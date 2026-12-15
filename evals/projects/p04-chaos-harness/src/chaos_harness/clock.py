"""Time sources for the mock backend and the clients under test.

Backoff is a property of *time*: whether a client waited 1 s or 8 s between
attempts is the thing being graded. Real sleeps would make a 280-case run
take hours and its timings noisy, so harness runs use a :class:`VirtualClock`
that the clients sleep on and the transport advances by each response's
latency. Every timestamp in the request log is then exact and reproducible.
:class:`WallClock` serves ``chaos-harness serve`` for external clients.
"""

from __future__ import annotations

import threading
import time
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float:
        """Seconds since the clock started."""
        ...

    def sleep(self, seconds: float) -> None: ...


class VirtualClock:
    """A clock that only moves when someone sleeps or a response takes time."""

    def __init__(self, start: float = 0.0) -> None:
        self._t = float(start)
        self._lock = threading.Lock()

    def now(self) -> float:
        with self._lock:
            return self._t

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("a clock cannot go backwards")
        with self._lock:
            # Round to the microsecond so sums of float delays stay reproducible.
            self._t = round(self._t + seconds, 6)


class WallClock:
    """Monotonic real time, relative to construction."""

    def __init__(self) -> None:
        self._start = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self._start

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)
