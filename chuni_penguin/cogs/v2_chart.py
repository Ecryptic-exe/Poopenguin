"""Shared chart additions and source-tag discovery; canonical search stays in A."""

import discord
from discord import app_commands
from discord.ext import commands

from chuni_penguin.context import PenguinContext
from chuni_penguin.repositories.chart_annotations import ChartAnnotationRepository
from chuni_penguin.services.phase1_charts import Phase1Charts
from chuni_penguin.ui import EmbedPaginationView
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text


class ChartCog(commands.Cog, name="V2Chart"):
    def __init__(self, bot):
        self.bot = bot
        self.service = Phase1Charts(
            allow_network=not bot.offline,
            annotations=ChartAnnotationRepository(
                bot.database.mapping_read_sessionmaker
            ),
        )
        bot.phase1_charts = self.service

    async def cog_unload(self):
        await self.service.close()
        if getattr(self.bot, "phase1_charts", None) is self.service:
            self.bot.phase1_charts = None

    @app_commands.command(name="tags", description="Find charts by community tag.")
    async def tags(self, interaction: discord.Interaction, tag: str):
        await interaction.response.defer(ephemeral=True)
        rows = await self.service.tag_matches(tag)
        language = get_chunithm_language(interaction)
        if not rows:
            await interaction.followup.send(
                t(language, "No matching tags.", "沒有符合的標籤。"), ephemeral=True
            )
            return
        title = f"{ui_text(language, '人工標籤')} · {discord.utils.escape_markdown(tag[:80])}"
        embeds = []
        for start in range(0, len(rows), 10):
            lines = []
            for _, row in rows[start : start + 10]:
                name = discord.utils.escape_markdown(row["title"])
                tags = [label for label in row.get("tags", []) if label != tag]
                suffix = " · " + ", ".join(tags) if tags else ""
                lines.append(f"**{name}** · {row['difficulty']}{suffix}")
            embeds.append(
                discord.Embed(title=title, description="\n".join(lines)[:4000])
            )
        view = EmbedPaginationView(
            await PenguinContext.from_interaction(interaction), embeds
        )
        view._panel_own_navigation = True
        await view.start(ephemeral=True)


async def setup(bot):
    await bot.add_cog(ChartCog(bot))
