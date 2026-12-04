"""Script name: test_follow_up.py. Exercise worker steering at each runtime boundary."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from dynamic_agent_client import DynamicAgentClient, TriggerResult
from dynamic_agent_client.service_handler import ServiceHandler
from dynamic_agent_service.agent.agent_runner import AgentRunner
from dynamic_agent_service.agent.agent_structs import AgentInvokeResult, AgentToolCall
from dynamic_agent_service.service.session_management import ChatAgentSession, TaskAgentSession


class FollowUpTests(unittest.IsolatedAsyncioTestCase):
    """Control exactly when the model, compactor and tools finish."""

    def setUp(self):
        self.session = ChatAgentSession("test")
        history = []

        async def append(role, item):
            history.append(item)
            return item.message_id or str(uuid4())

        self.session.append_message = append
        self.session.read_context = AsyncMock(side_effect=lambda: list(history))
        self.session.read_model_context = AsyncMock(side_effect=lambda: [item.public_message() for item in history])
        self.invoke = AsyncMock()
        self.send = AsyncMock()
        self.runner = AgentRunner("main", "main", SimpleNamespace(invoke=self.invoke), self.send)
        self.session.agi = SimpleNamespace(_runner=self.runner)
        self.session.trigger_id = self.runner.trigger_id = "turn"
        self.session._trigger_open = True
        self.session.client = SimpleNamespace(send_json=AsyncMock(), close=AsyncMock())
        self.runner.take_follow_ups = self.session.take_follow_ups
        self.runner.on_messages = self.session.persist_runner_messages
        self.initial = [{"role": "system", "content": "test"}, {"role": "user", "content": "work"}]

    async def submit(self, text, message_id=None):
        """Submit to the active session and require an immediate receipt."""
        receipt = await self.session.submit_trigger(text, message_id or str(uuid4()))
        self.assertEqual(receipt.trigger_id, "turn")

    async def test_steer_before_dispatch_or_final(self):
        """A pending instruction supersedes both a proposed tool and a proposed final answer."""
        requests = []
        tool = AgentToolCall(id="publish", name="Draft_publish", arguments="{}")

        async def respond(messages, **kwargs):
            requests.append(messages)
            if len(requests) == 1:
                identity = str(uuid4())
                await self.submit("Wait", identity)
                await self.submit("Wait", identity)
                return AgentInvokeResult(full_text="", tool_calls=[tool])
            if len(requests) == 2:
                await self.submit("Show the draft")
                return AgentInvokeResult(full_text="Draft ready.", tool_calls=[])
            return AgentInvokeResult(full_text="Here it is.", tool_calls=[])

        self.invoke.side_effect = respond
        await self.runner.trigger(self.initial)
        self.send.assert_not_awaited()
        self.assertEqual([m["content"] for m in requests[-1]],
                         ["test", "work", "Wait", "Draft ready.", "Show the draft"])
        self.assertEqual([m["content"] for m in await self.session.load_messages()],
                         ["Wait", "Draft ready.", "Show the draft", "Here it is."])
        self.session.client.send_json.assert_not_awaited()

    async def test_steer_during_parallel_tools(self):
        """Wait for the entire batch, then put both follow-ups after ordered results."""
        calls = [AgentToolCall(id=i, name="Read", arguments="{}") for i in ("a", "b")]
        self.invoke.side_effect = [AgentInvokeResult(full_text="", tool_calls=calls),
                                   AgentInvokeResult(full_text="done", tool_calls=[])]
        await self.runner.trigger(self.initial)
        await self.runner.append_tool_result("b", True, "B")
        await self.submit("first")
        await self.submit("second")
        self.assertEqual(len(await self.session.load_messages()), 1)
        await self.runner.append_tool_result("a", True, "A")
        await self.runner._continuation_task
        messages = self.invoke.await_args.kwargs["messages"]
        self.assertEqual([m["content"] for m in messages[-4:]], ["A", "B", "first", "second"])
        self.assertEqual([m["tool_call_id"] for m in messages[-4:-2]], ["a", "b"])

    async def test_steer_during_compaction(self):
        """Keep the exact new user instruction after the replacement memory."""
        async def compact():
            await self.submit("Exact new instruction")
            return [{"role": "user", "content": "memory"}]

        self.runner.on_compact = compact
        self.runner._last_total_tokens = self.runner.hard_limit_count
        self.invoke.return_value = AgentInvokeResult(full_text="done", tool_calls=[])
        await self.runner.trigger(self.initial)
        self.assertEqual([m["content"] for m in self.invoke.await_args.kwargs["messages"]],
                         ["test", "memory", "Exact new instruction"])

    async def test_stop_keeps_accepted_follow_up(self):
        """Stop cancels the waiting model and moves acknowledged input into history once."""
        entered = asyncio.Event()

        async def paused(**kwargs):
            entered.set()
            await asyncio.Event().wait()

        self.invoke.side_effect = paused
        self.session.agi.execution_tasks = self.runner.execution_tasks
        self.session.agi.reset_after_stop = self.runner.reset_after_stop
        self.session.agi.accumulated_assistant_text = ""
        self.session.agi.runner_id = self.runner.runner_id
        turn = asyncio.create_task(self.runner.trigger(self.initial))
        await asyncio.wait_for(entered.wait(), 1)
        await self.submit("keep the draft")
        terminal = await asyncio.wait_for(self.session.stop("turn"), 1)
        self.assertTrue(terminal.cancelled)
        self.assertTrue(turn.cancelled())
        await self.session.stop("turn")
        self.send.assert_not_awaited()
        self.assertEqual(await self.session.load_messages(), [{"role": "user", "content": "keep the draft"}])

    async def test_busy_task_rejects_another_trigger(self):
        """An active task returns HTTP 409 without accepting a follow-up."""
        from fastapi import HTTPException
        from dynamic_agent_service.service.service_router import TriggerRequest, trigger
        from dynamic_agent_service.service.session_management import SessionManager

        task = TaskAgentSession("test")
        task.agi = SimpleNamespace(_runner=self.runner)
        task._trigger_open = True
        with patch.object(SessionManager, "_sessions", {task.session_id: task}):
            with self.assertRaises(HTTPException) as rejected:
                await trigger(TriggerRequest(session_id=task.session_id, text="second"))
        self.assertEqual(rejected.exception.status_code, 409)
        self.assertEqual(await task.load_messages(), [])

    async def test_sdk_completion_race(self):
        """An input racing completion starts a new observable turn after the old one finishes."""
        from dynamic_agent_client.client_struct import AgentResponseChunk
        client = DynamicAgentClient()
        client.session_id = "session"

        replies = []
        client.on_complete = replies.append

        async def submit(session_id, text, *, trigger_id, images):
            return TriggerResult(success=True, trigger_id=trigger_id)

        with patch.object(ServiceHandler, "trigger", side_effect=submit):
            first = await client.trigger("first")
            second = await client.trigger("next")
        self.assertNotEqual(first.trigger_id, second.trigger_id)
        self.assertEqual(replies, [])
        for receipt, text in [(first, "old"), (second, "new"), (first, "duplicate")]:
            client._handle_response_chunk(AgentResponseChunk(type="agent_chunk", trigger_id=receipt.trigger_id,
                                                             text=text, finished=True))
        self.assertEqual(replies, ["old", "new"])

    async def test_sdk_steers_chat_through_http_and_receives_completion(self):
        """Run the SDK and service router together with a paused provider response."""
        import httpx
        from fastapi import FastAPI
        from dynamic_agent_service.agent.agent_general_interface import AgentGeneralInterface
        from dynamic_agent_service.service.service_router import router
        from dynamic_agent_service.service.session_management import SessionManager
        from dynamic_agent_service.logging.log_interface import LogInterface

        entered, release = asyncio.Event(), asyncio.Event()
        frames = asyncio.Queue()
        requested = []

        async def provider(messages, **kwargs):
            requested.append(messages)
            if len(requested) == 1:
                entered.set()
                await release.wait()
                return AgentInvokeResult(full_text="", tool_calls=[
                    AgentToolCall(id="publish", name="Draft_publish", arguments="{}")])
            await kwargs["stream_callback"](AgentResponseChunk(type="agent_chunk", text="draft"))
            return AgentInvokeResult(full_text="draft", tool_calls=[])

        async def websocket_frames():
            import json
            while True:
                yield json.dumps(await frames.get())

        from dynamic_agent_client.client_struct import AgentResponseChunk
        session = self.session
        session._trigger_open = False
        session.agi = await AgentGeneralInterface.create(openai_adapter=object(), setting="test",
                                                          send_tool_calls=session._send_tool_calls)
        self.addCleanup(LogInterface.release_session, session.session_id)
        session.agi._runner._response_handler.invoke = provider
        session.agi._runner.on_messages = session.persist_runner_messages
        session.agi._runner.take_follow_ups = session.take_follow_ups
        await session.attach_websocket(SimpleNamespace(send_json=frames.put))
        app = FastAPI()
        app.include_router(router)
        client = DynamicAgentClient()
        client.session_id, client.runner_id = session.session_id, session.agi.runner_id
        client.websocket = websocket_frames()
        events = []
        completed = asyncio.Queue()
        client.on_complete = completed.put_nowait
        client.on_event = events.append

        listener = asyncio.create_task(client._listen())
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
                with patch.object(ServiceHandler, "_http", http), patch.object(ServiceHandler, "_server_addr", "http://test"), \
                     patch.object(SessionManager, "_sessions", {session.session_id: session}):
                    turn = await asyncio.wait_for(client.trigger("publish"), 2)
                    await asyncio.wait_for(entered.wait(), 2)
                    steer = await asyncio.wait_for(client.trigger("show me first"), 2)
                    self.assertEqual(steer, turn)
                    self.assertTrue(turn.success)
                    self.assertTrue(completed.empty())
                    self.assertFalse(events)
                    release.set()
                    self.assertEqual(await asyncio.wait_for(completed.get(), 2), "draft")
                    self.assertTrue(completed.empty())
                    self.assertEqual(requested[-1][-1], {"role": "user", "content": "show me first"})
                    self.assertEqual([m["role"] for m in await session.load_messages()],
                                     ["user", "user", "assistant"])
        finally:
            release.set()
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
            await client.websocket.aclose()
            client.websocket = None
