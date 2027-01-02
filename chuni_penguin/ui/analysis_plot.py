"""Discord charts for verified, independent population samples."""

from __future__ import annotations

from io import BytesIO
from math import ceil, floor, hypot
from typing import TYPE_CHECKING, Literal

from PIL import Image, ImageDraw, ImageFont

from chuni_penguin.constants import ASSETS_DIR
from chuni_penguin.services.analysis_data import BANDS, GRADES

if TYPE_CHECKING:
    from chuni_penguin.services.analysis_data import AnalysisResult, SourceAnalysis

_NAMES = {"lib": "Chunilib", "rec": "Chunirec"}
_INK, _MUTED, _RULE = "#15263D", "#456079", "#DCE6EE"
_COLORS = {
    "lib": "#007970",
    "rec": "#6846AD",
    "P5": "#8D44B4",
    "P10": "#166CC2",
    "P30": "#008075",
    "P50": "#AF5F00",
    "P70": "#C52D54",
    "mean": _INK,
}
_W = 1120
_LEFT, _RIGHT = 220, _W - 78
type Plot = Literal["auto", "rates", "curves"]


class _Canvas:
    """Per-render fonts and pixels. No file cache or cross-request drawing state."""

    def __init__(self, height: int, language: str):
        self.image = Image.new("RGB", (_W, height), "white")
        self.draw = ImageDraw.Draw(self.image)
        self.fonts = {}
        self.chinese = language == "chinese"

    def caption(self, zh, en):
        return zh if self.chinese else en

    def text(self, x, y, label, size=34, color=_INK, anchor="lm", *, bold=True):
        if label.isascii():
            name = "Inter_28pt-Bold.ttf" if bold else "Inter_28pt-Regular.ttf"
            path = ASSETS_DIR / "fonts" / name
        else:
            path = ASSETS_DIR / "dailyupdate/NotoSansCJKjp-Regular.otf"
        key = (path, size)
        if key not in self.fonts:
            self.fonts[key] = ImageFont.truetype(path, size)
        self.draw.text(
            (x, y),
            label,
            font=self.fonts[key],
            fill=color,
            anchor=anchor,
            stroke_width=int(bold and not label.isascii()),
            stroke_fill=color,
        )

    def png(self):
        buffer = BytesIO()
        self.image.save(buffer, format="PNG")
        return buffer.getvalue()


def _percent(value: float | None) -> str:
    if value is None:
        return "—"
    if value > 0 and round(100 * value, 1) == 0:
        return "<0.1%"
    if value < 1 and round(100 * value, 1) == 100:
        return ">99.9%"
    return f"{100 * value:.1f}%"


