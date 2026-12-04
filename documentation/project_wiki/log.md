# Wiki maintenance log

## 2026-12-02 · Initial repository review

Reviewed source at `eaa44d139fabb17a8d5c13b57c03bcb63281a4d3`. Traced the SDK and service together through creation, streaming, tool execution and cleanup. Checked storage and history claims against the accessors, migration code and tests. Recorded two differences between smoke examples and the current factories on the client and development pages. The index and skill use the repository itself as the source collection. [Index](index.md) · [Runtime](runtime.md) · [Client and operators](client-and-operators.md) · [Storage and memory](storage-and-memory.md) · [Development](development.md) · [Maintenance skill](../../.agents/skills/maintain-project-wiki/SKILL.md)

Validated the skill and local links. All 29 unit tests passed. A read-only trial of the skill traced a session-creation failure and SDK wheel selection to their source files. Live database, provider and smoke flows were reviewed from source.

## 2026-12-02 · Chat compaction events

Updated [storage and conversation memory](storage-and-memory.md) for the working-tree SDK 0.9.0 lifecycle. Checked hard-limit compaction, explicit requests, cancellation, failure and provider retries. A low-limit MarketingHelper worker exercised the SDK over HTTP and WebSocket and recorded the compaction tool and its usage in PostgreSQL with a controlled provider and a rolled-back worker transaction. [Event subscriptions](../client/event-subscribe.md) · [Service tests](../../tests/unit/test_compaction_events.py) · [SDK callback test](../../tests/unit/test_compaction_callback.py)

## 2026-12-03 ? Worker follow-ups and Redis chat messages

Updated the [runtime](runtime.md) and [storage](storage-and-memory.md) pages for the SDK 0.10.0 working tree. Traced receipt, tool ordering, compaction and turn completion through the SDK and service. Verified checkpoint and cache reads with a disposable Redis namespace and rolled-back PostgreSQL schema. Downstream worker UI integration is outside this review. [Runtime tests](../../tests/unit/test_follow_up.py) ? [Storage tests](../../tests/integration/test_follow_up_storage.py)

## 2026-12-04 ? One entry point for text input

Revised [runtime](runtime.md) for the working-tree SDK and service. The service selects the turn for each text trigger. Checked overlapping submissions and delivery of the previous turn's terminal frame against the [SDK and service tests](../../tests/unit/test_follow_up.py).

The working-tree implementation now limits follow-ups to chat sessions and keeps pending text in memory. Verified busy-task rejection and loss of queued text when a chat session is recreated. [Storage behavior](storage-and-memory.md)

The SDK now returns a `TriggerResult` on admission and delivers the main reply through `on_complete`. The live smoke suite exercised all eight scripts, running the basic scenario with both session types. The chat used its original turn ID for a correction received during tool execution. The busy task rejected the correction and finished the original request. [Callback reference](../client/callbacks.md) · [Smoke scenario](../../tests/smoke/basic_chat.py)
