"""Concurrency-limit algorithms.

A concurrency limit caps how many requests a server works on at once.
Anything over the limit is rejected immediately instead of queueing.

Picking that number by hand is the problem. Too low and you turn away traffic
you could have served. Too high and, under overload, requests pile up in a
queue until every one of them blows its client's deadline. The server stays
100% busy doing work nobody is waiting for anymore, and goodput falls to zero.

Netflix's answer ("Performance Under Load", 2018) borrows from TCP congestion
control: watch latency, infer when a queue is forming, and move the limit
automatically. Little's Law says concurrency = throughput x latency, so at a
fixed throughput, latency rising above its no-load floor means requests are
waiting, and the limit should come down.

Every algorithm here is a plain object with no threads and no clock. It is fed
one aggregated sample at a time, which keeps the tests deterministic:

    update(rtt, inflight, dropped)

rtt       average latency of requests in the last sample window, seconds
inflight  peak number of requests in flight during that window
dropped   whether any request in the window counts as a drop (timed out or
          failed because of load)

AIMD, Vegas and Gradient2 are Python ports of the update rules in Netflix's
open-source library (github.com/Netflix/concurrency-limits, Apache-2.0). The
rules are the same; a few defaults are scaled down because this lab's server
handles about 100 requests a second, not thousands. Each difference is noted
where it happens.
"""

from __future__ import annotations

import math
import random


def _log10(limit: float) -> int:
    """int(log10(limit)), floored at 1 so small limits still move."""
    return max(1, int(math.log10(limit))) if limit >= 1 else 1


class FixedLimit:
    """A hand-picked number that never changes. The baseline to beat."""

    def __init__(self, limit: int) -> None:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        self._limit = limit

    @property
    def limit(self) -> int:
        return self._limit

    def update(self, rtt: float, inflight: int, dropped: bool) -> None:
        pass


class Unlimited(FixedLimit):
    """No admission control at all: every request is accepted and queues."""

    def __init__(self) -> None:
        super().__init__(10**9)


class AIMDLimit:
    """Additive increase, multiplicative decrease: classic TCP Reno.

    Loss-based: only a drop makes it back off, where a drop is a request
    slower than `timeout_s`. It grows by 1 per window while the limit is
    actually being used, and multiplies by `backoff` on a drop. It can't see a
    queue forming until requests are already slow enough to count as drops,
    which is why the latency-based algorithms below exist.

    Library defaults are min 20 / max 200 / timeout 5 s. Here: min 1, and a
    500 ms timeout, half of the 1 s client deadline used in the scenarios.
    """

    def __init__(
        self,
        initial: int = 20,
        min_limit: int = 1,
        max_limit: int = 200,
        backoff: float = 0.9,
        timeout_s: float = 0.5,
    ) -> None:
        if not 0.5 <= backoff < 1:
            raise ValueError("backoff must be in [0.5, 1)")
        self._limit = float(initial)
        self.min_limit = min_limit
        self.max_limit = max_limit
        self.backoff = backoff
        self.timeout_s = timeout_s

    @property
    def limit(self) -> int:
        return int(self._limit)

    def update(self, rtt: float, inflight: int, dropped: bool) -> None:
        if dropped or rtt > self.timeout_s:
            self._limit = max(self.min_limit, math.floor(self._limit * self.backoff))
        elif inflight * 2 >= self._limit:
            self._limit = min(self.max_limit, self._limit + 1)


class VegasLimit:
    """Delay-based, after TCP Vegas.

    It keeps `rtt_noload`, the lowest latency seen, as the cost of a request
    that didn't wait at all. From the current latency it estimates how many
    requests are queued:

        queue = limit * (1 - rtt_noload / rtt)

    queue <= threshold  no queue at all. Grow fast (+beta).
    queue <  alpha      a small queue. Grow slowly (+log10).
    queue >  beta       a real queue. Shrink (-log10).
    otherwise           the sweet spot. Hold.

    alpha = 3*log10(limit), beta = 6*log10(limit), threshold = log10(limit).

    The weak spot is `rtt_noload`. If the dependency gets permanently slower,
    the old minimum makes every request look queued and the limit sinks too
    far. So after roughly `probe_multiplier * limit` samples (jittered by
    0.5-1x) it "probes": it takes the current sample as the new rtt_noload.
    """

    def __init__(
        self,
        initial: int = 20,
        max_limit: int = 1000,
        smoothing: float = 1.0,
        probe_multiplier: int = 30,
        rng: random.Random | None = None,
    ) -> None:
        self._limit = float(initial)
        self.max_limit = max_limit
        self.smoothing = smoothing
        self.probe_multiplier = probe_multiplier
        self.rtt_noload = 0.0
        self._rng = rng or random.Random()
        self._probe_count = 0
        self._probe_jitter = self._rng.uniform(0.5, 1.0)
        self.probes = 0

    @property
    def limit(self) -> int:
        return int(self._limit)

    def update(self, rtt: float, inflight: int, dropped: bool) -> None:
        if rtt <= 0:
            return
        self._probe_count += 1
        if self._probe_jitter * self.probe_multiplier * self._limit <= self._probe_count:
            self._probe_jitter = self._rng.uniform(0.5, 1.0)
            self._probe_count = 0
            self.rtt_noload = rtt
            self.probes += 1
            return
        if self.rtt_noload == 0 or rtt < self.rtt_noload:
            self.rtt_noload = rtt
            return

        limit = self._limit
        log = _log10(limit)
        if dropped:
            new = limit - log
        elif inflight * 2 < limit:
            return  # not using the limit we have, so there's nothing to learn
        else:
            queue = math.ceil(limit * (1 - self.rtt_noload / rtt))
            alpha, beta, threshold = 3 * log, 6 * log, log
            if queue <= threshold:
                new = limit + beta
            elif queue < alpha:
                new = limit + log
            elif queue > beta:
                new = limit - log
            else:
                return
        new = max(1.0, min(float(self.max_limit), new))
        self._limit = (1 - self.smoothing) * limit + self.smoothing * new


