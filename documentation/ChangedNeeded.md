# Worker follow-ups and the Redis chat cache

Implemented in the working tree for SDK 0.10.0. See the [SDK example](client/quick-start.md), [HTTP contract](Endpoints.md) and [storage reference](storage/tables.md).

## 1. Let the user talk to a chat worker while it is working

Suppose I ask a worker to publish a draft. While it is preparing the post, I send “Wait, show me the draft first.” I want that message to reach the same worker, in the same turn, with the work it has already done.

| When I send the message | What should happen |
| --- | --- |
| The worker is idle | Start a turn, as today. |
| The model is still answering | Accept my message immediately. When the model finishes that response, check for my message before sending a tool call or marking the turn complete. If my message is waiting, give it to the model so it can choose its next action. |
| A tool call has already been sent | Let the call report what happened. Give the model the result and then my message. If the post was already published, the worker should tell me that. |
| The worker is compacting its history | Keep my message pending. Add it after the new compacted memory is ready so the model sees my exact words. |

A busy task rejects a second trigger. A busy chat keeps pending text in process memory. Restarting the service discards any text still waiting.

Keep the same `trigger_id` and working message list. Keep **Stop** as a separate action for ending the turn. If several follow-ups arrive, keep them in the order I sent them. Show each one in the conversation as soon as DA accepts it, even if a tool is still running.

For a tool call already in progress, the order the model reads should be:

```text
user        Check the draft.
assistant   Calls read_draft (call_17).
tool        Returns the draft for call_17.
user        Keep it under 100 words.    ← arrived while read_draft was running
```

If the model requested several tools together, collect the results for that batch before adding the follow-ups. Save each accepted follow-up once. If the turn finishes just as a message arrives, use that message to start the next turn.

### What happens after the model responds

The diagram's **ReAct Space** is the part of the working message list that grows during this turn. It holds the assistant's tool calls, the matching results, and any user follow-ups that the runner has picked up. The adapter receives the working messages and the available tool definitions.

After parsing a response, the runner makes one decision before it sends a tool call or marks the answer final. Read the table from the top and take the first matching row.

| What the runner sees | What it does next |
| --- | --- |
| Stop was accepted for this turn | End the turn through the existing cancellation path. Stop can also interrupt a model stream or a running tool while the runner is waiting. |
| A follow-up arrived before the proposed action was sent | Add the follow-up to the working messages and ask the model again. Leave the proposed action unsent. |
| The response requests tools | Record the calls, send them, and wait for their results. |
| The response contains a final answer | Deliver the answer and finish the turn. |

## 2. Cache the whole chat as a plain message list in Redis

Each entry in `chat:{session_id}:messages` decodes directly into a message the model accepts. PostgreSQL retains the versioned `MessageItem` with its ID and typed parts. For example, a whole two-message chat should look like this:

```json
[
  {"role": "user", "content": "Check the draft."},
  {"role": "assistant", "content": "The draft is 84 words."}
]
```

Use the same shape for tools and images. An assistant tool call keeps `tool_calls`; its result keeps the matching `tool_call_id`. An image message uses model-ready image content. A follow-up waiting for a tool result belongs in the pending inbox until it can be added to the list in the order shown above.

PostgreSQL owns the full chat history and the checkpoint records. Rebuild a missing or old-format cache from PostgreSQL. After compaction, the full transcript includes the new compacted user message. For the next model request, start at that message, include everything after it, and prepend the system prompt.
