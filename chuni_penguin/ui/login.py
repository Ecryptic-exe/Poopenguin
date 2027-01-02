from http.cookiejar import CookieJar
from typing import TYPE_CHECKING, override

import discord.ui
import httpx
import httpx_aiohttp
from discord import Interaction
from discord.abc import MISSING
from discord.ext.commands import Context

from chuni_penguin.adapters.chunithm_net._hooks import _AUTHENTICATION_URL
from chuni_penguin.logging import logger
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

from ._base import MessageKwargs, PenguinView
from .dismiss import CloseView
from .owner_view import send_view_message

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


class SegaIDLoginModal(discord.ui.Modal, title="Login with SEGA ID"):
    def __init__(
        self,
        code: str,
        *,
        title: str = MISSING,
        timeout: float | None = None,
        custom_id: str = MISSING,
        ctx=None,
    ) -> None:
        super().__init__(
            title=ui_text(ctx, "Login with SEGA ID") if title is MISSING else title,
            timeout=timeout,
            custom_id=custom_id,
        )
        self.ctx = ctx
        self.username = discord.ui.TextInput(min_length=1)
        self.password = discord.ui.TextInput(min_length=1)
        self.otp = discord.ui.TextInput(min_length=6, max_length=6, required=False)
        for text, component in (
            ("SEGA ID username", self.username),
            ("SEGA ID password", self.password),
            ("Two-factor authentication code (if enabled)", self.otp),
        ):
            self.add_item(
                discord.ui.Label(text=ui_text(ctx, text), component=component)
            )

        self.code = code

    # The client attached to the interaction is definitely ChuniBot.
    @override
    async def on_submit(self, interaction: Interaction["ChuniBot"]) -> None:  # pyright: ignore[reportIncompatibleMethodOverride]
        await interaction.response.defer(ephemeral=True)

        jar = CookieJar()

        async with httpx.AsyncClient(
            cookies=jar,
            timeout=httpx.Timeout(timeout=60.0),
            transport=httpx_aiohttp.AIOHTTPTransport(retries=5),
        ) as client:
            await client.get(_AUTHENTICATION_URL)

            resp = await client.post(
                "https://lng-tgk-aime-gw.am-all.net/common_auth/login/sid",
                data={
                    "retention": "1",
                    "sid": self.username.value,
                    "password": self.password.value,
                },
                follow_redirects=False,
            )

            location = resp.headers.get("location")
            correct_username_password = False

            if location == "https://lng-tgk-aime-gw.am-all.net/common_auth/login/otp":
                correct_username_password = True

                if not self.otp.value:
                    await send_view_message(
                        interaction,
                        embed=discord.Embed(
                            color=discord.Color.red(),
                            title=ui_text(self.ctx or interaction, "Error"),
                            description=ui_text(
                                interaction,
                                "Two-factor authentication was enabled, but a code was not provided.",
                            ),
                        ),
                        ephemeral=True,
                        view=CloseView(
                            interaction.user.id, ctx=self.ctx or interaction
                        ),
                    )
                    return

                resp = await client.post(
                    "https://lng-tgk-aime-gw.am-all.net/common_auth/login/otpauth",
                    data={"password": self.otp.value},
                    follow_redirects=False,
                )
                location = resp.headers.get("location")

            if location is None or "https://chunithm-net-eng.com" not in location:
                if correct_username_password:
                    description = ui_text(
                        interaction, "Invalid two-factor authentication code."
                    )
                else:
                    description = ui_text(
                        self.ctx or interaction, "Invalid username or password."
                    )

                await send_view_message(
                    interaction,
                    embed=discord.Embed(
                        color=discord.Color.red(),
                        title=ui_text(self.ctx or interaction, "Error"),
                        description=description,
                    ),
                    ephemeral=True,
                    view=CloseView(interaction.user.id, ctx=self.ctx or interaction),
                )
                return

            clal = client.cookies.get("clal", domain="lng-tgk-aime-gw.am-all.net")

            if clal is None:
                await send_view_message(
                    interaction,
                    embed=discord.Embed(
                        color=discord.Color.red(),
                        title=ui_text(self.ctx or interaction, "Failed to login"),
                    ),
                    ephemeral=True,
                    view=CloseView(interaction.user.id, ctx=self.ctx or interaction),
                )
                return

            interaction.client.dispatch(f"chunithm_login_{self.code}", clal)

            await send_view_message(
                interaction,
                embed=discord.Embed(
                    color=discord.Color.blurple(),
                    description=t(
                        get_chunithm_language(self.ctx or interaction),
                        "Player card submitted for verification.",
                        "已送出玩家卡驗證請求。",
                    ),
                ),
                ephemeral=True,
                view=CloseView(interaction.user.id, ctx=self.ctx or interaction),
            )

    @override
    async def on_error(self, interaction: Interaction, error: Exception, /) -> None:
        if isinstance(error, discord.NotFound):
            return

        await logger.aexception(
            "error in SEGA ID login modal",
            tag="error_sega_id_login_modal",
            exc_info=error,
        )


class LoginFlowView(PenguinView):
    def __init__(self, ctx: Context, code: str, server: str | None = None):
        super().__init__(ctx, timeout=300)
        self.code = code
        self.login_with_sega_id.label = ui_text(ctx, "Login with SEGA ID")

    @override
    async def _before_start(self, *, content: str | None = None) -> MessageKwargs:
        language = get_chunithm_language(self.ctx)
        return {
            "embed": discord.Embed(
                color=discord.Color.blurple(),
                title=t(
                    language,
                    "Link CHUNITHM-NET International",
                    "連結 CHUNITHM-NET 國際版",
                ),
                description=t(
                    language,
                    "The bot handles your SEGA ID, password and any two-factor code. "
                    "It saves a login cookie for score lookups after verifying your player card.",
                    "Bot 會處理你的 SEGA ID、密碼及選填的二階段驗證碼。"
                    "玩家卡驗證成功後會儲存登入 Cookie 供查分。",
                ),
            )
        }

    @discord.ui.button(
        label="Login with SEGA ID", style=discord.ButtonStyle.primary, row=4
    )
    async def login_with_sega_id(self, interaction: Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(
            SegaIDLoginModal(self.code, timeout=self.timeout, ctx=self.ctx)
        )
