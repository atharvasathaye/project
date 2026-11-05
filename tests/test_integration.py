"""End to end: real server process, real load. About 20 seconds.

Run with: pytest -m integration
"""

import pytest

from goodput import runner
from goodput.analysis import summarize
from goodput.scenario import Scenario

pytestmark = pytest.mark.integration

OVERLOAD = Scenario(
    name="it-overload",
    title="2x overload",
    question="",
    duration_s=9,
    deadline_ms=1000,
    load=[(0, 200)],
    connections=4,
    service_ms=40,
    strategies=["none", "vegas"],
    window=(3, 9),
)


def test_unlimited_server_collapses_and_limiter_does_not():
    quiet = lambda _msg: None
    none = summarize(runner.run(OVERLOAD, "none", log=quiet))
    vegas = summarize(runner.run(OVERLOAD, "vegas", log=quiet))

    # with no limit the queue grows past the 1 s deadline and goodput collapses
    assert none.efficiency < 30, none
    assert none.timeout_pct > 50, none
    assert none.wasted > 0, none

    # the limiter sheds the excess and keeps answering what it accepts, on time
    assert vegas.efficiency > 85, vegas
    assert vegas.shed_pct > 30, vegas
    assert vegas.timeout_pct < 2, vegas
