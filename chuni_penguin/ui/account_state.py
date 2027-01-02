# ruff: noqa: RUF001
"""Safe, read-only account state for the interactive account panel."""

from dataclasses import dataclass, field
from datetime import datetime

import discord
from sqlalchemy import select

from chuni_penguin.database import Cookie, PlayerSource
from chuni_penguin.services.native_scores import PartialScoreSync
from chuni_penguin.services.net_session import current_net_session, net_identity
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

ACCOUNT_SOURCES = (("CHUNITHM-NET", "net"),)


@dataclass(frozen=True, slots=True)
class AccountSourceState:
    """Display and action state that contains no account credentials or payloads."""

    key: str
    label: str
    linked: bool
    status: str
    last_sync: str | None
    can_sync: bool
    can_unlink: bool
    can_logout: bool
    can_token: bool
    primary_label: str | None
    primary_action: str | None
    notice: str | None = None
    needs_attention: bool = False
    profile_marker: object | None = field(default=None, repr=False, compare=False)

    @property
    def display_name(self) -> str:
        return self.label


@dataclass(frozen=True, slots=True)
class AccountState:
    sources: tuple[AccountSourceState, ...]

    def source(self, key: str) -> AccountSourceState | None:
        """Only NET can be resolved, including on cards from previous versions."""
        if key != "net":
            return None
        return next((source for source in self.sources if source.key == key), None)


def _sync_status(status: str | None, ctx=None) -> str | None:
    if status is None:
        return None
    return {
        "partial; recent scores read": t(
            get_chunithm_language(ctx),
            "Sync incomplete · Some data read",
            "同步未完成 · 已讀取部分資料",
        ),
        "failed": ui_text(ctx, "同步失敗"),
        "synced": ui_text(ctx, "已同步"),
        "failed; previous snapshot retained": ui_text(ctx, "同步失敗"),
        "failed; partial cache possible": ui_text(ctx, "同步失敗"),
    }.get(status)


async def load_account_state(ctx) -> AccountState:
    """Read the caller's account rows and return only safe UI-facing state."""
    database = getattr(ctx.bot, "database", None)
    previous = current_net_session(database, ctx.author.id)
    async with ctx.bot.begin_db_read() as db:
        row = (
            await db.execute(
                select(PlayerSource.status, PlayerSource.synced_at).where(
                    PlayerSource.discord_id == ctx.author.id,
                    PlayerSource.source == "net",
                )
            )
        ).one_or_none()
        cookie = await db.scalar(
            select(Cookie.cookie).where(Cookie.discord_id == ctx.author.id)
        )

    identity = net_identity(cookie)
    entry = current_net_session(database, ctx.author.id)
    if entry is not None and entry.identity != identity:
        # A stale read must not hide a concurrent, newer sign-in.
        if entry is previous:
            entry.forget_profile()
        entry = None
    expired = bool(entry and entry.rejected)
    usable = identity is not None and not expired
    linked = bool(cookie)
    status_code = row.status if row and not (entry and entry.just_linked) else None
    if usable:
        status = _sync_status(status_code, ctx) or ui_text(ctx, "已連結")
        primary_label = ui_text(ctx, "同步成績")
    elif linked:
        status = ui_text(ctx, "憑證需要更新")
        primary_label = ui_text(ctx, "重新登入")
    else:
        status = ui_text(ctx, "未連結")
        primary_label = ui_text(ctx, "登入 NET")

    label, key = ACCOUNT_SOURCES[0]
    failed = bool(status_code and status_code.startswith(("failed", "partial")))
    net = AccountSourceState(
        key=key,
        label=ui_text(ctx, label),
        linked=linked,
        status=status,
        last_sync=row.synced_at if row else None,
        needs_attention=failed if usable else linked,
        can_sync=usable,
        can_unlink=False,
        can_logout=linked,
        can_token=usable,
        primary_label=primary_label,
        primary_action="run_sync" if usable else "login",
        profile_marker=entry.marker if usable and entry else None,
        notice=t(
            get_chunithm_language(ctx),
            "NET login expired. Sign in again with /login.",
            "NET 登入已過期，請使用 /login 重新登入。",
        )
        if expired
        else ui_text(ctx, "NET 憑證格式無效，請重新登入。")
        if linked and not usable
        else None,
    )
    return AccountState((net,))


def _private_profile(ctx, source):
    marker = getattr(source, "profile_marker", None)
    interaction = getattr(ctx, "interaction", None)
    if (
        marker is None
        or getattr(getattr(interaction, "user", None), "id", None) != ctx.author.id
    ):
        return None
    # Editing an existing public message cannot make it ephemeral.
    panel = getattr(ctx, "panel_session", None)
    if getattr(panel, "owner_id", ctx.author.id) != ctx.author.id:
        return None
    target = (
        getattr(ctx, "response", None)
        or getattr(panel, "message", None)
        or getattr(interaction, "message", None)
    )
    if target is not None:
        if getattr(getattr(target, "flags", None), "ephemeral", False) is not True:
            return None
    elif getattr(ctx, "_panel_private", False) is not True:
        return None
    entry = current_net_session(getattr(ctx.bot, "database", None), ctx.author.id)
    return entry if entry and entry.marker is marker else None


def account_embed(
    ctx, source: AccountSourceState, notice: str | None = None
) -> discord.Embed:
    """Show NET status and the last complete sync when available."""
    description = f"**{source.status}**"
    if notice:
        description += "\n" + notice[:3000]
    elif source.notice:
        description += "\n" + source.notice

    embed = discord.Embed(
        title=source.display_name,
        description=description,
        color=0xB16A12
        if source.needs_attention
        else 0x238477
        if source.linked
        else 0x5865F2,
    )
    profile = _private_profile(ctx, source)
    if profile and profile.username:
        name = discord.utils.escape_mentions(
            discord.utils.escape_markdown(profile.username)
        )
        embed.add_field(
            name=t(get_chunithm_language(ctx), "Player", "玩家名稱"),
            value=name[:1024],
            inline=True,
        )
    if profile and profile.rating is not None:
        embed.add_field(name="Rating", value=f"{profile.rating:.2f}", inline=True)
    if source.last_sync:
        try:
            instant = datetime.fromisoformat(source.last_sync)
            updated = (
                discord.utils.format_dt(instant, style="f")
                if instant.tzinfo
                else source.last_sync
            )
        except ValueError:
            return embed
        embed.add_field(name=ui_text(ctx, "最後成功同步"), value=updated, inline=False)
    return embed


def sync_changed_notice(ctx):
    return t(
        get_chunithm_language(ctx),
        "Your NET account changed. Check /account and sync again.",
        "NET 帳號已變更。請到 /account 確認帳號後重新同步。",
    )


def partial_sync_notice(ctx, partial: PartialScoreSync) -> str:
    language = ctx if isinstance(ctx, str) else get_chunithm_language(ctx)
    if partial.detail_count is not None and partial.detail_count < partial.recent:
        return t(
            language,
            f"Read {partial.detail_count}/{partial.recent} recent play details. Sync incomplete. Previous data kept.",
            f"已讀取最近遊玩明細 {partial.detail_count}/{partial.recent} 筆。同步未完成，保留上次成功的資料。",
        )
    return t(
        language,
        f"Read {partial.recent} recent plays. Best scores incomplete. Sync incomplete. Previous data kept.",
        f"已讀取最近遊玩 {partial.recent} 筆，最佳成績不完整。同步未完成，保留上次成功的資料。",
    )
