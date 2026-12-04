"""Smoke test two conversational turns in a session."""
import asyncio
import os
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from dotenv import load_dotenv
from dynamic_agent_client import (
    AgentOperator,
    AgentResponseChunk,
    agent_tool,
    DynamicAgentChatClient,
    DynamicAgentTaskClient,
)
from dynamic_agent_client.service_handler import ServiceHandler
from tests.test_util.smoke_turns import SmokeTurns

load_dotenv()


class DraftOperator(AgentOperator):
    """Hold a tool call open while the client submits another message."""

    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    @agent_tool(description="Read the draft title.")
    async def read(self) -> str:
        """Wait until the smoke sends the second message."""
        self.started.set()
        await self.release.wait()
        return "Draft title: Silver Heron"


async def check_busy_submission(client, turns):
    """Observe the service accepting busy chat input or rejecting busy task input."""
    draft = DraftOperator()
    await client.add_operator(draft)
    turn_id = await turns.submit("Call DraftOperator_read and reply with the title.")
    try:
        await asyncio.wait_for(draft.started.wait(), 60)
        second = await client.trigger("Instead, reply with only the word marigold.")
        if client.session_type == "chat":
            assert second.success and second.trigger_id == turn_id, second
        else:
            assert not second.success and second.trigger_id is None, second
        assert turns.replies.empty()
    finally:
        draft.release.set()
    answer = await turns.reply()
    expected = "marigold" if client.session_type == "chat" else "silver heron"
    assert expected in answer.lower(), answer
    print(f"Busy {client.session_type} receipt and final reply verified")


async def main():
    client = None
    session_id = f"smoke-basic-chat-{uuid4().hex[:8]}"

    try:
        port = os.getenv("PORT", "7777")
        session_type = os.getenv("SMOKE_SESSION_TYPE", "task")
        client_type = DynamicAgentChatClient if session_type == "chat" else DynamicAgentTaskClient
        await client_type.connect(server_addr=f"http://localhost:{port}")

        client = await client_type.create(
            setting="You are a concise assistant.",
            session_id=session_id if session_type == "chat" else None,
        )
        print(f"session_id: {client.session_id}")
        print(f"session_type: {client.session_type}")
        print(f"messages on create: {client.messages}")
        session_id = client.session_id
        assert client.messages == [], "fresh smoke session should start empty"

        def on_chunk(chunk: AgentResponseChunk):
            if chunk.parent_runner_id is None and chunk.text and not chunk.finished:
                print(chunk.text, end="", flush=True)

        print("\n--- trigger ---")
        client.on_chunk = on_chunk
        turns = SmokeTurns(client)
        response = await turns.run("Say 'pong' and nothing else.")
        print()
        assert response, "expected a non-empty assistant response"

        follow_up = await turns.run(
            "What single word did you just say? Reply with only that word.",
        )
        print()
        assert "pong" in follow_up.lower(), "expected in-memory history to be available"

        await check_busy_submission(client, turns)
        print("ALL PASSED")
    finally:
        if client is not None:
            await client.close()
            await client.delete_session(session_id)

        await ServiceHandler.stop()


if __name__ == "__main__":
    asyncio.run(main())
