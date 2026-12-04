# Python SDK callbacks

Bind callbacks once on the client before submitting input. Each handler is a synchronous Python function that takes one argument and returns `None`. The same handlers receive updates on subsequent turns.

| Callback | Argument type | When it fires |
| --- | --- | --- |
| `on_complete(reply)` | `str` | Once when the main turn finishes. A stopped turn delivers the saved partial reply. |
| `on_chunk(chunk)` | `AgentResponseChunk` | As a runner streams text, reports usage, finishes a model invocation, or ends its turn. |
| `on_event(event)` | `AgentEvent` | When the SDK emits one of the three events below. Use `event.type` to distinguish them. |
| `on_compact(event)` | `CompactionEvent` | When chat compaction starts, then succeeds, fails, or is cancelled. |

## Events delivered to `on_event`

| `event.type` | Python type | What the event tells you |
| --- | --- | --- |
| `agent_invocation` | `AgentInvocationEvent` | One model invocation ended. `text` holds its accumulated output. Token counts are available when reported. |
| `tool_execution` | `ToolExecutionEvent` | A client-side tool started, succeeded, failed, or was cancelled. Match updates by `tool_call_id`. Read `result` on success and `error` on failure. |
| `compaction` | `CompactionEvent` | The chat is compacting its history. On success, `compacted_message` contains the exact saved memory text. If both callbacks are registered, the SDK delivers this event to `on_event` first and then to `on_compact`. Count its usage once. |

## Detecting turn completion

In `on_chunk`, check `chunk.finished and chunk.runner_id == client.runner_id` to detect the end of the main turn. A subagent can finish while its parent continues. If `chunk.cancelled` is true on the main terminal chunk, its `text` holds the saved partial answer. A chunk with only `invoked=True` marks the end of one model invocation, and the turn can continue with tools or a follow-up.

The SDK returns `TriggerResult(success, trigger_id)` when the service responds. Read the finished reply in `client.on_complete`. [Registration example](event-subscribe.md#subscribe) · [Callback dispatch](../../dynamic_agent_client/src/dynamic_agent_client/client.py) · [Payload definitions](../../dynamic_agent_client/src/dynamic_agent_client/client_struct.py)
