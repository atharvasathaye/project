import xml.etree.ElementTree as ET

import pytest

from goodput import charts
from goodput.analysis import per_second, percentile, summarize
from goodput.loadgen import Record
from goodput.runner import RunResult
from goodput.scenario import Scenario


def make_scenario(**kw):
    base = dict(
        name="t", title="t", question="", duration_s=4, deadline_ms=1000, load=[(0, 4)],
        connections=1, service_ms=500, strategies=["vegas"], window=(0, 4),
    )
    base.update(kw)
    return Scenario(**base)


def test_percentile_nearest_rank():
    xs = list(range(1, 101))
    assert percentile(xs, 50) == 50
    assert percentile(xs, 99) == 99
    assert percentile(xs, 100) == 100
    assert percentile([], 99) is None


def test_summary_counts_and_efficiency():
    # capacity = 1 * 1000 / 500 = 2 req/s; offered 4 req/s; best possible = 2/s
    sc = make_scenario()
    records = []
    for sec in range(4):
        records += [
            Record(sec + 0.0, "critical", "ok", 0.1),
            Record(sec + 0.25, "critical", "ok", 0.3),
            Record(sec + 0.5, "critical", "rejected", 0.001),
            Record(sec + 0.75, "critical", "timeout", 1.0),
        ]
    samples = [{"t": 0.0, "late": 0, "limit": 3}, {"t": 2.0, "late": 5, "limit": 3}, {"t": 3.9, "late": 9, "limit": 3}]
    res = RunResult(sc, "vegas", records, samples)
    secs = per_second(res)
    assert [s.ok for s in secs] == [2, 2, 2, 2]
    assert all(s.best == 2 for s in secs)
    assert secs[0].limit == 3

    s = summarize(res, secs)
    assert s.efficiency == pytest.approx(100)
    assert s.goodput_rps == pytest.approx(2)
    assert s.shed_pct == pytest.approx(25)
    assert s.timeout_pct == pytest.approx(25)
    assert s.p99_ms == pytest.approx(300)
    assert s.wasted == 9
    assert s.critical_ok_pct is None  # no priority mix in this scenario


def test_priority_split():
    sc = make_scenario(bulk_fraction=0.5)
    records = [Record(0.1, "critical", "ok", 0.1), Record(0.2, "bulk", "rejected", 0.0),
               Record(0.3, "bulk", "ok", 0.1), Record(0.4, "critical", "ok", 0.1)]
    s = summarize(RunResult(sc, "gradient+priority", records, []))
    assert s.critical_ok_pct == 100
    assert s.bulk_ok_pct == 50


@pytest.mark.parametrize("v, expected", [(25, 25), (105, 125), (47, 50), (1000, 1000), (0, 1e-9)])
def test_nice_max(v, expected):
    assert charts.nice_max(v) == pytest.approx(expected)


def test_ticks_are_round():
    assert charts.ticks(25) == [0, 5, 10, 15, 20, 25]
    assert charts.ticks(1000) == [0, 200, 400, 600, 800, 1000]


def _parse(svg: str) -> ET.Element:
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "prefers-color-scheme:dark" in svg
    return root


def test_charts_are_valid_svg():
    pts = [(t + 0.5, float(t)) for t in range(10)]
    _parse(charts.goodput_panels("T", "S", [{"name": "vegas", "note": "99%", "goodput": pts, "best": pts}], 10, [5]))
    _parse(charts.line_chart("T", "S", [("vegas", 1, pts), ("gradient", 2, [(1, None), (2, 3.0)])], 10, "y",
                             refs=[("DB", pts)], events=[3]))
    _parse(charts.grouped_bars("T", "S", ["a", "b"], [("critical", 1, [90, 50]), ("bulk", 2, [5, 50])]))


def test_titles_are_escaped():
    svg = charts.line_chart("a < b & c", "s", [("x", 1, [(0, 1.0)])], 1, "y")
    assert "a &lt; b &amp; c" in svg
    _parse(svg)
