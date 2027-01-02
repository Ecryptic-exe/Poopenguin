"""Cumulative daily changes from manual CHUNITHM-NET observations."""

import asyncio
from datetime import date as Date
from typing import TYPE_CHECKING

from discord import app_commands
from discord.ext import commands

from chuni_penguin.adapters.chunithm_net.adapter import complete_score_read
from chuni_penguin.adapters.errors import AuthenticationError, MaintenanceError
from chuni_penguin.context import PenguinContext
from chuni_penguin.logging import logger
from chuni_penguin.services.dailyupdate import (
    MissingSnapshotError,
    SnapshotStorageError,
    SnapshotStore,
    current_time,
    fetch_snapshot,
    has_changes,
    historical_pair,
    window_start,
)
from chuni_penguin.services.native_scores import AccountChanged, session_rejected
from chuni_penguin.services.net_session import begin_net_sync, current_net_session
from chuni_penguin.services.net_sync import SyncBusy, sync_slot
from chuni_penguin.ui.dailyupdate import DailyUpdateView
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


def authentication_failed(error: Exception) -> bool:
    return isinstance(error, commands.CommandError) or session_rejected(error)


class DailyUpdateCog(commands.Cog, name="DailyUpdate"):
    def __init__(self, bot: "ChuniBot"):
        self.bot = bot
        self.accounts = bot.services.accounts
        self.store = SnapshotStore()

    async def _cookie(self, user_id):
        saved = await self.accounts.database.cookies.get_by_discord_id(user_id)
        return saved.cookie if saved is not None else ""

    async def _history(self, user_id):
        try:
            return await asyncio.to_thread(self.store.load, user_id)
        except OSError as error:
            msg = "Dailyupdate history could not be read."
            raise SnapshotStorageError(msg) from error

    async def _mark_expired(self, user_id, login):
        try:
            # The account manager may refresh its jar even during a failed
            # request. Mark the current stored jar, never log its contents.
            cookie = await self._cookie(user_id)
            await asyncio.to_thread(
                self.store.mark_session_expired, user_id, cookie, login
            )
        except Exception as error:  # noqa: BLE001 - advisory metadata must not hide the authentication error
            await logger.awarning(
                "Dailyupdate session marker could not be saved",
                user_id=user_id,
                error_type=type(error).__name__,
            )

    async def _capture(self, user_id, context):
        if context.author.id != user_id:
            raise AuthenticationError("Use your own account.")
        database = self.accounts.database
        with sync_slot(database, user_id):
            ticket = begin_net_sync(database, user_id)

            async def validate_write(_session):
                if current_net_session(database, user_id) is not ticket:
                    raise AccountChanged

            history = await self._history(user_id)
            cookie = await self._cookie(user_id)
            expired, login = await asyncio.to_thread(
                self.store.login_state, user_id, cookie, ticket.daily_login
            )
            await validate_write(None)
            if expired:
                msg = "The stored CHUNITHM-NET session needs /login again."
                raise AuthenticationError(msg)
            try:
                async with (
                    asyncio.timeout(720),
                    complete_score_read(validate_write=validate_write),
                ):
                    await validate_write(None)
                    current = await fetch_snapshot(self.accounts, context)
                    await validate_write(None)
                    key = current.window_start.date().isoformat()
                    previous = history.for_login(key, login)
                    if (
                        previous
                        and not previous.latest.charts.keys() <= current.charts.keys()
                    ):
                        raise SnapshotStorageError("Incomplete NET chart list.")
            except Exception as error:
                if authentication_failed(error):
                    async with self.accounts.user_locks[user_id]:
                        active = current_net_session(database, user_id)
                        # A rejected session can replace the original ticket.
                        # A new login must never inherit the old expiry marker.
                        if active is not ticket and not (active and active.rejected):
                            raise AccountChanged from None
                        await self._mark_expired(user_id, login)
                raise
            # Do not hold the login lock while fetching from the network. It
            # is needed only for the final check and the local publication.
            async with self.accounts.user_locks[user_id]:
                await validate_write(None)
                saved = await self._publish(user_id, history, current)
                return saved, previous is None

    async def _publish(self, user_id, history, current):
        write = asyncio.create_task(
            asyncio.to_thread(self.store.save, user_id, history, current)
        )
        try:
            saved = await asyncio.shield(write)
        except asyncio.CancelledError:
            # Keep the user's lock until the disk write has finished.
            await asyncio.gather(write, return_exceptions=True)
            raise
        except OSError as error:
            msg = "Dailyupdate snapshot could not be saved."
            raise SnapshotStorageError(msg) from error
        try:
            await asyncio.to_thread(self.store.clear_session_expired, user_id)
        except OSError as error:
            await logger.awarning(
                "Dailyupdate session marker could not be cleared",
                user_id=user_id,
                error_type=type(error).__name__,
            )
        return saved

    @commands.hybrid_command(name="dailyupdate", extras={"invoke_on_edit": False})
    @app_commands.describe(
        date="Past day window to view (YYYY-MM-DD, starts at 04:00 GMT+8)."
    )
    @commands.max_concurrency(1, per=commands.BucketType.user, wait=False)
    @commands.cooldown(1, 30, commands.BucketType.user)
    async def dailyupdate(self, ctx: PenguinContext, date: str | None = None):
        """Show cumulative changes since this day window's fixed baseline.

        Your first successful manual fetch starts tracking for this window.
        The optional date names a completed window starting at 04:00 GMT+8.
        """
        await ctx.defer(ephemeral=True)
        language = get_chunithm_language(ctx)

        async def reply(english, chinese):
            await ctx.respond_or_edit(t(language, english, chinese))

        day = None
        if date is not None:
            try:
                day = Date.fromisoformat(date)
            except ValueError:
                day = None
            if (
                day is None
                or day.isoformat() != date
                or day >= window_start(current_time()).date()
            ):
                await reply(
                    "Choose a past date in YYYY-MM-DD. The day starts at 04:00 GMT+8.",
                    "請輸入過去日期 YYYY-MM-DD。每日 04:00 GMT+8 換日。",
                )
                return
        try:
            if day is not None:
                history = await self._history(ctx.author.id)
                previous, current = historical_pair(history, day)
            else:
                saved, is_new = await self._capture(ctx.author.id, ctx)
                previous, current = saved.baseline, saved.latest
                if is_new:
                    await reply(
                        f"Tracking starts now ({previous.captured_at:%Y-%m-%d %H:%M} GMT+8).",
                        f"已從 {previous.captured_at:%Y-%m-%d %H:%M} GMT+8 開始追蹤。",
                    )
                    return
        except AccountChanged:
            await reply(
                "Your NET account changed. Check /account and try /dailyupdate again.",
                "NET 帳號已變更。請到 /account 確認帳號後重新執行 /dailyupdate。",
            )
            return
        except SyncBusy:
            await reply(
                "A NET sync is already in progress.", "NET 同步中，請稍後再試。"
            )
            return
        except TimeoutError:
            await reply("NET timed out. Try again later.", "NET 連線逾時，請稍後再試。")
            return
        except MissingSnapshotError:
            await reply(
                f"The daily report for {day} is missing.",
                f"{day} 沒有可用的每日紀錄。",
            )
            return
        except SnapshotStorageError:
            await reply(
                "Daily reports are temporarily unavailable.",
                "暫時無法讀取每日紀錄。",
            )
            return
        except MaintenanceError:
            await reply(
                "CHUNITHM-NET is under maintenance.",
                "CHUNITHM-NET 維護中。",
            )
            return
        except Exception as error:  # noqa: BLE001 - never echo or log cookies, response bodies, or raw exceptions
            if authentication_failed(error):
                await reply(
                    "Run /login again.",
                    "請重新 /login。",
                )
            else:
                await reply(
                    "CHUNITHM-NET records are temporarily unavailable.",
                    "暫時無法取得 CHUNITHM-NET 成績。",
                )
            return

        if not has_changes(previous, current):
            await reply(
                f"No changes since {previous.captured_at:%Y-%m-%d %H:%M} GMT+8.",
                f"自 {previous.captured_at:%Y-%m-%d %H:%M} GMT+8 起沒有變化。",
            )
            return
        view = DailyUpdateView(ctx, previous, current, live=day is None)
        try:
            await view.start()
        except (OSError, ValueError):
            view.stop()
            await reply(
                "Could not render the daily report.",
                "暫時無法產生每日成績圖。",
            )


async def setup(bot: "ChuniBot"):
    await bot.add_cog(DailyUpdateCog(bot))
