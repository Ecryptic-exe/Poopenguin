# ruff: noqa: RUF001
"""Side-by-side observations and population-band estimates by Rating group."""

from itertools import batched

import discord

from chuni_penguin.services.analysis_data import (
    BANDS,
    AnalysisResult,
    ModelPoint,
    Sample,
)

_NAMES = {"lib": "Chunilib", "rec": "Chunirec"}


def _score(value: float | None) -> str:
    return "—" if value is None else f"{value:,.0f}"


def _observed(row: Sample, *, english: bool) -> str:
    rate = row.rate("SSS")
    ratio = "—" if rate is None else f"{rate:.2%}"
    mean = "Mean" if english else "均分"
    grade = "SSS or higher" if english else "SSS 以上"
    return f"{mean} {_score(row.average)} · {grade} {ratio}"


def _estimates(values: dict[str, float]) -> str:
    return " · ".join(f"{band} {_score(values.get(band))}" for band in BANDS)


def group_pages(
    result: AnalysisResult, title: str, *, language: str, section: str
) -> list[list[discord.Embed]]:
    """Keep both sources for one Rating together, even at page boundaries."""
    english = language == "english"
    estimated = section == "estimates"
    rows: dict[int, dict[str, Sample | ModelPoint]] = {}
    for part in result.parts:
        provider = part.sample.provider
        if result.mode not in ("mixed", provider):
            continue
        data = part.model.points if estimated else part.sample.bands
        for row in data:
            if row.cls is not None:
                rows.setdefault(row.cls, {})[provider] = row

    references = {
        pair.cls: pair.reference
        for pair in result.paired
        if result.mode == "mixed" and pair.reference
    }
    if estimated:
        intro = (
            "**Estimated scores** · Grade counts and group means give estimates "
            "for score bands ranked from highest to lowest. P50 covers 40–60%."
            if english
            else "**推估分** · 依級距人數與組內均分推估，按分數由高至低分段。"
            "P50 是第 40%～60% 這群人的平均分。"
        )
    else:
        intro = (
            "**Rating groups** · Published means and SSS or higher rates."
            if english
            else "**實力分組** · 各站公布的組內均分與 SSS 以上達成率。"
        )
    intro += "  — = unavailable" if english else "  — 表示缺資料"

    batches = list(batched(sorted(rows, reverse=True), 4, strict=False))
    if not batches:
        message = "No group data available." if english else "目前沒有可用的分組資料。"
        return [[discord.Embed(title=title, description=message)]]

    pages = []
    for classes in batches:
        embed = discord.Embed(title=title, description=intro)
        has_reference = False
        for cls in classes:
            lines = []
            for provider, name in _NAMES.items():
                row = rows[cls].get(provider)
                if row is None:
                    continue
                values = (
                    _estimates(row.estimates)
                    if isinstance(row, ModelPoint)
                    else _observed(row, english=english)
                )
                lines.append(f"**{name}** n={row.players:,} · {values}")
            if estimated and cls in references and len(rows[cls]) == 2:
                has_reference = True
                label = "Balanced reference" if english else "平衡參考"
                lines.append(f"**{label}** · {_estimates(references[cls])}")
            embed.add_field(
                name=f"Rating {cls / 10:.1f}", value="\n".join(lines), inline=False
            )
        if has_reference:
            embed.description += (
                "\nThe reference weights each source by n/(n+100). Players may overlap."
                if english
                else "\n平衡參考按各站 n/(n+100) 加權，兩站玩家可能重疊。"
            )
        dates = " · ".join(
            f"{_NAMES[p.sample.provider]} {(p.sample.band_date or p.sample.observed_at)[:10]}"
            for p in result.parts
            if p.sample.bands
        )
        if dates:
            embed.set_footer(text=dates)
        pages.append([embed])
    return pages
