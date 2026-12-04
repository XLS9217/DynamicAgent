# Development and verification

Run commands from the repository root. The uv workspace contains the Python SDK and FastAPI service. The workspace and service declare Python 3.13 or newer. The independently distributed SDK declares Python 3.11 or newer. [Workspace manifest](../../pyproject.toml) · [Service manifest](../../dynamic_agent_service/pyproject.toml) · [SDK manifest](../../dynamic_agent_client/pyproject.toml)

## Start a development service

1. Install the locked workspace with `uv sync --frozen`. Configure `POSTGRES_DSN` and `REDIS_URL` for the intended development stores. The service loads its environment on startup. [PostgreSQL pool](../../dynamic_agent_service/external_service/pg_instance.py) · [Redis client](../../dynamic_agent_service/external_service/redis_instance.py) · [Service entry point](../../dynamic_agent_service/__main__.py)
2. For a **new database**, `uv run -m dynamic_agent_service.init_storage` creates the tables and indexes. Schema initialization is a separate command from server startup. For an existing installation, check the message and checkpoint migrations against its schema. [Initializer](../../dynamic_agent_service/init_storage.py) · [Storage and migrations](storage-and-memory.md)
3. Start the development server with `uv run -m dynamic_agent_service`. Its module entry point runs Uvicorn on port 7777 with reload enabled. `GET /health` checks the HTTP process. Creating a session also requires an enabled model resource in PostgreSQL. [FastAPI application](../../dynamic_agent_service/__main__.py) · [Session setup](../../dynamic_agent_service/service/session_management/agent_session_base.py)

If health succeeds but session creation returns HTTP 500, check the server traceback. When it says `No enabled OpenAI resource is configured`, inspect the resource table with `uv run -m TUI`. The terminal browser reads PostgreSQL and marks the active resource. The accessor chooses an enabled, undeleted row by descending priority, breaking ties by resource ID. Agent setup uses that row's model, URL and credentials to create the adapter. Its `bypass_proxy` option and local endpoint detection control proxy use. [Exception handler](../../dynamic_agent_service/__main__.py) · [Resource browser](../../TUI/resource_browser.py) · [Selection query](../../dynamic_agent_service/external_service/openai_resource_accessor.py) · [Provider adapter](../../dynamic_agent_service/external_service/openai_adapter.py)

## Choose a verification path

| Change or symptom | Relevant check |
| --- | --- |
| Startup, SDK factories, usage events, parameter limits or memory behavior | Run `uv run python -m unittest discover -s tests/unit`. The suite includes mocked connections and streamed provider responses. [Startup](../../tests/unit/test_service_lifespan.py) · [Factories](../../tests/unit/test_client_memory_registration.py) · [Usage](../../tests/unit/test_cached_input_tokens.py) · [Tool schemas](../../tests/unit/test_param_limits.py) · [Memory](../../tests/unit/test_memory.py) |
| Expired chat, missing cache or unexpected log record | Integration tests use configured stores. The cleanup test uses a unique session and rolls back PostgreSQL writes. The logging test redirects logs to a temporary directory. [Cleanup test](../../tests/integration/test_session_storage_cleanup.py) · [Storage helpers](../../tests/test_util/storage_check.py) · [Log test](../../tests/integration/test_log_interface_integration.py) |
| Two real conversational turns | On a configured local development service, the PowerShell commands below select the chat branch of the example. The default task branch uses a service-generated session ID. Both branches check what happens when more input arrives during a tool call. [Basic chat smoke script](../../tests/smoke/basic_chat.py) · [Session factory](../../dynamic_agent_service/service/session_management/session_manager.py) |

```powershell
$env:SMOKE_SESSION_TYPE = 'chat'
uv run python tests/smoke/basic_chat.py
```

The smoke script creates and deletes its own session and calls the configured model. The repository's development guide describes smoke fixtures and test isolation. [Development conventions](../../DEV_GUIDE.md) · [Session lifecycle](runtime.md)

## Serve a matching SDK wheel

The Docker build creates the client wheel in `/app/sdk_dist`. To prepare the same artifact locally, run `uv build --package dynamic-agent-client --out-dir sdk_dist`. The SDK router matches the installed client version against wheel names in that directory, or in `DYNAMIC_AGENT_SDK_DIST_DIR` when configured. A missing match yields HTTP 503, and multiple matches yield HTTP 500. `GET /sdk/manifest.json` returns the version, download path and SHA-256. The simple package index is at `/sdk/simple/`. [Docker build](../../Dockerfile) · [SDK router](../../dynamic_agent_service/service/sdk_router.py)

[Project wiki index](index.md)
