"""Observed cumulative rates for a single chart, without model estimates."""

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from chuni_penguin.constants import ASSETS_DIR
from chuni_penguin.services.tsaibee_statistics import (
    RANKS,
    ChartStatistics,
    SongStatistics,
)

_WIDTH = 960
_PAD = 30
_INK = "#102F43"
_MUTED = "#516B7B"
_ACCENT = "#007D77"
_FONT = ASSETS_DIR / "fonts" / "Inter_28pt-Bold.ttf"


def _percent(rate: float, digits: int) -> str:
    value = round(rate * 100, digits)
    if rate and not value:
        return f"<{10**-digits}%"
    if rate < 1 and value == 100:
        return f">{100 - 10**-digits}%"
    return f"{value:.{digits}f}%"


def _heatmap(
    draw: ImageDraw.ImageDraw, bands: tuple[SongStatistics, ...], top: int
) -> None:
    heading = ImageFont.truetype(_FONT, 33)
    font = ImageFont.truetype(_FONT, 34)
    first = 300
    step = 115
    draw.line((_PAD, top, _WIDTH - _PAD, top), fill="#D6E3E9", width=3)
    y = top + 43
    draw.text((93, y), "BEST30", _INK, heading, anchor="mm")
    draw.text((194, y), "n", _MUTED, heading, anchor="mm")
    for i, rank in enumerate(reversed(RANKS)):
        draw.text((first + i * step, y), rank, _INK, heading, anchor="mm")

    for band in bands:
        y += 54
        draw.text((93, y), f"{band.best30:.1f}", _INK, font, anchor="mm")
        if not band.players:
            continue
        draw.text((194, y), str(band.players), _MUTED, heading, anchor="mm")
        for i, count in enumerate(reversed(band.counts)):
            x = first + i * step
            rate = count / band.players
            color = (
                round(236 - 236 * rate),
                round(246 - 162 * rate),
                round(248 - 164 * rate),
            )
            draw.rounded_rectangle((x - 55, y - 25, x + 55, y + 25), 7, fill=color)
            draw.text(
                (x, y),
                _percent(rate, 0),
                "white" if rate >= 0.72 else "#02070A",
                font,
                anchor="mm",
            )


def render_rates(stats: ChartStatistics, *, detailed: bool) -> bytes:
    """Render SS through MAX, adding S and observed BEST30 cohorts in detail."""
    ranks = len(RANKS) if detailed else len(RANKS) - 1
    bands = stats.bands if detailed and any(b.players for b in stats.bands) else ()
    row_height = 68 if bands else 94
    top = 40 + ranks * row_height
    height = top + (100 + 54 * len(bands) if bands else 0)
    image = Image.new("RGB", (_WIDTH, height), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(_FONT, 44)
    left, right = 178, 728
    for i, index in enumerate(reversed(range(ranks))):
        y = 20 + i * row_height + row_height // 2
        draw.text((_PAD, y), RANKS[index], _INK, font, anchor="lm")
        rate = stats.overall.counts[index] / stats.overall.players
        draw.rounded_rectangle((left, y - 13, right, y + 13), 13, fill="#E1EBEF")
        if rate:
            length = max(1, round((right - left) * rate))
            draw.rounded_rectangle(
                (left, y - 13, left + length, y + 13),
                min(13, length // 2),
                fill=_ACCENT,
            )
        draw.text((_WIDTH - _PAD, y), _percent(rate, 1), _INK, font, anchor="rm")
    if bands:
        _heatmap(draw, bands, top)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
