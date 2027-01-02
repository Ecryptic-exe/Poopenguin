# ruff: noqa: RUF001 - Traditional Chinese UI punctuation
import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from io import BytesIO
from typing import TYPE_CHECKING, Literal, cast, override
from urllib.parse import quote

import discord
import httpx
from discord.ext import commands
from discord.utils import escape_markdown, format_dt

from chuni_penguin.adapters.errors import (
    AuthenticationError,
    ChartNotFound,
    MaintenanceError,
    NetworkError,
    SongNotFound,
)
from chuni_penguin.calculation import calculate_rating
from chuni_penguin.database import Chart, Song
from chuni_penguin.logging import logger
from chuni_penguin.services.analysis_data import AnalysisResult, Mode
from chuni_penguin.services.chart_analysis import analyze_chart
from chuni_penguin.services.chart_locator import locate_chart
from chuni_penguin.services.song_details import (
    MissingScoreSnapshot,
    NetworkChoice,
    SongDetailsData,
)
from chuni_penguin.services.song_discovery import search_key
from chuni_penguin.services.song_id import explicit_song_id
from chuni_penguin.types import Difficulty, LeaderboardEntry
from chuni_penguin.utils import yt_search_link
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

from ._base import MessageKwargs, PenguinView
from ._embed_pages import embed_pages as _embed_pages
from .components.chart_card_embed import ChartCardEmbed
from .components.score_card_embed import ScoreCardEmbed
from .custom_justice import add_custom_justice_fields
from .processing import processing_embed, run_with_processing
from .song_info import SongInfoEmbed
from .song_labels import availability_label

if TYPE_CHECKING:
    from chuni_penguin.context import PenguinContext

Tab = Literal[
    "overview",
    "chart",
    "scores",
    "leaderboard",
    "rating",
    "rating_model",
    "reviews",
    "view",
    "jacket",
    "links",
    "rating_table",
    "borders",
]
TABS: tuple[tuple[Tab, str], ...] = (
    ("view", "視譜"),
    ("scores", "分數"),
    ("reviews", "玩家評價"),
    ("overview", "歌曲資訊"),
    ("rating", "成績分佈"),
    ("rating_model", "群體推估"),
    ("borders", "容錯／失分"),
    ("chart", "音符明細"),
    ("leaderboard", "排行榜"),
    ("jacket", "曲繪"),
    ("links", "相關連結"),
    ("rating_table", "Rating 試算"),
)
COMMON_TABS = ()


@dataclass(frozen=True)
class SongDetailsState:
    song_index: int = 0
    tab: Tab = "overview"
    difficulty: str = "MAS"
    network: NetworkChoice = "default"
    page: int = 0
    mirror: bool = False
    review_group: str = "overall"
    custom_justice: int | None = None
    other_artists: tuple[str, ...] = ()
    analysis_source: Mode = "mixed"
    analysis_section: str = "summary"


@dataclass
class SongDetailsPage:
    state: SongDetailsState
    charts: Sequence[Chart]
    pages: list[list[discord.Embed]]
    image: bytes | None = None
    filename: str = "chart.jpg"
    review_summary: dict | None = None
    retryable: bool = False
    sections: tuple[str, ...] = ("summary",)
    analysis: AnalysisResult | None = None
    can_mirror: bool = False


def _stale_score_notice(ctx) -> str:
    return t(
        get_chunithm_language(ctx),
        "This score card is out of date. Use /score to check NET.",
        "這張成績卡已失效，請用 /score 查詢 NET 成績。",
    )


def _value(value: object, ctx=None) -> str:
    return ui_text(ctx, "未知") if value is None else str(value)


class SongTabButton(discord.ui.Button["SongDetailsView"]):
    def __init__(self, tab: Tab, label: str, *, row: int, selected: bool):
        super().__init__(
            label=label,
            custom_id=f"song_details:tab:{tab}",
            row=row,
            style=discord.ButtonStyle.primary
            if selected
            else discord.ButtonStyle.secondary,
        )
        self.tab = tab

    @override
    async def callback(self, interaction: discord.Interaction):
        assert self.view is not None
        await self.view.transition(interaction, tab=self.tab, page=0)


class AnalysisSourceSelect(discord.ui.Select["SongDetailsView"]):
    def __init__(self, language, selected):
        super().__init__(
            custom_id="song_details:analysis_source",
            placeholder=t(language, "Analysis source", "分析來源"),
            row=3,
            options=[
                discord.SelectOption(
                    label=label, value=value, default=value == selected
                )
                for value, label in (
                    ("mixed", t(language, "Both sources", "兩站比較")),
                    ("lib", "Chunilib"),
                    ("rec", "Chunirec"),
                )
            ],
        )

    async def callback(self, interaction):
        await self.view.transition(interaction, analysis_source=self.values[0], page=0)


class AnalysisSectionButton(discord.ui.Button["SongDetailsView"]):
    def __init__(self, section, label, selected):
        super().__init__(
            custom_id=f"song_details:section:{section}",
            label=label,
            row=4,
            style=discord.ButtonStyle.primary
            if selected
            else discord.ButtonStyle.secondary,
        )
        self.section = section

    async def callback(self, interaction):
        active = self.view.state.analysis_section == self.section
        await self.view.transition(
            interaction, analysis_section="summary" if active else self.section, page=0
        )


class SongDifficultySelect(discord.ui.Select["SongDetailsView"]):
    def __init__(
        self,
        charts: Sequence[Chart],
        selected: str,
        *,
        songs=(),
        variant_charts=(),
        song_index=0,
        ctx=None,
    ):
        self.ctx = ctx
        positions = {song.id: index for index, song in enumerate(songs)}
        options = []
        for chart in variant_charts or charts:
            position = positions[chart.song_id] if variant_charts else song_index
            if len(variant_charts) > 25 and position != song_index:
                continue
            song = songs[position] if songs else None
            label = [f"{Difficulty(chart.difficulty)} {chart.level}"]
            if chart.difficulty != "WE" and chart.const is not None:
                label.append(str(chart.const))
            if song is not None:
                label.append(chart.version or song.version)
                if not song.available or song.removed:
                    label.append(availability_label(song, ctx=ctx))
            options.append(
                discord.SelectOption(
                    label=" · ".join(filter(None, label))[:100],
                    value=f"{position}:{chart.difficulty}"
                    if variant_charts
                    else chart.difficulty,
                    default=position == song_index and chart.difficulty == selected,
                )
            )
        # Only identical editions need the catalog number to distinguish them.
        labels = [option.label for option in options]
        for option in options:
            if variant_charts and labels.count(option.label) > 1:
                song = songs[int(option.value.split(":")[0])]
                option.label = f"{option.label[:74]} · #{song.id}"
        super().__init__(
            placeholder=ui_text(ctx, "選擇難度／特殊譜面")
            if variant_charts
            else ui_text(ctx, "選擇難度"),
            custom_id="song_details:difficulty",
            row=2,
            options=options
            or [discord.SelectOption(label=ui_text(ctx, "沒有譜面資料"), value="none")],
            disabled=not options,
        )

    @override
    async def callback(self, interaction: discord.Interaction):
        assert self.view is not None
        value = self.values[0]
        if ":" in value:
            song_index, difficulty = value.split(":", 1)
            await self.view.transition(
                interaction, song_index=int(song_index), difficulty=difficulty, page=0
            )
        else:
            await self.view.transition(interaction, difficulty=value, page=0)


