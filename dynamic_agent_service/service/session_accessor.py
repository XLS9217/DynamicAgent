"""Session message documents are written to PostgreSQL and cached in Redis.

Reads use Redis first and restore the cache from PostgreSQL on a cache miss.
"""
import json
import logging
import uuid

from redis.exceptions import RedisError, WatchError

from dynamic_agent_service.external_service.pg_instance import PgInstance
from dynamic_agent_service.external_service.redis_instance import RedisInstance
from dynamic_agent_service.service.media_storage import MediaStorage
from dynamic_agent_service.service.service_structs import MessageItem, SessionMeta, StoredImagePart


def _messages_key(session_id: str) -> str:
    return f"chat:{session_id}:messages"


def _meta_key(session_id: str) -> str:
    return f"chat:{session_id}:meta"


def _legacy_messages_key(session_id: str) -> str:
    return f"session:{session_id}:messages"


class SessionAccessor:
    """Read and write durable chat history and its model-ready Redis cache."""

    @staticmethod
    async def append_message(
        session_id: str,
        item: MessageItem,
    ) -> str:
        """Append a message to Redis and persist chat messages in PostgreSQL."""
        message_id = item.message_id or str(uuid.uuid4())
        item = item.model_copy(update={"message_id": message_id})
        pool = PgInstance.get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("""
                INSERT INTO session_message (message_id, session_id, content)
                VALUES ($1, $2, $3::jsonb)
                RETURNING sequence_no, (SELECT MAX(sequence_no) FROM session_message
                                        WHERE session_id = $2) AS previous
            """, message_id, session_id, item.model_dump_json())

        await SessionAccessor.cache_appended(session_id, row["previous"], row["sequence_no"], [item])
        return message_id

    @staticmethod
    async def cache_appended(session_id: str, previous: int | None, revision: int, items: list[MessageItem]) -> None:
        """Extend the matching cache revision with a committed batch of messages."""
        try:
            key = _messages_key(session_id)
            encoded = [json.dumps(await MediaStorage.materialize(item), ensure_ascii=False) for item in items]
            appended = await RedisInstance.get_client().eval("""
                local revision = redis.call('GET', KEYS[2])
                if (revision == ARGV[1] and redis.call('EXISTS', KEYS[1]) == 1)
                    or (ARGV[1] == '0' and not revision and redis.call('EXISTS', KEYS[1]) == 0) then
                    for i = 3, #ARGV do redis.call('RPUSH', KEYS[1], ARGV[i]) end
                    redis.call('SET', KEYS[2], ARGV[2])
                    return 1
                end
                return 0
            """, 2, key, key + ":revision", str(previous or 0), str(revision), *encoded)
            if not appended:
                await SessionAccessor.refresh_cache(session_id)
        except Exception:
            logging.getLogger(__name__).warning("Chat cache update failed", exc_info=True)

    @staticmethod
    async def load_messages(session_id: str) -> list[MessageItem]:
        """Return full storage documents, including their durable message IDs."""
        async with PgInstance.get_pool().acquire() as conn:
            rows = await conn.fetch(
                "SELECT message_id, content FROM session_message WHERE session_id = $1 ORDER BY sequence_no",
                session_id,
            )
        return [SessionAccessor._parse_content(row["content"]).model_copy(
            update={"message_id": str(row["message_id"])}) for row in rows]

    @staticmethod
    async def refresh_cache(session_id: str) -> list[dict]:
        """Rebuild the complete model-ready transcript and return the active context."""
        key = _messages_key(session_id)
        snapshot = None
        try:
            async with RedisInstance.get_client().pipeline(transaction=True) as pipe:
                # A concurrent append, cache expiry or deletion wins over this snapshot.
                await pipe.watch(key, key + ":revision")
                snapshot = await SessionAccessor._model_snapshot(session_id)
                rows, messages = snapshot
                pipe.multi()
                pipe.delete(key, key + ":revision", _legacy_messages_key(session_id))
                if rows:
                    pipe.rpush(key, *(json.dumps(message, ensure_ascii=False) for message in messages))
                    pipe.set(key + ":revision", str(rows[-1]["sequence_no"]))
                await pipe.execute()
        except WatchError:
            pass
        except (RedisError, OSError):
            logging.getLogger(__name__).warning("Chat cache unavailable", exc_info=True)
        if snapshot is None:
            snapshot = await SessionAccessor._model_snapshot(session_id)
        rows, messages = snapshot
        return [message for row, message in zip(rows, messages) if row["active"]]

    @staticmethod
    async def _model_snapshot(session_id: str) -> tuple[list, list[dict]]:
        """Read transcript rows and their checkpoint boundary in the same SQL snapshot."""
        async with PgInstance.get_pool().acquire() as conn:
            rows = await conn.fetch("""
                SELECT m.content, m.sequence_no, m.sequence_no >= COALESCE((
                    SELECT MAX(b.sequence_no) FROM session_memory_checkpoint c
                    JOIN session_message b ON b.message_id = c.last_message_id
                    WHERE c.session_id = $1
                ), 0) AS active
                FROM session_message m WHERE m.session_id = $1 ORDER BY m.sequence_no
            """, session_id)
        messages = [await MediaStorage.materialize(SessionAccessor._parse_content(row["content"]))
                    for row in rows]
        return rows, messages

    @staticmethod
    async def load_model_context(session_id: str) -> list[dict]:
        """Validate the cached transcript against PostgreSQL and read the checkpoint suffix."""
        async with PgInstance.get_pool().acquire() as conn:
            bounds = await conn.fetchrow("""
                SELECT count(*) AS size, max(sequence_no) AS revision,
                       count(*) FILTER (WHERE sequence_no < (
                           SELECT MAX(b.sequence_no) FROM session_memory_checkpoint c
                           JOIN session_message b ON b.message_id = c.last_message_id
                           WHERE c.session_id = $1
                       )) AS start_at
                FROM session_message WHERE session_id = $1
            """, session_id)
        key = _messages_key(session_id)
        try:
            async with RedisInstance.get_client().pipeline(transaction=True) as pipe:
                pipe.get(key + ":revision")
                pipe.llen(key)
                pipe.lrange(key, bounds["start_at"], -1)
                revision, size, values = await pipe.execute()
            if revision == str(bounds["revision"]) and size == bounds["size"]:
                messages = [json.loads(value) for value in values]
                if all(isinstance(message, dict) and "role" in message and "content" in message for message in messages):
                    return messages
        except Exception:
            logging.getLogger(__name__).warning("Reading chat cache failed", exc_info=True)
        return await SessionAccessor.refresh_cache(session_id)

    @staticmethod
    async def load_context(session_id: str) -> list[MessageItem]:
        """Read history starting at the latest compact call, inclusive."""
        async with PgInstance.get_pool().acquire() as conn:
            rows = await conn.fetch("""
                SELECT m.message_id, m.content
                FROM session_message m
                WHERE m.session_id = $1
                  AND m.sequence_no >= COALESCE((
                      SELECT MAX(boundary.sequence_no)
                      FROM session_memory_checkpoint c
                      JOIN session_message boundary
                        ON boundary.session_id = c.session_id
                       AND boundary.message_id = c.last_message_id
                      WHERE c.session_id = $1
                  ), 0)
                ORDER BY m.sequence_no
            """, session_id)
        return [SessionAccessor._parse_content(row["content"]).model_copy(
            update={"message_id": str(row["message_id"])}) for row in rows]


    @staticmethod
    async def delete_cached_messages(
        session_id: str,
        delete_media: bool = False,
        keep_meta: bool = False,
    ) -> None:
        """Delete Redis state and optionally its referenced media files."""
        redis = RedisInstance.get_client()
        key = _messages_key(session_id)
        if delete_media and await redis.exists(key):
            items = await SessionAccessor.load_messages(session_id)
            await MediaStorage.delete([part for item in items for part in item.parts if isinstance(part, StoredImagePart)])
        keys = [key, key + ":revision", f"session:chat:{session_id}:messages", f"session:chat:{session_id}:memory"]
        if not keep_meta:
            keys.extend((_meta_key(session_id), f"session:chat:{session_id}:meta"))
        keys.append(_legacy_messages_key(session_id))
        await redis.delete(*keys)

    @staticmethod
    async def delete_session(session_id: str) -> None:
        """Delete storage owned by one chat session."""
        pool = PgInstance.get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT content FROM session_message WHERE session_id = $1",
                session_id,
            )
            await conn.execute("DELETE FROM session_message WHERE session_id = $1", session_id)
        await SessionAccessor.delete_cached_messages(session_id)
        await MediaStorage.delete(SessionAccessor._images_from_values([row["content"] for row in rows]))

    @staticmethod
    async def save_meta(meta: SessionMeta) -> None:
        """Store session type and reconnect metadata in Redis."""
        redis = RedisInstance.get_client()
        await redis.set(_meta_key(meta.session_id), meta.model_dump_json())

    @staticmethod
    async def load_meta(session_id: str) -> SessionMeta | None:
        """Load persisted chat metadata."""
        redis = RedisInstance.get_client()
        raw = await redis.get(_meta_key(session_id))
        if raw is None:
            # Sessions created before the namespace change keep their settings.
            raw = await redis.get(f"session:chat:{session_id}:meta")
        if raw:
            return SessionMeta.model_validate_json(raw)
        return None

    @staticmethod
    async def has_persisted_messages(session_id: str) -> bool:
        """Check whether an ID already owns durable chat history."""
        pool = PgInstance.get_pool()
        async with pool.acquire() as conn:
            return bool(await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM session_message WHERE session_id = $1)",
                session_id,
            ))

    @staticmethod
    def _images_from_values(values: list[str | bytes | dict]) -> list[StoredImagePart]:
        """Extract stored image references from message documents."""
        return [
            part
            for value in values
            for part in SessionAccessor._parse_content(value).parts
            if isinstance(part, StoredImagePart)
        ]

    @staticmethod
    def _parse_content(value: str | bytes | dict) -> MessageItem:
        """Validate JSONB returned as either decoded data or a JSON string."""
        if isinstance(value, bytes):
            value = value.decode("utf-8")
        return MessageItem.model_validate(json.loads(value) if isinstance(value, str) else value)
