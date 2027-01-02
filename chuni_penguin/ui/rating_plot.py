"""English captions for the Rating Bot's two 1600 x 880 chart layouts."""

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from chuni_penguin.constants import ASSETS_DIR

# Both layouts use these six line samples. The longer SSS+ key shifts them.
_COLORS = (
    (25, 25, 25),
    (217, 170, 0),
    (0, 140, 131),
    (150, 97, 240),
    (81, 130, 239),
    (249, 216, 195),
)


def localize_plot(image: bytes, language: str) -> bytes:
    if language != "english":
        return image
    try:
        plot = Image.open(BytesIO(image), formats=("PNG",))
        if plot.size != (1600, 880) or plot.mode not in {"RGB", "RGBA"}:
            return image
        samples = tuple(
            plot.getpixel((x, y))[:3] for y in (803, 840) for x in (515, 760, 1015)
        )
    except OSError:
        return image
    if samples != _COLORS:
        return image

    dashed = plot.getpixel((735, 803))[:3] == _COLORS[1]
    labels = (
        "Observed mean",
        "Formula (SSS+ dashed)" if dashed else "Rating formula",
        "P30 Familiar (est.)",
        "P5 High (est.)",
        "P10 Strong (est.)",
        "P70 New / hard (est.)",
    )
    font = ImageFont.truetype(ASSETS_DIR / "fonts" / "Inter_28pt-Bold.ttf", 42)
    draw = ImageDraw.Draw(plot)
    draw.rectangle((0, 723, 1599, 879), fill="white")
    draw.text((876, 745), "Rating (BEST average)", "#344657", font, anchor="mm")
    for i, label in enumerate(labels):
        x = (45, 496, 1080)[i % 3]
        y = 797 + 53 * (i // 3)
        draw.line((x, y, x + 55, y), fill=_COLORS[i], width=11)
        draw.text((x + 73, y), label, "#152D40", font, anchor="lm")
    buffer = BytesIO()
    plot.save(buffer, format="PNG")
    return buffer.getvalue()
