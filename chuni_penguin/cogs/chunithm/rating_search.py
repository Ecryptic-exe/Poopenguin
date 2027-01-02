"""Search song metadata without opening a chart worker."""

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from chuni_penguin.services.rating_catalog import LocalRatings
from chuni_penguin.ui.song_lookup import lookup

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


class RatingSearchCog(commands.Cog, name="RatingSearch"):
    def __init__(self, bot: "ChuniBot"):
        self.bot = bot
        self.local = LocalRatings(bot)

    @app_commands.command(
        name="song_search",
        description="Search for a song and its available difficulties",
    )
    @app_commands.describe(query="Song title, alias or fragment")
    async def song_search(self, interaction: discord.Interaction, query: str):
        view = await lookup(self.local, interaction, query)
        await interaction.response.send_message(
            view.content,
            view=view,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )


async def setup(bot: "ChuniBot"):
    await bot.add_cog(RatingSearchCog(bot))
