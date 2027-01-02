import asyncio
import contextlib
import io
from asyncio import TimeoutError
from http.cookiejar import Cookie as HTTPCookie
from http.cookiejar import LWPCookieJar
from secrets import SystemRandom
from typing import TYPE_CHECKING, Optional

import discord
from discord import Interaction, app_commands
from discord.ext import commands
from discord.ext.commands import Context
from sqlalchemy import Executable, update
from sqlalchemy.dialects.sqlite import insert

from chuni_penguin.adapters.chunithm_net import ChunithmNetAdapter
from chuni_penguin.adapters.chunithm_net.utils import is_valid_clal
from chuni_penguin.adapters.errors import AuthenticationError, NetworkError
from chuni_penguin.config import config
from chuni_penguin.context import PenguinContext
from chuni_penguin.database import Cookie
from chuni_penguin.logging import logged_app_command, logged_prefix_command, logger
from chuni_penguin.services.net_session import clear_net_session, record_net_login
from chuni_penguin.ui import LoginFlowView
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


class AuthCog(commands.Cog, name="Auth"):
    def __init__(self, bot: "ChuniBot") -> None:
        self.bot = bot
        self.utils = self.bot.utils
        self.random = SystemRandom()

    async def _write_net_account(
        self,
        user_id: int,
        statement: Executable,
        *,
        login_cookie: str | None = None,
        profile=None,
    ) -> None:
        from chuni_penguin.services.net_scores import invalidate_net_database

        # A queued transaction can commit even if its caller leaves the panel.
        # Keep the account lock until the write and cache invalidation agree.
        database = self.bot.database
        write = asyncio.ensure_future(database.writer.execute(statement))
        cancelled = None
        while not write.done():
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError as error:
                cancelled = error
        write.result()
        invalidate_net_database(database, user_id)
        if login_cookie is None:
            clear_net_session(database, user_id)
        else:
            entry = record_net_login(database, user_id, login_cookie, profile)
            get_cog = getattr(self.bot, "get_cog", None)
            daily = get_cog("DailyUpdate") if get_cog else None
            if daily is not None and entry and entry.daily_login:
                # Account writes are serialized by user_locks. Complete the
                # marker before releasing that lock, even on cancellation.
                marker = asyncio.create_task(
                    asyncio.to_thread(
                        daily.store.mark_verified_login, user_id, entry.daily_login
                    )
                )
                while not marker.done():
                    try:
                        await asyncio.shield(marker)
                    except asyncio.CancelledError as error:
                        cancelled = error
                    except OSError:
                        break
                if marker.exception() is not None:
                    await logger.awarning(
                        "Daily login marker unavailable",
                        error_type=type(marker.exception()).__name__,
                    )
        if cancelled is not None:
            raise cancelled

    @commands.hybrid_command(name="logout", extras={"invoke_on_edit": False})
    @logged_prefix_command
    async def logout(self, ctx: PenguinContext, *, invalidate: bool = False):
        """Logs you out of the bot.

        Parameters
        ----------
        invalidate: bool
            Signs out from CHUNITHM-NET, making the token unusable.
        """
        accounts = self.bot.services.accounts
        if accounts.user_locks[ctx.author.id].locked():
            await ctx.reply(ui_text(ctx, "帳號正在同步或變更，請稍後再登出。"))
            return
        async with accounts.user_locks[ctx.author.id]:
            if accounts.active_users.get(ctx.author.id, 0):
                await ctx.reply(
                    ui_text(ctx, "請先關閉正在使用帳號的成績分頁，再登出。")
                )
                return
            await self._logout_unlocked(ctx, invalidate=invalidate)

    async def _logout_unlocked(self, ctx, *, invalidate=False):
        msg = ui_text(ctx, "Successfully logged out.")

        if invalidate:
            logged_out = False

            with contextlib.suppress(AuthenticationError):
                async with ctx.bot.chunithm_networks._network_unlocked(
                    ctx, ctx.author.id, chunithm_net=True
                ) as client:
                    await client.logout()
                    logged_out = True

            if not logged_out:
                await logger.awarning(
                    "Could not sign user out of CHUNITHM-NET",
                    tag="chunithm_net_logout_failed",
                    user_id=ctx.author.id,
                )
                msg = t(
                    get_chunithm_language(ctx),
                    "Unlinked here. CHUNITHM-NET sign-out failed.",
                    "已解除本機連結。CHUNITHM-NET 登出失敗。",
                )

        async with ctx.typing():
            stmt = (
                update(Cookie)
                .where(Cookie.discord_id == ctx.author.id)
                .values(cookie="")
            )
            await self._write_net_account(ctx.author.id, stmt)

        if getattr(ctx, "interaction", None) is not None:
            from chuni_penguin.ui.panel import show_account

            await show_account(ctx, notice=msg)
        else:
            await ctx.reply(msg, mention_author=False)

    async def _verify_and_login(self, id: int, clal: str) -> Optional[Exception]:
        async with self.bot.services.accounts.user_locks[id]:
            if self.bot.services.accounts.active_users.get(id, 0):
                return AuthenticationError(
                    ui_text(
                        getattr(self, "ctx", None),
                        "請先關閉正在使用帳號的成績分頁，再重新登入。",
                    )
                )
            return await self._verify_and_login_unlocked(id, clal)

    async def _verify_and_login_unlocked(
        self, id: int, clal: str
    ) -> Optional[Exception]:
        if clal.startswith("clal="):
            clal = clal[5:]

        cookie = HTTPCookie(
            version=0,
            name="clal",
            value=clal,
            port=None,
            port_specified=False,
            domain="lng-tgk-aime-gw.am-all.net",
            domain_specified=True,
            domain_initial_dot=False,
            path="/common_auth",
            path_specified=True,
            secure=False,
            expires=3856586927,  # 2092-03-17 10:08:47Z
            discard=False,
            comment=None,
            comment_url=None,
            rest={},
        )
        jar = LWPCookieJar()
        jar.set_cookie(cookie)
        raw_jar = f"#LWP-Cookies-2.0\n{jar.as_lwp_str()}"

        async with ChunithmNetAdapter(
            self.bot.database,
            id,
            raw_jar,
            limiter=self.bot.chunithm_networks.chunithm_net_limiter,
        ) as client:
            try:
                profile = await client.get_minimal_profile()
            except NetworkError as e:
                return e

        login_cookie = client.lwp_cookie_jar
        query = insert(Cookie).values(
            discord_id=id, cookie=login_cookie, kamaitachi_token=None
        )
        query = query.on_conflict_do_update(
            index_elements=[Cookie.discord_id], set_={"cookie": query.excluded.cookie}
        )
        await self._write_net_account(
            id,
            query,
            login_cookie=login_cookie,
            profile=profile if getattr(client, "discord_id", id) == id else None,
        )

        return None

    @commands.hybrid_command("login")
    @logged_prefix_command
    async def login(self, ctx: PenguinContext, clal: Optional[str] = None):
        """Link with your CHUNITHM-NET account.

        You must enable direct messages with the bot. Alternatively, use the slash
        command variant, `/login`.

        Parameters
        ----------
        clal: Optional[str]
            IGNORE IF YOU DON'T KNOW WHAT THIS IS FOR. You will get instructions on how to log in.
        """

        if (
            ctx.interaction is not None
            and ctx.guild is not None
            and not ctx.interaction.response.is_done()
        ):
            await ctx.interaction.response.defer(ephemeral=True, thinking=True)

        channel = ctx.channel

        await logger.adebug(
            "Received login request",
            tag="login_request_received",
            user_id=ctx.author.id,
            user_name=ctx.author.name,
        )

        # if message in guild and is text command
        if ctx.guild is not None and ctx.interaction is None:
            please_delete_message = ""

            if clal is not None:
                try:
                    await logger.adebug(
                        "Attempting to delete message for containing a token",
                        tag="attempt_delete_message_exposing_keys",
                        guild_id=ctx.guild.id if ctx.guild else None,
                        channel_id=ctx.channel.id,
                        user_id=ctx.author.id,
                        message_id=ctx.message.id,
                    )

                    await ctx.message.delete()
                except discord.errors.HTTPException:
                    await logger.awarning(
                        "Could not delete message with token exposed",
                        tag="failed_delete_message_exposing_keys",
                        guild_id=ctx.guild.id if ctx.guild else None,
                        channel_id=ctx.channel.id,
                        user_id=ctx.author.id,
                        message_id=ctx.message.id,
                    )

                    please_delete_message = t(
                        get_chunithm_language(ctx),
                        " Delete the message and sign out of CHUNITHM-NET to revoke the exposed session.",
                        "請刪除含登入資料的訊息並登出 CHUNITHM-NET。",
                    )

            await logger.adebug(
                "Sending login instructions",
                tag="send_login_instructions",
                user_id=ctx.author.id,
            )

            channel = (
                ctx.author.dm_channel
                if ctx.author.dm_channel
                else await ctx.author.create_dm()
            )

            await ctx.respond_or_edit(
                t(
                    get_chunithm_language(ctx),
                    "Check your DMs to sign in.",
                    "請到私訊登入。",
                )
                + please_delete_message
            )
        elif clal is not None and is_valid_clal(clal):
            if await self._verify_and_login(ctx.author.id, clal) is None:
                await logger.adebug(
                    "User logged in.", tag="user_logged_in", user_id=ctx.author.id
                )

                return await ctx.respond_or_edit(
                    embed=discord.Embed(
                        color=discord.Color.green(),
                        title=ui_text(ctx, "Successfully logged in"),
                    ),
                )

            await logger.adebug(
                "Invalid token provided.",
                tag="user_invalid_token_provided",
                user_id=ctx.author.id,
            )

            msg = ui_text(ctx, "Failed to login")
            raise commands.CommandError(msg)

        passcode = str(self.random.randrange(10**5, 10**6))
        view = LoginFlowView(ctx, passcode, config.web.base_url)

        await logger.adebug(
            "Initiating login flow",
            tag="login_flow_start",
            user_id=ctx.author.id,
        )

        if ctx.channel == channel or ctx.interaction is not None:
            msg = await view.start()
        else:
            try:
                msg = await view.start_in(channel)
            except discord.errors.Forbidden:
                await logger.awarning(
                    "could not send login instructions",
                    tag="error_dm_login",
                    user_id=ctx.author.id,
                )
                return None

        try:
            from chuni_penguin.ui.panel import finish_login, waiting_for_login

            async with waiting_for_login(ctx):
                clal = await self.bot.wait_for(
                    f"chunithm_login_{passcode}", timeout=300
                )

            if await self._verify_and_login(ctx.author.id, clal) is None:  # type: ignore[reportGeneralTypeIssues]
                await logger.adebug(
                    "User logged in.", tag="user_logged_in", user_id=ctx.author.id
                )

                await finish_login(
                    ctx,
                    msg,
                    discord.Embed(
                        color=discord.Color.green(),
                        title=ui_text(ctx, "Successfully logged in"),
                    ),
                )
            else:
                await logger.adebug(
                    "Invalid token provided.",
                    tag="user_invalid_token_provided",
                    user_id=ctx.author.id,
                )

                await finish_login(
                    ctx,
                    msg,
                    discord.Embed(
                        color=discord.Color.red(),
                        title=ui_text(ctx, "Failed to login"),
                    ),
                )
        except TimeoutError:
            await logger.awarning(
                "Login flow timed out.", tag="login_flow_timeout", user_id=ctx.author.id
            )

            await finish_login(
                ctx,
                msg,
                discord.Embed(
                    color=discord.Color.yellow(),
                    title=t(
                        get_chunithm_language(ctx), "Login timed out.", "登入已逾時。"
                    ),
                ),
            )

    @commands.command("token")
    @commands.dm_only()
    @logged_prefix_command
    async def token(self, ctx: Context):
        """Show your current token.

        Useful for logging into other bots, but DO NOT show it to other people.
        """

        async with ctx.typing():
            value = await self.token_value(ctx.author.id)
        await ctx.reply(
            ui_text(ctx, "你的登入權杖：||{0}||（點擊顯示，請勿分享給他人。）", value),
            mention_author=False,
        )

    async def token_value(self, user_id):
        raw_jar = await self.utils.login_check(user_id)
        jar = LWPCookieJar()
        jar._really_load(
            io.StringIO(raw_jar), "?", ignore_discard=False, ignore_expires=False
        )
        for cookie in jar:
            if cookie.name == "clal" and cookie.domain == "lng-tgk-aime-gw.am-all.net":
                return cookie.value
        raise commands.CommandError(
            ui_text(
                getattr(self, "ctx", None),
                "Could not find your token. This is probably a bug.",
            )
        )

    @app_commands.command(name="token", description="Show your current token.")
    @logged_app_command
    async def token_slash(self, interaction: Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)

        raw_jar = await self.utils.login_check(interaction.user.id)
        jar = LWPCookieJar()
        jar._really_load(  # pyright: ignore[reportAttributeAccessIssue]
            io.StringIO(raw_jar), "?", ignore_discard=False, ignore_expires=False
        )

        for cookie in jar:
            if cookie.name == "clal" and cookie.domain == "lng-tgk-aime-gw.am-all.net":
                await interaction.followup.send(
                    content=ui_text(
                        interaction,
                        "你的登入權杖：||{0}||（點擊顯示，請勿分享給他人。）",
                        cookie.value,
                    ),
                    ephemeral=True,
                )
                return

        msg = ui_text(interaction, "Could not find your token. This is probably a bug.")
        raise app_commands.AppCommandError(msg)


async def setup(bot: "ChuniBot") -> None:
    await bot.add_cog(AuthCog(bot))
