import random

import pytest

from goodput.limits import AIMDLimit, FixedLimit, Gradient2Limit, Unlimited, VegasLimit, make_limit

BASE = 0.040  # no-load latency of the model server
K = 4  # requests it can serve in parallel


def saturated(limit, steps):
    """Drive a limit against a server that's always saturated at its limit.

    By Little's law, with K parallel slots of BASE seconds each, latency is
    BASE * inflight / K once inflight > K.
    """
    history = []
    for _ in range(steps):
        inflight = limit.limit
        limit.update(BASE * max(1.0, inflight / K), inflight, False)
        history.append(limit.limit)
    return history


def warm(limit, samples=50):
    """Light traffic first, so the limiter learns the no-load latency."""
    for _ in range(samples):
        limit.update(BASE, 1, False)
    return limit


class TestFixed:
    def test_never_moves(self):
        f = FixedLimit(6)
        f.update(10.0, 6, True)
        assert f.limit == 6

    def test_unlimited_is_effectively_infinite(self):
        assert Unlimited().limit >= 10**9

    def test_rejects_zero(self):
        with pytest.raises(ValueError):
            FixedLimit(0)


class TestAIMD:
    def test_grows_by_one_when_limit_is_in_use(self):
        a = AIMDLimit(initial=10)
        a.update(0.01, 10, False)
        assert a.limit == 11

    def test_does_not_grow_when_app_limited(self):
        a = AIMDLimit(initial=10)
        a.update(0.01, 2, False)
        assert a.limit == 10

    def test_backs_off_on_drop(self):
        a = AIMDLimit(initial=20, backoff=0.9)
        a.update(0.01, 20, True)
        assert a.limit == 18

    def test_slow_request_counts_as_drop(self):
        a = AIMDLimit(initial=20, timeout_s=0.5)
        a.update(0.6, 20, False)
        assert a.limit == 18

    def test_respects_bounds(self):
        a = AIMDLimit(initial=1, min_limit=1)
        a.update(1.0, 1, True)
        assert a.limit == 1
        b = AIMDLimit(initial=200, max_limit=200)
        b.update(0.01, 200, False)
        assert b.limit == 200

    def test_validates_backoff(self):
        with pytest.raises(ValueError):
            AIMDLimit(backoff=1.0)


class TestVegas:
    def make(self, **kw):
        kw.setdefault("rng", random.Random(1))
        kw.setdefault("probe_multiplier", 10**6)  # no probing unless a test wants it
        return VegasLimit(**kw)

    def test_first_sample_sets_rtt_noload(self):
        v = self.make()
        v.update(0.05, 20, False)
        assert v.rtt_noload == 0.05
        assert v.limit == 20

    def test_no_queue_grows_fast(self):
        v = self.make(initial=20)
        v.update(BASE, 20, False)
        v.update(BASE, 20, False)  # queue = 0 -> + beta = 6 * log10(20) = 6
        assert v.limit == 26

    def test_big_queue_shrinks(self):
        v = self.make(initial=20)
        v.update(BASE, 20, False)
        v.update(BASE * 5, 20, False)  # queue = 20 * (1 - 1/5) = 16 > beta
        assert v.limit == 19

    def test_sweet_spot_holds(self):
        v = self.make(initial=20)
        v.update(BASE, 20, False)
        v.update(BASE / (1 - 4 / 20), 20, False)  # queue = 4: between alpha (3) and beta (6)
        assert v.limit == 20

    def test_drop_shrinks(self):
        v = self.make(initial=20)
        v.update(BASE, 20, False)
        v.update(BASE, 20, True)
        assert v.limit == 19

    def test_app_limited_holds(self):
        v = self.make(initial=20)
        v.update(BASE, 20, False)
        v.update(BASE, 3, False)
        assert v.limit == 20

    def test_probe_relearns_rtt_noload(self):
        v = VegasLimit(initial=10, probe_multiplier=1, rng=random.Random(3))
        v.update(BASE, 10, False)
        for _ in range(20):
            v.update(BASE * 3, 10, False)
        assert v.probes >= 1
        assert v.rtt_noload > BASE

    def test_converges_near_capacity_after_warmup(self):
        h = saturated(warm(self.make()), 300)
        # settles where the estimated queue is between alpha and beta: K + 3..6
        assert all(K + 3 <= x <= K + 6 for x in h[50:]), h[50:60]


class TestGradient2:
    def test_app_limited_holds(self):
        g = Gradient2Limit(initial=20)
        g.update(BASE, 5, False)
        assert g.limit == 20

    def test_steady_latency_grows_by_smoothed_queue_size(self):
        g = Gradient2Limit(initial=20, smoothing=0.2, queue_size=4)
        before = g._limit
        g.update(BASE, 20, False)
        assert g._limit == pytest.approx(before + 0.2 * 4)

    def test_latency_spike_cut_is_bounded(self):
        g = Gradient2Limit(initial=40)
        for _ in range(20):
            g.update(BASE, g.limit, False)
        before = g._limit
        g.update(BASE * 10, g.limit, False)
        # gradient is floored at 0.5, then smoothed: at most a ~10% cut per window
        assert g._limit == pytest.approx(before * 0.8 + (before * 0.5 + 4) * 0.2)

    def test_converges_after_warmup(self):
        h = saturated(warm(Gradient2Limit()), 40)
        assert 8 <= h[-1] <= 14, h

    def test_cold_start_absorbs_queueing_delay(self):
        """Characterises the drift described in the README.

        With no calm period to learn from, the long-term average RTT is
        learned from already-queued requests, so the queue looks normal and the
        limit keeps climbing under sustained overload.
        """
        h = saturated(Gradient2Limit(), 300)
        assert h[-1] > 3 * h[0]

    def test_respects_max(self):
        g = Gradient2Limit(initial=199, max_limit=200)
        for _ in range(10):
            g.update(BASE, g.limit, False)
        assert g.limit == 200


@pytest.mark.parametrize(
    "name, cls",
    [("none", Unlimited), ("fixed-low", FixedLimit), ("aimd", AIMDLimit), ("vegas", VegasLimit),
     ("gradient", Gradient2Limit), ("gradient+priority", Gradient2Limit)],
)
def test_make_limit(name, cls):
    assert isinstance(make_limit(name), cls)


def test_make_limit_fixed_n():
    assert make_limit("fixed:12").limit == 12


def test_make_limit_unknown():
    with pytest.raises(ValueError, match="unknown strategy"):
        make_limit("tcp-bbr")
