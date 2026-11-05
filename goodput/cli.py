from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from goodput import scenario as scenario_mod
from goodput.limits import STRATEGIES

ROOT = Path(__file__).resolve().parent.parent


def _cmd_serve(a: argparse.Namespace) -> int:
    from goodput.server import serve

    serve(a.port, a.admin_port, a.strategy, a.connections, a.service_ms, a.workers, a.seed)
    return 0


def _run_scenarios(paths: list[Path], strategies: list[str] | None, quick: bool, out: Path) -> int:
    from goodput import report, runner

    for path in paths:
        sc = scenario_mod.load(path)
        if quick:
            sc = sc.scaled(0.5)
        chosen = strategies or sc.strategies
        print(f"\n== {sc.title}  ({sc.name}, {sc.duration_s:.0f}s x {len(chosen)} strategies)")
        results = []
        for strategy in chosen:
            started = time.monotonic()
            results.append(runner.run(sc, strategy))
            print(f"  [{strategy}] done in {time.monotonic() - started:.0f}s")
        written = report.write_scenario(sc, results, out)
        print(f"  wrote {written.relative_to(Path.cwd()) if written.is_relative_to(Path.cwd()) else written}")
    if len(paths) > 1 or (out / "SUMMARY.md").exists():
        report.write_summary(out)
    return 0


def _cmd_run(a: argparse.Namespace) -> int:
    return _run_scenarios([Path(p) for p in a.scenarios], a.strategy, a.quick, Path(a.out))


def _cmd_suite(a: argparse.Namespace) -> int:
    paths = sorted(Path(a.dir).glob("*.toml"))
    if not paths:
        print(f"no scenarios in {a.dir}", file=sys.stderr)
        return 1
    return _run_scenarios(paths, None, a.quick, Path(a.out))


def _cmd_strategies(a: argparse.Namespace) -> int:
    for name, desc in STRATEGIES.items():
        print(f"  {name:<12} {desc}")
    print("  fixed:N      fixed limit of N")
    print("  <name>+priority  same limit, but bulk traffic only gets 70% of it")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="goodput", description="Adaptive concurrency limits, measured.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the service under test (the runner starts this for you)")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--admin-port", type=int, default=8081)
    s.add_argument("--strategy", default="gradient")
    s.add_argument("--connections", type=int, default=4)
    s.add_argument("--service-ms", type=float, default=40.0)
    s.add_argument("--workers", type=int, default=256)
    s.add_argument("--seed", type=int, default=None)
    s.set_defaults(func=_cmd_serve)

    r = sub.add_parser("run", help="run one or more scenario files")
    r.add_argument("scenarios", nargs="+")
    r.add_argument("--strategy", action="append", help="only these strategies (repeatable)")
    r.add_argument("--quick", action="store_true", help="compress time 2x (for CI)")
    r.add_argument("--out", default=str(ROOT / "results"))
    r.set_defaults(func=_cmd_run)

    u = sub.add_parser("suite", help="run every scenario in a directory and write results/SUMMARY.md")
    u.add_argument("--dir", default=str(ROOT / "scenarios"))
    u.add_argument("--quick", action="store_true")
    u.add_argument("--out", default=str(ROOT / "results"))
    u.set_defaults(func=_cmd_suite)

    l = sub.add_parser("strategies", help="list limiter strategies")
    l.set_defaults(func=_cmd_strategies)

    a = p.parse_args(argv)
    return a.func(a)
