"""Small, dependency-free SVG charts for the reports.

The SVGs carry their own light and dark palettes through
`prefers-color-scheme`, which also applies when GitHub renders them as
images in a README. Series colours are fixed per entity, so vegas is the same
blue in every chart.
"""

from __future__ import annotations

import math
from html import escape

FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

# Fixed colour per entity: (slot class, light hex, dark hex).
SLOTS = {
    1: ("#2a78d6", "#3987e5"),  # blue
    2: ("#eb6834", "#d95926"),  # orange
    3: ("#1baf7a", "#199e70"),  # aqua
    4: ("#eda100", "#c98500"),  # yellow
}
STRATEGY_SLOT = {"vegas": 1, "gradient": 2, "aimd": 3, "fixed-low": 4}


def _style() -> str:
    light = "".join(f".s{i}{{stroke:{c[0]}}}.f{i}{{fill:{c[0]}}}" for i, c in SLOTS.items())
    dark = "".join(f".s{i}{{stroke:{c[1]}}}.f{i}{{fill:{c[1]}}}" for i, c in SLOTS.items())
    return (
        "<style>"
        f"text{{font-family:{FONT}}}"
        ".bg{fill:#fcfcfb}.t1{fill:#0b0b0b}.t2{fill:#52514e}.t3{fill:#898781}"
        ".grid{stroke:#e1e0d9;stroke-width:1}.axis{stroke:#c3c2b7;stroke-width:1}"
        ".ref{fill:#ebeae5}.refline{stroke:#898781;stroke-width:1.5;fill:none}"
        ".event{stroke:#898781;stroke-width:1}"
        ".line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}"
        f"{light}"
        "@media (prefers-color-scheme:dark){"
        ".bg{fill:#1a1a19}.t1{fill:#f0efec}.t2{fill:#c3c2b7}.t3{fill:#898781}"
        ".grid{stroke:#2c2c2a}.axis{stroke:#383835}.ref{fill:#2e2e2b}"
        f"{dark}"
        "}</style>"
    )


def nice_step(v: float, max_ticks: int = 5) -> float:
    """Smallest 1/2/5 x 10^k step that covers v in at most `max_ticks` steps."""
    raw = max(v, 1e-9) / max_ticks
    exp = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if m * exp >= raw:
            return m * exp
    return 10 * exp


def nice_max(v: float, max_ticks: int = 5) -> float:
    step = nice_step(v, max_ticks)
    return step * math.ceil(max(v, 1e-9) / step)


def ticks(vmax: float, max_ticks: int = 5) -> list[float]:
    step = nice_step(vmax, max_ticks)
    n = int(round(vmax / step))
    return [round(step * i, 6) for i in range(n + 1)]


def _fmt(v: float) -> str:
    return f"{v:g}" if v < 1000 else f"{v / 1000:g}k"


class Frame:
    def __init__(self, x: float, y: float, w: float, h: float, xmax: float, ymax: float) -> None:
        self.x, self.y, self.w, self.h = x, y, w, h
        self.xmax, self.ymax = xmax, ymax

    def px(self, v: float) -> float:
        return self.x + self.w * v / self.xmax

    def py(self, v: float) -> float:
        return self.y + self.h - self.h * min(v, self.ymax) / self.ymax

    def path(self, points: list[tuple[float, float | None]]) -> str:
        parts, pen = [], False
        for t, v in points:
            if v is None:
                pen = False
                continue
            parts.append(f"{'L' if pen else 'M'}{self.px(t):.1f},{self.py(v):.1f}")
            pen = True
        return "".join(parts)

    def area(self, points: list[tuple[float, float]]) -> str:
        if not points:
            return ""
        top = "".join(f"L{self.px(t):.1f},{self.py(v):.1f}" for t, v in points)
        base = self.py(0)
        return f"M{self.px(points[0][0]):.1f},{base:.1f}{top}L{self.px(points[-1][0]):.1f},{base:.1f}Z"

    def axes(self, x_ticks: list[float], y_ticks: list[float], y_labels: bool = True, x_labels: bool = True,
             x_suffix: str = "s") -> str:
        out = []
        for v in y_ticks:
            y = self.py(v)
            out.append(f'<line class="grid" x1="{self.x:.1f}" x2="{self.x + self.w:.1f}" y1="{y:.1f}" y2="{y:.1f}"/>')
            if y_labels:
                out.append(f'<text class="t3" x="{self.x - 6:.1f}" y="{y + 4:.1f}" font-size="11" text-anchor="end">{_fmt(v)}</text>')
        base = self.py(0)
        out.append(f'<line class="axis" x1="{self.x:.1f}" x2="{self.x + self.w:.1f}" y1="{base:.1f}" y2="{base:.1f}"/>')
        if x_labels:
            for v in x_ticks:
                out.append(f'<text class="t3" x="{self.px(v):.1f}" y="{base + 15:.1f}" font-size="11" text-anchor="middle">{_fmt(v)}{x_suffix}</text>')
        return "".join(out)

    def events(self, times: list[float]) -> str:
        return "".join(
            f'<line class="event" x1="{self.px(t):.1f}" x2="{self.px(t):.1f}" y1="{self.y:.1f}" y2="{self.py(0):.1f}"/>'
            for t in times
        )


