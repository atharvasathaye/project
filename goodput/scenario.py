"""Scenario files: what load to offer, and what happens to capacity during the run.

    title = "Downstream slows down 3x"
    duration_s = 45
    deadline_ms = 1000
    strategies = ["none", "fixed-low", "gradient"]
    window = [12, 27]                  # the stretch the summary table scores
    load = [[0, 80], [45, 80]]         # [t, req/s] points, linear in between

    [capacity]                         # at t = 0
    connections = 4
    service_ms = 40

    [[event]]                          # capacity changes during the run
    at_s = 12
    service_ms = 120
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from goodput.limits import make_limit


@dataclass(frozen=True)
class CapacityEvent:
    at_s: float
    connections: int | None = None
    service_ms: float | None = None
    note: str = ""


@dataclass(frozen=True)
class Scenario:
    name: str
    title: str
    question: str
    duration_s: float
    deadline_ms: int
    load: list[tuple[float, float]]
    connections: int
    service_ms: float
    strategies: list[str]
    window: tuple[float, float]
    events: list[CapacityEvent] = field(default_factory=list)
    bulk_fraction: float = 0.0
    seed: int = 7

    def capacity_at(self, t: float) -> tuple[int, float]:
        conns, ms = self.connections, self.service_ms
        for e in self.events:
            if e.at_s <= t:
                conns = e.connections if e.connections is not None else conns
                ms = e.service_ms if e.service_ms is not None else ms
        return conns, ms

    def capacity_rps(self, t: float) -> float:
        conns, ms = self.capacity_at(t)
        return conns * 1000 / ms

    def scaled(self, factor: float) -> Scenario:
        """Same scenario with every time compressed by `factor` (for quick CI runs)."""
        return replace(
            self,
            duration_s=self.duration_s * factor,
            load=[(t * factor, r) for t, r in self.load],
            window=(self.window[0] * factor, self.window[1] * factor),
            events=[replace(e, at_s=e.at_s * factor) for e in self.events],
        )


def load(path: str | Path) -> Scenario:
    path = Path(path)
    with path.open("rb") as f:
        raw = tomllib.load(f)
    cap = raw.get("capacity", {})
    events = [
        CapacityEvent(
            at_s=float(e["at_s"]),
            connections=e.get("connections"),
            service_ms=e.get("service_ms"),
            note=e.get("note", ""),
        )
        for e in raw.get("event", [])
    ]
    duration = float(raw["duration_s"])
    window = raw.get("window", [0, duration])
    sc = Scenario(
        name=raw.get("name", path.stem),
        title=raw["title"],
        question=raw.get("question", ""),
        duration_s=duration,
        deadline_ms=int(raw.get("deadline_ms", 1000)),
        load=[(float(t), float(r)) for t, r in raw["load"]],
        connections=int(cap.get("connections", 4)),
        service_ms=float(cap.get("service_ms", 40)),
        strategies=list(raw["strategies"]),
        window=(float(window[0]), float(window[1])),
        events=sorted(events, key=lambda e: e.at_s),
        bulk_fraction=float(raw.get("bulk_fraction", 0.0)),
        seed=int(raw.get("seed", 7)),
    )
    for s in sc.strategies:
        make_limit(s)  # fail early on a typo, not 3 minutes into a suite
    if not 0 <= sc.window[0] < sc.window[1] <= sc.duration_s:
        raise ValueError(f"{path}: window must sit inside [0, duration_s]")
    return sc
