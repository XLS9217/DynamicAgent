"""Script name: test_follow_up_storage.py. Verify chat follow-ups and cache in isolated storage."""
import json
import hashlib
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from dotenv import load_dotenv

from dynamic_agent_service.external_service.pg_instance import PgInstance
from dynamic_agent_service.external_service.redis_instance import RedisInstance
from dynamic_agent_service.init_storage import SCHEMA_SQL
from dynamic_agent_service.service.memory_accessor import MemoryAccessor
from dynamic_agent_service.service.service_structs import MessageItem, StoredImagePart
from dynamic_agent_service.service.media_storage import MediaStorage
from dynamic_agent_service.service.session_accessor import SessionAccessor
from dynamic_agent_service.service.session_management import ChatAgentSession
import asyncio
from tests.test_util.storage_check import storage_connections


class FollowUpStorageTests(unittest.IsolatedAsyncioTestCase):
    """Use rolled-back PostgreSQL tables and a disposable Redis namespace."""

    async def test_history_cache_and_checkpoint(self):
        """Keep pending text in process memory, preserve tool ordering and migrate an old cache."""
        load_dotenv()
        session_id = str(uuid4())
        key = f"chat:{session_id}:messages"
        async with storage_connections(), PgInstance.get_pool().acquire() as conn:
            redis = RedisInstance.get_client()
            transaction = conn.transaction()
            await transaction.start()
            try:
                schema = "test_da_" + uuid4().hex
                await conn.execute(f"CREATE SCHEMA {schema}")
                await conn.execute(f"SET LOCAL search_path TO {schema}")
                await conn.execute(SCHEMA_SQL)
                pool = MagicMock()
                pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
                with patch.object(PgInstance, "get_pool", return_value=pool):
                    user = MessageItem.from_text("user", "work")
                    await SessionAccessor.append_message(session_id, user)
                    call = {"id": "check", "type": "function", "function": {"name": "Read", "arguments": "{}"}}
                    await SessionAccessor.append_message(session_id, MessageItem.from_model(
                        {"role": "assistant", "content": "", "tool_calls": [call]}))
                    chat = ChatAgentSession("test", session_id=session_id)
                    chat.agi = SimpleNamespace(_runner=SimpleNamespace(runner_id="main", pending_input_bytes=0,
                                                                      action_lock=asyncio.Lock()))
                    chat.trigger_id = "turn"
                    chat._trigger_open = True
                    receipt = await chat.submit_trigger("wait", str(uuid4()))
                    restored = ChatAgentSession("test", session_id=session_id)
                    self.assertEqual(await restored.take_follow_ups(), [])
                    self.assertEqual(len(await restored.read_context()), 2)
                    self.assertEqual(await redis.llen(key), 2)
                    await SessionAccessor.append_message(session_id, MessageItem.from_model(
                        {"role": "tool", "content": "result", "tool_call_id": "check"}))
                    self.assertEqual(await chat.take_follow_ups(), [{"role": "user", "content": "wait"}])
                    self.assertEqual(await chat.take_follow_ups(), [])
                    self.assertTrue(receipt.success)
                    self.assertEqual(receipt.trigger_id, "turn")
                    snapshot = [json.loads(v) for v in await redis.lrange(key, 0, -1)]
                    self.assertEqual([m["role"] for m in snapshot], ["user", "assistant", "tool", "user"])
                    self.assertEqual(snapshot[1]["tool_calls"], [call])
                    self.assertEqual(snapshot[2]["tool_call_id"], "check")
                    self.assertEqual(snapshot[-1], {"role": "user", "content": "wait"})
                    await redis.delete(key, key + ":revision")
                    await redis.rpush(key, user.model_dump_json())
                    self.assertEqual(await SessionAccessor.load_model_context(session_id), snapshot)
                    memory = MessageItem.from_text("user", "compacted")
                    memory.message_id = str(uuid4())
                    await MemoryAccessor.save(session_id, {"id": str(uuid4()), "summary": "summary",
                                              "compacted": "memory", "last_message_id": memory.message_id}, memory)
                    await SessionAccessor.append_message(session_id, MessageItem.from_text("assistant", "done"))
                    self.assertEqual(await redis.llen(key), 6)
                    with patch.object(SessionAccessor, "refresh_cache", side_effect=AssertionError("cache miss")):
                        context = await SessionAccessor.load_model_context(session_id)
                    self.assertEqual([m["content"] for m in context], ["compacted", "done"])
                    with TemporaryDirectory() as directory, patch.object(MediaStorage, "root", return_value=Path(directory)):
                        data = b"GIF89a-test"
                        (Path(directory) / "sample.gif").write_bytes(data)
                        image = StoredImagePart(media_id=uuid4(), relative_path="sample.gif", mime_type="image/gif",
                                                byte_size=len(data), sha256=hashlib.sha256(data).hexdigest())
                        await SessionAccessor.append_message(session_id, MessageItem.from_user("Look", [image]))
                        with patch.object(MediaStorage, "materialize", side_effect=AssertionError("cache miss")):
                            message = (await SessionAccessor.load_model_context(session_id))[-1]
                        self.assertEqual(message["content"][1]["image_url"]["url"], "data:image/gif;base64,R0lGODlhLXRlc3Q=")
                        public = (await SessionAccessor.load_context(session_id))[-1].public_message()
                        self.assertEqual(public["content"][1]["type"], "image")
            finally:
                await transaction.rollback()
                await redis.delete(key, key + ":revision")
