"""On-demand Rating Bot charts, alongside the existing /rating calculator."""

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from chuni_penguin.services.rating_catalog import local_ratings
from chuni_penguin.services.rating_search import DIFFICULTIES, rating_matches
from chuni_penguin.ui.owner_view import edit_view_message
from chuni_penguin.ui.rating_chart import RatingChoiceView, deliver_rating_chart
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


class RatingAnalysisCog(commands.Cog, name="RatingAnalysis"):
    def __init__(self, bot: "ChuniBot"):
        self.service = local_ratings(bot)

    async def _index(self, interaction):
        return await self.service.index(interaction.guild_id)

    @app_commands.command(
        name="rating_chart",
        description="Analyze a chart’s score distribution · 查看譜面成績分佈",
    )
    @app_commands.describe(
        song="Song title, alias or local id:123 · 曲名、別名或本機編號 id:123",
        difficulty="Chart difficulty · 譜面難度",
        source="Analysis source · 分析來源",
        detailed="Show the full range instead of the focused chart · 顯示完整圖，預設為聚焦圖",
    )
    @app_commands.choices(
        source=[
            app_commands.Choice(name="Both · 兩站比較", value="mixed"),
            app_commands.Choice(name="Chunilib", value="lib"),
            app_commands.Choice(name="Chunirec", value="rec"),
        ],
        difficulty=[
            app_commands.Choice(name=difficulty, value=difficulty)
            for difficulty in DIFFICULTIES
        ],
    )
    @app_commands.checks.cooldown(1, 5, key=lambda interaction: interaction.user.id)
    async def rating_chart(
        self,
        interaction: discord.Interaction,
        song: str,
        difficulty: str = "MASTER",
        *,
        detailed: bool = False,
        source: str = "mixed",
    ):
        await interaction.response.defer(thinking=True)
        language = get_chunithm_language(interaction)
        if source not in ("mixed", "lib", "rec") or difficulty not in DIFFICULTIES:
            await interaction.edit_original_response(
                content=t(
                    language,
                    "Choose a listed source and difficulty.",
                    "請選擇清單中的分析來源和難度。",
                ),
                view=None,
            )
            return

        search = await self._index(interaction)
        query = song.strip()
        matches = rating_matches(search, query, exact_only=True) if query else []
        if matches:
            songs = [item for item in matches if difficulty in item.difficulties]
            if not songs:
                available = sorted(
                    {diff for match in matches for diff in match.difficulties},
                    key=DIFFICULTIES.index,
                )
                await interaction.edit_original_response(
                    content=t(language, "Available difficulties", "可選難度")
                    + " · "
                    + ", ".join(available),
                    view=None,
                )
                return
            if len(songs) == 1:
                await deliver_rating_chart(
                    interaction,
                    songs[0],
                    difficulty,
                    self.service,
                    origin=interaction,
                    detailed=detailed,
                    source=source,
                )
                return
        else:
            songs = rating_matches(search, query, difficulty) if query else []
        if not songs:
            await interaction.edit_original_response(
                content=t(language, "No matches.", "查無歌曲。"), view=None
            )
            return
        view = RatingChoiceView(
            songs[:25],
            difficulty,
            interaction,
            self.service,
            detailed=detailed,
            language=language,
            source=source,
        )
        await edit_view_message(
            interaction, view=view, allowed_mentions=discord.AllowedMentions.none()
        )

    @rating_chart.autocomplete("song")
    async def complete_song(self, interaction: discord.Interaction, current: str):
        difficulty = getattr(interaction.namespace, "difficulty", "MASTER") or "MASTER"
        if difficulty not in DIFFICULTIES:
            return []
        search = await self._index(interaction)
        query = current.strip()
        exact = rating_matches(search, query, exact_only=True)
        if exact:
            songs = [song for song in exact if difficulty in song.difficulties][:25]
        else:
            songs = rating_matches(search, query, difficulty)
        titles = [song.title[:100] for song in songs]
        return [
            app_commands.Choice(
                name=f"{title[:76]} · #{song.song_id}"
                if titles.count(title) > 1
                else title,
                value="id:" + song.song_id,
            )
            for title, song in zip(titles, songs, strict=True)
        ]


async def setup(bot: "ChuniBot"):
    await bot.add_cog(RatingAnalysisCog(bot))
