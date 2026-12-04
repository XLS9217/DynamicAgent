"""Observe SDK trigger receipts and terminal callbacks in smoke scenarios."""
import asyncio


class SmokeTurns:
    """Collect completed replies without changing the SDK's receipt-only contract."""

    def __init__(self, client):
        self.client = client
        self.replies = asyncio.Queue()
        client.on_complete = self.replies.put_nowait

    async def submit(self, text, **kwargs):
        """Submit and require a successful, identifiable receipt."""
        result = await self.client.trigger(text, **kwargs)
        assert result.success and result.trigger_id, f"Trigger rejected: {result}"
        return result.trigger_id

    async def reply(self, timeout=120):
        """Wait for the main runner's completion callback."""
        return await asyncio.wait_for(self.replies.get(), timeout)

    async def run(self, text, *, images=None, timeout=120):
        """Submit one turn and wait for its callback before checking its output."""
        await self.submit(text, images=images)
        return await self.reply(timeout)
