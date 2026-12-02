"""Define the shared state, tool-call, and invocation-result models used by agents."""

from enum import StrEnum

from pydantic import BaseModel


class AgentState(StrEnum):
    """Lifecycle states for an agent invocation."""

    IDLE = "idle"
    RUNNING = "running"
    GATHERING = "gathering_tool_result"


class AgentToolCall(BaseModel):
    id: str
    name: str
    arguments: str  # this must be json string
    session_id: str | None = None
    runner_id: str | None = None


class AgentInvokeResult(BaseModel):
    full_text: str
    tool_calls: list[AgentToolCall]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_input_tokens: int | None = None
