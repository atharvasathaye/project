import threading

import pytest

from goodput.limiter import Limiter
from goodput.limits import FixedLimit


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Recorder:
    """A limit algorithm that just records what it was fed."""

    def __init__(self, limit=10):
        self.limit = limit
        self.calls = []

    def update(self, rtt, inflight, dropped):
        self.calls.append((rtt, inflight, dropped))


def test_rejects_over_limit_and_frees_on_release():
    lim = Limiter(FixedLimit(2))
    a, b = lim.acquire(), lim.acquire()
    assert a and b
    assert lim.acquire() is None
    a.success()
    assert lim.acquire() is not None
    assert lim.rejected["critical"] == 1


def test_finishing_a_token_twice_is_harmless():
    lim = Limiter(FixedLimit(1))
    t = lim.acquire()
    t.success()
    t.success()
    assert lim.inflight == 0


def test_unknown_priority_is_treated_as_critical():
    lim = Limiter(FixedLimit(1))
    assert lim.acquire("vip") is not None
    assert lim.accepted["critical"] == 1


def test_bulk_reserve_holds_headroom_for_critical():
    lim = Limiter(FixedLimit(10), bulk_reserve=0.3)
    bulk = [lim.acquire("bulk") for _ in range(10)]
    assert sum(t is not None for t in bulk) == 7  # bulk may use 70% of the limit
    critical = [lim.acquire("critical") for _ in range(5)]
    assert sum(t is not None for t in critical) == 3  # critical gets the rest
    assert lim.rejected == {"critical": 2, "bulk": 3}


def test_bulk_reserve_validation():
    with pytest.raises(ValueError):
        Limiter(FixedLimit(10), bulk_reserve=1.0)


def test_window_aggregates_average_rtt_max_inflight_and_drops():
    clock = Clock()
    algo = Recorder(limit=100)
    lim = Limiter(algo, min_window_s=0.2, max_window_s=0.5, window_size=3, clock=clock)

    # the first completion closes an empty window (like the library), so prime it
    t = lim.acquire()
    clock.t += 0.01
    t.success()
    assert algo.calls == []

    tokens = [lim.acquire() for _ in range(3)]  # inflight 1, 2, 3
    for i, tok in enumerate(tokens):
        clock.t += 0.05
        if i == 1:
            tok.dropped()
        else:
            tok.success()
    clock.t += 0.3  # past the window end
    last = lim.acquire()
    clock.t += 0.05
    last.success()

    assert len(algo.calls) == 1
    rtt, inflight, dropped = algo.calls[0]
    assert inflight == 3
    assert dropped is True
    assert rtt == pytest.approx((0.05 + 0.10 + 0.15 + 0.05) / 4)


def test_small_windows_are_discarded():
    clock = Clock()
    algo = Recorder()
    lim = Limiter(algo, window_size=10, clock=clock)
    for _ in range(3):
        t = lim.acquire()
        clock.t += 1.0
        t.success()
    assert algo.calls == []


def test_ignored_samples_never_reach_the_algorithm():
    clock = Clock()
    algo = Recorder()
    lim = Limiter(algo, window_size=1, clock=clock)
    for _ in range(5):
        t = lim.acquire()
        clock.t += 1.0
        t.ignore()
    assert algo.calls == []
    assert lim.inflight == 0


def test_concurrent_use_never_exceeds_limit():
    lim = Limiter(FixedLimit(5))
    peak = 0
    peak_lock = threading.Lock()

    def worker():
        nonlocal peak
        for _ in range(500):
            t = lim.acquire()
            if t is None:
                continue
            with peak_lock:
                peak = max(peak, lim.inflight)
            t.success()

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert lim.inflight == 0
    assert peak <= 5
