"""Source-snapshot Best 50 cards shared by the slash command and account panel."""

import itertools
from io import BytesIO
from math import ceil

import discord

from chuni_penguin.calculation import calculate_rating
from chuni_penguin.renderers.imported_b50 import RatedPlay, render_imported_b50
from chuni_penguin.utils.chunithm_i18n import ui_text


def _best_plays(payload) -> list[RatedPlay]:
    ranked = sorted(
        (
            (calculate_rating(row["score"], row["source_const"]), row)
            for row in payload["records"]
            if row.get("source_const") is not None
        ),
        key=lambda pair: pair[0],
        reverse=True,
    )[:50]
    return [
        RatedPlay(
            " ".join(row["title"].split()),
            row["diff"],
            row["source_const"],
            row["score"],
            rating,
        )
        for rating, row in ranked
    ]


def imported_b50_file(payload, synced_at: str | None) -> discord.File | None:
    plays = _best_plays(payload)
    if not plays:
        return None
    rating = payload.get("rating")
    summary = " · ".join(
        part
        for part in (
            f"Rating {rating}" if rating is not None else "",
            synced_at[:10] if synced_at else "",
        )
        if part
    )
    lines = [f"Best 50 · {summary}" if summary else "Best 50"]
    for rank, play in enumerate(plays, start=1):
        name = play.title if len(play.title) <= 150 else play.title[:149] + "…"
        line = f"{rank}. {name} · {play.difficulty} · {play.score:,} · Rating {play.rating:.2f}"
        if len(("\n".join([*lines, line])).encode("utf-16-le")) > 2048:
            break
        lines.append(line)
    return discord.File(
        BytesIO(render_imported_b50(plays, summary)),
        filename="best50.png",
        description="\n".join(lines),
    )


def imported_b50_pages(
    ctx, payload, source: str, synced_at: str | None, *, direct: bool = False
) -> list[discord.Embed]:
    """Rank matched imports with an available chart constant."""
    ranked = _best_plays(payload)
    source_rating = payload.get("rating")
    summary = f"Rating {source_rating}\n\n" if source_rating is not None else ""
    pages = []
    for i, batch in enumerate(itertools.batched(ranked, 5, strict=False)):
        lines = []
        for rank, play in enumerate(batch, start=i * 5 + 1):
            title = play.title
            title = title if len(title) <= 150 else title[:149] + "…"
            title = discord.utils.escape_markdown(
                discord.utils.escape_mentions(title), ignore_links=False
            )
            lines.append(
                f"**{rank}. {title}**\n{play.difficulty} · {play.score:,} · Rating {play.rating:.2f}"
            )
        page = discord.Embed(
            title="Best 50",
            description=(summary if not direct or i == 0 else "") + "\n\n".join(lines),
            color=0x57B9CF,
        )
        footer = [synced_at] if synced_at else []
        if not direct and len(ranked) > 5:
            footer.append(ui_text(ctx, "第 {0}/{1} 頁", i + 1, ceil(len(ranked) / 5)))
        if footer:
            page.set_footer(text=" · ".join(footer))
        pages.append(page)
    return pages