class SongMoreSelect(discord.ui.Select["SongDetailsView"]):
    def __init__(self, state, chart, *, ctx=None, has_results=False, can_mirror=False):
        section = "rating" if state.tab == "rating_model" else state.tab
        labels = dict(TABS)
        labels["rating"] = t(
            get_chunithm_language(ctx), "Score distribution", "成績分佈"
        )
        labels["scores"] = t(
            get_chunithm_language(ctx), "My scores · private", "我的成績 · 僅本人"
        )
        tabs = ["overview"]
        if chart is not None:
            tabs.extend(("view", "scores", "chart"))
            if chart.maxcombo:
                tabs.append("borders")
            if chart.difficulty != "WE":
                tabs.append("rating")
        options = [
            discord.SelectOption(
                label=ui_text(ctx, labels[tab]),
                value=f"tab:{tab}",
                default=section == tab,
            )
            for tab in tabs
        ]
        if can_mirror:
            options.append(
                discord.SelectOption(
                    label=ui_text(ctx, "還原正譜" if state.mirror else "鏡像視譜"),
                    value="action:mirror",
                )
            )
        options.append(
            discord.SelectOption(label=ui_text(ctx, "重新搜尋"), value="action:correct")
        )
        if has_results:
            options.append(
                discord.SelectOption(
                    label=ui_text(ctx, "返回篩選結果"),
                    value="panel:return_results",
                )
            )
        options.append(
            discord.SelectOption(label=ui_text(ctx, "關閉"), value="action:close")
        )
        super().__init__(
            placeholder=ui_text(ctx, "選擇單曲功能"),
            custom_id="song_details:more",
            row=0,
            options=options,
        )

    async def callback(self, interaction):
        assert self.view is not None
        value = self.values[0]
        if value.startswith("tab:"):
            tab = value[4:]
            if tab == "rating" and self.view.state.tab == "rating_model":
                tab = "rating_model"
            await self.view.transition(interaction, tab=tab, page=0)
        elif value == "action:mirror":
            await self.view.mirror_button.callback(interaction)
        elif value == "action:close":
            from .dismiss import dismiss_message

            await dismiss_message(
                interaction, self.view, self.view.ctx.author.id, ctx=self.view.ctx
            )
        elif value == "action:correct":
            await self.view.correct_song.callback(interaction)
        else:
            from .panel import navigate

            await navigate(self.view.ctx, interaction, value[6:])


class SongPageSelect(discord.ui.Select["SongDetailsView"]):
    """Keep page and song navigation in a single select."""

    def __init__(self, view, rendered):
        options = []
        if view.state.page > 0:
            options.append(
                discord.SelectOption(
                    label=ui_text(view.ctx, "上一頁"), value="previous_page"
                )
            )
        if view.state.page + 1 < len(rendered.pages):
            options.append(
                discord.SelectOption(
                    label=ui_text(view.ctx, "下一頁"), value="next_page"
                )
            )
        if view.show_song_navigation and view.state.song_index > 0:
            options.append(
                discord.SelectOption(
                    label=ui_text(view.ctx, "上一首"), value="previous_song"
                )
            )
        if view.show_song_navigation and view.state.song_index + 1 < len(view.songs):
            options.append(
                discord.SelectOption(
                    label=ui_text(view.ctx, "下一首"), value="next_song"
                )
            )
        super().__init__(
            placeholder=ui_text(view.ctx, "切換頁次／歌曲"), row=1, options=options
        )

    async def callback(self, interaction):
        action = self.values[0]
        if action.endswith("song"):
            await self.view.transition(
                interaction,
                song_index=self.view.state.song_index
                + (1 if action == "next_song" else -1),
                page=0,
            )
        else:
            await self.view.transition(
                interaction,
                page=self.view.state.page + (1 if action == "next_page" else -1),
            )


