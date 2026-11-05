from pathlib import Path

import pytest

from goodput import scenario
from goodput.loadgen import RateSchedule

SCENARIOS = sorted((Path(__file__).parent.parent / "scenarios").glob("*.toml"))


class TestRateSchedule:
    def test_interpolates_and_holds(self):
        s = RateSchedule([(0, 50), (40, 300)])
        assert s.rate(0) == 50
        assert s.rate(20) == pytest.approx(175)
        assert s.rate(40) == 300
        assert s.rate(99) == 300

    def test_send_times_follow_the_integral(self):
        s = RateSchedule([(0, 50), (40, 300)])
        # area under the ramp: 40 s * (50 + 300) / 2 = 7000 requests
        assert len(s.send_times(40)) == pytest.approx(7000, rel=0.01)

    def test_constant_rate_is_evenly_spaced(self):
        times = RateSchedule([(0, 10)]).send_times(1.0)
        assert times == pytest.approx([i / 10 for i in range(10)])

    def test_zero_rate_sends_nothing(self):
        assert RateSchedule([(0, 0)]).send_times(1.0) == []

    @pytest.mark.parametrize("points", [[], [(0, -1)]])
    def test_rejects_bad_points(self, points):
        with pytest.raises(ValueError):
            RateSchedule(points)


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_every_scenario_file_loads(path):
    sc = scenario.load(path)
    assert sc.title and sc.strategies
    assert sc.capacity_rps(0) > 0


def test_there_are_scenarios():
    assert len(SCENARIOS) >= 5


def test_capacity_follows_events():
    sc = scenario.load(next(p for p in SCENARIOS if "slow-dependency" in p.name))
    assert sc.capacity_rps(0) == pytest.approx(100)
    assert sc.capacity_rps(20) == pytest.approx(100 / 3)
    assert sc.capacity_rps(40) == pytest.approx(100)


def test_scaled_compresses_every_time(tmp_path):
    sc = scenario.load(next(p for p in SCENARIOS if "slow-dependency" in p.name)).scaled(0.5)
    assert sc.duration_s == 22.5
    assert [e.at_s for e in sc.events] == [6, 13.5]
    assert sc.window == (6, 22.5)


def test_typo_in_strategy_fails_at_load_time(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text('title = "x"\nduration_s = 10\nstrategies = ["vegass"]\nload = [[0, 10]]\n')
    with pytest.raises(ValueError, match="unknown strategy"):
        scenario.load(p)


def test_window_must_fit(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text('title = "x"\nduration_s = 10\nwindow = [5, 20]\nstrategies = ["vegas"]\nload = [[0, 10]]\n')
    with pytest.raises(ValueError, match="window"):
        scenario.load(p)
