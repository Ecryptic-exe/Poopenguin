"""User-invoked score reads into the existing local cache."""

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from chuni_penguin import flags
from chuni_penguin.adapters.errors import MaintenanceError
from chuni_penguin.cogs.chunithm.dailyupdate import authentication_failed
from chuni_penguin.context import PenguinContext
from chuni_penguin.logging import logged_app_command, logged_prefix_command
from chuni_penguin.services.native_scores import AccountChanged, PartialScoreSync
from chuni_penguin.services.player_sources import PlayerSourceService, SourceError
from chuni_penguin.ui.account_state import sync_changed_notice
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


class ScoreSyncCog(commands.Cog, name="ScoreSync"):
    def __init__(self, bot: "ChuniBot"):
        self.accounts = bot.services.accounts
        self.sources = PlayerSourceService(bot.services.database)

    @flags.command("sync", aliases=["refresh", "update"])
    @commands.cooldown(2, 60, commands.BucketType.user)
    @logged_prefix_command
    async def sync(self, ctx: PenguinContext):
        """Sync your own CHUNITHM-NET best scores and recent plays."""
        await self._sync_impl(ctx)

    @app_commands.command(name="sync", description="Sync your own CHUNITHM-NET scores.")
    @app_commands.checks.cooldown(2, 60)
    @logged_app_command
    async def sync_slash(self, interaction: discord.Interaction["ChuniBot"]):
        await self._sync_impl(await PenguinContext.from_interaction(interaction))

    async def _sync_impl(self, ctx: PenguinContext):
        await ctx.defer(ephemeral=True)
        language = get_chunithm_language(ctx)
        try:
            _, recent, bests = await self.sources.sync_native(
                ctx.author.id, "net", self.accounts.network(ctx, chunithm_net=True)
            )
        except AccountChanged:
            message = sync_changed_notice(ctx)
        except PartialScoreSync as error:
            if authentication_failed(error.__cause__):
                message = t(language, "Run /login again.", "請重新 /login。")
            else:
                message = t(
                    language,
                    "Incomplete NET read. Try again later.",
                    "NET 成績未讀取完整，請稍後再試。",
                )
        except MaintenanceError:
            message = t(language, "NET is under maintenance.", "NET 維護中。")
        except TimeoutError:
            message = t(
                language,
                "NET timed out. Try again later.",
                "NET 連線逾時，請稍後再試。",
            )
        except SourceError:
            message = t(
                language,
                "A NET sync is already in progress.",
                "NET 同步中，請稍後再試。",
            )
        except Exception as error:  # Never echo a response body or cookie.
            if authentication_failed(error):
                message = t(language, "Run /login again.", "請重新 /login。")
            else:
                message = t(
                    language,
                    "NET sync failed. Try again later.",
                    "NET 同步失敗，請稍後再試。",
                )
        else:
            message = t(
                language,
                f"Personal bests {bests:,} · Recent plays {recent:,}",
                f"個人最佳 {bests:,} 筆 · 最近遊玩 {recent:,} 筆",
            )
        await ctx.respond_or_edit(message)


async def setup(bot: "ChuniBot"):
    await bot.add_cog(ScoreSyncCog(bot))
