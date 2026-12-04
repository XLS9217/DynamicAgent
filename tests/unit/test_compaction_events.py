"""Exercise compaction events through the chat runner with controlled provider streams."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

from dynamic_agent_service.external_service.openai_resource_accessor import OpenAIResourceAccessor
from dynamic_agent_service.logging.log_interface import LogInterface
from dynamic_agent_service.service.memory_accessor import MemoryAccessor
from dynamic_agent_service.service.service_structs import MessageItem
from dynamic_agent_service.service.session_management import ChatAgentSession


def usage_frame(prompt, completion, cached=None):
    return SimpleNamespace(choices=[], usage=SimpleNamespace(
        prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion,
        prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
    ))


def delta_frame(**fields):
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(**fields))])


class CompactionEventTests(unittest.IsolatedAsyncioTestCase):
    async def test_low_limit_compacts_before_resuming_main_runner(self):
        attempts = 0

        async def stream(messages, tools, parallel_tool_calls):
            nonlocal attempts
            if not tools:
                self.assertIn("Compacted memory:", messages[-1]["content"])
                yield delta_frame(content="resumed")
                yield usage_frame(10, 1)
                return
            self.assertEqual(tools[0]["function"]["name"], "CompactionSubmitOperator_submit")
            attempts += 1
            if attempts == 1:
                yield delta_frame(content="retry me")
                yield usage_frame(5, 1, 0)
                return
            yield usage_frame(6, 1, 0)
            yield delta_frame(tool_calls=[SimpleNamespace(index=0, id="submit", function=SimpleNamespace(
                name="CompactionSubmitOperator_submit", arguments='{"summary":"brief","compacted":"details"}',
            ))])
            yield usage_frame(6, 3, 2)

        session = ChatAgentSession("test", soft_limit_count=250, hard_limit_count=300)
        self.addCleanup(LogInterface.release_session, session.session_id)
        history = [MessageItem.from_text("user", "past context " * 220)]
        session.read_model_context = AsyncMock(side_effect=lambda: [item.public_message() for item in history])

        async def append(role, item):
            history.append(item)
            return "user-message"

        session.append_message = append
        events = []

        async def save(session_id, checkpoint, message):
            self.assertEqual([e["status"] for e in events if e["type"] == "compaction"], ["started"])
            history[:] = [message]

        with (
            patch.object(OpenAIResourceAccessor, "get_active_resource", return_value=SimpleNamespace(
                api_key="test", base_url="test", model="test", bypass_proxy=False, resource_id="resource",
            )),
            patch("dynamic_agent_service.service.session_management.agent_session_base.OpenAIAdapter",
                  return_value=SimpleNamespace(async_stream_response=stream)),
            patch.object(LogInterface, "append_invoke_log") as log,
            patch.object(MemoryAccessor, "save", side_effect=save) as checkpoint,
        ):
            await session.agent_setup()
            await session.attach_websocket(SimpleNamespace(send_json=AsyncMock(side_effect=events.append)))
            session.start_trigger("continue", "turn")
            await session.active_trigger_task

        checkpoint.assert_awaited_once()
        start, terminal = [e for e in events if e["type"] == "compaction"]
        self.assertEqual((start["status"], terminal["status"]), ("started", "succeeded"))
        self.assertEqual(start["trigger_id"], "turn")
        self.assertEqual(start["parent_runner_id"], session.agi.runner_id)
        self.assertEqual(start["session_id"], session.session_id)
        self.assertTrue(start["runner_id"].startswith("compact-"))
        UUID(start["tool_call_id"])
        for field in ("session_id", "runner_id", "parent_runner_id", "tool_call_id", "trigger_id"):
            self.assertEqual(start[field], terminal[field])
        self.assertNotIn("prompt_tokens", start)
        self.assertNotIn("compacted_message", start)
        self.assertEqual(terminal["compacted_message"], checkpoint.await_args.args[2].parts[0].text)
        self.assertIn("Last user instruction:\ncontinue", terminal["compacted_message"])
        self.assertEqual((terminal["prompt_tokens"], terminal["completion_tokens"],
                          terminal["total_tokens"], terminal["cached_input_tokens"]), (11, 4, 15, 2))
        self.assertEqual([call.kwargs["runner_id"] for call in log.await_args_list],
                         [start["runner_id"], start["runner_id"], session.agi.runner_id])
        self.assertTrue(events[-1]["finished"])
        self.assertEqual(events[-1]["runner_id"], session.agi.runner_id)
        self.assertEqual(session.agi.accumulated_assistant_text, "resumed")

    async def test_explicit_request_acknowledges_before_checkpoint_failure(self):
        async def stream(*args, **kwargs):
            yield delta_frame(tool_calls=[SimpleNamespace(index=0, id="submit", function=SimpleNamespace(
                name="CompactionSubmitOperator_submit", arguments='{"summary":"brief","compacted":"details"}',
            ))])

        session = ChatAgentSession("test")
        session.agi = SimpleNamespace(
            runner_id="main", openai_adapter=SimpleNamespace(async_stream_response=stream),
            validate_pending_tool_call=lambda runner, tool: None,
            pending_tool_calls={"request": SimpleNamespace(name="MemoryOperator_compact", arguments="{}")},
        )
        session.trigger_id = "turn"
        session._trigger_open = True
        session.load_model_messages = AsyncMock(return_value=[])
        events = []
        session.client = SimpleNamespace(send_json=AsyncMock(side_effect=events.append))
        response = await session.memory(SimpleNamespace(
            runner_id="main", tool_call_id="request", action="compact", trigger_id="turn",
        ))
        self.assertEqual(response["status"], "requested")
        self.assertEqual(events, [])
        with (
            patch.object(LogInterface, "append_invoke_log"),
            patch.object(MemoryAccessor, "save", side_effect=RuntimeError("write failed")),
        ):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                await session.compacted_context()
        self.assertEqual([event["status"] for event in events], ["started", "failed"])
        self.assertNotEqual(events[0]["tool_call_id"], "request")
        self.assertNotIn("total_tokens", events[-1])
        self.assertEqual(events[-1]["error"], "write failed")
        self.assertNotIn("compacted_message", events[-1])

    async def test_interrupted_stream_reports_observed_usage(self):
        for status in ("failed", "cancelled"):
            with self.subTest(status=status):
                waiting = asyncio.Event()

                async def stream(*args, **kwargs):
                    yield usage_frame(3, 0)
                    if status == "failed":
                        raise ValueError("provider failed")
                    waiting.set()
                    await asyncio.Event().wait()

                session = ChatAgentSession("test")
                session.agi = SimpleNamespace(runner_id="main", openai_adapter=SimpleNamespace(async_stream_response=stream))
                session.trigger_id = "turn"
                session.load_model_messages = AsyncMock(return_value=[])
                events = []
                session.client = SimpleNamespace(send_json=AsyncMock(side_effect=events.append))
                with patch.object(LogInterface, "append_invoke_log"), patch.object(MemoryAccessor, "save") as save:
                    task = asyncio.create_task(session.perform_compaction())
                    if status == "cancelled":
                        await asyncio.wait_for(waiting.wait(), timeout=2)
                        task.cancel()
                    with self.assertRaises(asyncio.CancelledError if status == "cancelled" else ValueError):
                        await task
                save.assert_not_awaited()
                self.assertEqual([e["status"] for e in events], ["started", status])
                self.assertEqual(events[-1]["total_tokens"], 3)
                self.assertEqual(events[-1]["completion_tokens"], 0)
                self.assertNotIn("cached_input_tokens", events[-1])
                if status == "failed":
                    self.assertEqual(events[-1]["error"], "provider failed")
