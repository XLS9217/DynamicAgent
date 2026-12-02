# Wiki maintenance log

## 2026-12-02 · Initial repository review

Reviewed source at `eaa44d139fabb17a8d5c13b57c03bcb63281a4d3`. Traced the SDK and service together through creation, streaming, tool execution and cleanup. Checked storage and history claims against the accessors, migration code and tests. Recorded two differences between smoke examples and the current factories on the client and development pages. The index and skill use the repository itself as the source collection. [Index](index.md) · [Runtime](runtime.md) · [Client and operators](client-and-operators.md) · [Storage and memory](storage-and-memory.md) · [Development](development.md) · [Maintenance skill](../../.agents/skills/maintain-project-wiki/SKILL.md)

Validated the skill and local links. All 29 unit tests passed. A read-only trial of the skill traced a session-creation failure and SDK wheel selection to their source files. Live database, provider and smoke flows were reviewed from source.

## 2026-12-02 · Chat compaction events

Updated [storage and conversation memory](storage-and-memory.md) for the working-tree SDK 0.9.0 lifecycle. Checked hard-limit compaction, explicit requests, cancellation, failure and provider retries. A low-limit MarketingHelper worker exercised the SDK over HTTP and WebSocket and recorded the compaction tool and its usage in PostgreSQL with a controlled provider and a rolled-back worker transaction. [Event subscriptions](../client/event-subscribe.md) · [Service tests](../../tests/unit/test_compaction_events.py) · [SDK callback test](../../tests/unit/test_compaction_callback.py)