class SongDetailsView(PenguinView["PenguinContext"]):
    """One song, all available information, in one message."""

    _panel_own_navigation = True
    _standalone_ui = True
    search_query: str

    def __init__(
        self,
        ctx: "PenguinContext",
        items: Sequence[Song],
        *,
        detailed: bool = False,
        synthesis_alt_jacket: str | None = None,
        fun_mode: bool = False,
        data: SongDetailsData | None = None,
        initial_tab: Tab | None = None,
        difficulty: str = "MAS",
        network: NetworkChoice = "default",
        mirror: bool = False,
        variant_charts: Sequence[Chart] = (),
        analysis_source: Mode = "mixed",
    ):
        if not items:
            msg = "Song details requires at least one search result."
            raise ValueError(msg)
        super().__init__(ctx, timeout=600)
        self.message = None
        self.songs = tuple(items)
        self.variant_charts = tuple(variant_charts)
        self.state = SongDetailsState(
            tab=initial_tab or ("chart" if detailed else "overview"),
            difficulty=difficulty,
            network=network,
            mirror=mirror,
            analysis_source=analysis_source,
        )
        self.data = data or SongDetailsData(ctx)
        self.synthesis_alt_jacket = synthesis_alt_jacket
        self.fun_mode = fun_mode
        self._revision = 0
        self._edit_lock = asyncio.Lock()
        self._expired = False
        self._opening_private_scores = False
        self._visible_chart = None
        self._analysis_task = None
        self._analysis_result: AnalysisResult | None = None

    @property
    def song_shortcut(self):
        return getattr(self.ctx, "_song_mode", None) == "direct"

    @discord.ui.button(label="Song", custom_id="song_details:open")
    async def open_song(self, interaction: discord.Interaction, _: discord.ui.Button):
        self.ctx._song_mode = "browse"
        self.ctx._standalone_ui = False
        tab = "overview" if self.state.tab == "scores" else self.state.tab
        await self.transition(interaction, tab=tab, page=0)

    @property
    def show_song_navigation(self) -> bool:
        # A Discord string select has room for 25 chart/variant choices.
        return len(self.songs) > 1 and (
            not self.variant_charts or len(self.variant_charts) > 25
        )

    def _info_embed(self, song: Song, charts: Sequence[Chart]) -> SongInfoEmbed:
        return SongInfoEmbed(
            song,
            charts,
            compact=True,
            synthesis_alt_jacket=self.synthesis_alt_jacket,
            fun_mode=self.fun_mode,
            language=get_chunithm_language(self.ctx),
        )

    def _notice(self, song: Song, text: str) -> discord.Embed:
        return discord.Embed(
            title=song.title[:256], description=text, color=discord.Color.yellow()
        )

    async def add_community_annotations(self, embed, chart, *, include_semantic=True):
        extras = getattr(self.ctx.bot, "phase1_charts", None)
        if extras is not None:
            manual = await extras.annotations_for(chart)
            for row in manual:
                details = []
                if row["tags"]:
                    details.append(
                        ui_text(self.ctx, "標籤：")
                        + ", ".join(escape_markdown(tag) for tag in row["tags"])
                    )
                if row["sss_stars"] is not None:
                    details.append("SSS " + ("★" * row["sss_stars"] or "0"))
                if row["note"]:
                    details.append(escape_markdown(row["note"]))
                for link in row["links"][:3]:
                    label = escape_markdown(link["label"] or ui_text(self.ctx, "連結"))
                    url = link["url"].replace(")", "%29")
                    details.append(f"[{label}]({url})")
                if not details:
                    continue
                embed.add_field(
                    name=ui_text(self.ctx, "社群譜面資料"),
                    value="\n".join(details),
                    inline=False,
                )
            for row in extras.semantic_for(chart) if include_semantic else ():
                if row.get("summary"):
                    embed.add_field(
                        name=t(get_chunithm_language(self.ctx), "Notes", "譜面重點"),
                        value=escape_markdown(str(row["summary"])),
                        inline=False,
                    )

    async def _analysis_page(self, state, charts, chart, publish):
        from .analysis_card import build_analysis_card

        async def page(result, *, pending=False):
            card = await build_analysis_card(
                result,
                chart,
                language=get_chunithm_language(self.ctx),
                detailed=state.tab == "rating_model",
                section=state.analysis_section,
                pending=pending,
            )
            selected = (
                state.analysis_section
                if state.analysis_section in card.sections
                else "summary"
            )
            return SongDetailsPage(
                replace(state, analysis_section=selected),
                charts,
                card.pages,
                card.image,
                card.filename,
                retryable=not pending
                and (
                    not result.parts
                    or any(
                        reason not in ("missing", "conflict")
                        for reason in result.unavailable.values()
                    )
                    or (selected in ("summary", "rates") and not card.image)
                    or any(
                        part.model.reason == "model_unavailable"
                        for part in result.parts
                    )
                ),
                sections=card.sections,
                analysis=None if pending else result,
            )

        accepting_preview = True

        async def preview(result):
            if accepting_preview:
                rendered = await page(result, pending=True)
                if accepting_preview:
                    await publish(rendered)

        result = self._analysis_result
        if result is None or (result.song_id, result.difficulty, result.mode) != (
            chart.song_id,
            chart.difficulty,
            state.analysis_source,
        ):
            try:
                result = await analyze_chart(
                    self.ctx.bot,
                    chart,
                    mode=state.analysis_source,
                    on_partial=preview
                    if publish and state.analysis_source == "mixed"
                    else None,
                )
            finally:
                accepting_preview = False
        return await page(result)

    async def render(self, state: SongDetailsState, *, publish=None) -> SongDetailsPage:
        song = self.songs[state.song_index]
        charts = await self.data.charts(song)
        chart = next((c for c in charts if c.difficulty == state.difficulty), None)
        if chart is None and charts:
            chart = next((c for c in charts if c.difficulty == "MAS"), charts[-1])
            state = replace(state, difficulty=chart.difficulty, custom_justice=None)

        image = None
        if state.tab == "overview":
            pages = _embed_pages(self._info_embed(song, charts))
            if chart is None:
                pages[0][0].add_field(
                    name=ui_text(self.ctx, "目前選擇"),
                    value=ui_text(self.ctx, "此歌曲目前沒有譜面資料。"),
                    inline=False,
                )
        elif state.tab == "jacket":
            embed = self._info_embed(song, ())
            embed.description = ui_text(self.ctx, "曲繪")
            # Respect the same alternative-jacket setting as the overview.
            if embed.thumbnail.url:
                embed.set_image(url=embed.thumbnail.url)
                embed.set_thumbnail(url=None)
            else:
                embed.description = ui_text(self.ctx, "此歌曲目前沒有可用的曲繪。")
            pages = _embed_pages(embed)
        elif state.tab == "links":
            links = [
                ui_text(
                    self.ctx,
                    "[歌曲 Wiki](https://wikiwiki.jp/chunithmwiki/{0})",
                    quote(song.wikiwiki_title or song.title, safe=""),
                ),
                ui_text(
                    self.ctx,
                    "[搜尋影片]({0})",
                    yt_search_link(song.title, state.difficulty),
                ),
            ]
            locator = await self._chart_locator(chart, state.mirror)
            if locator and locator.viewer:
                links.append(ui_text(self.ctx, "[sdvx.in 視譜]({0})", locator.viewer))
            jacket = self._info_embed(song, ()).thumbnail.url
            if jacket:
                links.append(ui_text(self.ctx, "[開啟曲繪]({0})", jacket))
            pages = _embed_pages(self._notice(song, "\n\n".join(links)))
        elif chart is None:
            pages = [
                [self._notice(song, ui_text(self.ctx, "此歌曲目前沒有譜面資料。"))]
            ]
            if state.tab == "view":
                return SongDetailsPage(
                    replace(state, mirror=False), charts, pages, retryable=True
                )
        elif state.tab == "chart":
            embed = ChartCardEmbed(
                chart,
                show_chart_fields=False,
                synthesis_alt_jacket=self.synthesis_alt_jacket,
                language=get_chunithm_language(self.ctx),
            )
            details = []
            if chart.maxcombo is not None:
                details.append(f"**{ui_text(self.ctx, '總物量')}  {chart.maxcombo}**")
            for columns in (
                (("TAP", chart.tap), ("HOLD", chart.hold)),
                (("SLIDE", chart.slide), ("AIR", chart.air), ("FLICK", chart.flick)),
            ):
                line = " · ".join(
                    f"{label} {count}" for label, count in columns if count is not None
                )
                if line:
                    details.append(line)
            credits = []
            if chart.charter:
                credits.append(
                    f"{ui_text(self.ctx, '譜師')}  {escape_markdown(chart.charter)}"
                )
            if song.artist:
                credits.append(
                    f"{ui_text(self.ctx, '曲師')}  {escape_markdown(song.artist)}"
                )
            embed.description = "\n\n".join(
                filter(None, ("\n".join(details), "\n".join(credits)))
            )
            await self.add_community_annotations(embed, chart)
            pages = _embed_pages(embed)
        elif state.tab == "reviews":
            from chuni_penguin.services.chart_reviews import ChartReviewService

            from .chart_reviews import summary_embed

            summary = await ChartReviewService(self.ctx.bot.database).public_summary(
                chart.id
            )
            if state.review_group != "overall" and not summary.get("groups", {}).get(
                state.review_group
            ):
                state = replace(state, review_group="overall")
            embed = summary_embed(chart, summary, state.review_group, self.ctx)
            await self.add_community_annotations(embed, chart, include_semantic=False)
            pages = _embed_pages(embed)
            return SongDetailsPage(state, charts, pages, review_summary=summary)
        elif state.tab in ("rating_table", "borders"):
            embed = ChartCardEmbed(
                chart,
                border=state.tab == "borders",
                show_chart_fields=False,
                synthesis_alt_jacket=self.synthesis_alt_jacket,
                language=get_chunithm_language(self.ctx),
            )
            if state.tab == "rating_table" and chart.difficulty == "WE":
                embed.add_field(
                    name="Rating",
                    value=ui_text(self.ctx, "WORLD'S END 不計入 Rating。"),
                    inline=False,
                )
            elif state.tab == "rating_table" and chart.const is None:
                embed.add_field(
                    name="Rating",
                    value=ui_text(self.ctx, "定數未知，無法計算單曲 Rating。"),
                    inline=False,
                )
            elif state.tab == "rating_table":
                targets = (
                    ("S", 975000),
                    ("S+", 990000),
                    ("SS", 1000000),
                    ("SS+", 1005000),
                    ("SSS", 1007500),
                    ("SSS+", 1009000),
                    ("MAX", 1010000),
                )
                embed.add_field(
                    name=ui_text(self.ctx, "目標分數 → 單曲 Rating"),
                    value="\n".join(
                        f"{rank} · {score:,} → **{calculate_rating(score, chart.const):.2f}**"
                        for rank, score in targets
                    ),
                    inline=False,
                )
            if state.tab == "borders" and not chart.maxcombo:
                embed.add_field(
                    name=ui_text(self.ctx, "容錯"),
                    value=ui_text(self.ctx, "這張譜面的物量為零。無法計算容錯與失分。")
                    if chart.maxcombo == 0
                    else ui_text(self.ctx, "總物量未知，無法計算容錯與失分。"),
                    inline=False,
                )
            elif state.tab == "borders" and state.custom_justice is not None:
                add_custom_justice_fields(
                    embed,
                    chart.maxcombo,
                    state.custom_justice,
                    get_chunithm_language(self.ctx),
                )
            embed.description = None
            for index, field in enumerate(embed.fields):
                embed.set_field_at(
                    index, name=field.name, value=field.value, inline=False
                )
            pages = _embed_pages(embed)
        elif state.tab in ("rating", "rating_model"):
            return await self._analysis_page(state, charts, chart, publish)
        elif state.tab == "scores":
            if state.network not in ("default", "chunithm_net"):
                raise MissingScoreSnapshot
            result = await self.data.scores(song, "chunithm_net")
            records = [r for r in result.records if r.song.id == song.id]
            selected = Difficulty(state.difficulty)
            pages = []
            player = getattr(self.ctx.author, "display_name", str(self.ctx.author.id))
            byline = escape_markdown(player)
            if result.saved_at:
                byline += f" · {format_dt(result.saved_at, 'f')}"
            for record in records:
                if record.chart.difficulty != selected:
                    continue
                embed = ScoreCardEmbed(
                    record,
                    detailed=not self.song_shortcut,
                    compact=self.song_shortcut,
                    clear_reported=result.reported_clear is None
                    or state.difficulty in result.reported_clear,
                    synthesis_alt_jacket=self.synthesis_alt_jacket,
                    language=get_chunithm_language(self.ctx),
                )
                embed.title = song.title[:256]
                embed.description = f"{embed.description}\n{byline}"
                pages.extend(_embed_pages(embed))
            if not pages:
                language = get_chunithm_language(self.ctx)
                played = {r.chart.difficulty for r in records}
                available = ", ".join(
                    str(Difficulty(c.difficulty))
                    for c in charts
                    if Difficulty(c.difficulty) in played
                )
                if available:
                    reason = t(
                        language,
                        f"No {selected} score yet. Switch to {available} to see your scores.",
                        f"{selected} 暫無成績。切換至 {available} 即可查看成績。",
                    )
                elif played:
                    missing = ", ".join(
                        str(d) for d in sorted(played, key=lambda d: d.value)
                    )
                    reason = t(
                        language,
                        f"NET has scores for {missing}. This catalog lacks those charts.",
                        f"NET 有 {missing} 成績，但曲庫缺少對應譜面。",
                    )
                else:
                    reason = t(
                        language, "No score yet for this song.", "這首歌暫無成績。"
                    )
                pages = [[self._notice(song, f"{reason}\n{byline}")]]
                return SongDetailsPage(state, charts, pages, retryable=not available)
        elif state.tab == "leaderboard":
            result = await self.data.leaderboard(chart, state.network)
            pages = []
            for start in range(0, len(result.leaderboard.ranking), 10):
                rows = result.leaderboard.ranking[start : start + 10]
                embed = self._notice(
                    song, "\n".join(self._ranking_row(row) for row in rows)
                )
                embed.timestamp = result.leaderboard.updated_at
                pages.extend(_embed_pages(embed))
            if not pages:
                pages = [[self._notice(song, ui_text(self.ctx, "暫無排行榜。"))]]
        else:  # chart view
            embed = ChartCardEmbed(
                chart,
                show_chart_fields=False,
                synthesis_alt_jacket=self.synthesis_alt_jacket,
                language=get_chunithm_language(self.ctx),
            )
            embed.title = song.title[:256]
            embed.description = None
            locator = await self._chart_locator(chart, state.mirror)
            if locator is None:
                embed.description = ui_text(self.ctx, "暫無視譜。")
                return SongDetailsPage(
                    replace(state, mirror=False),
                    charts,
                    _embed_pages(embed),
                    retryable=True,
                )

            language = get_chunithm_language(self.ctx)
            try:
                image = await self.data.chart_image(chart, mirror=state.mirror)
            except (
                NotImplementedError,
                commands.CommandError,
                NetworkError,
                httpx.HTTPError,
                TimeoutError,
            ):
                image = None
            if not image:
                embed.description = (
                    t(
                        language,
                        "Mirror unavailable. Retry or switch to the original.",
                        "鏡像視譜暫時無法顯示。請重試或切回正譜。",
                    )
                    if state.mirror
                    else ui_text(self.ctx, "視譜暫時無法顯示。")
                )
                return SongDetailsPage(
                    state,
                    charts,
                    _embed_pages(embed),
                    retryable=True,
                    can_mirror=state.mirror,
                )
            if locator.viewer:
                embed.url = locator.viewer
            else:
                embed.description = t(
                    language,
                    "This archived chart has no external viewer.",
                    "此舊版譜面沒有可用的外部視譜連結。",
                )
            embed.set_image(url="attachment://chart.jpg")
            if state.mirror:
                embed.set_footer(text="MIRROR")
            return SongDetailsPage(
                state, charts, _embed_pages(embed), image, can_mirror=True
            )
        return SongDetailsPage(state, charts, pages, image)

    @staticmethod
    async def _chart_locator(chart, mirror):
        # The data service clears rejected bindings. Do not infer a replacement
        # from the catalog after the original conflict has been stripped.
        if chart is None or chart.sdvxin_chart_view is None:
            return None
        try:
            return await asyncio.to_thread(locate_chart, chart, mirror=mirror)
        except NotImplementedError:
            return None

    @staticmethod
    def _ranking_row(row: LeaderboardEntry) -> str:
        text = f"**{row.position}.** {escape_markdown(row.player_name)} · **{row.score:,}**"
        lamps = [
            str(lamp) for lamp in (row.clear_lamp, row.combo_lamp) if lamp is not None
        ]
        if lamps:
            text += f" · {' / '.join(lamps)}"
        if row.judgements is not None:
            j = row.judgements
            text += f" · {j.justice_critical}/{j.justice}/{j.attack}/{j.miss}"
        if row.ajc_count is not None:
            text += f" · AJC {row.ajc_count}"
        if row.achieved_at is not None:
            text += f" · {format_dt(row.achieved_at, 'f')}"
        return text

    async def _safe_render(
        self, state: SongDetailsState, *, recover_unavailable=False, publish=None
    ) -> SongDetailsPage:
        try:
            notice = None
            if state.network == "default":
                state = replace(state, network="chunithm_net")
            if state.tab == "leaderboard" and state.network not in (
                "default",
                "chunithm_net",
                "kamaitachi",
            ):
                state = replace(state, network="chunithm_net")
            if recover_unavailable:
                charts = await self.data.charts(self.songs[state.song_index])
                selected = next(
                    (chart for chart in charts if chart.difficulty == state.difficulty),
                    None,
                )
                selected = selected or next(
                    (chart for chart in charts if chart.difficulty == "MAS"),
                    charts[-1] if charts else None,
                )
                unsupported = (
                    selected is None
                    and state.tab not in ("overview", "links", "jacket")
                    or selected is not None
                    and (
                        (state.tab == "view" and selected.sdvxin_chart_view is None)
                        or state.tab == "rating_table"
                        and (selected.const is None or selected.difficulty == "WE")
                        or state.tab == "borders"
                        and not selected.maxcombo
                        or state.tab == "reviews"
                        and selected.id is None
                    )
                )
                if unsupported:
                    notice = ui_text(
                        self.ctx,
                        "此難度暫無「{0}」資料。",
                        ui_text(self.ctx, dict(TABS)[state.tab]),
                    )
                    state = replace(state, tab="overview")
            rendered = await self.render(state, publish=publish)
            if notice:
                rendered.pages[0][0].add_field(
                    name=ui_text(self.ctx, "分頁切換"), value=notice, inline=False
                )
            return rendered
        except MissingScoreSnapshot:
            text = _stale_score_notice(self.ctx)
        except MaintenanceError:
            text = (
                ui_text(
                    self.ctx,
                    "CHUNITHM-NET is currently undergoing maintenance. Please try again later.",
                )
                if state.tab == "view"
                else t(
                    get_chunithm_language(self.ctx), "Under maintenance.", "維護中。"
                )
            )
        except (AuthenticationError, commands.CommandError):
            if state.tab == "scores" and not self.songs[state.song_index].available:
                text = availability_label(self.songs[state.song_index], self.ctx)
            elif state.tab == "scores":
                text = t(
                    get_chunithm_language(self.ctx),
                    "Check your CHUNITHM-NET login in /account, then retry.",
                    "請到 /account 確認已登入 CHUNITHM-NET 後重試。",
                )
            elif state.tab == "leaderboard":
                text = ui_text(self.ctx, "暫無排行榜。")
            elif state.tab == "view":
                text = ui_text(self.ctx, "視譜暫時無法顯示。")
            else:
                text = ui_text(self.ctx, "暫時無法顯示。")
        except (SongNotFound, ChartNotFound):
            text = ui_text(
                self.ctx,
                "此來源沒有這首歌曲或難度的資料。"
                if state.tab == "view"
                else "此歌曲目前沒有譜面資料。",
            )
        except (NetworkError, httpx.HTTPError, TimeoutError):
            if state.tab == "scores":
                text = t(
                    get_chunithm_language(self.ctx),
                    "NET scores are unavailable. Please retry later.",
                    "暫時無法取得 NET 成績，請稍後重試。",
                )
            else:
                text = ui_text(
                    self.ctx,
                    "資料來源暫時無法回應。"
                    if state.tab == "view"
                    else "暫時無法顯示。",
                )
        except NotImplementedError:
            text = ui_text(
                self.ctx,
                "此來源目前不支援這項資料。"
                if state.tab == "view"
                else "暫時無法顯示。",
            )
        except Exception as error:  # noqa: BLE001 - isolate a failed tab; never expose remote response/credentials
            await logger.awarning(
                "Song details page failed",
                tag="song_details_error",
                error_type=type(error).__name__,
            )
            text = ui_text(self.ctx, "暫時無法顯示。")
        song = self.songs[state.song_index]
        # Preserve an already-loaded difficulty menu even when a remote page fails.
        charts = self.data.cached_charts(song)
        if charts and state.difficulty not in {c.difficulty for c in charts}:
            chart = next((c for c in charts if c.difficulty == "MAS"), charts[-1])
            state = replace(state, difficulty=chart.difficulty)
        return SongDetailsPage(
            state, charts, [[self._notice(song, text)]], retryable=True
        )

    def _controls(self, rendered: SongDetailsPage):
        from .panel import PanelRoute, session_for

        self.clear_items()
        session = session_for(self.ctx)
        session.active_view = self
        if self.state.tab == "view" and rendered.retryable:
            self.retry_page.row = 4
            self.retry_page.label = t(get_chunithm_language(self.ctx), "Retry", "重試")
            self.add_item(self.retry_page)
        if self.song_shortcut:
            self.add_item(self.open_song)
            if self.state.tab in ("view", "scores"):
                self.correct_song.label = t(
                    get_chunithm_language(self.ctx), "Another song", "查下一首"
                )
                self.add_item(self.correct_song)
            if self.state.tab == "view" and rendered.can_mirror:
                self.mirror_button.label = ui_text(
                    self.ctx, "還原正譜" if self.state.mirror else "鏡像視譜"
                )
                self.add_item(self.mirror_button)

        chart = next(
            (c for c in rendered.charts if c.difficulty == self.state.difficulty), None
        )
        session.song_card = {
            "songs": self.songs,
            "state": self.state,
            "variant_charts": self.variant_charts,
            "search_query": getattr(
                self, "search_query", self.songs[self.state.song_index].title
            ),
        }
        song = self.songs[self.state.song_index]
        score_route = (
            self.state.tab == "scores"
            or session.route.section == "score"
            or explicit_song_id(session.route.query) is not None
        )
        session.route = PanelRoute(
            "score" if self.state.tab == "scores" else "chart",
            f"id:{song.id}" if score_route else song.title,
            "net",
            self.state.difficulty,
        )
        if self.song_shortcut and self.state.tab != "scores":
            return None
        if not self.song_shortcut:
            self.ctx._standalone_ui = False
            self.add_item(
                SongMoreSelect(
                    self.state,
                    chart,
                    ctx=self.ctx,
                    has_results=session.chart_results is not None,
                    can_mirror=rendered.can_mirror,
                )
            )
        selector = SongDifficultySelect(
            rendered.charts,
            self.state.difficulty,
            songs=self.songs,
            variant_charts=self.variant_charts,
            song_index=self.state.song_index,
            ctx=self.ctx,
        )
        if len(selector.options) > 1:
            self.add_item(selector)
        if self.state.tab in ("rating", "rating_model"):
            language = get_chunithm_language(self.ctx)
            self.add_item(AnalysisSourceSelect(language, self.state.analysis_source))
            sections = (
                ("rates", t(language, "Rates", "達成率")),
                ("groups", t(language, "Rating groups", "實力分組")),
                ("estimates", t(language, "Estimates", "推估分")),
            )
            if rendered.retryable:
                # Preserve all active sections while the other site can be retried.
                crowded = len(rendered.sections) >= 4 and bool(rendered.image)
                if not crowded or not (
                    self.show_song_navigation or len(rendered.pages) > 1
                ):
                    self.retry_page.row = 1 if crowded else 4
                    self.retry_page.label = t(language, "Retry", "重試")
                    self.add_item(self.retry_page)
            if rendered.image:
                if self.state.tab == "rating":
                    tab, label = "rating_model", t(language, "Full chart", "完整圖")
                else:
                    tab, label = "rating", t(language, "Focus chart", "聚焦圖")
                self.add_item(SongTabButton(tab, label, row=4, selected=False))
            for key, label in sections:
                if key in rendered.sections:
                    selected = self.state.analysis_section == key
                    if selected:
                        label = t(language, "Back to summary", "返回總覽")
                    self.add_item(AnalysisSectionButton(key, label, selected))
            self.add_item(
                SongTabButton(
                    "overview",
                    t(language, "Back to song", "返回單曲"),
                    row=4,
                    selected=False,
                )
            )
        if self.state.tab == "reviews" and chart is not None:
            from .chart_reviews import ReviewEntrySelect

            self.add_item(
                ReviewEntrySelect(
                    chart,
                    self.ctx,
                    source=self.state.network,
                    summary=rendered.review_summary,
                    selected=self.state.review_group,
                )
            )
        if len(rendered.pages) > 1 or self.show_song_navigation:
            self.add_item(SongPageSelect(self, rendered))
        if self.state.tab == "scores":
            language = get_chunithm_language(self.ctx)
            if rendered.retryable:
                self.retry_page.row = 4
                self.retry_page.label = t(language, "Retry", "重試")
                self.add_item(self.retry_page)
        if self.state.tab == "borders" and chart is not None and chart.maxcombo:
            from .custom_justice import CustomJusticeButton

            self.add_item(
                CustomJusticeButton(self, chart.maxcombo, reopen_command="/song")
            )
        return (
            next((opt for opt in selector.options if opt.default), None)
            if len(selector.options) > 1
            else None
        )

    def _kwargs(self, rendered: SongDetailsPage, *, editing: bool) -> dict:
        self.state = replace(
            rendered.state,
            page=max(0, min(rendered.state.page, len(rendered.pages) - 1)),
        )
        selected_option = self._controls(rendered)
        self._chart_caption = selected_option.label if selected_option else None
        embeds = [embed.copy() for embed in rendered.pages[self.state.page]]
        chart = next(
            (
                item
                for item in rendered.charts
                if item.difficulty == self.state.difficulty
            ),
            None,
        )
        song = self.songs[self.state.song_index]
        if chart is not None:
            difficulty = Difficulty(chart.difficulty)
            identity = f"{difficulty} · {chart.level}"
            if chart.difficulty != "WE":
                identity += " · " + ui_text(
                    self.ctx, "定數 {0}", _value(chart.const, self.ctx)
                )
            for embed in embeds:
                embed.color = difficulty.color()
                if not selected_option:
                    embed.set_author(name=identity[:256])
                else:
                    embed.remove_author()
        footer = embeds[-1].footer.text or ""
        details = []
        if self.state.other_artists:
            if not song.artist or song.artist in self.state.other_artists:
                details.append(f"#{song.id}")
            elif self.state.tab not in ("overview", "chart"):
                details.append(song.artist)
        if self.show_song_navigation:
            details.append(
                ui_text(
                    self.ctx, "歌曲 {0}/{1}", self.state.song_index + 1, len(self.songs)
                )
            )
        if chart is not None and not selected_option:
            edition = chart.version or song.version
            if self.state.tab == "overview":
                details.append(
                    ui_text(
                        self.ctx,
                        "收錄版本 {0} · {1}",
                        edition,
                        availability_label(song, self.ctx),
                    )
                )
            else:
                if self.variant_charts or self.state.tab == "chart":
                    details.append(ui_text(self.ctx, "收錄版本 {0}", edition))
                if not song.available:
                    details.append(availability_label(song, self.ctx))
                if (
                    self.variant_charts
                    and sum(
                        variant.difficulty == chart.difficulty
                        and variant.level == chart.level
                        for variant in self.variant_charts
                    )
                    > 1
                ):
                    details.append(f"#{song.id}")
        if len(rendered.pages) > 1:
            details.append(f"{self.state.page + 1}/{len(rendered.pages)}")
        if details:
            navigation = " · ".join(details)[:384]
            footer = footer[: 2048 - len(navigation) - 1]
            embeds[-1].set_footer(text=f"{footer}\n{navigation}".strip())
        files = []
        if rendered.image:
            files.append(
                discord.File(BytesIO(rendered.image), filename=rendered.filename)
            )
        return {
            "content": None,
            "embeds": embeds,
            "attachments" if editing else "files": files,
        }

    def _private_score_target(self, message) -> bool:
        from .panel import private_message

        if (
            getattr(self.ctx, "guild", None) is None
            and getattr(self.ctx, "interaction", None) is None
        ):
            return True  # A text command in a direct message.
        if message is None:
            return getattr(self.ctx, "_panel_private", False)
        return private_message(message)

    async def _open_private_scores(
        self,
        interaction: discord.Interaction,
        state: SongDetailsState,
        current: Callable[[], bool],
    ):
        from .panel import defer_panel, private_message, sensitive_context

        # Once a public message has been sent its visibility cannot be changed.
        # Deferring a new private response also gives its View an independent anchor.
        updated = sensitive_context(self.ctx, interaction)
        await defer_panel(updated, interaction)
        if not current():
            if private_message(updated.response):
                await interaction.edit_original_response(
                    content=_stale_score_notice(updated)
                )
            return
        child = SongDetailsView(
            updated,
            self.songs,
            variant_charts=self.variant_charts,
            synthesis_alt_jacket=self.synthesis_alt_jacket,
            fun_mode=self.fun_mode,
        )
        child.state = state
        child.search_query = getattr(
            self, "search_query", self.songs[state.song_index].title
        )
        await child.start(ephemeral=True)

    def _invalidate_render(self):
        self._revision += 1
        task = self._analysis_task
        if task is not None and not task.done() and not self._edit_lock.locked():
            task.cancel()

    async def start_analysis(self, interaction: discord.Interaction):
        """Use the deferred command or candidate response as the song card."""
        from .panel import session_for

        session = session_for(self.ctx)
        if session.closed or self._expired or self.is_finished():
            return None
        session.active_view = self
        self.ctx._song_mode = "browse"
        await self.transition(interaction, _initial=True)
        return self.message

    async def transition(
        self, interaction: discord.Interaction, *, _initial=False, **changes
    ):
        from .panel import bind_panel_message, session_for

        session = session_for(self.ctx)
        if (
            self._expired
            or self.is_finished()
            or getattr(self, "_panel_inactive", False)
            or session.closed
        ):
            if interaction.response.is_done():
                return
            await interaction.response.send_message(
                ui_text(self.ctx, "資訊卡已逾時，請重新搜尋。"), ephemeral=True
            )
            return
        if changes.get("tab", self.state.tab) == "scores":
            if self._opening_private_scores:
                await interaction.response.send_message(
                    ui_text(self.ctx, "正在開啟歌曲，請稍候。"), ephemeral=True
                )
                return
            if interaction.user.id != self.ctx.author.id:
                await interaction.response.send_message(
                    ui_text(self.ctx, "請使用 /song 開啟自己的卡片。"), ephemeral=True
                )
                return
            if changes.get("network", self.state.network) not in (
                "default",
                "chunithm_net",
            ):
                await interaction.response.send_message(
                    _stale_score_notice(self.ctx),
                    ephemeral=True,
                )
                return
        self._invalidate_render()
        revision = self._revision

        def current():
            return (
                revision == self._revision
                and not self._expired
                and not self.is_finished()
                and not getattr(self, "_panel_inactive", False)
                and not session.closed
                and session.active_view in (None, self)
            )

        if any(
            key in changes and changes[key] != getattr(self.state, key)
            for key in ("song_index", "difficulty")
        ):
            changes["custom_justice"] = None
            changes["page"] = 0
            self._analysis_result = None
        if "analysis_source" in changes or "analysis_section" in changes:
            changes["page"] = 0
        if "tab" in changes and changes["tab"] not in ("rating", "rating_model"):
            changes["analysis_section"] = "summary"
        state = replace(self.state, **changes)
        if state.tab == "scores" and not self._private_score_target(self.message):
            self._opening_private_scores = True
            try:
                await self._open_private_scores(interaction, state, current)
            finally:
                self._opening_private_scores = False
            return
        # Reuse only successful results for local paging and display changes.
        if (
            not changes
            or "analysis_source" in changes
            or state.tab not in ("rating", "rating_model")
        ):
            self._analysis_result = None
        self.state = state
        if not interaction.response.is_done():
            await interaction.response.defer()

        # A newer click may have won while Discord acknowledged this one.
        if not current():
            return

        async def publish(rendered: SongDetailsPage):
            async with self._edit_lock:
                if not current():
                    return
                kwargs = self._kwargs(rendered, editing=True)
                try:
                    if _initial and self.message is None:
                        from .dismiss import ensure_close

                        ensure_close(self, self.ctx.author.id, ctx=self.ctx)
                        self.message = await interaction.edit_original_response(
                            **kwargs,
                            view=self,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                        bind_panel_message(self.ctx, self.message)
                    else:
                        await self.edit_message(interaction, **kwargs)
                    self._visible_chart = self._chart_caption
                    if (
                        current()
                        and rendered.analysis is not None
                        and not rendered.retryable
                    ):
                        self._analysis_result = rendered.analysis
                finally:
                    for file in kwargs["attachments"]:
                        file.close()

        work = self._safe_render(
            state,
            recover_unavailable="song_index" in changes and not self.variant_charts,
            publish=publish,
        )
        if state.tab in ("rating", "rating_model"):
            task = self._analysis_task = asyncio.create_task(work)
            try:
                rendered = await task
            except asyncio.CancelledError:
                if revision == self._revision or asyncio.current_task().cancelling():
                    raise
                return
            finally:
                if self._analysis_task is task:
                    self._analysis_task = None
        else:
            rendered = await work
        await publish(rendered)

    @override
    async def _before_start(self, *, content: str | None = None) -> MessageKwargs:
        from .panel import session_for

        async def show_processing():
            if hasattr(self.ctx, "respond_or_edit"):
                try:
                    await self.ctx.respond_or_edit(
                        embed=processing_embed(ui_text(self.ctx, "載入歌曲"), self.ctx),
                        view=None,
                    )
                except discord.HTTPException:
                    pass

        # Search normalizes text for matching. Keep the spelling the player typed.
        query = session_for(self.ctx).route.query
        if query and search_key(query) == search_key(getattr(self, "search_query", "")):
            self.search_query = query

        previous = getattr(self.ctx, "_song_requery_state", None)
        if previous is not None:
            del self.ctx._song_requery_state
            if previous.tab == self.state.tab:
                self.state = replace(
                    self.state,
                    difficulty=previous.difficulty,
                    mirror=previous.mirror,
                    analysis_source=previous.analysis_source,
                    analysis_section=previous.analysis_section,
                )

        protected = self.state.tab == "scores" and not self._private_score_target(
            getattr(self.ctx, "response", None)
        )
        if protected:
            # A guild text command or an already-public deferred interaction can
            # safely offer a private score action on its public song overview.
            self.state = replace(self.state, tab="overview", page=0)
        rendered = (
            await self._safe_render(self.state)
            if getattr(self.ctx, "_processing_response_active", False)
            else await run_with_processing(
                self._safe_render(self.state), show_processing
            )
        )
        kwargs = self._kwargs(rendered, editing=False)
        self._visible_chart = self._chart_caption
        kwargs["allowed_mentions"] = discord.AllowedMentions.none()
        kwargs["content"] = (
            t(
                get_chunithm_language(self.ctx),
                "Use /score for a private reply.",
                "請用 /score 私下查看自己的成績。",
            )
            if protected
            else content
        )
        return cast(MessageKwargs, kwargs)

    @override
    async def interaction_check(self, interaction: discord.Interaction, /) -> bool:
        # An owner's access to other menus must not allow fetching the requester's scores.
        if interaction.user.id == self.ctx.author.id:
            return True
        await interaction.response.send_message(
            ui_text(self.ctx, "請使用 /song 開啟自己的卡片。"), ephemeral=True
        )
        return False

    @override
    async def on_timeout(self):
        self._expired = self._owner_expired = self._navigation_expired = True
        self._invalidate_render()
        self.stop()
        self.clear_items()
        await self.data.close()
        async with self._edit_lock:
            if self.message is None or getattr(self, "_panel_inactive", False):
                return
            # Only echo the selection from the last successful edit, never an in-flight tab.
            kwargs = {"view": None}
            if self._visible_chart:
                kwargs.update(
                    content=self._visible_chart,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            try:
                await self.message.edit(**kwargs)
            except discord.HTTPException:
                pass

    async def deactivate(self):
        """A late tab load must not overwrite a different panel group."""
        self._expired = True
        self._invalidate_render()
        self.stop()
        # Drain an edit already sent before a successor replaces this message.
        async with self._edit_lock:
            await self.data.close()

    @discord.ui.button(label="查下一首", row=0)
    async def correct_song(self, interaction, button):
        from .panel import component_context, session_for
        from .song_search import song_query_modal

        session = session_for(self.ctx)
        if (
            self._expired
            or self.is_finished()
            or session.closed
            or session.active_view is not self
        ):
            await interaction.response.send_message(
                ui_text(self.ctx, "資訊卡已逾時，請重新搜尋。"), ephemeral=True
            )
            return
        # Only this form carries the choices. Cancelling leaves the live card alone.
        updated = component_context(self.ctx, interaction)
        updated._song_requery_state = self.state
        query = (
            None
            if self.song_shortcut
            else getattr(self, "search_query", self.songs[self.state.song_index].title)
        )
        await interaction.response.send_modal(
            song_query_modal(updated, self.state.tab, query)
        )

    @discord.ui.button(label="重試此頁", row=4)
    async def retry_page(self, interaction, button):
        await self.transition(interaction)

    @discord.ui.button(label="上一首", row=3)
    async def previous_song(
        self, interaction: discord.Interaction, _: discord.ui.Button
    ):
        await self.transition(
            interaction, song_index=max(self.state.song_index - 1, 0), page=0
        )

    @discord.ui.button(label="歌曲 1/1", row=3, disabled=True)
    async def song_position(
        self, interaction: discord.Interaction, _: discord.ui.Button
    ):
        pass

    @discord.ui.button(label="下一首", row=3)
    async def next_song(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self.transition(
            interaction,
            song_index=min(self.state.song_index + 1, len(self.songs) - 1),
            page=0,
        )

    @discord.ui.button(label="上一頁", row=3)
    async def previous_page(
        self, interaction: discord.Interaction, _: discord.ui.Button
    ):
        await self.transition(interaction, page=max(self.state.page - 1, 0))

    @discord.ui.button(label="下一頁", row=3)
    async def next_page(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self.transition(interaction, page=self.state.page + 1)

    @discord.ui.button(label="MIRROR", row=1)
    async def mirror_button(
        self, interaction: discord.Interaction, _: discord.ui.Button
    ):
        await self.transition(interaction, mirror=not self.state.mirror, page=0)
