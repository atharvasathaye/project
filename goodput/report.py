"""Write a scenario's results to disk: charts, a markdown report, CSV, JSON.

results/<scenario>/README.md     the report (renders on GitHub)
results/<scenario>/*.svg         charts
results/<scenario>/seconds.csv   per-second data for every strategy
results/<scenario>/summary.json  scored-window summary, read by SUMMARY.md
results/SUMMARY.md               every scenario in one table
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from goodput import charts
from goodput.analysis import Second, Summary, per_second, summarize
from goodput.limits import STRATEGIES
from goodput.runner import RunResult
from goodput.scenario import Scenario


def _ms(v: float | None) -> str:
    return "–" if v is None else f"{v:,.0f} ms"


def _pct(v: float | None) -> str:
    return "–" if v is None else f"{v:.1f}%"


def _describe_load(sc: Scenario) -> str:
    pts = sc.load
    if all(r == pts[0][1] for _, r in pts):
        return f"constant {pts[0][1]:.0f} req/s"
    return " → ".join(f"{r:.0f} req/s @ {t:.0f}s" for t, r in pts)


def write_scenario(sc: Scenario, results: list[RunResult], out: Path) -> Path:
    d = Path(out) / sc.name
    d.mkdir(parents=True, exist_ok=True)
    series = {r.strategy: per_second(r) for r in results}
    summaries = [summarize(r, series[r.strategy]) for r in results]
    events = [e.at_s for e in sc.events]
    xmax = sc.duration_s

    _write_csv(d / "seconds.csv", series)
    (d / "summary.json").write_text(
        json.dumps(
            {"name": sc.name, "title": sc.title, "window": sc.window, "bulk_fraction": sc.bulk_fraction,
             "strategies": [s.to_dict() for s in summaries]},
            indent=2,
        )
    )

    charts_md = []
    panels = []
    for s in summaries:
        secs = series[s.strategy]
        panels.append({
            "name": s.strategy,
            "note": f"{s.efficiency:.0f}% of best possible",
            "goodput": [(x.t + 0.5, x.ok) for x in secs],
            "best": [(x.t + 0.5, x.best) for x in secs],
        })
    (d / "goodput.svg").write_text(
        charts.goodput_panels(
            sc.title,
            f"Goodput per second for each strategy. Client deadline {sc.deadline_ms} ms. Load: {_describe_load(sc)}.",
            panels, xmax, events,
        )
    )
    charts_md.append("![Goodput per strategy](goodput.svg)")

    lined = [r.strategy for r in results if r.strategy in charts.STRATEGY_SLOT]
    if lined:
        conns = [(x.t + 0.5, float(sc.capacity_at(x.t + 0.5)[0])) for x in series[lined[0]]]
        (d / "limits.svg").write_text(
            charts.line_chart(
                "Concurrency limit over time",
                "What each limiter decided the server could handle at once. Grey: DB connections, the work it can really do in parallel.",
                [(name, charts.STRATEGY_SLOT[name], [(x.t + 0.5, x.limit) for x in series[name]]) for name in lined],
                xmax, "limit (requests in flight)",
                refs=[("DB connections", conns)], events=events,
            )
        )
        (d / "latency.svg").write_text(
            charts.line_chart(
                "p99 latency of successful requests",
                f"Per second, measured from the scheduled send time. The client gives up at {sc.deadline_ms} ms.",
                [(name, charts.STRATEGY_SLOT[name], [(x.t + 0.5, x.p99_ms) for x in series[name]]) for name in lined],
                xmax, "p99 latency (ms)", events=events, ymax=float(sc.deadline_ms),
            )
        )
        charts_md += ["![Concurrency limit over time](limits.svg)", "![p99 latency](latency.svg)"]

    if sc.bulk_fraction:
        (d / "priority.svg").write_text(
            charts.grouped_bars(
                "Who survives the overload?",
                "Share of each class answered inside the deadline, over the scored window.",
                [s.strategy for s in summaries],
                [("critical", 1, [s.critical_ok_pct or 0 for s in summaries]),
                 ("bulk", 2, [s.bulk_ok_pct or 0 for s in summaries])],
            )
        )
        charts_md.insert(0, "![Critical vs bulk success](priority.svg)")

    report = d / "README.md"
    report.write_text(_scenario_md(sc, summaries, charts_md))
    return report


def _write_csv(path: Path, series: dict[str, list[Second]]) -> None:
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["strategy", "t", "offered", "ok", "rejected", "timeout", "error",
                    "ok_critical", "offered_critical", "p99_ms", "limit", "capacity_rps"])
        for name, secs in series.items():
            for s in secs:
                w.writerow([name, s.t, s.offered, s.ok, s.rejected, s.timeout, s.error, s.ok_critical,
                            s.offered_critical, "" if s.p99_ms is None else f"{s.p99_ms:.1f}",
                            "" if s.limit is None else s.limit, f"{s.capacity_rps:.1f}"])


def _scenario_md(sc: Scenario, summaries: list[Summary], charts_md: list[str]) -> str:
    cap0 = sc.capacity_rps(0)
    lines = [
        f"# {sc.title}",
        "",
        sc.question.strip(),
        "",
        f"- **Capacity:** {sc.connections} DB connections × {sc.service_ms:g} ms ≈ {cap0:.0f} req/s at the start",
        f"- **Offered load:** {_describe_load(sc)}",
        f"- **Client deadline:** {sc.deadline_ms} ms",
        f"- **Scored window:** t = {sc.window[0]:g}–{sc.window[1]:g} s",
    ]
    for e in sc.events:
        lines.append(f"- **t = {e.at_s:g} s:** {e.note or 'capacity change'} → capacity ≈ {sc.capacity_rps(e.at_s):.0f} req/s")
    lines += ["", charts_md[0], ""]
    priority = bool(sc.bulk_fraction)
    head = "| strategy | efficiency | goodput | p50 | p99 | shed | timed out | wasted work |"
    sep = "|---|--:|--:|--:|--:|--:|--:|--:|"
    if priority:
        head = "| strategy | critical answered | bulk answered | efficiency | p99 | shed | timed out |"
        sep = "|---|--:|--:|--:|--:|--:|--:|"
    lines += [head, sep]
    for s in summaries:
        if priority:
            lines.append(f"| `{s.strategy}` | {_pct(s.critical_ok_pct)} | {_pct(s.bulk_ok_pct)} | {s.efficiency:.1f}% "
                         f"| {_ms(s.p99_ms)} | {_pct(s.shed_pct)} | {_pct(s.timeout_pct)} |")
        else:
            lines.append(f"| `{s.strategy}` | {s.efficiency:.1f}% | {s.goodput_rps:.1f}/s | {_ms(s.p50_ms)} "
                         f"| {_ms(s.p99_ms)} | {_pct(s.shed_pct)} | {_pct(s.timeout_pct)} | {s.wasted:,} |")
    lines += [
        "",
        "**efficiency**: goodput ÷ best possible (min of offered load and capacity, second by second). "
        "**shed**: rejected immediately with 503. **timed out**: the client gave up waiting. "
        "**wasted work**: requests the server finished after the client had already given up. "
        "Capacity is the nominal connections × 1000 / service_ms, so a policy that loses nothing can "
        "measure a little over 100%.",
        "",
    ]
    for c in charts_md[1:]:
        lines += [c, ""]
    strategies = sorted({s.strategy.removesuffix("+priority") for s in summaries})
    lines += ["Strategies:", ""]
    for name in strategies:
        if name in STRATEGIES:
            lines.append(f"- `{name}`: {STRATEGIES[name]}")
    if priority:
        lines.append("- `+priority`: same limit, but bulk requests may only use 70% of it")
    lines += [
        "",
        f"Per-second data for every strategy: [`seconds.csv`](seconds.csv). "
        f"Reproduce with `python -m goodput run scenarios/{sc.name}.toml`.",
        "",
    ]
    return "\n".join(lines)


def _short(name: str) -> str:
    """'02-slow-dependency' -> 'slow dependency'"""
    head, _, rest = name.partition("-")
    return (rest if head.isdigit() else name).replace("-", " ")


def write_summary(out: Path) -> Path:
    out = Path(out)
    data = [json.loads(p.read_text()) for p in sorted(out.glob("*/summary.json"))]
    plain = [d for d in data if not d.get("bulk_fraction")]
    prio = [d for d in data if d.get("bulk_fraction")]
    lines = ["# Results", "",
             "Efficiency = goodput ÷ best possible over each scenario's scored window (shown capped at "
             "100%; the per-scenario tables have the raw figures). p99 is the latency of successful "
             "requests. Click a scenario for its charts.", ""]
    if plain:
        order = []
        for d in plain:
            for s in d["strategies"]:
                if s["strategy"] not in order:
                    order.append(s["strategy"])
        lines.append("| strategy | " + " | ".join(f"[{_short(d['name'])}]({d['name']}/README.md)" for d in plain) + " |")
        lines.append("|---|" + "--:|" * len(plain))
        for name in order:
            cells = []
            for d in plain:
                s = next((x for x in d["strategies"] if x["strategy"] == name), None)
                cells.append("–" if s is None else f"{min(s['efficiency'], 100):.0f}% · p99 {_ms(s['p99_ms'])}")
            lines.append(f"| `{name}` | " + " | ".join(cells) + " |")
        lines.append("")
    for d in prio:
        lines += [f"### [{d['title']}]({d['name']}/README.md)", "",
                  "| strategy | critical answered | bulk answered | p99 |", "|---|--:|--:|--:|"]
        for s in d["strategies"]:
            lines.append(f"| `{s['strategy']}` | {_pct(s['critical_ok_pct'])} | {_pct(s['bulk_ok_pct'])} | {_ms(s['p99_ms'])} |")
        lines.append("")
    path = out / "SUMMARY.md"
    path.write_text("\n".join(lines))
    return path
