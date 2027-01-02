# ruff: noqa: RUF001
"""Personal NET commands and the private account panel callbacks."""

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import delete

from chuni_penguin.context import PenguinContext
from chuni_penguin.database import (
    Cookie,
    PendingKamaitachiImport,
    PersonalBest,
    PlayerSource,
    Song,
    UserConfig,
)
from chuni_penguin.logging import logged_prefix_command
from chuni_penguin.services.native_scores import AccountChanged, PartialScoreSync
from chuni_penguin.services.net_session import active_net_identity, clear_net_session
from chuni_penguin.services.player_sources import PlayerSourceService, SourceError
from chuni_penguin.services.song_id import explicit_song_id, local_song_id
from chuni_penguin.ui.account_state import partial_sync_notice, sync_changed_notice
from chuni_penguin.ui.entrypoints import (
    chart_query_complete,
    compare_entry,
    reject_obsolete_source,
    score_entry,
)
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

from .chunithm.best_plays import BestPlaysCog
from .chunithm.recent_scores import RecentScoresCog
from .chunithm.score_queries import net_song_records


class PlayersCog(commands.Cog, name="V2Players"):
    account = app_commands.Group(
        name="account", description="管理自己的 CHUNITHM-NET 帳號"
    )

    def __init__(self, bot):
        self.bot = bot
        if not hasattr(bot, "player_sources"):
            bot.player_sources = PlayerSourceService(bot.services.database)
            bot.player_sources.locks = bot.services.accounts.user_locks
        self.sources = bot.player_sources
        self.best = BestPlaysCog(bot)
        self.recent_native = RecentScoresCog(bot)

    async def cog_load(self):
        await self.best.cog_load()

    async def send_result(self, interaction, content):
        from chuni_penguin.ui.panel import show_account

        if getattr(interaction, "command", None) is None:
            await interaction.followup.send(
                embed=discord.Embed(title="CHUNITHM-NET", description=content),
                ephemeral=True,
            )
            return
        ctx = await PenguinContext.from_interaction(interaction)
        ctx._panel_private = True
        await show_account(ctx, notice=content)

    @account.command(name="status", description="查看自己的 CHUNITHM-NET 同步狀態")
    async def status(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.send_result(interaction, None)

    @account.command(
        name="delete", description="刪除自己的所有帳號憑證、成績快取與偏好"
    )
    async def delete_account(
        self, interaction: discord.Interaction, *, confirm: bool = False
    ):
        if not confirm:
            await interaction.response.send_message(
                ui_text(
                    interaction,
                    "此操作刪除自己的本機帳號、成績、偏好、譜面評價與評論者背景。確認後請指定 confirm: true；來源網站資料不受影響。",
                ),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        await self.send_result(
            interaction,
            await self.delete_own_data(interaction.user.id, interaction),
        )

    async def delete_own_data(self, user_id, ctx=None):
        """Shared confirmed deletion for the original command and account UI."""
        if self.sources.locks[user_id].locked():
            return ui_text(ctx, "帳號目前正在查詢或同步，請結束操作後重試。")
        async with self.sources.locks[user_id]:
            if self.bot.services.accounts.active_users.get(
                user_id, 0
            ) or self.sources.native_sync_active(user_id):
                return ui_text(ctx, "請先關閉正在使用帳號的成績分頁，再刪除帳號。")

            async def erase(session):
                from chuni_penguin.database import ChartReviewerProfile

                await session.execute(
                    delete(ChartReviewerProfile).where(
                        ChartReviewerProfile.discord_id == user_id
                    )
                )
                for model in (
                    PlayerSource,
                    PersonalBest,
                    Cookie,
                    UserConfig,
                    PendingKamaitachiImport,
                ):
                    await session.execute(
                        delete(model).where(model.discord_id == user_id)
                    )

            from chuni_penguin.services.net_scores import invalidate_net_database

            try:
                await self.bot.database.writer.execute_fn(erase)
            finally:
                invalidate_net_database(self.bot.database, user_id)
                clear_net_session(self.bot.database, user_id)
        return ui_text(
            ctx,
            "已刪除自己的本機帳號、成績、偏好、譜面評價與評論者背景。備份檔請由管理者依保存政策清除。",
        )

    @app_commands.command(
        name="privacy", description="設定是否允許其他 Discord 使用者查詢自己的資料"
    )
    async def privacy(self, interaction: discord.Interaction, *, share: bool = False):
        await interaction.response.defer(ephemeral=True)
        users = self.bot.services.users
        old = await users.stored_user_config(interaction.user.id)
        row = old or UserConfig(
            discord_id=interaction.user.id, synthesis_alt_jacket="default"
        )
        row.privacy_mode = not share
        await users.save_user_config(row, is_new=old is None)
        await self.send_result(
            interaction,
            ui_text(
                interaction,
                "已允許他人查詢與比較；這不會改變目前訊息的公開／私人狀態。",
            )
            if share
            else ui_text(interaction, "已設為僅本人可查詢。"),
        )

    @app_commands.command(name="sync", description="同步自己的 CHUNITHM-NET 成績")
    @app_commands.checks.cooldown(2, 60, key=lambda i: i.user.id)
    async def sync(self, interaction: discord.Interaction):
        if await reject_obsolete_source(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ctx = await PenguinContext.from_interaction(interaction)
        ctx._panel_private = True
        try:
            result = await self.sync_native(ctx, "net")
        except SourceError as exc:
            result = ui_text(interaction, str(exc))
        await self.send_result(interaction, result)

    @staticmethod
    def _require_net(ctx, source):
        if source != "net":
            msg = t(
                get_chunithm_language(ctx),
                "This option has expired. Reopen /account to use CHUNITHM-NET.",
                "這個選項已失效。請重新開啟 /account，使用 CHUNITHM-NET。",
            )
            raise SourceError(msg)

    async def source_rows(self, ctx, source, target=None, *, song_id=None):
        self._require_net(ctx, source)
        user_id = target.id if target is not None else ctx.author.id
        if user_id != ctx.author.id:
            if song_id is None:
                msg = t(
                    get_chunithm_language(ctx),
                    "Choose a song to compare scores.",
                    "請先選擇要比較的歌曲。",
                )
                raise SourceError(msg)
            config = await self.bot.services.users.fetch_user_config(user_id)
            if config is None or config.privacy_mode is not False:
                raise SourceError(ui_text(ctx, "該玩家尚未允許分享成績。"))
        if song_id is not None:
            async with self.bot.begin_db_read() as session:
                song = await session.get(Song, song_id)
            if song is None:
                return []
            records = await net_song_records(ctx, song, target)
        else:
            async with self.bot.services.accounts.network(
                ctx, user_id, chunithm_net=True
            ) as client:
                records = await client.get_all_personal_bests()
        return [
            {
                "song_id": r.song.id,
                "id": str(r.song.id),
                "title": r.song.title,
                "diff": r.chart.difficulty.short(),
                "score": r.score,
                "record": r,
            }
            for r in records
        ]

    async def sync_native(self, ctx, source):
        self._require_net(ctx, source)
        network = self.bot.services.accounts.network(
            ctx, kamaitachi=False, chunithm_net=True
        )
        try:
            _, recent, bests = await self.sources.sync_native(
                ctx.author.id, source, network
            )
        except AccountChanged:
            raise SourceError(sync_changed_notice(ctx)) from None
        except PartialScoreSync as error:
            raise SourceError(partial_sync_notice(ctx, error)) from None
        return t(
            get_chunithm_language(ctx),
            f"Personal bests {bests:,} · Recent plays {recent:,}",
            f"個人最佳 {bests:,} 筆 · 最近遊玩 {recent:,} 筆",
        )

    async def matching_rows(self, ctx, query, source, difficulty=None, target=None):
        self._require_net(ctx, source)
        identifier = explicit_song_id(query)
        if identifier is not None:
            song_id = local_song_id(identifier)
        else:
            song, _, _ = await ctx.find_song(query)
            song_id = song.id if song is not None else None
        if song_id is None:
            return []
        rows = await self.source_rows(ctx, source, target, song_id=song_id)
        return [r for r in rows if difficulty is None or r["diff"] == difficulty]

    @commands.command(name="scores", aliases=["score"])
    @logged_prefix_command
    async def scores_prefix(self, ctx: PenguinContext, *, query: str = ""):
        """Open the same song score panel as /score."""
        from chuni_penguin.ui.entrypoints import show_song_entry

        if {"-k", "--kamaitachi"}.intersection(query.split()):
            raise commands.BadArgument(
                t(
                    get_chunithm_language(ctx),
                    "Use /score to view your NET scores.",
                    "請改用 /score 查詢 NET 成績。",
                )
            )
        return await show_song_entry(ctx, query, section="score", tab="scores")

    @app_commands.command(name="score", description="查詢自己的 CHUNITHM-NET 單曲成績")
    @app_commands.autocomplete(query=chart_query_complete)
    async def score(self, interaction: discord.Interaction, query: str | None = None):
        await score_entry.callback(interaction, query)

    @app_commands.command(name="compare", description="與最近的成績訊息比較")
    async def compare(
        self, interaction: discord.Interaction, user: discord.User | None = None
    ):
        await compare_entry.callback(interaction, user)

    async def _open_records(self, interaction, render):
        if await reject_obsolete_source(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        cookie = await self.bot.database.cookies.get_by_discord_id(interaction.user.id)
        if (
            cookie is None
            or active_net_identity(
                self.bot.database, interaction.user.id, cookie.cookie
            )
            is None
        ):
            await interaction.followup.send(
                content=t(
                    get_chunithm_language(interaction),
                    "Use /login first.",
                    "請先 /login。",
                ),
                ephemeral=True,
            )
            return
        ctx = await PenguinContext.from_interaction(interaction)
        ctx._panel_private = ctx._standalone_ui = True
        await render(ctx, chunithm_net=True)

    @app_commands.command(name="b50", description="View your Best 50")
    async def b50(self, interaction: discord.Interaction):
        await self._open_records(interaction, self.best._best50_inner)

    @app_commands.command(name="recent", description="View your recent plays")
    async def recent(self, interaction: discord.Interaction):
        await self._open_records(interaction, self.recent_native._recent_inner)


async def setup(bot):
    await bot.add_cog(PlayersCog(bot))