def _svg(width: int, height: int, title: str, desc: str, body: list[str]) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        f'role="img" aria-labelledby="title desc">'
        f'<title id="title">{escape(title)}</title><desc id="desc">{escape(desc)}</desc>'
        f"{_style()}"
        f'<rect class="bg" x="0" y="0" width="{width}" height="{height}" rx="8"/>'
        + "".join(body)
        + "</svg>\n"
    )


def _header(title: str, subtitle: str, width: int) -> list[str]:
    return [
        f'<text class="t1" x="24" y="32" font-size="16" font-weight="600">{escape(title)}</text>',
        f'<text class="t2" x="24" y="52" font-size="12">{escape(subtitle)}</text>',
    ]


def _x_ticks(xmax: float) -> list[float]:
    step = 5 if xmax <= 30 else 10 if xmax <= 60 else 20
    return [float(v) for v in range(0, int(xmax) + 1, step)]


def goodput_panels(
    title: str,
    subtitle: str,
    panels: list[dict],
    xmax: float,
    events: list[float],
    ncols: int = 3,
) -> str:
    """Small multiples, one panel per strategy, all on the same y-scale.

    Each panel: grey area = best possible, blue line = goodput. Wherever the
    line falls below the grey, that's traffic the policy lost.
    panels: [{"name", "note", "goodput": [(t, v)], "best": [(t, v)]}]
    """
    width = 960
    pw, ph = 280, 120
    gap_x, gap_y = 32, 64
    left, top = 56, 112
    nrows = math.ceil(len(panels) / ncols)
    height = top + nrows * (ph + gap_y) - 8
    ymax = nice_max(max([v for p in panels for _, v in p["best"] + p["goodput"] if v is not None] + [1]), 3)
    body = _header(title, subtitle, width)
    # legend
    body += [
        '<rect class="ref" x="24" y="68" width="18" height="12" rx="2"/>',
        '<text class="t2" x="48" y="78" font-size="12">best possible: min(offered load, capacity)</text>',
        '<line class="line s1" x1="330" x2="350" y1="74" y2="74"/>',
        '<text class="t2" x="356" y="78" font-size="12">goodput: answered inside the deadline (req/s)</text>',
    ]
    if events:
        body += [
            '<line class="event" x1="680" x2="680" y1="67" y2="81"/>',
            '<text class="t2" x="688" y="78" font-size="12">capacity change</text>',
        ]
    for i, p in enumerate(panels):
        r, c = divmod(i, ncols)
        x = left + c * (pw + gap_x)
        y = top + r * (ph + gap_y)
        f = Frame(x, y, pw, ph, xmax, ymax)
        body.append(f'<text class="t1" x="{x:.1f}" y="{y - 14:.1f}" font-size="13" font-weight="600">{escape(p["name"])}</text>')
        name_w = 7.6 * len(p["name"])
        body.append(f'<text class="t2" x="{x + name_w + 8:.1f}" y="{y - 14:.1f}" font-size="12">{escape(p.get("note", ""))}</text>')
        body.append(f'<path class="ref" d="{f.area(p["best"])}"/>')
        body.append(f.axes(_x_ticks(xmax), ticks(ymax, 3), y_labels=(c == 0), x_labels=True))
        body.append(f.events(events))
        body.append(f'<path class="line s1" d="{f.path(p["goodput"])}"/>')
    desc = "; ".join(f'{p["name"]}: {p.get("note", "")}' for p in panels)
    return _svg(width, height, title, desc, body)


