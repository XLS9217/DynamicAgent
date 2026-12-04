# Client Quick Start

## Install

With Python 3.11 or newer, install the SDK from your backend's package index.

```sh
uv add --index "http://localhost:7777/sdk/simple" dynamic-agent-client
```

## Choose a session

|                         | Chat (`DynamicAgentChatClient`)                             | Task (`DynamicAgentTaskClient`)                                                                                        |
| ----------------------- | ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| When to use it          | A conversation someone can steer or return to later.          | A job with a defined input and result, such as calculating a total.                                                      |
| While a turn is running | Another text trigger adds a follow-up to that turn.           | A new trigger is rejected while the task is busy.                                                                        |
| Afterward               | Reopen the chat by session ID to continue from saved history. | You can run another turn on the same live session. Its history is lost when the session expires or the service restarts. |

Both clients can use tools. In each example, `trigger()` submits the input and `on_complete(reply)` receives the finished answer.

## Chat

```python
from dynamic_agent_client import DynamicAgentChatClient

def on_complete(reply: str) -> None:
    print(reply)

await DynamicAgentChatClient.connect("http://localhost:7777")
client = await DynamicAgentChatClient.create(
  setting="Reply concisely."
)
client.on_complete = on_complete

await client.trigger("Hello!")
```

`trigger()` returns a `TriggerResult`. Its `success` field tells you whether the service accepted the message. Its `trigger_id` identifies the turn, or is `None` on rejection. When the turn finishes, `on_complete` prints the reply.

**Image Input**

Use a vision-capable model and a local image file such as `photo.png`.

```python
from dynamic_agent_client import DynamicAgentChatClient

def on_complete(reply: str) -> None:
    print(reply)

await DynamicAgentChatClient.connect("http://localhost:7777")
client = await DynamicAgentChatClient.create(
  setting="Describe images concisely."
)
client.on_complete = on_complete

await client.trigger(
  "What is in this photo?",
  images=["photo.png"]
)
```

## Send a follow-up

Call `trigger()` again. A running chat accepts the message on the same turn.

```python
from dynamic_agent_client import DynamicAgentChatClient

def on_complete(reply: str) -> None:
    print(reply)

await DynamicAgentChatClient.connect("http://localhost:7777")
client = await DynamicAgentChatClient.create(
  setting="Reply concisely."
)
client.on_complete = on_complete

await client.trigger("Explain what is the transformer")

await client.trigger("Give me a shorter answer.")
```

## Task with a tool

Create a calculator with the precision you want, then register it with the task. The SDK runs `add()` locally when the model requests it. [Operator guide](operator.md)

```python
from dynamic_agent_client import (
  AgentOperator,
  DynamicAgentTaskClient,
  agent_tool,
  description,
  flow,
)

class Calculator(AgentOperator):
    # Each calculator keeps its own rounding precision.
    def __init__(self, decimal_places: int):
        super().__init__()
        self.decimal_places = decimal_places

    # Tell the model what this operator can do.
    @description
    def describe(self) -> str:
        return f"Adds two numbers and rounds the sum to {self.decimal_places} decimal places."

    # Tell the model when to call the tool and how to use its result.
    @flow
    def add_numbers(self) -> str:
        return "Call add with the two numbers, then report the returned sum."

    # The SDK runs this Python method when the model calls add.
    @agent_tool(description="Add two numbers")
    async def add(self, a: float, b: float) -> float:
        return round(a + b, self.decimal_places)

def on_complete(reply: str) -> None:
    print(reply)

await DynamicAgentTaskClient.connect("http://localhost:7777")
client = await DynamicAgentTaskClient.create(
  setting="Use the calculator for arithmetic."
)
client.on_complete = on_complete

# Register this instance so each call uses its two-decimal precision.
calculator = Calculator(decimal_places=2)
await client.add_operator(calculator)

await client.trigger("Add 12.345 and 6.789.")
```

## Events

Bind `on_event` to observe what happens during a turn. This example prints the token count for each model call and the finished reply for the turn.

```python
from dynamic_agent_client import (
  AgentEvent,
  AgentInvocationEvent,
  DynamicAgentChatClient,
)

def on_event(event: AgentEvent) -> None:
    if isinstance(event, AgentInvocationEvent):
        print("Tokens used:", event.total_tokens)

def on_complete(reply: str) -> None:
    print(reply)

await DynamicAgentChatClient.connect("http://localhost:7777")
client = await DynamicAgentChatClient.create(
  setting="Reply concisely."
)
client.on_event = on_event
client.on_complete = on_complete

await client.trigger("Explain attention in one sentence.")
```

| Event | When it arrives |
| --- | --- |
| `AgentInvocationEvent` | A model call finishes. Token counts are available when the provider reports them. |
| `ToolExecutionEvent` | A tool starts, succeeds, fails, or is cancelled. Match updates by `tool_call_id`. |
| `CompactionEvent` | Chat history compaction starts or ends. On success, `compacted_message` contains the saved text. |

## Stop a Turn

Stop a running request, then ask a new question in the same chat.

```python
from dynamic_agent_client import DynamicAgentChatClient

def on_complete(reply: str) -> None:
    print(reply)

await DynamicAgentChatClient.connect("http://localhost:7777")
client = await DynamicAgentChatClient.create(
  setting="Explain machine learning in plain English."
)
client.on_complete = on_complete

await client.trigger("Write a detailed tutorial on transformers.")
await client.stop()

await client.trigger("Explain attention in one sentence.")
```

## Session Lifetime

Save the session ID to reopen the chat later. Close the shared connection when your application exits.

```python
from dynamic_agent_client import DynamicAgentChatClient
from dynamic_agent_client.service_handler import ServiceHandler

await DynamicAgentChatClient.connect("http://localhost:7777")
client = await DynamicAgentChatClient.create(
  setting="Reply concisely."
)
session_id = client.session_id
await client.close()

client = await DynamicAgentChatClient.create(
  setting="Reply concisely.",
  session_id=session_id
)
await client.close()
await ServiceHandler.stop()
```
