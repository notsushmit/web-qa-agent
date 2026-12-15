import asyncio
import time
from datetime import UTC, datetime


class Clock:
    """Real time. Tests swap in a fake with the same three methods."""

    def monotonic(self) -> float:
        return time.monotonic()

    def now(self) -> datetime:
        return datetime.now(UTC)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
