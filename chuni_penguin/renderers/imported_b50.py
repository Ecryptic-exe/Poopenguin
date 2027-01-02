"""A Best 50 image for imported scores without NET profiles or online jackets."""

from decimal import Decimal
from io import BytesIO
from typing import NamedTuple

from PIL import Image, ImageDraw, ImageFont

from chuni_penguin.constants import ASSETS_DIR
from chuni_penguin.types import Difficulty


class RatedPlay(NamedTuple):
    title: str
    difficulty: str
    constant: float
    score: int
    rating: Decimal


def _fit(title: str, font: ImageFont.FreeTypeFont, width: int) -> str:
    if font.getlength(title) <= width:
        return title
    low, high = 0, len(title)
    while low + 1 < high:
        mid = (low + high) // 2
        if font.getlength(title[:mid] + "…") <= width:
            low = mid
        else:
            high = mid
    return title[:low].rstrip() + "…"


def render_imported_b50(plays: list[RatedPlay], summary: str) -> bytes:
    columns = 1 if len(plays) <= 12 else 2
    rows = (len(plays) + columns - 1) // columns
    width, header, height = 960, 113, 152
    fonts = ASSETS_DIR / "fonts"
    bold = fonts / "Inter_28pt-Bold.ttf"
    heading = ImageFont.truetype(bold, 56)
    title = ImageFont.truetype(fonts / "NotoSansJP-Bold.ttf", 43)
    number = ImageFont.truetype(bold, 43)
    small = ImageFont.truetype(bold, 36)
    ink = "#122E42"
    muted = "#49677A"
    image = Image.new("RGB", (width * columns, header + height * rows), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, image.width, header - 1), fill=ink)
    draw.text((30, header // 2), "Best 50", "white", heading, anchor="lm")
    if summary:
        draw.text(
            (image.width - 30, header // 2), summary, "#98EADD", small, anchor="rm"
        )
    for index, play in enumerate(plays):
        col, row = divmod(index, rows)
        x, y = col * width, header + row * height
        if row % 2:
            draw.rectangle((x, y, x + width - 1, y + height - 1), fill="#F0F6FA")
        color = f"#{Difficulty(play.difficulty).color():06x}"
        draw.rounded_rectangle((x + 92, y + 24, x + 101, y + 128), radius=4, fill=color)
        draw.text((x + 47, y + 76), f"{index + 1:02}", muted, number, anchor="mm")
        draw.text(
            (x + 127, y + 43),
            _fit(play.title, title, width - 157),
            ink,
            title,
            anchor="lm",
        )
        draw.text(
            (x + 127, y + 106),
            f"{play.difficulty}  {play.constant:.1f}",
            muted,
            small,
            anchor="lm",
        )
        draw.text((x + 605, y + 106), f"{play.score:,}", ink, number, anchor="rm")
        draw.text(
            (x + width - 30, y + 106),
            f"Rating  {play.rating:.2f}",
            "#006D68",
            small,
            anchor="rm",
        )
    if columns == 2:
        draw.line((width, header, width, image.height), fill="#D4E3EB", width=3)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
