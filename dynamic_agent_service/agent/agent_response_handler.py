"""Invoke the model, process streamed responses and tool calls, and record invocation logs."""

from contextlib import aclosing
from typing import Callable

from openai import APIError

from dynamic_agent_service.agent.agent_structs import AgentToolCall, AgentInvokeResult
from dynamic_agent_service.external_service.openai_adapter import OpenAIAdapter
from dynamic_agent_client.client_struct import AgentResponseChunk
from dynamic_agent_service.logging.log_interface import LogInterface

DATA_INSPECTION_ERROR_MARKER = "DataInspectionFailed"
SAFETY_RETRY_INSTRUCTION = (
    "The previous response may have been rejected by the model provider's safety "
    "inspection. Answer safely and briefly. Avoid explicit, violent, hateful, "
    "sexual, or otherwise sensitive details. If the request cannot be answered "
    "safely, refuse briefly and offer a safe alternative."
)
DATA_INSPECTION_FALLBACK = (
    "I couldn't complete that response because the model provider rejected the "
    "generated output during safety inspection. Please rephrase the request or "
    "remove sensitive details and try again."
)


def _is_data_inspection_failed(exc: Exception) -> bool:
    return isinstance(exc, APIError) and DATA_INSPECTION_ERROR_MARKER in str(exc)


def _with_safety_retry_instruction(messages: list) -> list:
    retry_messages = [dict(message) for message in messages]
    if retry_messages and retry_messages[0].get("role") == "system":
        retry_messages[0]["content"] = (
            f"{retry_messages[0].get('content', '')}\n\n"
            f"Additional safety instruction:\n{SAFETY_RETRY_INSTRUCTION}"
        )
    else:
        retry_messages.insert(0, {"role": "system", "content": SAFETY_RETRY_INSTRUCTION})
    return retry_messages


