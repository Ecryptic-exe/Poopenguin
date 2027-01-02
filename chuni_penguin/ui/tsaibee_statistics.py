"""Player counts, BEST30 cohorts and the Rating Bot plot for one chart."""

import asyncio

import discord

from chuni_penguin.logging import logger
from chuni_penguin.services.distribution_source import DistributionUnavailable
from chuni_penguin.services.tsaibee_statistics import (
    RANKS,
    StatisticsUnavailable,
    chart_statistics,
    statistics_for,
)
from chuni_penguin.types import Difficulty
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

from .rating_chart import rating_summary
from .rating_plot import localize_plot


def _counts(row):
    return "\n".join(
        f"**{rank}** ▸ {value:,} ({value / row.players:.1%})"
        for rank, value in zip(RANKS, row.counts, strict=True)
    )


async def _available(request):
    try:
        return await request
    except (DistributionUnavailable, StatisticsUnavailable):
        return None
    except Exception as error:  # noqa: BLE001 - keep the other independent result
        await logger.awarning(
            "Distribution data unavailable",
            tag="distribution_error",
            error_type=type(error).__name__,
        )
        return None


async def statistics_embeds(ctx, song, chart, *, fallback=True):
    embed = discord.Embed(
        title=song.title[:256], color=Difficulty(chart.difficulty).color()
    )
    result = await _available(chart_statistics(statistics_for(ctx.bot), chart))
    if result is None:
        if not fallback:
            return []
        embed.description = ui_text(ctx, "暫無成績分佈。")
        return [[embed]]
    row = result.overall
    embed.add_field(
        name=ui_text(ctx, "玩家人數／平均分"),
        value=f"**{row.players:,}** / **{row.average:,}**",
        inline=False,
    )
    embed.add_field(
        name=ui_text(ctx, "達成人數／比例"), value=_counts(row), inline=False
    )
    embed.add_field(
        name="AJ / FC",
        value=f"{row.aj:,} ({row.aj / row.players:.1%}) / {row.fc:,} ({row.fc / row.players:.1%})",
        inline=False,
    )
    embed.set_footer(text=result.source.observed_at[:10])
    pages = [[embed]]
    for offset in range(0, len(result.bands), 6):
        cohort = discord.Embed(title=song.title[:256], color=embed.color)
        for band in result.bands[offset : offset + 6]:
            if not band.players:
                continue
            cohort.add_field(
                name=ui_text(
                    ctx,
                    "BEST30 {0:.1f} · {1:,} 人 · 平均 {2:,}",
                    band.best30,
                    band.players,
                    band.average,
                ),
                value=_counts(band),
                inline=False,
            )
        if result.band_source is not None:
            cohort.set_footer(text=result.band_source.observed_at[:10])
        if cohort.fields:
            pages.append([cohort])
    return pages


def _combine(ctx, song, chart, pages, model):
    if not model or not model[1]:
        if not pages:
            pages = [
                [
                    discord.Embed(
                        title=song.title[:256],
                        description=ui_text(ctx, "暫無成績分佈。"),
                    )
                ]
            ]
        return pages, None

    origin, image = model
    if pages:
        embed = pages[0][0]
        # Keep the count sample's date beside its own denominator.
        sample = embed.fields[0]
        embed.set_field_at(
            0,
            name=f"{sample.name} · {embed.footer.text}",
            value=sample.value,
            inline=False,
        )
    else:
        embed = discord.Embed(title=song.title[:256])
        pages = [[embed]]

    summary = rating_summary(ctx, origin)
    label = ui_text(ctx, "群體推估")
    constant = origin.get("constant")
    if constant is not None and str(constant) != str(chart.const):
        name = t(get_chunithm_language(ctx), "Model constant", "推估定數")
        label += f" · {name} {constant}"
    if summary:
        embed.add_field(name=label, value=summary, inline=False)
    else:
        embed.description = label
    population = ui_text(ctx, "{0:,} 位玩家", origin["players"])
    caption = t(get_chunithm_language(ctx), "Plot sample", "圖表樣本")
    embed.set_footer(text=f"{caption} · {population} · {origin['observed_at'][:10]}")
    embed.set_image(url="attachment://score-distribution.png")
    return pages, image


async def distribution_embeds(ctx, song, chart, *, detailed, preview=None):
    """Return independent cohort counts and a selected plot on the same card."""
    service = getattr(ctx.bot, "phase1_charts", None)
    if service is None or chart.difficulty == "WE":
        return await statistics_embeds(ctx, song, chart), None

    async def localized_plot():
        origin, image = await service.analysis(chart, detailed=detailed)
        language = get_chunithm_language(ctx)
        return origin, await asyncio.to_thread(localize_plot, image, language)

    async with asyncio.TaskGroup() as group:
        counts = group.create_task(statistics_embeds(ctx, song, chart, fallback=False))
        plot = group.create_task(_available(localized_plot()))
        if preview is not None:
            done, pending = await asyncio.wait(
                (counts, plot), return_when=asyncio.FIRST_COMPLETED
            )
            if pending and next(iter(done)).result():
                _, pending = await asyncio.wait(pending, timeout=0.6)
                if pending:
                    await preview(
                        *_combine(
                            ctx,
                            song,
                            chart,
                            counts.result() if counts.done() else [],
                            plot.result() if plot.done() else None,
                        )
                    )
    return _combine(ctx, song, chart, counts.result(), plot.result())
