"""In-process server tests: real sockets, no subprocesses, about a second."""

import http.client
import json
import threading
import time

import pytest

from goodput.runner import _admin, free_ports
from goodput.server import App, Database, PooledHTTPServer, _make_admin_handler, _make_api_handler


@pytest.fixture
def server():
    started = []

    def start(strategy="fixed:1", connections=1, service_ms=300.0):
        port, admin_port = free_ports(2)
        app = App(strategy, Database(connections, service_ms, seed=1))
        api = PooledHTTPServer(("127.0.0.1", port), _make_api_handler(app), workers=16)
        admin = PooledHTTPServer(("127.0.0.1", admin_port), _make_admin_handler(app), workers=2)
        for s in (api, admin):
            threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
            started.append(s)
        return app, port, admin_port

    yield start
    for s in started:
        s.shutdown()
        s.server_close()


def get(port, headers=None, timeout=5.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/api/play", headers=headers or {})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read())
    finally:
        conn.close()


def test_serves_a_request(server):
    _, port, _ = server(strategy="none", service_ms=5)
    assert get(port) == (200, {"ok": True})


def test_sheds_over_the_limit_immediately(server):
    _, port, _ = server(strategy="fixed:1", service_ms=400)
    results = []
    first = threading.Thread(target=lambda: results.append(get(port)))
    first.start()
    time.sleep(0.1)  # first request now holds the only slot
    t0 = time.monotonic()
    status, body = get(port)
    elapsed = time.monotonic() - t0
    first.join()
    assert status == 503 and body["error"] == "overloaded"
    assert elapsed < 0.2  # rejected straight away, not after queueing
    assert results == [(200, {"ok": True})]


def test_counts_work_finished_after_the_deadline(server):
    app, port, _ = server(strategy="none", service_ms=250)
    status, _ = get(port, headers={"X-Deadline-Ms": "100"})
    assert status == 200  # the server still answers...
    assert app.counters.snapshot()["late"] == 1  # ...but knows nobody was waiting


def test_admin_reports_stats_and_changes_capacity(server):
    _, _, admin_port = server(strategy="vegas", connections=4, service_ms=40)
    stats = _admin(admin_port, "/stats")
    assert stats["limit"] == 20 and stats["capacity_rps"] == pytest.approx(100)
    stats = _admin(admin_port, "/capacity?service_ms=120", method="POST")
    assert stats["db_service_ms"] == 120
    assert stats["capacity_rps"] == pytest.approx(100 / 3)


def test_database_pool_bounds_concurrency():
    db = Database(connections=2, service_ms=50, seed=1)
    peak = 0

    def watcher():
        nonlocal peak
        for _ in range(50):
            peak = max(peak, db.busy)
            time.sleep(0.005)

    ts = [threading.Thread(target=db.query) for _ in range(6)] + [threading.Thread(target=watcher)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert peak == 2
