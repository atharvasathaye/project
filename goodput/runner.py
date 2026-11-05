"""Run one strategy through one scenario.

The server runs in its own process (its own interpreter and GIL), so the load
generator and the server don't fight over the same Python lock. The runner:

1. starts the server with the strategy's limiter,
2. starts the open-loop load generator,
3. polls the admin port every 250 ms for the limit, in-flight count and
   counters,
4. applies the scenario's capacity changes on schedule,
5. waits for every in-flight request to resolve, then stops the server.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from goodput.loadgen import LoadGenerator, RateSchedule, Record
from goodput.scenario import Scenario


@dataclass
class RunResult:
    scenario: Scenario
    strategy: str
    records: list[Record]
    samples: list[dict] = field(default_factory=list)  # admin /stats polls, each with "t"
    final_stats: dict = field(default_factory=dict)


def free_ports(n: int) -> list[int]:
    socks = []
    try:
        for _ in range(n):
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            socks.append(s)
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


def _admin(admin_port: int, path: str, method: str = "GET", timeout: float = 1.0) -> dict:
    # http.client, not urllib: urllib honours HTTP_PROXY and would route localhost through it
    conn = http.client.HTTPConnection("127.0.0.1", admin_port, timeout=timeout)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        body = resp.read()
    except http.client.HTTPException as e:
        raise OSError(str(e)) from e
    finally:
        conn.close()
    if resp.status != 200:
        raise OSError(f"admin {path} returned {resp.status}")
    return json.loads(body)


class ServerProcess:
    def __init__(self, strategy: str, connections: int, service_ms: float, seed: int) -> None:
        self.port, self.admin_port = free_ports(2)
        pkg_root = str(Path(__file__).resolve().parent.parent)
        env = dict(os.environ)
        env["PYTHONPATH"] = pkg_root + os.pathsep + env.get("PYTHONPATH", "")
        cmd = [
            sys.executable, "-m", "goodput", "serve",
            "--port", str(self.port),
            "--admin-port", str(self.admin_port),
            "--strategy", strategy,
            "--connections", str(connections),
            "--service-ms", str(service_ms),
            "--seed", str(seed),
        ]  # fmt: skip
        self.proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    @property
    def addr(self) -> str:
        return f"127.0.0.1:{self.port}"

    def wait_ready(self, timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"server exited with code {self.proc.returncode}")
            try:
                _admin(self.admin_port, "/health", timeout=0.5)
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.05)
        raise TimeoutError("server did not become ready")

    def stats(self) -> dict:
        return _admin(self.admin_port, "/stats")

    def set_capacity(self, connections: int | None, service_ms: float | None) -> dict:
        q = []
        if connections is not None:
            q.append(f"connections={connections}")
        if service_ms is not None:
            q.append(f"service_ms={service_ms}")
        return _admin(self.admin_port, "/capacity?" + "&".join(q), method="POST")

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


def run(scenario: Scenario, strategy: str, log: Callable[[str], None] = print) -> RunResult:
    server = ServerProcess(strategy, scenario.connections, scenario.service_ms, scenario.seed)
    try:
        server.wait_ready()
        lg = LoadGenerator(
            server.addr,
            RateSchedule(scenario.load),
            duration_s=scenario.duration_s,
            deadline_s=scenario.deadline_ms / 1000,
            bulk_fraction=scenario.bulk_fraction,
            seed=scenario.seed,
        )
        samples: list[dict] = []
        stop_polling = threading.Event()

        def poll() -> None:
            while not stop_polling.wait(0.25):
                try:
                    s = server.stats()
                except OSError:
                    continue
                s["t"] = lg.elapsed()
                samples.append(s)

        poller = threading.Thread(target=poll, name="poller", daemon=True)
        lg.start()
        poller.start()

        pending = list(scenario.events)
        next_log = 1.0
        while (now := lg.elapsed()) < scenario.duration_s:
            while pending and pending[0].at_s <= now:
                e = pending.pop(0)
                server.set_capacity(e.connections, e.service_ms)
                log(f"  [{strategy}] t={now:4.1f}s  capacity -> {scenario.capacity_rps(e.at_s):.0f} req/s"
                    + (f"  ({e.note})" if e.note else ""))
            if now >= next_log:
                next_log += 1.0
                if int(now) % 5 == 0:
                    c = lg.recent(now - 2, now - 1)
                    limit = samples[-1]["limit"] if samples else "?"
                    if isinstance(limit, int) and limit >= 10**8:
                        limit = "inf"
                    log(f"  [{strategy}] t={now:4.1f}s  offered {sum(c.values()):3d}/s  ok {c['ok']:3d}"
                        f"  shed {c['rejected']:3d}  timeout {c['timeout']:3d}  limit {limit}")
            time.sleep(0.05)

        records = lg.join()
        stop_polling.set()
        poller.join()
        final = server.stats()
        return RunResult(scenario, strategy, records, samples, final)
    finally:
        server.stop()