class AgentResponseHandler:
    """
    The response wrapper for generating response
    """
    def __init__(
        self,
        openai_adapter: OpenAIAdapter,
        parallel_tool_calls: bool = False,
        log_session_id: str | None = None,
        runner_id: str = "main",
        parent_runner_id: str | None = None,
        on_attempt_usage: Callable[[dict[str, int]], None] | None = None,
    ):
        self.openai_adapter = openai_adapter
        self.parallel_tool_calls = parallel_tool_calls
        self.log_session_id = log_session_id
        self.runner_id = runner_id
        self.parent_runner_id = parent_runner_id
        self.on_attempt_usage = on_attempt_usage

    async def _invoke_once(
        self,
        messages: list,
        tools: list | None,
        stream_callback: Callable | None,
    ) -> AgentInvokeResult:
        observed_usage: dict[str, int] = {}
        try:
            result = await self._stream_response_flow(messages, tools, stream_callback, observed_usage)
        except BaseException as exc:
            if self.log_session_id is not None:
                await LogInterface.append_invoke_log(
                    session_id=self.log_session_id,
                    runner_id=self.runner_id,
                    parent_runner_id=self.parent_runner_id,
                    messages=messages,
                    usage_detail=observed_usage or None,
                    error={**LogInterface.error(exc), "stream_progress": getattr(self, "_stream_progress", {})},
                )
            raise
        finally:
            if self.on_attempt_usage is not None:
                self.on_attempt_usage(observed_usage)

        if self.log_session_id is not None:
            await LogInterface.append_invoke_log(
                session_id=self.log_session_id,
                runner_id=self.runner_id,
                parent_runner_id=self.parent_runner_id,
                messages=messages,
                text=result.full_text or None,
                tool_use={
                    "items": [tool_call.model_dump() for tool_call in result.tool_calls],
                } if result.tool_calls else None,
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                usage_detail=result.model_dump(
                    include={"prompt_tokens", "completion_tokens", "total_tokens", "cached_input_tokens"},
                    exclude_none=True,
                ),
            )
        return result

    async def _stream_response_flow(
            self,
            messages: list,
            tools: list | None,
            stream_callback: Callable | None,
            observed_usage: dict[str, int],
    ) -> AgentInvokeResult:
        """
        Handle streaming response flow.

        :param messages: Conversation history in OpenAI format (including system message)
        :param tools: Optional list of tools in OpenAI function calling format
        :param stream_callback: Async callback for content chunks
        :return: AgentInvokeResponse with full text and tool calls
        """
        import time
        started = time.monotonic()
        self._stream_progress = {"phase": "waiting", "chunks": 0, "text_chars": 0, "tool_argument_chars": 0}
        full_response = ""
        tool_calls_dict = {}
        async with aclosing(self.openai_adapter.async_stream_response(
            messages,
            tools=tools,
            parallel_tool_calls=self.parallel_tool_calls,
        )) as stream:
            async for chunk in stream:
                # Count provider activity without exposing generated arguments.
                progress = self._stream_progress
                elapsed = round(time.monotonic() - started, 3)
                progress.setdefault("first_chunk_seconds", elapsed)
                progress.update(chunks=progress["chunks"] + 1, last_chunk_seconds=elapsed)

                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    # Provider usage frames contain cumulative counts for this request.
                    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
                        count = getattr(usage, name, None)
                        if type(count) is int and count >= 0:
                            observed_usage[name] = count
                    details = getattr(usage, "prompt_tokens_details", None)
                    reported_cache = getattr(details, "cached_tokens", None)
                    if type(reported_cache) is int and reported_cache >= 0:
                        observed_usage["cached_input_tokens"] = reported_cache
                    if stream_callback:
                        await stream_callback(AgentResponseChunk(
                            type="agent_chunk",
                            text="",
                            **observed_usage,
                        ))

                if hasattr(chunk, 'choices') and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta

                    if hasattr(delta, 'content') and delta.content:
                        full_response += delta.content
                        if stream_callback:
                            await stream_callback(AgentResponseChunk(type="agent_chunk", text=delta.content))

                    if hasattr(delta, 'tool_calls') and delta.tool_calls:
                        for tool_call_chunk in delta.tool_calls:
                            idx = tool_call_chunk.index
                            if idx not in tool_calls_dict:
                                tool_calls_dict[idx] = {
                                    "id": "",
                                    "name": "",
                                    "arguments": ""
                                }

                            if hasattr(tool_call_chunk, 'id') and tool_call_chunk.id:
                                tool_calls_dict[idx]["id"] = tool_call_chunk.id

                            if hasattr(tool_call_chunk, 'function'):
                                func = tool_call_chunk.function
                                if hasattr(func, 'name') and func.name:
                                    tool_calls_dict[idx]["name"] = func.name
                                if hasattr(func, 'arguments') and func.arguments:
                                    tool_calls_dict[idx]["arguments"] += func.arguments

                progress.update(
                    phase="building_tool_result" if tool_calls_dict else "generating",
                    text_chars=len(full_response),
                    tool_argument_chars=sum(len(tc["arguments"]) for tc in tool_calls_dict.values()),
                )
                if stream_callback:
                    await stream_callback(AgentResponseChunk(
                        type="agent_chunk", text="", stream_progress=dict(progress)))

        tool_calls = [
            AgentToolCall(
                id=tc["id"],
                name=tc["name"],
                arguments=tc["arguments"]
            )
            for tc in tool_calls_dict.values()
        ]

        if not self.parallel_tool_calls and len(tool_calls) > 1:
            tool_calls = tool_calls[:1]

        return AgentInvokeResult(
            full_text=full_response,
            tool_calls=tool_calls,
            **observed_usage,
        )

    async def invoke(
            self,
            messages: list,
            tools: list = None,
            stream_callback: Callable[[str], None] | None = None,
    ) -> AgentInvokeResult:
        """
        Invoke the response flow.

        :param messages: Conversation history in OpenAI format (including system message)
        :param tools: Optional list of tools in OpenAI function calling format
        :param stream_callback: Async callback for content chunks
        :return: AgentInvokeResponse with full text and tool calls
        """
        try:
            return await self._invoke_once(messages, tools, stream_callback)
        except Exception as exc:
            if not _is_data_inspection_failed(exc):
                raise


        try:
            return await self._invoke_once(
                _with_safety_retry_instruction(messages),
                tools,
                stream_callback,
            )
        except Exception as exc:
            if not _is_data_inspection_failed(exc):
                raise


            if stream_callback:
                await stream_callback(AgentResponseChunk(type="agent_chunk", text=DATA_INSPECTION_FALLBACK))
            return AgentInvokeResult(full_text=DATA_INSPECTION_FALLBACK, tool_calls=[])
