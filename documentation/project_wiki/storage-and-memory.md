# Storage and conversation memory

For a missing turn, establish the session type and which view the caller read. A chat has a durable transcript and a potentially shorter working context. A task keeps its transcript in the owning service process. See the [session lifecycle](runtime.md) and [wiki index](index.md).

## Why an older chat turn disappears from the API

1. `SessionAccessor.append_message` commits a versioned document with a stable UUID to PostgreSQL. The Redis list contains its model form, including image URLs and tool-call fields. Chat follow-ups wait in the live chat session until the runner can append them after the current tool batch or compaction. [Session accessor](../../dynamic_agent_service/service/session_accessor.py) ? [Storage integration test](../../tests/integration/test_follow_up_storage.py)
2. `SessionAccessor.load_messages` returns the complete durable transcript. For model input, `load_model_context` validates the cached revision and length and reads from the newest checkpoint, inclusive. It rebuilds a missing or old-format cache from PostgreSQL. [Session accessor](../../dynamic_agent_service/service/session_accessor.py)
3. Chat creation and the saved-messages endpoint use `load_context` and expose public image metadata. Model preparation also supplies an error result for each interrupted tool call missing its result. [Routes](../../dynamic_agent_service/service/service_router.py) ? [Model input assembly](../../dynamic_agent_service/service/session_management/agent_session_base.py)

## How a checkpoint advances the boundary

The chat client registers `MemoryOperator`. Its `compact` action must be the main runner's sole pending call. The service waits until the tool result has been recorded before compacting. A second path starts in `AgentRunner._invoke`. The runner compares its most recent total token count and a message-size estimate against the configured limits. The soft limit adds a hint for that invocation. The hard limit triggers compaction directly and rejects a replacement context that is still too large. [Client registration](../../dynamic_agent_client/src/dynamic_agent_client/chat_client.py) · [Memory actions](../../dynamic_agent_service/service/session_management/chat_agent_session.py) · [Runner thresholds](../../dynamic_agent_service/agent/agent_runner.py)

`CompactTaskAgent` receives the current context and last user instruction. Its sole tool accepts a summary and detailed compacted text. The chat session builds a user-role memory message from that submission and the last instruction. `MemoryAccessor.save` inserts this message and a checkpoint in one transaction, then adds the model-ready memory message to the full Redis list. The checkpoint's `last_message_id` points to the **new memory message**. Earlier rows remain available in the transcript. The memory tools list summaries and retrieve details within the current chat. [Compaction agent](../../dynamic_agent_service/agent/compact_agent.py) · [Checkpoint writer](../../dynamic_agent_service/service/memory_accessor.py) · [Session integration](../../dynamic_agent_service/service/session_management/chat_agent_session.py) · [Memory behavior tests](../../tests/unit/test_memory.py)

## Observing compaction and its cost

Before the compactor reads the snapshot it emits a `CompactionEvent` with status `started`. After the checkpoint write it emits `succeeded`. Failure and cancellation carry their own terminal statuses. All updates share one `tool_call_id` and identify the compactor runner and its parent. Both explicit and hard-limit compaction use this path. Terminal token counts cover usage reported by the compactor's provider requests, including retries. Consumers can bind `client.on_compact` or receive the same event via `on_event`. [Chat session](../../dynamic_agent_service/service/session_management/chat_agent_session.py) · [Usage capture](../../dynamic_agent_service/agent/compact_agent.py) · [Callback contract](../client/event-subscribe.md)

## Where images and settings survive

| Data | Location and lifetime |
| --- | --- |
| Chat settings | Redis string `chat:{session_id}:meta`. Expiring a disconnected chat drops its cached messages and retains metadata, PostgreSQL history, and media. [Chat expiration](../../dynamic_agent_service/service/session_management/chat_agent_session.py) · [Cleanup integration test](../../tests/integration/test_session_storage_cleanup.py) |
| Chat image | A message part contains a relative path, MIME type, byte size, and SHA-256. Uploads are staged beneath `MEDIA_DIR` and renamed to a service-generated path. Explicit chat storage deletion reads the rows to find the files to remove. [Media storage](../../dynamic_agent_service/service/media_storage.py) · [Session deletion](../../dynamic_agent_service/service/session_accessor.py) |
| Task messages and images | Turns live in `TaskAgentSession._messages`. Image bytes live at `task:{session_id}:image:{media_id}` with a TTL of `max(300, reconnect_keep + 60)` seconds. The cleanup loop refreshes live tasks' image TTLs. On expiration the session clears turns and removes its tracked keys. A service restart loses the in-process turns. [Task session](../../dynamic_agent_service/service/session_management/task_agent_session.py) · [Cleanup loop](../../dynamic_agent_service/service/session_management/session_manager.py) |

When model image input fails, follow the part through `MediaStorage.materialize`. It resolves the chat file or fetches the task's binary Redis key, verifies length and digest, and emits a base64 data URL. The public history projection exposes image metadata. [Materialization](../../dynamic_agent_service/service/media_storage.py) · [Public message projection](../../dynamic_agent_service/service/service_structs.py)

## Schema and migration sources

The fresh-install DDL defines `session_message`, `session_memory_checkpoint`, and `openai_resource`. The checkpoint's composite foreign key binds it to a message in the same session and cascades on message deletion. The resource table supplies model connection settings and selection priority. Older design notes show timestamp-ordered history and a smaller message schema. Use the DDL and accessor together to establish current columns and read order. [Fresh-install schema](../../dynamic_agent_service/init_storage.py) · [Resource selection](../../dynamic_agent_service/external_service/openai_resource_accessor.py) · [Storage reference](../storage/tables.md) · [Earlier storage design](../storage/new_session.md)

Two upgrades address different starting states. The Python migration converts the old text `role` and `content` columns into a JSONB document. The SQL migration backfills `sequence_no` in historical `create_at, message_id` order and creates the checkpoint table for existing installations. Identify the existing shape before choosing an upgrade. [Message document migration](../../dynamic_agent_service/migrate_session_messages.py) · [Memory history migration](../../migrations/memory_history.sql)

## Trace an invocation

Use the trigger ID to find `trigger_log/<trigger_id>.jsonl` under `CACHE_DIR` (default root `.cache`). An invocation without a trigger ID uses its invoke ID for the filename. The record's message ID links the trigger to its user turn. Runner and parent-runner IDs distinguish model calls within the same execution, and cancellation can append a separate record to that file. [Log context](../../dynamic_agent_service/logging/log_interface.py) · [File writer](../../dynamic_agent_service/logging/cache_log_accessor.py) · [Log integration test](../../tests/integration/test_log_interface_integration.py)
