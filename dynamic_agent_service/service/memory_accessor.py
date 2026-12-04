"""Script name: memory_accessor.py. Store session-scoped memory checkpoints."""
from dynamic_agent_service.external_service.pg_instance import PgInstance
from dynamic_agent_service.service.session_accessor import SessionAccessor


class MemoryAccessor:
    """Store durable chat memory."""

    @staticmethod
    async def save(session_id: str, checkpoint: dict, message) -> dict:
        """Atomically save the compacted user message and its checkpoint."""
        async with PgInstance.get_pool().acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("""
                    INSERT INTO session_message(message_id, session_id, content) VALUES($1,$2,$3::jsonb)
                    RETURNING sequence_no, (SELECT MAX(sequence_no) FROM session_message
                                            WHERE session_id = $2) AS previous
                    """,
                    checkpoint["last_message_id"], session_id, message.model_dump_json())
                await conn.execute("""
                    INSERT INTO session_memory_checkpoint(id,session_id,summary,compacted,last_message_id)
                    VALUES($1,$2,$3,$4,$5)
                """, checkpoint["id"], session_id, checkpoint["summary"],
                    checkpoint["compacted"], checkpoint["last_message_id"])
        # Include the new memory message in both the transcript and the cached model context.
        await SessionAccessor.cache_appended(session_id, row["previous"], row["sequence_no"], [message])
        return checkpoint

    @staticmethod
    async def all(session_id: str) -> list[dict]:
        """Read checkpoints only within the current session."""
        async with PgInstance.get_pool().acquire() as conn:
            rows = await conn.fetch("""
                SELECT c.id,c.summary,c.compacted,c.last_message_id
                FROM session_memory_checkpoint c JOIN session_message m
                  ON m.session_id=c.session_id AND m.message_id=c.last_message_id
                WHERE c.session_id=$1 ORDER BY m.sequence_no
            """, session_id)
        return [{k:str(v) for k,v in dict(row).items()} for row in rows]

