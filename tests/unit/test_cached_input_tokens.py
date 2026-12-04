"""Verify provider cache usage through the service stream and client callbacks."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from openai.types.completion_usage import CompletionUsage

from dynamic_agent_client import AgentResponseChunk, DynamicAgentClient
from dynamic_agent_service.agent.agent_response_handler import AgentResponseHandler
from dynamic_agent_service.agent.agent_runner import AgentRunner


class CachedInputTokensTest(unittest.IsolatedAsyncioTestCase):
    """Exercise streaming, callback accumulation, and cancellation without a service."""

    async def test_final_provider_usage_reaches_callback_and_log(self):
        """Preserve reported cache hits and zeros while leaving missing detail unknown."""
        for detail, expected in [({"cached_tokens": 6}, 6), ({"cached_tokens": 0}, 0), (None, None)]:
            with self.subTest(detail=detail):
                usage = CompletionUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12,
                                        prompt_tokens_details=detail)

                async def stream(*args, **kwargs):
                    yield SimpleNamespace(choices=[], usage=None)
                    yield SimpleNamespace(choices=[], usage=usage)

                handler = AgentResponseHandler(SimpleNamespace(async_stream_response=stream), log_session_id="session")
                sdk = DynamicAgentClient()
                sdk.session_id = "session"
                sdk.runner_id = "runner"
                sdk._open_turns.add("turn")
                events = []
                sdk.on_event = events.append
                chunks = []

                async def forward(chunk):
                    chunks.append(chunk)
                    sdk._handle_response_chunk(AgentResponseChunk.model_validate_json(chunk.model_dump_json()))

                runner = AgentRunner("main", "runner", handler, stream_callback=forward)
                runner.trigger_id = "turn"
                with patch("dynamic_agent_service.agent.agent_response_handler.LogInterface.append_invoke_log",
                           new_callable=AsyncMock) as log:
                    await runner.trigger([{"role": "user", "content": "hello"}])

                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].cached_input_tokens, expected)
                self.assertEqual((events[0].prompt_tokens, events[0].total_tokens), (10, 12))
                self.assertEqual(chunks[-1].cached_input_tokens, expected)
                logged = log.await_args.kwargs["usage_detail"]
                self.assertEqual(logged.get("cached_input_tokens"), expected)
                self.assertEqual("cached_input_tokens" in logged, expected is not None)

    def test_cancel_preserves_only_observed_cache_usage(self):
        """Close an interrupted invocation with the latest explicit cache count."""
        for expected in (12, 0, None):
            with self.subTest(cache=expected):
                sdk = DynamicAgentClient()
                sdk.session_id = "session"
                # The legacy wire format has no cached_input_tokens field.
                legacy = AgentResponseChunk.model_validate({"type": "agent_chunk", "text": "part"})
                sdk._accumulate_invocation(legacy)
                if expected is not None:
                    sdk._accumulate_invocation(AgentResponseChunk(type="agent_chunk", text="", cached_input_tokens=expected))
                sdk._accumulate_invocation(legacy)
                terminal = sdk._accumulate_invocation(AgentResponseChunk(
                    type="agent_chunk", text="", finished=True, cancelled=True,
                ))
                self.assertTrue(terminal.cancelled)
                self.assertEqual(terminal.cached_input_tokens, expected)
