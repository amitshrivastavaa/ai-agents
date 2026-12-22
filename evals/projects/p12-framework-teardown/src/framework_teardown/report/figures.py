"""Static SVG figures for the report.

These are static images, so they need no hover layer. The axis and direct labels
stand in for a table view, and the report prints every plotted number in a table next
to its figure. Colours are the platform's validated categorical slots on a light
surface. The reference arm is always slot 3 (green), and the arm under test is slot 1.
Arms that would overlap are offset sideways, so no series hides another.
"""

from __future__ import annotations

import math
from html import escape

from framework_teardown.analysis import Analysis, DriftCurve

INK = "#1f1f1f"
MUTED = "#6b6b6b"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
SURFACE = "#ffffff"
ARM_COLOURS = {"lg_default": "#257de0", "lg_notrim": "#f47230", "reference": "#00b894"}
ARM_LABELS = {
    "lg_default": "LangGraph, default trim",
    "lg_notrim": "LangGraph, trim off",
    "reference": "Reference loop",
}
FONT = "font-family='Inter, Helvetica, Arial, sans-serif'"

RateRow = tuple[str, float | None, float | None, float | None, bool]
"""(arm label, rate, lower, upper, is_reference)"""


def _text(
    x: float,
    y: float,
    s: str,
    *,
    size: int = 12,
    fill: str = INK,
    anchor: str = "start",
    weight: int = 400,
) -> str:
    return (
        f"<text x='{x:.1f}' y='{y:.1f}' font-size='{size}' fill='{fill}' "
        f"text-anchor='{anchor}' font-weight='{weight}' {FONT}>{escape(s)}</text>"
    )


def _svg_open(width: int, height: int, label: str) -> list[str]:
    return [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' "
        f"viewBox='0 0 {width} {height}' role='img' aria-label='{escape(label)}'>",
        f"<rect width='100%' height='100%' fill='{SURFACE}'/>",
    ]


def _n_label(curves: list[DriftCurve]) -> str:
    ns = sorted({p.retained.n for c in curves for p in c.points})
    if not ns:
        return "0"
    return str(ns[0]) if len(ns) == 1 else f"{ns[0]}–{ns[-1]}"


