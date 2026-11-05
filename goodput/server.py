"""The service under test.

It has the shape of a typical thread-per-request backend:

    accept -> worker pool (256 threads) -> admission check -> database -> respond

The database is what actually limits capacity: a pool of `connections`, each
query taking ~`service_ms`. Capacity is therefore about
connections * 1000 / service_ms requests a second; with the defaults
(4 connections, 40 ms) that's 100 req/s. Both numbers can be changed while the
server runs, which is how scenarios simulate a dependency slowing down or a
scale-up.

What makes overload dangerous here is the same thing that makes it dangerous
in production: once a request is queued, the server works on it even if the
client has already given up. Every request carries its deadline in
X-Deadline-Ms, and the server counts the ones it finished after that deadline
("late"). That's capacity spent on answers nobody received.

A second, independent server on the admin port exposes /stats and accepts
/capacity changes, so measuring the system never competes with the traffic
being measured.
"""

from __future__ import annotations

import json
import random
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from goodput.limiter import Limiter
from goodput.limits import make_limit

_local = threading.local()


class Database:
    """A connection pool you can resize, with a query time you can change."""

    def __init__(self, connections: int, service_ms: float, seed: int | None = None) -> None:
        self._cond = threading.Condition()
        self.connections = connections
        self.service_ms = service_ms
        self.busy = 0
        self._rng = random.Random(seed)

    def query(self) -> None:
        with self._cond:
            while self.busy >= self.connections:
                self._cond.wait()
            self.busy += 1
            service = self.service_ms * self._rng.uniform(0.8, 1.2) / 1000
        try:
            time.sleep(service)
        finally:
            with self._cond:
                self.busy -= 1
                self._cond.notify()

    def configure(self, connections: int | None = None, service_ms: float | None = None) -> None:
        with self._cond:
            if connections is not None:
                self.connections = max(1, connections)
            if service_ms is not None:
                self.service_ms = max(0.1, service_ms)
            self._cond.notify_all()

    @property
    def capacity_rps(self) -> float:
        return self.connections * 1000 / self.service_ms


class Counters:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.completed = 0
        self.late = 0
        self.write_failed = 0

    def add(self, **kw: int) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self, k, getattr(self, k) + v)

    def snapshot(self) -> dict:
        with self._lock:
            return {"completed": self.completed, "late": self.late, "write_failed": self.write_failed}


class PooledHTTPServer(HTTPServer):
    """HTTPServer that hands each connection to a fixed-size worker pool.

    That's how a servlet container works (Tomcat calls the pool size
    maxThreads). When every worker is busy, new connections wait in the pool's
    queue with no limit, which is exactly the queue that grows without bound
    during overload when nothing sheds load.
    """

    allow_reuse_address = True
    request_queue_size = 1024

    def __init__(self, addr, handler, workers: int) -> None:
        super().__init__(addr, handler)
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="worker")

    def process_request(self, request, client_address) -> None:
        self.pool.submit(self._work, request, client_address, time.monotonic())

    def _work(self, request, client_address, accepted_at: float) -> None:
        _local.accepted_at = accepted_at
        try:
            self.finish_request(request, client_address)
        except Exception:
            pass  # client went away mid-request; that's expected under overload
        finally:
            self.shutdown_request(request)

    def handle_error(self, request, client_address) -> None:
        pass

    def server_close(self) -> None:
        super().server_close()
        self.pool.shutdown(wait=False, cancel_futures=True)


class App:
    def __init__(self, strategy: str, db: Database, bulk_reserve: float | None = None, seed: int | None = None) -> None:
        if bulk_reserve is None:
            bulk_reserve = 0.3 if strategy.endswith("+priority") else 0.0
        self.strategy = strategy
        self.db = db
        self.limiter = Limiter(make_limit(strategy, seed=seed), bulk_reserve=bulk_reserve)
        self.counters = Counters()
        self.started = time.monotonic()

    def stats(self) -> dict:
        return {
            "strategy": self.strategy,
            "uptime_s": time.monotonic() - self.started,
            **self.limiter.snapshot(),
            **self.counters.snapshot(),
            "db_busy": self.db.busy,
            "db_connections": self.db.connections,
            "db_service_ms": self.db.service_ms,
            "capacity_rps": self.db.capacity_rps,
        }


def _make_api_handler(app: App):
    class ApiHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *args) -> None:
            pass

        def _send(self, status: int, body: dict) -> bool:
            data = json.dumps(body).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                if status == 503:
                    self.send_header("Retry-After", "1")
                self.end_headers()
                self.wfile.write(data)
                return True
            except (BrokenPipeError, ConnectionResetError, socket.timeout):
                app.counters.add(write_failed=1)
                return False

        def do_GET(self) -> None:
            accepted_at = getattr(_local, "accepted_at", time.monotonic())
            priority = self.headers.get("X-Priority", "critical")
            try:
                deadline_s = float(self.headers.get("X-Deadline-Ms", "0")) / 1000
            except ValueError:
                deadline_s = 0.0

            token = app.limiter.acquire(priority)
            if token is None:
                self._send(503, {"error": "overloaded", "limit": app.limiter.limit})
                return
            try:
                app.db.query()
            except Exception:
                token.ignore()
                raise
            late = bool(deadline_s) and time.monotonic() - accepted_at > deadline_s
            if late:
                token.dropped()  # finished, but after the client stopped waiting
            else:
                token.success()
            app.counters.add(completed=1, late=int(late))
            self._send(200, {"ok": True})

    return ApiHandler


def _make_admin_handler(app: App):
    class AdminHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *args) -> None:
            pass

        def _json(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path in ("/stats", "/health"):
                self._json(200, app.stats())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            url = urlparse(self.path)
            if url.path != "/capacity":
                self._json(404, {"error": "not found"})
                return
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                app.db.configure(
                    connections=int(q["connections"]) if "connections" in q else None,
                    service_ms=float(q["service_ms"]) if "service_ms" in q else None,
                )
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            self._json(200, app.stats())

    return AdminHandler


def serve(
    port: int,
    admin_port: int,
    strategy: str,
    connections: int = 4,
    service_ms: float = 40.0,
    workers: int = 256,
    seed: int | None = None,
    host: str = "127.0.0.1",
) -> None:
    db = Database(connections, service_ms, seed=seed)
    app = App(strategy, db, seed=seed)
    api = PooledHTTPServer((host, port), _make_api_handler(app), workers=workers)
    admin = ThreadingHTTPServer((host, admin_port), _make_admin_handler(app))
    admin.daemon_threads = True
    threading.Thread(target=admin.serve_forever, name="admin", daemon=True).start()
    try:
        api.serve_forever(poll_interval=0.05)
    except KeyboardInterrupt:
        pass
    finally:
        admin.shutdown()
        api.server_close()
