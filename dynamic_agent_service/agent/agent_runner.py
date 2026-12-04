"""Run an agent's model-and-tool loop while tracking lifecycle and streamed output."""

import asyncio
import json
from typing import Awaitable, Callable

from dynamic_agent_service.agent.agent_response_handler import AgentResponseHandler
from dynamic_agent_service.agent.agent_structs import AgentState, AgentToolCall
from dynamic_agent_client.client_struct import AgentResponseChunk


class AgentRunner:
    """Stateful execution loop for one agent."""

    def __init__(
        self,
        name: str,
        runner_id: str,
        response_handler: AgentResponseHandler,
        send_tool_calls: Callable[[list[AgentToolCall]], Awaitable[None]] | None = None,
        stream_callback: Callable | None = None,
        parent_runner: "AgentRunner | None" = None,
    ):
        if response_handler is None:
            raise ValueError("An agent response handler is required")
        if not name.strip():
            raise ValueError("Agent runner name must not be empty")
        if not runner_id.strip():
            raise ValueError("Agent runner ID must not be empty")

        self.name = name.strip()
        self.runner_id = runner_id.strip()
        self._response_handler = response_handler
        self._send_tool_calls = send_tool_calls
        self._stream_callback = stream_callback
        self.parent_runner = parent_runner
        self.parent_tool_call_id: str | None = None

        self.state = AgentState.IDLE
        self.pending_tool_calls: dict[str, AgentToolCall] = {}
        self.pending_tool_results: dict[str, str] = {}
        self._running_message_list: list[dict] = []
        self._tools: list[dict] = []
        self._full_assistant_text = ""
        self.trigger_id: str | None = None
        self._execution_tasks: set[asyncio.Task] = set()
        self._continuation_task: asyncio.Task | None = None
        self.on_messages = None
        self.on_error = None
        self.after_tools = None
        self.soft_limit_count = 512_000
        self.hard_limit_count = 768_000
        self._last_total_tokens = 0
        self._persisted_text_length = 0
        self.on_compact = None
        self.action_lock = asyncio.Lock()
        self.pending_input_bytes = 0
        self.take_follow_ups = None

    @property
    def accumulated_assistant_text(self) -> str:
        return self._full_assistant_text

    @property
    def stream_callback(self) -> Callable | None:
        return self._stream_callback

    @stream_callback.setter
    def stream_callback(self, callback: Callable | None) -> None:
        self._stream_callback = callback

    async def trigger(self, messages: list[dict], tools: list[dict] | None = None) -> None:
        if self.state is not AgentState.IDLE:
            raise RuntimeError(f"Agent is {self.state}")

        self.state = AgentState.RUNNING
        self._running_message_list = list(messages)
        self._tools = list(tools or [])
        self._full_assistant_text = ""
        self._persisted_text_length = 0

        await self.invoke()

    async def invoke(self) -> None:
        """Track the active invocation so stop can cancel every continuation."""
        task = asyncio.current_task()
        self._execution_tasks.add(task)
        try:
            while await self._invoke():
                pass
        finally:
            self._execution_tasks.discard(task)

    async def _invoke(self) -> bool:
        """Return true when a follow-up supersedes the model's proposed action."""
        if self.state is not AgentState.RUNNING:
            raise RuntimeError(f"Agent is {self.state}")

        messages = await self._request_messages()
        previous_text = self._full_assistant_text
        invoke_response = await self._response_handler.invoke(
            messages=messages,
            tools=self._tools,
            stream_callback=self._handle_response_chunk,
        )

        # Reconcile final text without duplicating the chunks already collected.
        self._full_assistant_text = previous_text + (invoke_response.full_text or "")

        self._last_total_tokens = getattr(invoke_response, "total_tokens", 0) or 0
        async with self.action_lock:
            superseded = bool(self.pending_input_bytes)
            await self._commit_response(invoke_response, superseded)
        return superseded

    async def _request_messages(self) -> list[dict]:
        """Check the input size, compact if needed, and append waiting user text last."""
        compacted = False
        while True:
            async with self.action_lock:
                size = len(json.dumps(self._running_message_list, ensure_ascii=False).encode("utf-8"))
                count = max(self._last_total_tokens, size // 3) + self.pending_input_bytes // 3
                if self.on_compact is None or count < self.hard_limit_count:
                    self._running_message_list.extend(await self.drain_follow_ups())
                    break
            if compacted:
                raise RuntimeError("Compacted context still exceeds the hard limit")
            replacement = await self.on_compact()
            self._running_message_list = [self._running_message_list[0], *replacement]
            self._last_total_tokens = 0
            compacted = True

        messages = list(self._running_message_list)
        if self.on_compact is not None and count >= self.soft_limit_count:
            messages[0] = {**messages[0], "content": messages[0]["content"] +
                          "\nContext soft limit reached. Consider calling MemoryOperator_compact()."}
        return messages

    async def drain_follow_ups(self) -> list[dict]:
        """Commit accepted user messages in arrival order at a safe boundary."""
        if not self.pending_input_bytes:
            return []
        messages = await self.take_follow_ups()
        self.pending_input_bytes = 0
        return messages

    async def _commit_response(self, invoke_response, superseded: bool) -> None:
        """Record streamed text and dispatch only the action selected at the gate."""
        calls = [] if superseded else invoke_response.tool_calls
        assistant = self._build_assistant_tool_call_message(invoke_response) if calls else {
            "role": "assistant", "content": invoke_response.full_text or "",
        }
        if self.on_messages is not None and (not superseded or assistant["content"]):
            await self.on_messages([assistant])
        if superseded and assistant["content"]:
            self._running_message_list.append(assistant)
        self._persisted_text_length = len(self._full_assistant_text)
        finished = not calls and not superseded
        terminal_text = ""
        if finished:
            terminal_text = self._full_assistant_text if self.parent_runner is not None else assistant["content"]
            self._complete_run()
        await self._emit_chunk(AgentResponseChunk(
            type="agent_chunk",
            text=terminal_text,
            invoked=True,
            finished=finished,
            cached_input_tokens=getattr(invoke_response, "cached_input_tokens", None),
        ))

        if calls:
            if self._send_tool_calls is None:
                raise RuntimeError("Tool call sender is not configured")

            self._running_message_list.append(assistant)
            self._start_tool_result_gather(calls)
            await self._send_tool_calls(calls)

    async def _handle_response_chunk(self, chunk: AgentResponseChunk) -> None:
        """Forward model stream chunks with runner metadata."""
        if chunk.text and not chunk.finished:
            self._full_assistant_text += chunk.text
        await self._emit_chunk(chunk)

    async def _emit_chunk(self, chunk: AgentResponseChunk) -> None:
        if self._stream_callback is None:
            return
        await self._stream_callback(chunk.model_copy(update={
            "trigger_id": self.trigger_id,
            "runner_id": self.runner_id,
            "runner_name": self.name,
            "parent_runner_id": (
                self.parent_runner.runner_id if self.parent_runner is not None else None
            ),
            "parent_tool_call_id": self.parent_tool_call_id,
        }))

    async def append_tool_result(self, tool_call_id: str, ok: bool, result: object) -> None:
        if self.state is not AgentState.GATHERING:
            raise ValueError(f"Agent is {self.state}")
        if tool_call_id not in self.pending_tool_calls:
            raise ValueError("Unknown tool_call_id")
        if tool_call_id in self.pending_tool_results:
            return

        content = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
        if not ok and not content.startswith("Error:"):
            content = f"Error: {content}"
        self.pending_tool_results[tool_call_id] = content

        if self._all_tool_results_received():
            self._continuation_task = asyncio.create_task(self._continue_safely())
            self._execution_tasks.add(self._continuation_task)
            self._continuation_task.add_done_callback(self._execution_tasks.discard)

    async def _continue_safely(self) -> None:
        """Report continuation failures instead of leaving the trigger pending."""
        try:
            await self._complete_tool_results_and_invoke()
        except Exception as exc:
            if self.on_error is None:
                raise
            await self.on_error(exc)

    def execution_tasks(self) -> set[asyncio.Task]:
        """Return owned tasks that must finish cancellation before runner reuse."""
        tasks = self._execution_tasks.copy()
        if self._continuation_task is not None:
            tasks.add(self._continuation_task)
        return {task for task in tasks if not task.done()}

    def reset_after_stop(self) -> None:
        """Release execution state once owned tasks have been cancelled."""
        self._complete_run()
        self._continuation_task = None

    def _start_tool_result_gather(self, tool_calls: list[AgentToolCall]) -> None:
        self.state = AgentState.GATHERING
        self.pending_tool_calls = {tool_call.id: tool_call for tool_call in tool_calls}
        self.pending_tool_results = {}

    async def _complete_tool_results_and_invoke(self) -> None:
        if self.state is not AgentState.GATHERING:
            return

        tool_messages = [
            {
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": self.pending_tool_results[tool_call.id],
            }
            for tool_call in self.pending_tool_calls.values()
        ]
        if self.on_messages is not None:
            await self.on_messages(tool_messages)
        self._running_message_list.extend(tool_messages)
        if self.after_tools is not None:
            replacement = await self.after_tools()
            if replacement is not None:
                self._running_message_list = [self._running_message_list[0], *replacement]
                self._last_total_tokens = 0
        self._clear_tool_state()
        self.state = AgentState.RUNNING
        await self.invoke()

    def _all_tool_results_received(self) -> bool:
        return all(tool_call_id in self.pending_tool_results for tool_call_id in self.pending_tool_calls)

    def _clear_tool_state(self) -> None:
        self.pending_tool_calls = {}
        self.pending_tool_results = {}

    def _complete_run(self) -> None:
        """Clear execution state while retaining completed text until the next trigger."""
        self._clear_tool_state()
        self._running_message_list = []
        self._tools = []
        self.state = AgentState.IDLE

    @staticmethod
    def _build_assistant_tool_call_message(invoke_response) -> dict:
        return {
            "role": "assistant",
            "content": invoke_response.full_text or None,
            "tool_calls": [
                {
                    "id": tool_call.id,
                    "type": "function",
                    "function": {
                        "name": tool_call.name,
                        "arguments": tool_call.arguments,
                    },
                }
                for tool_call in invoke_response.tool_calls
            ],
        }
