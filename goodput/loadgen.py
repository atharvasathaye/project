"""Open-loop load generator.

Requests go out on a fixed schedule whether or not earlier ones have come back,
and latency is measured from the time a request was *scheduled*, not the time
it actually went out.

That matters. A closed-loop generator (send, wait for the reply, send the next)
slows down when the server slows down, so it quietly stops offering load at the
moment you most need to measure, and reports latencies that look fine. Gil Tene
named this "coordinated omission". Real users don't wait for each other before
pressing play, so an open-loop generator is the honest model.
"""

from __future__ import annotations

import bisect
import http.client
import random
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

OUTCOMES = ("ok", "rejected", "timeout", "error")


@dataclass(frozen=True, slots=True)
class Record:
    t: float  # scheduled send time, seconds since the run started
    priority: str  # "critical" or "bulk"
    outcome: str  # ok | rejected | timeout | error
    latency: float  # seconds from scheduled send to response (or giving up)


class RateSchedule:
    """Offered load as a piecewise-linear function of time.

    RateSchedule([(0, 50), (40, 300)]) ramps from 50 to 300 req/s over 40 s
    and holds 300 after that.
    """

    def __init__(self, points: list[tuple[float, float]]) -> None:
        if not points:
            raise ValueError("schedule needs at least one point")
        pts = sorted((float(t), float(r)) for t, r in points)
        if any(r < 0 for _, r in pts):
            raise ValueError("rates must be >= 0")
        self.times = [t for t, _ in pts]
        self.rates = [r for _, r in pts]

    def rate(self, t: float) -> float:
        i = bisect.bisect_right(self.times, t)
        if i == 0:
            return self.rates[0]
        if i == len(self.times):
            return self.rates[-1]
        t0, t1 = self.times[i - 1], self.times[i]
        r0, r1 = self.rates[i - 1], self.rates[i]
        return r0 + (r1 - r0) * (t - t0) / (t1 - t0)

    def send_times(self, duration: float) -> list[float]:
        """Evenly spaced send times following the rate curve."""
        out = []
        t = 0.0
        while t < duration - 1e-9:  # tolerance: summed float steps drift
            r = self.rate(t)
            if r <= 0:
                t += 0.01
                continue
            out.append(t)
            t += 1.0 / r
        return out


class LoadGenerator:
    def __init__(
        self,
        addr: str,
        schedule: RateSchedule,
        duration_s: float,
        deadline_s: float = 1.0,
        bulk_fraction: float = 0.0,
        seed: int = 0,
        max_workers: int = 1024,
    ) -> None:
        self.host, port = addr.rsplit(":", 1)
        self.port = int(port)
        self.schedule = schedule
        self.duration_s = duration_s
        self.deadline_s = deadline_s
        self.bulk_fraction = bulk_fraction
        self._rng = random.Random(seed)
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="client")
        self._lock = threading.Lock()
        self.records: list[Record] = []
        self.t0 = 0.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    def start(self) -> None:
        self.t0 = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self) -> list[Record]:
        """Wait for the schedule to finish and every in-flight request to resolve."""
        if self._thread:
            self._thread.join()
        self._pool.shutdown(wait=True)
        with self._lock:
            self.records.sort(key=lambda r: r.t)
            return list(self.records)

    def _run(self) -> None:
        for t in self.schedule.send_times(self.duration_s):
            if self._stop.is_set():
                break
            delay = self.t0 + t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            priority = "bulk" if self._rng.random() < self.bulk_fraction else "critical"
            self._pool.submit(self._send, t, priority)

    def _send(self, t: float, priority: str) -> None:
        scheduled = self.t0 + t
        remaining = scheduled + self.deadline_s - time.monotonic()
        outcome = "timeout"
        if remaining > 0:
            outcome = self._request(priority, remaining)
        latency = time.monotonic() - scheduled
        if outcome == "ok" and latency > self.deadline_s:
            outcome = "timeout"
        with self._lock:
            self.records.append(Record(t, priority, outcome, latency))

    def _request(self, priority: str, timeout: float) -> str:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request(
                "GET",
                "/api/play",
                headers={"X-Priority": priority, "X-Deadline-Ms": str(int(self.deadline_s * 1000))},
            )
            resp = conn.getresponse()
            resp.read()
        except (socket.timeout, TimeoutError):
            return "timeout"
        except (OSError, http.client.HTTPException):
            return "error"
        finally:
            conn.close()
        if resp.status == 200:
            return "ok"
        if resp.status in (429, 503):
            return "rejected"
        return "error"

    def recent(self, start: float, end: float) -> dict[str, int]:
        """Outcome counts for requests scheduled in [start, end) that have resolved."""
        counts = dict.fromkeys(OUTCOMES, 0)
        with self._lock:
            for r in self.records[-4000:]:
                if start <= r.t < end:
                    counts[r.outcome] += 1
        return counts
