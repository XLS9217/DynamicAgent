"""Check how a chat subscriber receives the server's compaction lifecycle."""
import asyncio
import unittest
from unittest.mock import patch

from dynamic_agent_client import AgentResponseChunk, CompactionEvent, DynamicAgentChatClient
from dynamic_agent_client.service_handler import ServiceHandler


class CompactionCallbackTest(unittest.IsolatedAsyncioTestCase):
    async def test_compaction_is_reported_without_ending_or_adding_text_to_the_turn(self):
        client = DynamicAgentChatClient()
        client.session_id = "session"
        client.runner_id = "main"
        wire = asyncio.Queue()

        async def messages():
            while (message := await wire.get()) is not None:
                yield message

        async def post_trigger(session_id, text, *, trigger_id):
            start = CompactionEvent(
                session_id=session_id, trigger_id=trigger_id, runner_id="compact-1",
                parent_runner_id="main", tool_call_id="operation-1", status="started",
            )
            for frame in (
                start.model_copy(update={"trigger_id": "old-turn"}),
                start.model_copy(update={"session_id": "other-session"}),
                start,
                start.model_copy(update={"status": "succeeded", "total_tokens": 19, "cached_input_tokens": 0}),
                AgentResponseChunk(type="agent_chunk", text="ready", finished=True, trigger_id=trigger_id),
            ):
                wire.put_nowait(frame.model_dump_json())
            wire.put_nowait(None)

        events, compact_events, chunks = [], [], []
        client.websocket = messages()
        listener = asyncio.create_task(client._listen())
        with patch.object(ServiceHandler, "trigger", side_effect=post_trigger):
            answer = await asyncio.wait_for(client.trigger(
                "continue", on_chunk=chunks.append, on_event=events.append, on_compact=compact_events.append,
            ), timeout=2)
        await listener
        client.websocket = None
        await client.close()
        self.assertEqual(answer, "ready")
        self.assertEqual(events, compact_events)
        self.assertEqual([event.status for event in events], ["started", "succeeded"])
        self.assertEqual([event.tool_call_id for event in events], ["operation-1"] * 2)
        self.assertEqual(events[-1].total_tokens, 19)
        self.assertEqual(events[-1].cached_input_tokens, 0)
        self.assertEqual([chunk.text for chunk in chunks], ["ready"])