def line_chart(
    title: str,
    subtitle: str,
    series: list[tuple[str, int, list[tuple[float, float | None]]]],
    xmax: float,
    y_label: str,
    refs: list[tuple[str, list[tuple[float, float]]]] = (),
    events: list[float] = (),
    ymax: float | None = None,
) -> str:
    """Up to four coloured series, plus grey step-line references, one y-axis."""
    width, height = 960, 380
    f_x, f_y, f_w, f_h = 64, 104, 760, 220
    values = [v for _, _, pts in series for _, v in pts if v is not None] + [v for _, pts in refs for _, v in pts]
    ymax = ymax or nice_max(max(values + [1]) * 1.05, 5)
    f = Frame(f_x, f_y, f_w, f_h, xmax, ymax)
    body = _header(title, subtitle, width)
    # legend: one row
    lx = 24
    for label, slot, _ in series:
        body.append(f'<line class="line s{slot}" x1="{lx}" x2="{lx + 20}" y1="74" y2="74"/>')
        body.append(f'<text class="t2" x="{lx + 26}" y="78" font-size="12">{escape(label)}</text>')
        lx += 26 + 7 * len(label) + 24
    for label, _ in refs:
        body.append(f'<line class="refline" x1="{lx}" x2="{lx + 20}" y1="74" y2="74"/>')
        body.append(f'<text class="t2" x="{lx + 26}" y="78" font-size="12">{escape(label)}</text>')
        lx += 26 + 7 * len(label) + 24
    if events:
        body.append(f'<line class="event" x1="{lx}" x2="{lx}" y1="67" y2="81"/>')
        body.append(f'<text class="t2" x="{lx + 8}" y="78" font-size="12">capacity change</text>')
    body.append(f'<text class="t3" x="{f_x - 48}" y="{f_y - 10}" font-size="11">{escape(y_label)}</text>')
    body.append(f.axes(_x_ticks(xmax), ticks(ymax, 5)))
    body.append(f.events(list(events)))
    for _, pts in refs:
        body.append(f'<path class="refline" d="{f.path(pts)}"/>')
    ends = []
    for label, slot, pts in series:
        body.append(f'<path class="line s{slot}" d="{f.path(pts)}"/>')
        last = next(((t, v) for t, v in reversed(pts) if v is not None), None)
        if last:
            ends.append([f.py(last[1]), label])
    # direct labels at line ends, nudged apart so they never overlap
    ends.sort()
    for i in range(1, len(ends)):
        ends[i][0] = max(ends[i][0], ends[i - 1][0] + 15)
    overflow = (ends[-1][0] - (f_y + f_h)) if ends else 0
    if overflow > 0:  # lines converge near the floor: stack labels upward instead
        for e in ends:
            e[0] -= overflow
    for y, label in ends:
        body.append(f'<text class="t2" x="{f_x + f_w + 10}" y="{y + 4:.1f}" font-size="12">{escape(label)}</text>')
    desc = f"{y_label} over time for " + ", ".join(s[0] for s in series)
    return _svg(width, height, title, desc, body)


def _bar_path(x: float, y_top: float, w: float, base: float, r: float = 4) -> str:
    h = base - y_top
    if h <= 0:
        return ""
    r = min(r, h, w / 2)
    return (
        f"M{x:.1f},{base:.1f}L{x:.1f},{y_top + r:.1f}Q{x:.1f},{y_top:.1f} {x + r:.1f},{y_top:.1f}"
        f"L{x + w - r:.1f},{y_top:.1f}Q{x + w:.1f},{y_top:.1f} {x + w:.1f},{y_top + r:.1f}L{x + w:.1f},{base:.1f}Z"
    )


def grouped_bars(
    title: str,
    subtitle: str,
    groups: list[str],
    series: list[tuple[str, int, list[float]]],
    y_label: str = "% answered inside the deadline",
    ymax: float = 100,
) -> str:
    width, height = 960, 360
    f_x, f_y, f_w, f_h = 64, 104, 860, 200
    f = Frame(f_x, f_y, f_w, f_h, 1, ymax)
    body = _header(title, subtitle, width)
    lx = 24
    for label, slot, _ in series:
        body.append(f'<rect class="f{slot}" x="{lx}" y="68" width="12" height="12" rx="2"/>')
        body.append(f'<text class="t2" x="{lx + 18}" y="78" font-size="12">{escape(label)}</text>')
        lx += 18 + 7 * len(label) + 24
    body.append(f'<text class="t3" x="{f_x - 48}" y="{f_y - 10}" font-size="11">{escape(y_label)}</text>')
    body.append(f.axes([], ticks(ymax, 5), x_labels=False))
    group_w = f_w / len(groups)
    bar_w = min(56, (group_w * 0.6) / len(series))
    base = f.py(0)
    for gi, g in enumerate(groups):
        gx = f_x + gi * group_w + (group_w - bar_w * len(series) - 2 * (len(series) - 1)) / 2
        for si, (_, slot, values) in enumerate(series):
            v = values[gi]
            x = gx + si * (bar_w + 2)
            body.append(f'<path class="f{slot}" d="{_bar_path(x, f.py(v), bar_w, base)}"/>')
            body.append(f'<text class="t2" x="{x + bar_w / 2:.1f}" y="{f.py(v) - 6:.1f}" font-size="12" text-anchor="middle">{v:.0f}%</text>')
        body.append(f'<text class="t1" x="{f_x + gi * group_w + group_w / 2:.1f}" y="{base + 20:.1f}" font-size="12" text-anchor="middle">{escape(g)}</text>')
    desc = "; ".join(f"{g}: " + ", ".join(f"{s[0]} {s[2][i]:.0f}%" for s in series) for i, g in enumerate(groups))
    return _svg(width, height, title, desc, body)
