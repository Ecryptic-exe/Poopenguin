# ruff: noqa: RUF001
"""Shared Discord content for public chart statistics and grouped estimates."""

import asyncio
from dataclasses import dataclass, replace

import discord

from chuni_penguin.services.analysis_data import GRADES, AnalysisResult, SourceAnalysis

from .analysis_groups import group_pages
from .analysis_plot import render_analysis

_NAMES = {"lib": "Chunilib", "rec": "Chunirec"}
_LEVELS = {
    "BAS": "BASIC",
    "ADV": "ADVANCED",
    "EXP": "EXPERT",
    "MAS": "MASTER",
    "ULT": "ULTIMA",
}
_GRADES = (*GRADES, "AJ", "FC")


@dataclass(slots=True)
class AnalysisCard:
    pages: list[list[discord.Embed]]
    image: bytes | None
    filename: str
    sections: tuple[str, ...]


def _limits(part: SourceAnalysis, local, *, en: bool) -> list[str]:
    sample, model = part.sample, part.model
    issues = sample.issues
    notes = []
    if "stale" in issues:
        notes.append("Cached data" if en else "沿用舊快照")
    if "mismatched_rank_groups" in issues:
        notes.append(
            "Exclusive grade counts exceed the overall totals"
            if en
            else "分組互斥級距人數超過總表，資料矛盾"
        )
    missing = [i.split(":")[1] for i in issues if i.startswith("missing_byr:")]
    if missing:
        labels = ", ".join(f"{int(k) / 10:.1f}" for k in missing[:3] if k.isdecimal())
        if len(missing) > 3:
            labels += "…"
        notes.append(
            f"Missing player counts at {labels}" if en else f"{labels} 組缺人數"
        )
    if "band_source_mismatch" in issues or "invalid_bands" in issues:
        notes.append("Inconsistent group data" if en else "分組資料不一致")
    elif not sample.bands:
        notes.append("No group data" if en else "缺分組資料")
    elif any(row.average is None for row in sample.bands):
        notes.append("Some group means missing" if en else "缺部分均分")

    value = sample.constant
    if value is not None and local is not None and value != local:
        uncertain = (
            (" (unverified)" if en else "（未確認）")
            if not sample.constant_verified
            else ""
        )
        notes.append(
            f"Source constant {value}{uncertain} differs from local {local}"
            if en
            else f"定數不符，來源 {value}{uncertain}，採本機 {local}"
        )
    elif "constant_mismatch" in issues or model.reason == "constant_conflict":
        notes.append("Constant mismatch" if en else "來源與本機定數不符")
    elif value is not None and not sample.constant_verified:
        notes.append(f"Unverified constant {value}" if en else f"定數 {value} 未確認")
    elif value is None:
        notes.append("Source constant unavailable" if en else "缺來源定數")

    if sample.model_blocked:
        notes.append("Estimates unavailable" if en else "不提供推估")
    elif model.reason in ("missing_constant", "unsupported_constant"):
        notes.append("No usable local constant" if en else "缺可用的本機定數")
    elif model.reason == "mean_outside_grade_count_bounds":
        notes.append("Mean conflicts with grade counts" if en else "均分與級距人數矛盾")
    elif model.reason == "missing_counts":
        notes.append("Grade counts unavailable" if en else "缺級距人數")
    elif model.reason == "model_unavailable":
        notes.append("Model unavailable" if en else "暫時無法推估")
    elif model.reason in ("below_minimum_players", "insufficient_data"):
        notes.append(
            f"Insufficient data for 3 consecutive groups of {model.minimum}+ players"
            if en
            else f"樣本不足，須連續 3 組各至少 {model.minimum} 人"
        )
    return notes


def _summary(part: SourceAnalysis, language: str) -> str:
    en = language == "english"
    sample = part.sample
    avg = sample.overall.average
    mean = f"{avg:,.0f}" if avg is not None else ("unavailable" if en else "未提供")
    lines = [f"Overall mean {mean}" if en else f"整體均分 {mean}"]
    if part.model.reason == "constant_conflict":
        lines.append(
            "A constant mismatch prevents a reliable Rating comparison."
            if en
            else "定數有差異，暫不判定吃分及持續趨勢。"
        )
    elif not sample.model_blocked and part.model.signals.get("compact_lines"):
        from .rating_chart import rating_summary

        summary = rating_summary(language, {"numeric_summary": part.model.signals})
        # Keep repeated negative findings together on a narrow card. Never collapse
        # a range, positive signal, or a source limitation into a negative finding.
        if en:
            summary = summary.replace(
                "Player spread · no sustained signal · Specialization · no sustained signal",
                "Player spread and specialization · no sustained signal",
            ).replace(" · Specialization · ", "\nSpecialization · ")
        else:
            summary = (
                summary.replace(
                    "個人差：未達持續門檻；相對特化：未達持續門檻",
                    "個人差與相對特化未達持續門檻",
                )
                .replace(
                    "個人差：資料不足；相對特化：資料不足", "個人差與相對特化資料不足"
                )
                .replace("；", "\n")
                .replace("：", " · ")
            )
        lines.append(summary)
    elif part.model.points:
        lines.append("Group estimates only" if en else "僅提供分組推估分")
    elif not sample.model_blocked:
        lines.append("Estimates unavailable" if en else "無可用推估")
    return "\n".join(lines)


