"""Resolve a deferred analysis selection into the shared song card."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import discord

from chuni_penguin.context import PenguinContext
from chuni_penguin.services.rating_search import DIFF_CODES
from chuni_penguin.ui.owner_view import (
    bind_owner_view,
    edit_view_message,
    private_notice,
)
from chuni_penguin.ui.song_details import SongDetailsView
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t

if TYPE_CHECKING:
    from chuni_penguin.services.rating_catalog import LocalRatings
    from vendor.rating_bot.ratingbot.catalog import Song as CatalogSong


_SIGNAL_LABELS = {
    "個人差：": "Player spread · ",
    "相對特化：": "Specialization · ",
    "吃分：": "Rating advantage · ",
    "未達持續門檻": "no sustained signal",
    "資料不足": "not enough data",
    "有傾向": "moderate",
    "中等": "medium",
    "大": "large",
    "強": "strong",
    "（明顯）": " (clear) ",
    "（估計）": " (estimated) ",
    "、": ", ",
    "；": " · ",
}


def rating_summary(ctx, result) -> str:
    """Translate only the engine's fixed labels, keeping its actual bands and ranges."""
    lines = result.get("numeric_summary", {}).get("compact_lines", ())
    summary = "\n".join(lines)
    language = ctx if isinstance(ctx, str) else get_chunithm_language(ctx)
    if language == "chinese":
        return summary
    for label, translated in _SIGNAL_LABELS.items():
        summary = summary.replace(label, translated)
    return re.sub(r" 等(\d+)段", r" (\1 intervals)", summary)


async def deliver_rating_chart(
    interaction: discord.Interaction,
    song: CatalogSong,
    difficulty: str,
    service: LocalRatings,
    *,
    origin: discord.Interaction,
    detailed: bool,
    source: str,
):
    local = await service.selected_song(song, difficulty)
    if local is None:
        await edit_view_message(
            interaction,
            content=t(
                get_chunithm_language(origin),
                "This chart is no longer available. Search again with /rating_chart.",
                "此譜面已無法使用。請用 /rating_chart 重新搜尋。",
            ),
            view=None,
        )
        return
    # Component interactions do not carry the original slash command or its locale.
    ctx = await PenguinContext.from_interaction(origin)
    ctx._song_mode = "browse"
    view = SongDetailsView(
        ctx,
        [local],
        initial_tab="rating_model" if detailed else "rating",
        difficulty=next(
            code for code, name in DIFF_CODES.items() if name == difficulty
        ),
        analysis_source=source,
    )
    view.search_query = f"id:{local.id}"
    await view.start_analysis(interaction)


class RatingChoiceView(discord.ui.View):
    def __init__(
        self,
        songs: list[CatalogSong],
        difficulty: str,
        origin: discord.Interaction,
        service: LocalRatings,
        *,
        detailed: bool,
        language: str,
        source: str,
    ):
        super().__init__(timeout=120)
        self.service = service
        self.origin = origin
        self.source = source
        self.difficulty, self.detailed = difficulty, detailed
        self.songs = {song.song_id: song for song in songs}
        self.select = discord.ui.Select(
            placeholder=t(language, "Choose a song", "選擇歌曲"),
            options=[
                discord.SelectOption(
                    label=song.title[:100],
                    value=song.song_id,
                    description=f"{difficulty} · #{song.song_id}",
                )
                for song in songs
            ],
        )
        self.select.callback = self.selected
        self.add_item(self.select)
        bind_owner_view(self, origin.user.id, ctx=language)

    async def selected(self, interaction: discord.Interaction):
        if not await self.interaction_check(interaction):
            return
        values = self.select.values
        if self.is_finished() or len(values) != 1 or values[0] not in self.songs:
            await private_notice(interaction, self._owner_ctx, "已關閉。")
            return
        song = self.songs[values[0]]
        self.stop()
        await interaction.response.defer()
        await deliver_rating_chart(
            interaction,
            song,
            self.difficulty,
            self.service,
            origin=self.origin,
            detailed=self.detailed,
            source=self.source,
        )