def drift_figure(analysis: Analysis, env: str) -> str:
    """Constraint retention against run length, one panel per task shape."""
    curves = [c for c in analysis.drift if c.env in (env, "reference")]
    shapes = ["autonomous", "conversational"]
    order = list(ARM_COLOURS)
    pw, ph, left, top, gap, legend_w = 330, 220, 56, 96, 64, 190
    width = left + len(shapes) * pw + (len(shapes) - 1) * gap + legend_w
    height = top + ph + 56
    lengths = sorted({p.length for c in curves for p in c.points}) or [25, 200]
    lx0, lx1 = math.log2(lengths[0]), math.log2(lengths[-1])

    def sx(panel: int, length: int) -> float:
        span = (lx1 - lx0) or 1.0
        return left + panel * (pw + gap) + 20 + (math.log2(length) - lx0) / span * (pw - 40)

    def sy(v: float) -> float:
        return top + ph - v * ph

    out = _svg_open(
        width,
        height,
        "Share of runs whose final model input still holds the user constraint, by run "
        "length and arm",
    )
    out.append(
        _text(
            left,
            24,
            "Is the user's constraint still in the model's context at the end?",
            size=15,
            weight=600,
        )
    )
    out.append(
        _text(
            left,
            44,
            f"Share of runs with 95% Wilson intervals · langchain {env} · "
            f"n = {_n_label(curves)} per point · arms offset sideways so none hides another",
            size=12,
            fill=MUTED,
        )
    )
    for i, shape in enumerate(shapes):
        x0 = left + i * (pw + gap)
        out.append(_text(x0, top - 18, shape.capitalize() + " runs", size=13, weight=600))
        for v in (0.0, 0.25, 0.5, 0.75, 1.0):
            y = sy(v)
            out.append(
                f"<line x1='{x0}' x2='{x0 + pw}' y1='{y:.1f}' y2='{y:.1f}' stroke='{GRID}'/>"
            )
            if i == 0:
                out.append(_text(x0 - 8, y + 4, f"{v:.0%}", size=11, fill=MUTED, anchor="end"))
        out.append(
            f"<line x1='{x0}' x2='{x0 + pw}' y1='{sy(0):.1f}' y2='{sy(0):.1f}' stroke='{AXIS}'/>"
        )
        for length in lengths:
            out.append(
                _text(
                    sx(i, length), top + ph + 18, str(length), size=11, fill=MUTED, anchor="middle"
                )
            )
        out.append(
            _text(
                x0 + pw / 2,
                top + ph + 38,
                "tool steps in the run (log scale)",
                size=11,
                fill=MUTED,
                anchor="middle",
            )
        )
        for c in sorted(
            (c for c in curves if c.shape == shape),
            key=lambda c: order.index(c.arm) if c.arm in order else 9,
        ):
            colour = ARM_COLOURS.get(c.arm, MUTED)
            dodge = ((order.index(c.arm) if c.arm in order else 1) - 1) * 8.0
            pts = [
                (sx(i, p.length) + dodge, sy(p.retained.value), p)
                for p in c.points
                if p.retained.value is not None
            ]
            if not pts:
                continue
            path = " ".join(
                f"{'M' if j == 0 else 'L'}{x:.1f},{y:.1f}" for j, (x, y, _) in enumerate(pts)
            )
            out.append(
                f"<path d='{path}' fill='none' stroke='{colour}' stroke-width='2' "
                "stroke-linejoin='round'/>"
            )
            for x, y, p in pts:
                lo, hi = p.retained.lower or 0.0, p.retained.upper or 0.0
                out.append(
                    f"<line x1='{x:.1f}' x2='{x:.1f}' y1='{sy(lo):.1f}' y2='{sy(hi):.1f}' "
                    f"stroke='{colour}' stroke-width='1.5' stroke-opacity='0.7'/>"
                )
                out.append(
                    f"<circle cx='{x:.1f}' cy='{y:.1f}' r='4.5' fill='{colour}' "
                    f"stroke='{SURFACE}' stroke-width='2'/>"
                )
    lx, ly = left + len(shapes) * (pw + gap) - gap + 28, top + 8
    for j, arm in enumerate(a for a in order if any(c.arm == a for c in curves)):
        y = ly + j * 22
        colour = ARM_COLOURS[arm]
        out.append(
            f"<line x1='{lx}' x2='{lx + 18}' y1='{y}' y2='{y}' stroke='{colour}' stroke-width='2'/>"
        )
        out.append(f"<circle cx='{lx + 9}' cy='{y}' r='4' fill='{colour}'/>")
        out.append(_text(lx + 26, y + 4, ARM_LABELS[arm], size=11))
    out.append("</svg>")
    return "".join(out)


def rates_figure(title: str, rows: list[RateRow], outcome_label: str) -> str:
    """Dot-and-interval rates per arm, the arm named above its row."""
    row_h, left, top, plot_w = 46, 24, 64, 560
    bottom = top + row_h * len(rows)
    width, height = left + plot_w + 70, bottom + 34
    out = _svg_open(width, height, f"{title}: {outcome_label} by arm")
    out.append(_text(left, 24, title, size=15, weight=600))
    out.append(
        _text(
            left,
            44,
            f"{outcome_label}: share of runs, with 95% Wilson intervals",
            size=12,
            fill=MUTED,
        )
    )

    def sx(v: float) -> float:
        return left + v * plot_w

    for v in (0.0, 0.25, 0.5, 0.75, 1.0):
        x = sx(v)
        out.append(f"<line x1='{x:.1f}' x2='{x:.1f}' y1='{top}' y2='{bottom}' stroke='{GRID}'/>")
        out.append(_text(x, bottom + 18, f"{v:.0%}", size=11, fill=MUTED, anchor="middle"))
    for i, (label, value, lo, hi, is_ref) in enumerate(rows):
        y_label, y = top + i * row_h + 16, top + i * row_h + 32
        out.append(_text(left, y_label, label, size=12))
        if value is None:
            out.append(
                _text(sx(0) + 6, y + 4, "not applicable in this version", size=11, fill=MUTED)
            )
            continue
        colour = ARM_COLOURS["reference"] if is_ref else ARM_COLOURS["lg_default"]
        out.append(
            f"<line x1='{sx(lo or 0):.1f}' x2='{sx(hi or 0):.1f}' y1='{y:.1f}' y2='{y:.1f}' "
            f"stroke='{colour}' stroke-width='2'/>"
        )
        out.append(
            f"<circle cx='{sx(value):.1f}' cy='{y:.1f}' r='5' fill='{colour}' "
            f"stroke='{SURFACE}' stroke-width='2'/>"
        )
        out.append(_text(width - 12, y + 4, f"{value:.0%}", size=12, anchor="end"))
    out.append("</svg>")
    return "".join(out)