def _rates(part: SourceAnalysis) -> str:
    row = part.sample.overall
    counts = row.counts if row.counts is not None else (None,) * len(GRADES)
    lines = []
    for grade, n in zip(_GRADES, (*counts, row.aj, row.fc), strict=True):
        value = "—" if n is None else f"{row.rate(grade):.2%}  ({n:,})"
        lines.append(f"**{grade}**  {value}")
    return "\n".join(lines)


def _status(result: AnalysisResult, *, pending: bool, en: bool) -> list[str]:
    reasons = {
        "missing": "No data" if en else "沒有資料",
        "conflict": "Chart identity mismatch" if en else "譜面對應不符",
        "invalid": "Invalid data" if en else "資料異常",
        "timeout": "Timed out" if en else "讀取逾時",
    }
    present = {p.sample.provider for p in result.parts}
    lines = []
    for key, name in _NAMES.items():
        if result.mode not in ("mixed", key) or key in present:
            continue
        if pending and key not in result.unavailable:
            message = "Loading…" if en else "讀取中…"
        else:
            message = reasons.get(
                result.unavailable.get(key), "Unavailable" if en else "暫無資料"
            )
        lines.append(f"{name} · {message}")
    return lines


async def build_analysis_card(
    result: AnalysisResult,
    chart,
    *,
    language="chinese",
    detailed=False,
    section="summary",
    pending=False,
) -> AnalysisCard:
    """Keep the same chart and source selection for the text and attachment."""
    en = language == "english"
    level = _LEVELS.get(chart.difficulty, chart.difficulty)
    suffix = f" · {level}"
    title = chart.song.title[: 256 - len(suffix)] + suffix
    filename = f"rating_{chart.song_id}_{level}.png"
    if result.mode != "mixed":
        parts = tuple(p for p in result.parts if p.sample.provider == result.mode)
        result = replace(result, parts=parts, paired=())
    parts = result.parts
    sections = ["summary"]
    if any(p.sample.overall.rate(k) is not None for p in parts for k in _GRADES):
        sections.append("rates")
    if any(p.sample.bands for p in parts):
        sections.append("groups")
    if any(p.model.points for p in parts):
        sections.append("estimates")
    if section not in sections:
        section = "summary"

    notices = _status(result, pending=pending, en=en)
    for part in parts:
        notes = _limits(part, getattr(chart, "const", None), en=en)
        if notes:
            notices.append(f"{_NAMES[part.sample.provider]} · " + " · ".join(notes))

    image = None
    if section in ("groups", "estimates"):
        pages = group_pages(result, title, language=language, section=section)
    else:
        rates = section == "rates"
        embed = discord.Embed(title=title)
        pages = [[embed]]
        if rates:
            embed.description = (
                "Cumulative achievement rates · FC includes AJ · — unavailable"
                if en
                else "達成率按達到該級以上計算，FC 含 AJ。— 表示未提供。"
            )
        for part in parts:
            sample = part.sample
            name = _NAMES[sample.provider]
            date = sample.observed_at[:10]
            embed.add_field(
                name=f"{name} · n={sample.overall.players:,} · {date}",
                value=(_rates(part) if rates else _summary(part, language))[:1024],
                inline=rates,
            )
        if parts:
            try:
                image = await asyncio.to_thread(
                    render_analysis,
                    result,
                    detailed=detailed,
                    language=language,
                    kind="rates" if rates else "auto",
                )
            except Exception:  # noqa: BLE001 - the tables remain usable without a PNG.
                image = None
            if image:
                embed.set_image(url=f"attachment://{filename}")
            else:
                image = None
                notices.append("Plot unavailable" if en else "圖表暫時無法顯示")

    if notices:
        for page in pages:
            embed = page[0]
            note = "\n".join(notices)
            if embed.fields:
                embed.add_field(
                    name="Notes" if en else "資料說明", value=note, inline=False
                )
            else:
                embed.description = note
    return AnalysisCard(pages, image, filename, tuple(sections))
