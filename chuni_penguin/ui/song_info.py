from collections.abc import Sequence
from typing import override
from urllib.parse import quote

import discord
from discord.ext.commands import Context
from discord.utils import escape_markdown
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from chuni_penguin.config import config
from chuni_penguin.database import Chart, Song
from chuni_penguin.services import chart_locator
from chuni_penguin.types import Difficulty
from chuni_penguin.utils import get_jacket_url, yt_search_link
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text
from chuni_penguin.utils.formatting import card_jacket_url

from ._pagination import FormatPageReturn, ListPageSource, PaginationView


class SongInfoEmbed(discord.Embed):
    def __init__(
        self,
        song: Song,
        charts: Sequence[Chart],
        *,
        detailed: bool = False,
        synthesis_alt_jacket: str | None = None,
        fun_mode: bool = False,
        compact: bool = False,
        language: str | None = None,
    ):
        language = language or get_chunithm_language()
        song_description_parts = []

        aliases = [escape_markdown(x.alias) for x in song.aliases if x.guild_id == 0]

        if not song.available and not compact:
            if song.removed:
                song_description_parts.append(
                    t(
                        language,
                        "\n**This song is removed.**\n\n",
                        "\n**此歌曲已下架。**\n\n",
                    )
                )
            else:
                song_description_parts.append(
                    t(
                        language,
                        "\n**This song is not available in CHUNITHM International.**\n\n",
                        "\n**此歌曲尚未在 CHUNITHM 國際版開放。**\n\n",
                    )
                )

        displayed_version = song.version
        timing = []

        if song.release is not None:
            displayed_version += f" ({song.release})"

        if song.bpm is not None:
            displayed_bpm = str(song.bpm)

            if (
                song.min_bpm is not None
                and song.max_bpm is not None
                and song.min_bpm != song.max_bpm
            ):
                displayed_bpm = f"{displayed_bpm} ({song.min_bpm}~{song.max_bpm})"

            timing.append(f"BPM {displayed_bpm}")
        if song.duration is not None:
            timing.append(
                f"{ui_text(language, 'Duration')} {song.duration // 60000}:{song.duration % 60000 // 1000:02}"
            )

        if compact:
            charts = ()
            artist = (
                f"**{ui_text(language, 'Artist')}**  {escape_markdown(song.artist)}"
            )
            song_description_parts.append(f"{artist} · {escape_markdown(song.genre)}\n")
        else:
            song_description_parts.append(
                f"**{ui_text(language, 'Artist')}**: {escape_markdown(song.artist)}\n"
                f"{escape_markdown(song.genre)} · {ui_text(language, 'Version')} {escape_markdown(displayed_version)}\n"
            )

        for chart in charts:
            if chart.version is not None and chart.version != song.version:
                difficulty = Difficulty(chart.difficulty)

                song_description_parts.append(
                    f"**{ui_text(language, 'Version')} ({difficulty})**: {chart.version}\n"
                )

        if timing:
            song_description_parts.append(" · ".join(timing))
        else:
            song_description_parts[-1] = song_description_parts[-1].rstrip()

        super().__init__(title=song.title, color=discord.Color.yellow())
        self.set_thumbnail(
            url=card_jacket_url(song.id, get_jacket_url(song), synthesis_alt_jacket)
        )

        if (
            fun_mode
            and song.id in (45, 8100)
            and config.web.serve_assets
            and config.web.is_accessible
        ):
            self.set_thumbnail(url=f"{config.web.base_url}/assets/jackets/45_67.webp")

        if fun_mode and song.id == 881:
            self.set_footer(
                text=(
                    '"Learning trrricksters is just like learning how to ride a bike: '
                    "except the bike has no handlebars, no seats and the wheels are on "
                    'fire. Good luck. (Tap slides are slower than you imagine)" - 8por?'
                )
            )

        if compact and song.release is not None:
            self.set_footer(text=str(song.release))

        chart_level_desc = []

        for chart in charts:
            viewer = (
                chart_locator.chart_viewer_url(chart)
                if chart.song_id == song.id
                else None
            )
            url = viewer or yt_search_link(song.title, chart.difficulty)

            if detailed:
                difficulty = Difficulty(chart.difficulty)

                link_text = f"Lv.{chart.level}"
                if chart.const is not None and difficulty != Difficulty.worlds_end:
                    link_text += f" ({chart.const:.1f})"

                desc = f"{difficulty.emoji()} [{link_text}]({url})"
            else:
                desc = f"[{Difficulty(chart.difficulty)}]({url}) · {chart.level}"
                if chart.difficulty != "WE":
                    constant = (
                        f"{chart.const:.1f}"
                        if chart.const is not None
                        else ui_text(language, "未知")
                    )
                    desc += " · " + ui_text(language, "定數 {0}", constant)

            if detailed and chart.charter is not None:
                desc += f" {ui_text(language, 'NOTES DESIGNER')}: {escape_markdown(chart.charter)}"

            if detailed:
                counts = (
                    chart.maxcombo,
                    chart.tap,
                    chart.hold,
                    chart.slide,
                    chart.air,
                    chart.flick,
                )
                desc += "\n" + " / ".join(
                    str(count) if count is not None else ui_text(language, "未知")
                    for count in counts
                )
            chart_level_desc.append(desc)

        if len(chart_level_desc) > 0:
            song_description_parts.append(f"\n\n**{ui_text(language, 'Level')}**\n")

            if detailed:
                song_description_parts.append(
                    "**CHAIN** / TAP / HOLD / SLIDE / AIR / FLICK\n\n"
                )
            song_description_parts.append("\n".join(chart_level_desc))

        if aliases:
            label = ui_text(language, "別名")
            song_description_parts.append(
                f"\n**{label}**  " if compact else f"\n\n**{label}**\n"
            )
            song_description_parts.append(" / ".join(aliases))

        self.description = "".join(song_description_parts)