def _rates(parts: tuple[SourceAnalysis, ...], detailed: bool, language: str):
    grades = list(reversed(GRADES if detailed else GRADES[:-1]))
    if detailed or not any(p.sample.overall.counts for p in parts):
        grades += ["AJ", "FC"]
    grades = [
        grade
        for grade in grades
        if any(p.sample.overall.rate(grade) is not None for p in parts)
    ]
    if not grades:
        return None
    canvas = _Canvas(126 + 88 * len(grades), language)
    canvas.text(38, 51, canvas.caption("實際達成率", "Achievement rates"), 46)
    columns = (808, 1004) if len(parts) == 2 else (1004,)
    start, end = 182, columns[0] - 120
    canvas.draw.line((36, 100, _W - 36, 100), _RULE, width=3)
    for column, part in zip(columns, parts, strict=True):
        source = part.sample.provider
        canvas.text(column, 53, _NAMES[source], 35, _COLORS[source], "mm")
    for row, grade in enumerate(grades):
        y = 145 + row * 88
        canvas.text(36, y, grade, 39)
        for index, part in enumerate(parts):
            source = part.sample.provider
            rate = part.sample.overall.rate(grade)
            canvas.text(columns[index], y, _percent(rate), 39, _COLORS[source], "mm")
            if rate is None:
                continue
            h = 11 if len(parts) == 2 else 16
            y0 = y + (30 * index - 15 if len(parts) == 2 else 0)
            canvas.draw.rounded_rectangle((start, y0 - h, end, y0 + h), h, "#EAF0F5")
            if rate:
                w = max(2, round((end - start) * rate))
                canvas.draw.rounded_rectangle(
                    (start, y0 - h, start + w, y0 + h), min(h, w // 2), _COLORS[source]
                )
    return canvas.png()


def _series(parts, detailed):
    for part in parts:
        groups = part.model.points
        if not groups:
            continue
        if not detailed:
            low, high = (
                part.model.signals.get("rating_scope") or part.model.domain or (0, 30)
            )
            groups = [
                g
                for g in groups
                if low - 1e-8 <= g.cls / 10 <= high + 1e-8
                and max((g.average, *g.estimates.values())) >= 1_000_000
            ]
        if groups:
            yield part.sample.provider, sorted(groups, key=lambda g: g.cls)


def has_curves(result: AnalysisResult) -> bool:
    return any(len(part.model.points) >= 2 for part in result.parts)


def _scale(values):
    bottom, top = min(values), max(values)
    extent = max(top - bottom, 400)
    for step in (
        100,
        200,
        250,
        500,
        1000,
        2000,
        2500,
        5000,
        10000,
        20000,
        50000,
        100000,
        200000,
        250000,
    ):
        if step * 5 >= extent:
            break
    low = max(0, floor((bottom - 0.04 * extent) / step) * step)
    high = ceil((top + 0.04 * extent) / step) * step
    while high - low < step * 3:
        if high > 1_010_000 and low:
            low -= step
        else:
            high += step
    ticks = [v for v in range(low, high + 1, step) if v <= 1_010_000]
    return low, min(high, 1_010_000 + 0.25 * step), ticks


def _line(draw, start, end, color, dashed):
    if not dashed:
        draw.line((start, end), fill=color, width=7)
        return
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    length = hypot(dx, dy)
    segments = max(1, round(length / 28))
    for i in range(segments):
        a, b = i / segments, (i + 0.57) / segments
        draw.line((x + dx * a, y + dy * a, x + dx * b, y + dy * b), fill=color, width=7)


def _marker(draw, x, y, color, square=False, radius=7):
    shape = draw.rectangle if square else draw.ellipse
    shape((x - radius, y - radius, x + radius, y + radius), fill=color)


def _curve_data(result, series, detailed, canvas):
    # A short two-site chart compares published means and a shared P50 guide.
    # The complete view gives every site its own five estimated population bands.
    if len(series) == 2 and not detailed:
        means = [
            (_NAMES[name], name, {g.cls: g.average for g in groups})
            for name, groups in series
        ]
        common = set(means[0][2]).intersection(means[1][2])
        guide = {
            p.cls: p.reference["P50"]
            for p in result.paired
            if p.cls in common and "P50" in p.reference
        }
        if guide:
            means.append((canvas.caption("綜合 P50", "P50 guide"), "P50", guide))
        yield canvas.caption("分組平均分", "Group means"), means
        return
    for name, groups in series:
        lines = [
            (canvas.caption("均分", "Mean"), "mean", {g.cls: g.average for g in groups})
        ]
        for band in BANDS:
            curve = {g.cls: g.estimates[band] for g in groups if band in g.estimates}
            if curve:
                lines.append((band, band, curve))
        yield _NAMES[name], lines


def _curves(result: AnalysisResult, detailed: bool, language: str):
    series = list(_series(result.parts, detailed))
    height = 620
    count = len(series) if detailed else 1
    canvas = _Canvas(80 + height * count, language)
    panels = list(_curve_data(result, series, detailed, canvas))
    if not detailed:
        # Do not advertise lines whose entire population falls below SS.
        panels = [
            (title, [line for line in lines if max(line[2].values()) >= 1_000_000])
            for title, lines in panels
        ]
    points = [
        (k, v) for _, lines in panels for _, _, data in lines for k, v in data.items()
    ]
    if not detailed:
        points = [(k, value) for k, value in points if value >= 1_000_000]
    if not points:
        return None
    lo, hi = min(k for k, _ in points), max(k for k, _ in points)
    if hi == lo:
        return None
    if detailed:
        lower, upper, ticks = _scale([value for _, value in points])
    else:
        lower, upper = 1_000_000, 1_010_000
        ticks = list(range(lower, upper + 1, 2000))

    def x(cls):
        return _LEFT + round((cls - lo) * (_RIGHT - _LEFT) / (hi - lo))

    for idx, (title, lines) in enumerate(panels):
        top = 130 + idx * height
        bottom = top + 400
        canvas.text(40, top - 75, title, 42)
        key_start = 254 if len(lines) >= 5 else 334
        stride = (_W - key_start - 30) / len(lines)
        for col, (label, key, _) in enumerate(lines):
            center = key_start + stride * (col + 0.5)
            start = center - (56 if len(lines) >= 5 else 82)
            if key == "mean" and len(lines) >= 5:
                start -= 13
            color = _COLORS[key]
            _line(
                canvas.draw,
                (start, top - 74),
                (start + 32, top - 74),
                color,
                key == "P50",
            )
            if key in ("lib", "rec"):
                _marker(canvas.draw, start + 16, top - 74, color, key == "rec", 9)
            canvas.text(start + 43, top - 75, label, 32, color)
        canvas.draw.line((40, top - 25, _W - 40, top - 25), _RULE, width=2)

        def y(value, origin=bottom):
            return origin - round((value - lower) / (upper - lower) * 400)

        for tick in ticks:
            yt = y(tick)
            canvas.text(_LEFT - 24, yt, f"{tick:,}", 33, _MUTED, "rm", bold=False)
            canvas.draw.line((_LEFT, yt, _RIGHT, yt), _RULE, width=2)
        pitch = max(1, ceil((hi - lo) / 7))
        marks = list(range(lo, hi, pitch))
        if len(marks) > 1 and (x(hi) - x(marks[-1])) < 90:
            marks.pop()
        marks.append(hi)
        for cls in marks:
            canvas.text(
                x(cls), bottom + 40, f"{cls / 10:.1f}", 34, _MUTED, "mm", bold=False
            )
            canvas.draw.line((x(cls), top, x(cls), bottom), "#EAF0F6", width=2)
        order = lines if len(series) == 2 and not detailed else reversed(lines)
        for _, key, values in order:
            color = _COLORS[key]
            visible = {c: v for c, v in values.items() if lower <= v <= upper}
            for cls, value in visible.items():
                start = x(cls), y(value)
                # Never draw an inferred segment across a missing Rating class.
                if cls + 1 in visible:
                    end = x(cls + 1), y(visible[cls + 1])
                    _line(canvas.draw, start, end, color, key == "P50")
                _marker(
                    canvas.draw,
                    *start,
                    color,
                    key == "rec",
                    7 if key in ("lib", "rec", "mean") else 5,
                )
    footer = canvas.caption("橫軸  Rating 分組", "Rating group")
    if any(key in BANDS for _, lines in panels for _, key, _ in lines):
        footer += canvas.caption(
            "    ·    P 值為群體區間均分推估",
            "    ·    P lines estimate population band means",
        )
    canvas.text(_W / 2, canvas.image.height - 45, footer, 32, _MUTED, "mm", bold=False)
    return canvas.png()


def render_analysis(
    result: AnalysisResult,
    *,
    detailed: bool = False,
    language: str = "chinese",
    kind: Plot = "auto",
) -> bytes | None:
    """Return a PNG, or None if the selected chart lacks usable values."""
    if kind not in ("auto", "rates", "curves"):
        raise ValueError("unknown_plot")
    if not result.parts:
        return None
    if kind != "rates" and has_curves(result):
        curves = _curves(result, detailed, language)
        if curves is not None:
            return curves
    return None if kind == "curves" else _rates(result.parts, detailed, language)
