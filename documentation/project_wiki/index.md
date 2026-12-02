# DynamicAgent project wiki

DynamicAgent lets a Python application give a model access to its own tools. The FastAPI service builds the model request and tracks the turn. When the model requests a tool, the service sends its name and arguments over the session WebSocket. The SDK runs the application's Python method and posts the result back so the model can continue. [SDK dispatch](../../dynamic_agent_client/src/dynamic_agent_client/client.py) · [Service runner](../../dynamic_agent_service/agent/agent_runner.py)

## Where to start

| If you need to know… | Start here |
| --- | --- |
| Who owns a turn, what finishes it, or what survives a disconnect? | [How a turn runs](runtime.md) follows a request from session creation through streaming, stop and reconnection. |
| Where is a tool registered, who executes it, and how does a child runner return its answer? | [Python client and operators](client-and-operators.md) traces the public factories, callbacks, tool bindings and result handoff. |
| Why does saved history begin halfway through a conversation? Where did an image or tool result go? | [Storage and conversation memory](storage-and-memory.md) distinguishes the transcript, active context, checkpoints, media and invocation logs. |
| How do I start the service, diagnose model selection, choose a test or build the matching SDK wheel? | [Development and verification](development.md) maps each task to its entry point and prerequisites. |

## Which file owns the contract?

The service imports `CreateSessionRequest` and `AgentResponseChunk` from the client package. For a protocol change, start with the SDK model, then trace both the FastAPI route that uses it and the SDK transport that serializes or reads it. The service defines its own persistence types, including `MessageItem`. A new stored field and a new wire field can therefore require changes in different files. [Session requests](../../dynamic_agent_client/src/dynamic_agent_client/session_struct.py) · [Stream events](../../dynamic_agent_client/src/dynamic_agent_client/client_struct.py) · [Service types and imports](../../dynamic_agent_service/service/service_structs.py) · [HTTP and WebSocket routes](../../dynamic_agent_service/service/service_router.py)

The endpoint guide provides example payloads. For the saved-context and memory routes, go directly to `session_messages` and `memory` in the router. For historical references to vector search, the archive records the removal of the built-in retrieval stack. Applications can expose their own retrieval through an operator. [Endpoint guide](../Endpoints.md) · [Current router](../../dynamic_agent_service/service/service_router.py) · [Retrieval migration record](../archive/BYEBYE_OLD_RAG.md)

## Maintaining this wiki

The repository's source, tests, migrations and design notes provide the evidence. Wiki pages connect those sources to answer recurring questions. The repository-local skill explains how to ingest a change, answer a question and check for drift. The log identifies the last reviewed source revision. This structure adapts Andrej Karpathy's LLM Wiki pattern to a codebase that already keeps its sources in Git. [Maintenance skill](../../.agents/skills/maintain-project-wiki/SKILL.md) · [Maintenance log](log.md) · [Karpathy's original LLM Wiki note](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)
