"""Turn raw request records into per-second series and one summary per run.

Definitions used everywhere:

goodput         requests answered 200 within the client's deadline, per second.
                A 200 that arrives after the client gave up doesn't count.
best possible   min(offered load, capacity) for each second: the most any
                admission policy could have served.
efficiency      goodput / best possible over the scored window. 100% means
                nothing was lost that could have been saved. Capacity is the
                nominal connections x 1000 / service_ms, so measurements can
                land a hair either side of 100%.
wasted          requests the server finished after their deadline: work done
                for nobody.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from goodput.runner import RunResult


def percentile(sorted_values: list[float], q: float) -> float | None:
    """Nearest-rank percentile of an already-sorted list. q in [0, 100]."""
    if not sorted_values:
        return None
    rank = max(1, math.ceil(q / 100 * len(sorted_values)))
    return sorted_values[min(rank, len(sorted_values)) - 1]


@dataclass
class Second:
    t: int
    offered: int
    ok: int
    rejected: int
    timeout: int
    error: int
    offered_critical: int
    ok_critical: int
    p99_ms: float | None
    limit: float | None
    capacity_rps: float

    @property
    def best(self) -> float:
        return min(self.offered, self.capacity_rps)


def per_second(result: RunResult) -> list[Second]:
    sc = result.scenario
    n = int(math.floor(sc.duration_s))  # whole seconds only; a partial last bucket reads as a fake drop
    buckets: list[list] = [[] for _ in range(n)]
    for r in result.records:
        i = int(r.t)
        if 0 <= i < n:
            buckets[i].append(r)
    limits: list[list[float]] = [[] for _ in range(n)]
    for s in result.samples:
        i = int(s["t"])
        if 0 <= i < n and s.get("limit") is not None and s["limit"] < 10**8:
            limits[i].append(s["limit"])
    out = []
    for i, rs in enumerate(buckets):
        counts = {"ok": 0, "rejected": 0, "timeout": 0, "error": 0}
        for r in rs:
            counts[r.outcome] += 1
        lat = sorted(r.latency * 1000 for r in rs if r.outcome == "ok")
        crit = [r for r in rs if r.priority == "critical"]
        lim = sorted(limits[i])
        out.append(
            Second(
                t=i,
                offered=len(rs),
                ok=counts["ok"],
                rejected=counts["rejected"],
                timeout=counts["timeout"],
                error=counts["error"],
                offered_critical=len(crit),
                ok_critical=sum(r.outcome == "ok" for r in crit),
                p99_ms=percentile(lat, 99),
                limit=lim[len(lim) // 2] if lim else None,
                capacity_rps=sc.capacity_rps(i + 0.5),
            )
        )
    return out


@dataclass
class Summary:
    strategy: str
    goodput_rps: float
    efficiency: float
    p50_ms: float | None
    p99_ms: float | None
    shed_pct: float
    timeout_pct: float
    error_pct: float
    critical_ok_pct: float | None
    bulk_ok_pct: float | None
    wasted: int
    median_limit: float | None

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _late_at(samples: list[dict], t: float) -> int:
    best = None
    for s in samples:
        if s["t"] <= t:
            best = s
        else:
            break
    return best["late"] if best else 0


def summarize(result: RunResult, seconds: list[Second] | None = None) -> Summary:
    sc = result.scenario
    w0, w1 = sc.window
    seconds = seconds if seconds is not None else per_second(result)
    in_window = [s for s in seconds if w0 <= s.t < w1]
    recs = [r for r in result.records if w0 <= r.t < w1]
    n = len(recs) or 1
    ok_lat = sorted(r.latency * 1000 for r in recs if r.outcome == "ok")
    ok = len(ok_lat)
    best = sum(s.best for s in in_window) or 1

    def ok_pct(priority: str) -> float | None:
        sub = [r for r in recs if r.priority == priority]
        return 100 * sum(r.outcome == "ok" for r in sub) / len(sub) if sub else None

    limits = sorted(s.limit for s in in_window if s.limit is not None)
    samples = sorted(result.samples, key=lambda s: s["t"])
    wasted = _late_at(samples, w1) - _late_at(samples, w0) if samples else 0
    return Summary(
        strategy=result.strategy,
        goodput_rps=ok / (w1 - w0),
        efficiency=100 * ok / best,
        p50_ms=percentile(ok_lat, 50),
        p99_ms=percentile(ok_lat, 99),
        shed_pct=100 * sum(r.outcome == "rejected" for r in recs) / n,
        timeout_pct=100 * sum(r.outcome == "timeout" for r in recs) / n,
        error_pct=100 * sum(r.outcome == "error" for r in recs) / n,
        critical_ok_pct=ok_pct("critical") if sc.bulk_fraction else None,
        bulk_ok_pct=ok_pct("bulk") if sc.bulk_fraction else None,
        wasted=max(0, wasted),
        median_limit=limits[len(limits) // 2] if limits else None,
    )
