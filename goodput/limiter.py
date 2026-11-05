"""Admission control: in-flight accounting around a limit algorithm.

    token = limiter.acquire("critical")
    if token is None:
        return 503              # over the limit: reject now, don't queue
    try:
        do_the_work()
        token.success()         # or token.dropped() if it blew its deadline
    except Exception:
        token.ignore()          # outcome says nothing about load
        raise

Samples are batched into windows the way the library's WindowedLimit does it:
a window closes after 2x its fastest request, clamped to [min_window_s,
max_window_s], and only counts if it holds at least `window_size` samples.
The algorithm then sees the window's average RTT, its peak in-flight count,
and whether anything in it was dropped. The library's default window is 1 s;
these scenarios last 45 s, so the default here is 0.2-0.5 s.

Priority: `bulk_reserve` holds back a share of the limit for critical traffic.
A bulk request is only admitted while in-flight < limit * (1 - bulk_reserve),
so under overload bulk work is shed first and critical requests keep the
remaining headroom. It's a simpler cousin of the library's partitioned limiter,
and of the priority-based shedding Netflix describes for its Zuul gateway.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable

PRIORITIES = ("critical", "bulk")


class Token:
    __slots__ = ("_limiter", "start", "inflight", "_done")

    def __init__(self, limiter: Limiter, start: float, inflight: int) -> None:
        self._limiter = limiter
        self.start = start
        self.inflight = inflight
        self._done = False

    def success(self) -> None:
        self._finish("success")

    def dropped(self) -> None:
        self._finish("dropped")

    def ignore(self) -> None:
        self._finish("ignore")

    def _finish(self, outcome: str) -> None:
        if self._done:
            return
        self._done = True
        self._limiter._release(self, outcome)


class Limiter:
    def __init__(
        self,
        algorithm,
        *,
        min_window_s: float = 0.2,
        max_window_s: float = 0.5,
        window_size: int = 10,
        bulk_reserve: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not 0 <= bulk_reserve < 1:
            raise ValueError("bulk_reserve must be in [0, 1)")
        self.algorithm = algorithm
        self.min_window_s = min_window_s
        self.max_window_s = max_window_s
        self.window_size = window_size
        self.bulk_reserve = bulk_reserve
        self._clock = clock
        self._lock = threading.Lock()
        self._inflight = 0
        self.accepted = {p: 0 for p in PRIORITIES}
        self.rejected = {p: 0 for p in PRIORITIES}
        self.updates = 0
        self._next_update = 0.0
        self._reset_window()

    @property
    def limit(self) -> int:
        return self.algorithm.limit

    @property
    def inflight(self) -> int:
        return self._inflight

    def admit_limit(self, priority: str) -> int:
        limit = self.algorithm.limit
        if priority == "critical" or not self.bulk_reserve:
            return limit
        return max(1, math.floor(limit * (1 - self.bulk_reserve)))

    def acquire(self, priority: str = "critical") -> Token | None:
        if priority not in PRIORITIES:
            priority = "critical"
        with self._lock:
            if self._inflight >= self.admit_limit(priority):
                self.rejected[priority] += 1
                return None
            self._inflight += 1
            self.accepted[priority] += 1
            return Token(self, self._clock(), self._inflight)

    def _reset_window(self) -> None:
        self._w_min = math.inf
        self._w_sum = 0.0
        self._w_count = 0
        self._w_max_inflight = 0
        self._w_dropped = False

    def _release(self, token: Token, outcome: str) -> None:
        now = self._clock()
        with self._lock:
            self._inflight -= 1
            if outcome == "ignore":
                return
            rtt = now - token.start
            self._w_min = min(self._w_min, rtt)
            self._w_sum += rtt
            self._w_count += 1
            self._w_max_inflight = max(self._w_max_inflight, token.inflight)
            self._w_dropped = self._w_dropped or outcome == "dropped"
            if now <= self._next_update:
                return
            span = min(max(2 * self._w_min, self.min_window_s), self.max_window_s)
            self._next_update = now + span
            if self._w_count >= self.window_size:
                self.algorithm.update(self._w_sum / self._w_count, self._w_max_inflight, self._w_dropped)
                self.updates += 1
            self._reset_window()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "limit": self.algorithm.limit,
                "inflight": self._inflight,
                "accepted": dict(self.accepted),
                "rejected": dict(self.rejected),
                "updates": self.updates,
            }
