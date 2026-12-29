"""Shared test setup: actions wait for their turn, so tests must not really sleep."""
from __future__ import annotations

import asyncio
import time

import pytest

from tiktokrapi import pacing


class Clock:
    """Stands in for `time` inside `tiktokrapi.pacing`: sleeping only moves the clock."""

    def __init__(self) -> None:
        self.slept: list[float] = []
        self._ahead = 0.0

    def time(self) -> float:
        return time.time() + self._ahead

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.skip(seconds)

    def skip(self, seconds: float) -> None:
        self._ahead += seconds


class AsyncClock:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds / 2000)  # a short real wait keeps things in their true order
        self._clock.sleep(seconds)


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(pacing, "time", fake)
    monkeypatch.setattr(pacing, "asyncio", AsyncClock(fake))
    return fake