class _EWMA:
    """Exponentially weighted moving average that starts as a plain average
    for its first `warmup` samples, so one early outlier can't dominate."""

    def __init__(self, window: int, warmup: int = 10) -> None:
        self.window = window
        self.warmup = warmup
        self.value = 0.0
        self.count = 0

    def add(self, x: float) -> float:
        if self.count < self.warmup:
            self.count += 1
            self.value += (x - self.value) / self.count
        else:
            factor = 2.0 / (self.window + 1)
            self.value = self.value * (1 - factor) + x * factor
        return self.value


class Gradient2Limit:
    """Delay-based, comparing short-term latency to its own long-term average.

    Instead of one fragile minimum, it keeps an exponentially smoothed long-term
    RTT and compares each window's RTT against it:

        gradient  = clamp(tolerance * long_rtt / short_rtt, 0.5, 1.0)
        new_limit = limit * gradient + queue_size

    While latency is at or under `tolerance` x normal, gradient is 1 and the
    limit creeps up by `queue_size`. As latency climbs, gradient drops below 1
    and the limit shrinks in proportion, never by more than half in one step.

    Because the long-term average itself drifts, a permanent change in the
    dependency's speed gets absorbed instead of read as a queue. That drift
    has a failure mode too: under a long overload the average creeps up and the
    limiter starts tolerating more latency. When long_rtt is more than twice
    short_rtt (latency has just recovered), long_rtt is pulled down 5% per
    sample to catch up faster.

    Library defaults are min 20 / max 200. Here the minimum is 1, because this
    lab's whole capacity is about 4 concurrent requests.
    """

    def __init__(
        self,
        initial: int = 20,
        min_limit: int = 1,
        max_limit: int = 200,
        smoothing: float = 0.2,
        tolerance: float = 1.5,
        queue_size: float = 4.0,
        long_window: int = 600,
    ) -> None:
        self._limit = float(initial)
        self.min_limit = min_limit
        self.max_limit = max_limit
        self.smoothing = smoothing
        self.tolerance = tolerance
        self.queue_size = queue_size
        self.long_rtt = _EWMA(long_window)
        self.last_gradient = 1.0

    @property
    def limit(self) -> int:
        return int(self._limit)

    def update(self, rtt: float, inflight: int, dropped: bool) -> None:
        if rtt <= 0:
            return
        short = rtt
        long = self.long_rtt.add(rtt)
        if long / short > 2:
            self.long_rtt.value *= 0.95
        if inflight < self._limit / 2:
            return  # app-limited: low traffic says nothing about capacity
        gradient = max(0.5, min(1.0, self.tolerance * long / short))
        self.last_gradient = gradient
        new = self._limit * gradient + self.queue_size
        new = self._limit * (1 - self.smoothing) + new * self.smoothing
        self._limit = max(float(self.min_limit), min(float(self.max_limit), new))


STRATEGIES = {
    "none": "no admission control; every request queues",
    "fixed-low": "fixed limit of 6, hand-tuned for the starting capacity",
    "fixed-high": "fixed limit of 200, a common thread-pool default (Tomcat's maxThreads)",
    "aimd": "loss-based AIMD; backs off only when requests exceed 500 ms",
    "vegas": "delay-based, TCP Vegas style (minimum-RTT queue estimate)",
    "gradient": "delay-based, Gradient2 style (short vs long-term RTT)",
}


def make_limit(strategy: str, seed: int | None = None):
    """Build the limit algorithm for a strategy name used in scenarios and the CLI."""
    base = strategy.removesuffix("+priority")
    if base == "none":
        return Unlimited()
    if base == "fixed-low":
        return FixedLimit(6)
    if base == "fixed-high":
        return FixedLimit(200)
    if base.startswith("fixed:"):
        return FixedLimit(int(base.split(":", 1)[1]))
    if base == "aimd":
        return AIMDLimit()
    if base == "vegas":
        return VegasLimit(rng=random.Random(seed))
    if base == "gradient":
        return Gradient2Limit()
    raise ValueError(f"unknown strategy {strategy!r}; pick from {', '.join(STRATEGIES)}")