class SongInfoPageSource(ListPageSource[Song]):
    __slots__ = ("detailed", "fun_mode", "synthesis_alt_jacket")

    def __init__(
        self,
        entries: list[Song],
        *,
        detailed: bool,
        synthesis_alt_jacket: str | None = None,
        fun_mode: bool = False,
    ) -> None:
        super().__init__(entries, per_page=1)
        self.detailed: bool = detailed
        self.synthesis_alt_jacket: str | None = synthesis_alt_jacket
        self.fun_mode: bool = fun_mode

    @override
    async def format_page(
        self, menu: "PaginationView", page: Sequence[Song]
    ) -> FormatPageReturn:
        embeds: list[discord.Embed] = []

        async with menu.ctx.bot.begin_db_read() as session:
            for song in page:
                stmt = (
                    select(Chart)
                    .where(Chart.song_id == song.id)
                    .order_by(Chart.id)
                    .options(
                        joinedload(Chart.song), joinedload(Chart.sdvxin_chart_view)
                    )
                )
                charts = (await session.execute(stmt)).scalars().all()

                embeds.append(
                    SongInfoEmbed(
                        song,
                        charts,
                        detailed=self.detailed,
                        synthesis_alt_jacket=self.synthesis_alt_jacket,
                        fun_mode=self.fun_mode,
                        language=get_chunithm_language(menu.ctx),
                    )
                )

            menu.clear_items()
            menu.fill_items()

            if len(page) > 0:
                menu.add_item(
                    discord.ui.Button(
                        style=discord.ButtonStyle.link,
                        label="wikiwiki",
                        url=f"https://wikiwiki.jp/chunithmwiki/{quote(page[0].wikiwiki_title or page[0].title)}",
                        row=1,
                    )
                )

                if page[0].chunirec_id is not None:
                    menu.add_item(
                        discord.ui.Button(
                            style=discord.ButtonStyle.link,
                            label="chunirec",
                            url=f"https://db.chunirec.net/music/{page[0].chunirec_id}",
                            row=1,
                        )
                    )

        return {"embeds": embeds}


class SongInfoPaginationView(PaginationView):
    def __init__(
        self,
        ctx: Context,
        items: list[Song],
        *,
        detailed: bool = False,
        synthesis_alt_jacket: str | None = None,
        fun_mode: bool = False,
    ):
        super().__init__(
            ctx,
            SongInfoPageSource(
                items,
                detailed=detailed,
                synthesis_alt_jacket=synthesis_alt_jacket,
                fun_mode=fun_mode,
            ),
        )
