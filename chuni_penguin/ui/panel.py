# ruff: noqa: RUF001
"""Shared, owner-bound Embed navigation over the existing commands/services."""

import asyncio
import copy
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from types import SimpleNamespace

import discord
from discord.ext import commands
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from chuni_penguin.adapters.errors import (
    AuthenticationError,
    MaintenanceError,
    SongNotFound,
)
from chuni_penguin.database import Chart
from chuni_penguin.logging import logger
from chuni_penguin.services.catalog_b30 import B30_VERSIONS, LATEST_JP_VERSION
from chuni_penguin.services.player_sources import SourceError
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

from ._base import PenguinView
from .account_state import account_embed
from .dismiss import standalone_ui

SECTIONS = (
    ("home", "主選單"),
    ("chart", "歌曲／譜面"),
    ("score", "我的成績"),
    ("b50", "Best 50"),
    ("all30", "All 30"),
    ("recent", "最近遊玩"),
    ("source_scores", "我的成績"),
    ("daily", "每日變化"),
    ("compare", "成績比較"),
    ("account", "主資料介面"),
    ("sync", "同步資料"),
    ("find", "篩選譜面"),
    ("tags", "人工標籤"),
    ("alias", "歌曲別名"),
    ("tools", "計算工具"),
    ("account_settings", "帳號設定"),
    ("fun", "娛樂工具"),
)
PERSONAL_RECORDS = ("b50", "all30", "recent", "source_scores", "daily")
FORM_COMMANDS = {
    "find": (
        "篩選譜面",
        "find",
        (
            ("level", "等級或定數範圍", True),
            ("difficulty", "難度（可留白）", False),
            ("version", "版本（可留白）", False),
            ("tag", "人工標籤（可留白）", False),
        ),
    ),
    "alias": ("歌曲別名", "alias list", (("query", "歌曲或別名", True),)),
    "alias_add": (
        "新增歌曲別名",
        "alias add",
        (
            ("song_title_or_alias", "歌曲名稱", True),
            ("added_alias", "新增別名", True),
            ("global_alias", "全域別名 true/false（可留白）", False),
        ),
    ),
    "alias_remove": (
        "移除歌曲別名",
        "alias remove",
        (("removed_alias", "要移除的別名", True),),
    ),
    "alias_reload": ("重新載入別名", "alias reload", ()),
    "calculate": (
        "Rating 試算",
        "calculate",
        (("score", "分數", True), ("chart_constant", "譜面定數（可留白）", False)),
    ),
    "anmitsu": (
        "餡蜜間隔",
        "anmitsu",
        (
            ("bpm", "BPM", True),
            ("note_density", "音符密度（例如 16 分音符填 16）", True),
        ),
    ),
    "const": (
        "定數試算",
        "const",
        (
            ("chart_constant", "譜面定數", True),
            ("mode", "default 或 aj（可留白）", False),
        ),
    ),
    "rating": ("目標 Rating", "rating", (("rating", "目標單曲 Rating", True),)),
    "border": (
        "容錯計算",
        "border",
        (
            ("difficulty_or_notecount", "難度或總物量", True),
            ("query", "歌曲（直接輸入物量時留白）", False),
        ),
    ),
    "ask": ("問問企鵝", "ask", (("question", "你的問題", True),)),
    "pick": ("幫我選", "pick", (("choices", "選項（空格分隔，可用引號）", True),)),
    "rng": (
        "隨機數字",
        "rng",
        (
            ("min_val", "最小值", False),
            ("max_val", "最大值", False),
            ("type", "int 或 float", False),
        ),
    ),
    "rcg": ("隨機顏色", "rcg", ()),
    "gacha": ("抽卡", "gacha", ()),
}
AUTO_PANEL_ROOTS = {
    "menu",
    "dailyupdate",
    "help",
    "tools",
    "chart",
    "chartview",
    "score",
    "compare",
    "b50",
    "recent",
    "sync",
    "account",
    "privacy",
    "login",
    "logout",
    "find",
    "alias",
    "calculate",
    "const",
    "rating",
    "border",
    "anmitsu",
    "tags",
    "ask",
    "pick",
    "rng",
    "rcg",
    "gacha",
}
NO_AUTO_PANEL = {
    "token",
    "permissions",
    "botconfig",
    "cog",
    "say",
    "treesync",
    "treediff",
}


@dataclass(frozen=True)
class PanelRoute:
    section: str = "home"
    query: str = ""
    source: str = "net"
    difficulty: str = "MAS"


class PanelSession:
    def __init__(self, ctx):
        self.owner_id = ctx.author.id
        name = getattr(getattr(ctx, "command", None), "qualified_name", "home").split()[
            0
        ]
        namespace = getattr(getattr(ctx, "interaction", None), "namespace", None)
        query = getattr(namespace, "query", "")
        difficulty = getattr(namespace, "difficulty", "MAS")
        self.route = PanelRoute(
            "chart"
            if name in ("info", "chartview")
            else name
            if name in dict(SECTIONS) or name in FORM_COMMANDS
            else "home",
            query if isinstance(query, str) else "",
            "net",
            difficulty
            if difficulty in ("BAS", "ADV", "EXP", "MAS", "ULT", "WE")
            else "MAS",
        )
        self.history = []
        self.message = None
        self.active_view = None
        # Public analysis sources never select the owner's personal account.
        self.obsolete_source = (
            (
                name != "rating_chart"
                and getattr(namespace, "source", None) not in (None, "net")
            )
            or bool(getattr(namespace, "kamaitachi", False))
            or getattr(namespace, "export", None) is not None
        )
        self.busy = False
        self.pending_login = None
        self.parameters = {}
        self.song_card = None
        self.chart_results = None
        self.retry_action = None
        self.closed = False
        target = getattr(namespace, "user", None)
        if target is not None and getattr(target, "id", None):
            self.parameters["compare"] = {
                "user_id": str(target.id),
                "query": self.route.query,
            }

    def move(self, section, *, remember=True):
        before = self.route
        if section == "back":
            group = group_for(before.section)
            while self.history:
                candidate = self.history.pop()
                if group_for(candidate.section) == group:
                    self.route = candidate
                    break
            else:
                self.route = PanelRoute(
                    group_home(group), before.query, before.source, before.difficulty
                )
        else:
            if remember and section != before.section:
                self.history = [*self.history[-7:], before]
            if section == "home":
                self.history.clear()
            self.route = PanelRoute(
                section, before.query, before.source, before.difficulty
            )


def session_for(ctx):
    session = getattr(ctx, "panel_session", None)
    if session is None:
        session = ctx.panel_session = PanelSession(ctx)
    return session


def panel_message(ctx, interaction=None):
    """Keep the response anchor even when a modal omits its source message."""
    session = session_for(ctx)
    for message in (
        session.message,
        getattr(ctx, "response", None),
        getattr(interaction, "message", None),
    ):
        if message is not None and (
            not getattr(ctx, "_panel_new_private", False) or private_message(message)
        ):
            return message
    return None


def bind_panel_message(ctx, message):
    session = getattr(ctx, "panel_session", None)
    if session is not None and message is not None:
        ctx.panel_session.message = message
        ctx.response = message
        ctx._panel_new_private = False


async def defer_panel(ctx, interaction):
    """Acknowledge and obtain the webhook-backed response for ephemeral edits.

    interaction.message is a regular Message: editing it uses the channel API,
    which cannot edit an ephemeral message. original_response supplies the
    InteractionMessage and current interaction token for the same message ID.
    """
    anchor = getattr(ctx, "response", None)
    if not interaction.response.is_done():
        await interaction.response.defer(
            thinking=anchor is None,
            ephemeral=bool(getattr(ctx, "_panel_private", False)),
        )
    try:
        response = await interaction.original_response()
    except discord.NotFound:
        if anchor is None:
            raise
        return
    if anchor is None or response.id == anchor.id:
        bind_panel_message(ctx, response)


@asynccontextmanager
async def waiting_for_login(ctx):
    """Allow leaving the existing login prompt while it waits for user input."""
    session = getattr(ctx, "panel_session", None)
    interactive = session is not None and getattr(ctx, "_panel_edit", False)
    if interactive:
        session.pending_login = asyncio.current_task()
        session.busy = False
    try:
        yield
    finally:
        if interactive:
            session.pending_login = None
            session.busy = True


async def finish_login(ctx, message, embed):
    if getattr(ctx, "interaction", None) is not None:
        bind_panel_message(ctx, message)
        await show_account(ctx, notice=f"{embed.title}\n{embed.description or ''}")
        await refresh_account_parent(ctx)
    else:
        from .dismiss import CloseView

        view = CloseView(ctx.author.id, ctx=ctx)
        view.message = await message.edit(content=None, embed=embed, view=view)


def private_message(message):
    return bool(getattr(getattr(message, "flags", None), "ephemeral", False))


def component_context(ctx, interaction):
    updated = copy.copy(ctx)
    # A processing wrapper temporarily closes over its original context.
    # Never copy that bound responder into a different public/private session.
    responder = (
        getattr(ctx, "_processing_response_original", None)
        if getattr(ctx, "_processing_response_active", False)
        else ctx.respond_or_edit
    )
    if responder is not None:
        updated.respond_or_edit = (
            responder.__func__.__get__(updated, type(updated))
            if getattr(responder, "__self__", None) is not None
            else responder
        )
    updated._processing_response_active = False
    updated._processing_response_original = None
    updated.interaction = interaction
    updated.response = panel_message(ctx, interaction)
    updated.panel_session = session_for(ctx)
    updated._panel_private = private_message(updated.response) or getattr(
        ctx, "_panel_new_private", False
    )
    updated._panel_edit = True
    updated._panel_new_private = getattr(ctx, "_panel_new_private", False)
    interaction._baton = updated
    return updated


def sensitive_context(ctx, interaction):
    updated = component_context(ctx, interaction)
    if not private_message(updated.response):
        before = session_for(ctx)
        updated.panel_session = PanelSession(updated)
        updated.panel_session.route = before.route
        updated.panel_session.history = list(before.history)
        updated.panel_session.song_card = copy.copy(before.song_card)
        updated.panel_session.parameters = copy.deepcopy(before.parameters)
        updated.response = None
        updated._panel_new_private = True
        updated._account_parent = ctx
    updated._panel_private = True
    return updated


async def check_route(ctx, command_name):
    from .entrypoints import panel_command

    target = panel_command(ctx.bot, command_name)
    if isinstance(target, discord.app_commands.Group):
        target = (
            target.get_command("status")
            or target.get_command("share")
            or target.commands[0]
        )
    if target is None:
        raise commands.CommandError(ui_text(ctx, "此功能尚未啟用。"))
    ctx.command = target
    if not await ctx.bot.services.permissions.check(ctx):
        raise commands.CheckFailure(ui_text(ctx, "此功能目前無法使用。"))


async def invoke_existing(ctx, command_name, values=None):
    """Use explicit safe UI entries and the original checks/converters/callbacks."""
    if command_name not in {spec[1] for spec in FORM_COMMANDS.values()} | {
        "login",
        "logout",
        "dailyupdate",
        "token",
    }:
        raise commands.CheckFailure(ui_text(ctx, "此指令不能從面板執行。"))
    command = ctx.bot.get_command(command_name)
    if command is None:
        raise commands.CommandError(ui_text(ctx, "此功能尚未啟用。"))
    ctx.command = command
    # HybridCommand.can_run assumes a slash Interaction._baton. Components use
    # the original command checks and the application checks explicitly instead.
    if not await commands.Command.can_run(command, ctx):
        raise commands.CheckFailure(ui_text(ctx, "此功能目前無法使用。"))
    application_command = getattr(command, "app_command", None)
    if application_command is not None:
        for check in application_command.checks:
            if not await discord.utils.maybe_coroutine(check, ctx.interaction):
                raise commands.CheckFailure(ui_text(ctx, "此功能目前無法使用。"))
    converted = {}
    values = values or {}
    for name, param in command.clean_params.items():
        raw = values.get(name, "")
        if not raw:
            if param.required:
                raise commands.MissingRequiredArgument(param)
            converted[name] = param.default
        else:
            ctx.current_parameter = param
            ctx.current_argument = raw
            converted[name] = await commands.run_converters(
                ctx, param.converter, raw, param
            )
    ctx.args = [ctx] if command.cog is None else [command.cog, ctx]
    ctx.kwargs = converted
    ctx.invoked_with = command.name
    ctx.invoked_subcommand = None
    command._prepare_cooldowns(ctx)
    concurrency = command._max_concurrency
    if concurrency is not None:
        await concurrency.acquire(ctx)
    try:
        await command.call_before_hooks(ctx)
        await command.callback(*ctx.args, **ctx.kwargs)
    finally:
        if concurrency is not None:
            await concurrency.release(ctx)
        await command.call_after_hooks(ctx)


def group_for(section):
    if section in (
        "account",
        "sync",
        "login",
        "logout",
        "privacy",
        "run_sync",
        *PERSONAL_RECORDS,
        "account_settings",
        "account_refresh",
        "token",
        "delete_account",
    ):
        return "net"
    if section in ("fun", "ask", "pick", "rng", "rcg", "gacha"):
        return "fun"
    if section in ("tools", "calculate", "const", "rating", "border", "anmitsu"):
        return "tools"
    return "home" if section in ("home", "menu", "help") else "song"


def group_home(group):
    return {"net": "account", "song": "chart", "fun": "fun", "tools": "tools"}.get(
        group, "home"
    )


def _all30_description(ctx):
    return ui_text(
        ctx,
        "日服 {0} 定數 · 新舊曲合併取前 30 名",
        B30_VERSIONS[LATEST_JP_VERSION],
    )


class PanelMenu(discord.ui.Select):
    def __init__(self, ctx, *, row=4):
        self.ctx = ctx
        options = []
        route = session_for(ctx).route
        section = route.section
        group = group_for(section)
        related = {
            "net": PERSONAL_RECORDS,
            "song": ("chart", "find", "tags"),
            "fun": ("ask", "pick", "rng", "rcg", "gacha"),
            "tools": ("calculate", "const", "rating", "border", "anmitsu"),
            "home": (),
        }[group]
        labels = {
            **dict(SECTIONS),
            **{key: value[0] for key, value in FORM_COMMANDS.items()},
            "source_scores": t(get_chunithm_language(ctx), "Song score", "單曲查分"),
            "daily": t(get_chunithm_language(ctx), "Daily changes", "每日變化"),
        }
        options.extend(
            discord.SelectOption(
                label=ui_text(ctx, labels[key]),
                value=key,
                description=_all30_description(ctx) if key == "all30" else None,
            )
            for key in related
            if key != section or group == "fun"
            if key != "all30" or route.source == "net"
        )
        if group == "net" and section != "account" and row != 1:
            options.insert(
                0,
                discord.SelectOption(
                    label=t(get_chunithm_language(ctx), "Account", "返回帳號"),
                    value="account",
                ),
            )
        if group == "fun" and any(
            group_for(route.section) == group for route in session_for(ctx).history
        ):
            options.append(
                discord.SelectOption(label=ui_text(ctx, "返回上一層"), value="back")
            )
        if not options:
            options.append(
                discord.SelectOption(label=ui_text(ctx, "主選單"), value="menu")
            )
        super().__init__(
            placeholder={
                "net": ui_text(ctx, "個人紀錄"),
                "song": ui_text(ctx, "單曲相關操作"),
                "fun": ui_text(ctx, "Poopenguin 功能"),
                "tools": ui_text(ctx, "其他計算工具"),
            }.get(group, ui_text(ctx, "分類入口")),
            custom_id="penguin:panel:navigation",
            row=row,
            options=options,
        )

    async def callback(self, interaction):
        await navigate(self.ctx, interaction, self.values[0])


def attach_navigation(ctx, view):
    root = getattr(getattr(ctx, "command", None), "qualified_name", "").split(" ")[0]
    if root not in AUTO_PANEL_ROOTS and not getattr(ctx, "panel_session", None):
        return
    if standalone_ui(ctx, view):
        return
    if root == "login":
        session_for(ctx).active_view = view
        return
    if getattr(view, "_panel_navigation", False) or getattr(
        view, "_panel_own_navigation", False
    ):
        return
    if isinstance(view, discord.ui.LayoutView):
        return
    used = {getattr(item, "_rendered_row", item.row) for item in view.children}
    row = next((row for row in (4, 3, 2, 1, 0) if row not in used), None)
    if row is None:
        return
    view.add_item(PanelMenu(ctx, row=row))
    view._panel_navigation = True
    session_for(ctx).active_view = view


def prepare_response(ctx, content, kwargs):
    from .dismiss import close_response

    content, kwargs = _prepare_panel_response(ctx, content, kwargs)
    return content, close_response(ctx, kwargs)


def _prepare_panel_response(ctx, content, kwargs):
    """Use the slash presentation for both command entry points."""
    if getattr(ctx, "bot", None) is None:
        return content, kwargs
    root = getattr(getattr(ctx, "command", None), "qualified_name", "").split(" ")[0]
    if getattr(ctx, "_panel_private", False):
        kwargs["ephemeral"] = True
    if (
        root in NO_AUTO_PANEL
        or root not in AUTO_PANEL_ROOTS
        or standalone_ui(ctx, kwargs.get("view"))
    ):
        return content, kwargs
    if isinstance(kwargs.get("view"), discord.ui.LayoutView):
        return content, kwargs
    if content and not kwargs.get("embed") and not kwargs.get("embeds"):
        mode = session_for(ctx).route.section
        title = dict(SECTIONS).get(
            mode, FORM_COMMANDS.get(mode, ("CHUNITHM Penguin",))[0]
        )
        kwargs["embed"] = discord.Embed(
            title=ui_text(ctx, title), description=str(content)[:4096], color=0x57B9CF
        )
        content = None
    if "view" not in kwargs:
        kwargs["view"] = PanelView(ctx)
    view = kwargs.get("view")
    if isinstance(view, discord.ui.View):
        attach_navigation(ctx, view)
    files = kwargs.get("files") or ([kwargs["file"]] if kwargs.get("file") else [])
    if files and not kwargs.get("embeds") and not kwargs.get("embed"):
        embed = discord.Embed(
            title="Best 50" if root in ("b50", "best50") else "CHUNITHM Penguin",
            color=0x57B9CF,
        )
        if files[0].filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            embed.set_image(url="attachment://" + files[0].filename)
        kwargs["embed"] = embed
    return content, kwargs


class PanelButton(discord.ui.Button):
    def __init__(
        self,
        ctx,
        label,
        action,
        *,
        row=0,
        style=discord.ButtonStyle.secondary,
        emoji=None,
    ):
        super().__init__(
            label=ui_text(ctx, label),
            row=row,
            style=style,
            emoji=emoji,
            custom_id=f"penguin:panel:{action}:{row}",
        )
        self.ctx, self.action = ctx, action

    async def callback(self, interaction):
        session = session_for(self.ctx)
        if (
            group_for(session.route.section) == "net"
            and self.view is not None
            and (self.view.is_finished() or self.view is not session.active_view)
        ):
            await interaction.response.send_message(
                t(
                    get_chunithm_language(self.ctx),
                    "Reopen /account.",
                    "請重新開啟 /account。",
                ),
                ephemeral=True,
            )
            return
        await navigate(self.ctx, interaction, self.action)


class SongPanelSelect(discord.ui.Select):
    def __init__(self, ctx):
        self.ctx = ctx
        session = session_for(ctx)
        if session.route.section == "alias":
            choices = [
                (ui_text(ctx, "新增別名"), "alias_add"),
                (ui_text(ctx, "移除別名"), "alias_remove"),
                (ui_text(ctx, "返回單曲"), "song_return"),
            ]
            if getattr(ctx, "_can_reload_alias", False):
                choices.insert(2, (ui_text(ctx, "重新載入別名"), "alias_reload"))
        else:
            action = "score" if session.route.section == "score" else "chart"
            choices = [(ui_text(ctx, "搜尋歌曲／簡寫"), "input:" + action)]
            if session.song_card is not None:
                choices.append((ui_text(ctx, "返回單曲"), "song_return"))
            if session.chart_results is not None:
                choices.append((ui_text(ctx, "返回篩選結果"), "return_results"))
        super().__init__(
            placeholder=ui_text(ctx, "選擇操作"),
            row=0,
            options=[
                discord.SelectOption(label=label, value=value)
                for label, value in choices
            ],
        )

    async def callback(self, interaction):
        await navigate(self.ctx, interaction, self.values[0])


class PanelView(PenguinView):
    _panel_own_navigation = True

    def __init__(self, ctx):
        super().__init__(ctx, timeout=600)
        self.session = session_for(ctx)
        mode = self.session.route.section
        group = group_for(mode)
        state = getattr(ctx, "_account_state", None)
        selected = (
            state.source(self.session.route.source) if state is not None else None
        )
        buttons = []
        if mode == "account":
            language = get_chunithm_language(ctx)
            if selected and selected.can_sync:
                buttons.extend(
                    [
                        (ui_text(ctx, "同步成績"), "run_sync"),
                        ("Best 50", "b50"),
                        ("All 30", "all30"),
                        (ui_text(ctx, "最近遊玩"), "recent"),
                        (t(language, "Song score", "單曲查分"), "input:source_scores"),
                        (t(language, "Daily changes", "每日變化"), "daily"),
                    ]
                )
            else:
                buttons.append(
                    (
                        selected.primary_label
                        if selected
                        else ui_text(ctx, "登入 NET"),
                        "login",
                    )
                )
            buttons.append((ui_text(ctx, "帳號設定"), "account_settings"))
        elif mode == "account_settings":
            private = getattr(getattr(ctx, "user_config", None), "privacy_mode", False)
            buttons = [
                (
                    ui_text(ctx, "允許他人查詢")
                    if private
                    else ui_text(ctx, "停止分享成績"),
                    "privacy",
                )
            ]
            if selected is not None:
                if selected.can_logout:
                    buttons.append((ui_text(ctx, "登出 NET"), "confirm:logout"))
                if selected.can_token:
                    buttons.append((ui_text(ctx, "查看 NET 憑證"), "token"))
            buttons.append((ui_text(ctx, "刪除全部本機資料"), "confirm:delete_account"))
        for label, action in buttons:
            primary = (
                mode == "account"
                and selected is not None
                and action == selected.primary_action
            )
            style = (
                discord.ButtonStyle.primary
                if primary
                else discord.ButtonStyle.secondary
            )
            second_row = mode == "account" and action in (
                "input:source_scores",
                "daily",
                "account_settings",
            )
            row = 1 if second_row else 0
            self.add_item(PanelButton(ctx, label, action, row=row, style=style))
        if mode == "home":
            from .navigation import HelpButton, menu_categories

            for action, label, emoji, _ in menu_categories(ctx):
                self.add_item(PanelButton(ctx, label, action, emoji=emoji))
            self.add_item(HelpButton(ctx, row=1))
        if group == "song" and mode in ("chart", "score", "alias"):
            self.add_item(SongPanelSelect(ctx))
        elif group != "home" and mode not in ("account", "account_settings"):
            self.add_item(PanelMenu(ctx, row=1))
        actions = {
            "source_scores": (
                (
                    t(get_chunithm_language(ctx), "Find scores", "查詢成績"),
                    "input:source_scores",
                ),
            ),
            "b50": ((ui_text(ctx, "重新整理"), "refresh"),),
            "all30": ((ui_text(ctx, "重新整理"), "refresh"),),
            "recent": ((ui_text(ctx, "重新整理"), "refresh"),),
            "compare": ((ui_text(ctx, "選擇歌曲"), "input:compare"),),
        }
        for label, action in actions.get(mode, ()):
            self.add_item(
                PanelButton(ctx, label, action, row=4 if mode == "compare" else 3)
            )
        if mode == "compare":
            self.add_item(CompareUserSelect(ctx))
        if group == "net" and mode != "account":
            self.add_item(
                PanelButton(
                    ctx,
                    t(get_chunithm_language(ctx), "Account", "返回帳號"),
                    "account",
                    row=3,
                )
            )
        elif group == "song" and mode not in ("chart", "score", "alias"):
            if self.session.song_card is not None:
                self.add_item(
                    PanelButton(
                        ctx,
                        ui_text(ctx, "返回單曲"),
                        "song_return",
                        row=4 if mode == "compare" else 3,
                    )
                )
            else:
                self.add_item(
                    PanelButton(
                        ctx,
                        ui_text(ctx, "返回歌曲搜尋"),
                        "song_home",
                        row=4 if mode == "compare" else 3,
                    )
                )
        if (
            self.session.retry_action is not None
            and group in ("net", "song")
            and mode not in ("chart", "score", "alias")
        ):
            self.add_item(
                PanelButton(
                    ctx,
                    ui_text(ctx, "重試上次操作"),
                    "retry_last",
                    row=4 if mode == "compare" else 3,
                )
            )
        if mode in FORM_COMMANDS and FORM_COMMANDS[mode][2] and mode != "alias":
            self.add_item(PanelButton(ctx, ui_text(ctx, "修改參數"), mode, row=3))
        from .dismiss import CloseButton, ensure_close

        if group == "net":
            self.add_item(
                CloseButton(ctx.author.id, ctx=ctx, row=0 if mode == "account" else 3)
            )
        ensure_close(self, ctx.author.id, ctx=ctx)
        self.session.active_view = self


class CompareUserSelect(discord.ui.UserSelect):
    def __init__(self, ctx):
        super().__init__(
            placeholder=ui_text(ctx, "選擇要比較的玩家"),
            custom_id="penguin:panel:compare_user",
            row=3,
            min_values=1,
            max_values=1,
        )
        self.ctx = ctx

    async def callback(self, interaction):
        session = session_for(self.ctx)
        await navigate(
            self.ctx,
            interaction,
            "compare",
            values={"user_id": str(self.values[0].id), "query": session.route.query},
        )


class PanelModal(discord.ui.Modal):
    def __init__(self, ctx, action, title, fields, *, song_tab=None):
        super().__init__(title=ui_text(ctx, title)[:45], timeout=300)
        self.ctx, self.action = ctx, action
        self.song_tab = song_tab
        self.origin = session_for(ctx).active_view
        self.origin_revision = getattr(self.origin, "_revision", None)
        self.inputs = {}
        for key, label, required in fields:
            session = session_for(ctx)
            default = (
                ("" if action == "source_scores" else session.route.query)
                if key == "query"
                else session.parameters.get(action, {}).get(key)
            )
            item = discord.ui.TextInput(
                label=ui_text(ctx, label)[:45],
                required=required,
                max_length=300,
                default=default or None,
            )
            self.inputs[key] = item
            self.add_item(item)

    async def reject_expired_search(self, interaction) -> bool:
        """A new tab or difficulty can reuse the same Discord view object."""
        session = session_for(self.ctx)
        if (
            not self.is_finished()
            and not session.closed
            and self.origin is session.active_view
            and (self.origin is None or not self.origin.is_finished())
            and getattr(self.origin, "_revision", None) == self.origin_revision
        ):
            return False
        reply = (
            interaction.followup.send
            if interaction.response.is_done()
            else interaction.response.send_message
        )
        await reply(
            t(
                get_chunithm_language(self.ctx),
                "This search has expired. Open a new search on the current card.",
                "這個搜尋表單已失效。請從目前的卡片重新搜尋。",
            ),
            ephemeral=True,
        )
        return True

    async def on_submit(self, interaction):
        if interaction.user.id != session_for(self.ctx).owner_id:
            await interaction.response.send_message(
                ui_text(self.ctx, "此表單只供開啟者操作。"), ephemeral=True
            )
            return
        values = {key: item.value.strip() for key, item in self.inputs.items()}
        search = self.action in {"source_scores", "score", "chart"}
        if search:
            if await self.reject_expired_search(interaction):
                return
            if not values.get("query"):
                await interaction.response.send_message(
                    ui_text(self.ctx, "請先搜尋歌曲。"), ephemeral=True
                )
                return
        if self.song_tab is not None:
            values["song_tab"] = self.song_tab
        await navigate(
            self.ctx,
            interaction,
            self.action,
            values=values,
            search_form=self if search else None,
        )

    async def on_error(self, interaction, error):
        await logger.awarning("Panel modal failed", error_type=type(error).__name__)
        message = ui_text(self.ctx, "此操作暫時無法完成，請回到面板重試。")
        updated = component_context(self.ctx, interaction)
        await defer_panel(updated, interaction)
        await show_panel(
            updated, session_for(self.ctx).route.section, description=message
        )


async def show_panel(ctx, section="home", *, description=None):
    if section in ("account", "sync"):
        return await show_account(ctx, notice=description)
    session = session_for(ctx)
    session.move(section, remember=False)
    if group_for(section) == "net":
        from .account_state import load_account_state

        ctx._account_state = await load_account_state(ctx)
    if section == "account_settings" and description is None:
        settings = await ctx.bot.services.users.fetch_user_config(ctx.author.id)
        ctx.user_config = settings
        description = ui_text(ctx, "成績分享：") + (
            ui_text(ctx, "僅本人可查詢")
            if settings.privacy_mode
            else ui_text(ctx, "允許其他玩家查詢與比較")
        )
    embed = discord.Embed(
        title=ui_text(ctx, dict(SECTIONS).get(section, "CHUNITHM Penguin")),
        description=description,
        color=0x57B9CF,
    )
    if section == "home":
        from .navigation import main_menu_embed

        embed = main_menu_embed(ctx)
        if description:
            embed.description = description + "\n\n" + (embed.description or "")
    await retire_previous(ctx)
    view = PanelView(ctx)
    view.message = await ctx.respond_or_edit(
        embed=embed,
        view=view,
        ephemeral=private_message(getattr(ctx, "response", None)),
    )
    bind_panel_message(ctx, view.message)
    return view


async def retire_previous(ctx):
    previous = session_for(ctx).active_view
    if previous is None or getattr(previous, "_navigation_retired", False):
        return
    previous._navigation_retired = True
    previous._panel_inactive = True
    try:
        for method in ("close_network", "deactivate"):
            cleanup = getattr(previous, method, None)
            if cleanup is not None:
                try:
                    await cleanup()
                except Exception as error:
                    await logger.awarning(
                        "Panel cleanup failed", error_type=type(error).__name__
                    )
    finally:
        previous.stop()


async def show_account(ctx, *, notice=None):
    """Data landing page; status is read from existing account/source stores."""
    session = session_for(ctx)
    session.route = PanelRoute("account")
    session.obsolete_source = False
    session.history.clear()
    session.parameters.pop("source_scores", None)
    session.retry_action = None
    ctx._panel_private = True
    from .account_state import load_account_state

    state = ctx._account_state = await load_account_state(ctx)
    selected = state.source(session.route.source)
    assert selected is not None
    embed = account_embed(ctx, selected, notice)
    if selected.can_sync:
        embed.add_field(name="All 30", value=_all30_description(ctx), inline=False)
    await retire_previous(ctx)
    view = PanelView(ctx)
    view.message = await ctx.respond_or_edit(
        embed=embed,
        view=view,
        ephemeral=True,
    )
    bind_panel_message(ctx, view.message)
    return view


async def show_song(ctx, query, *, tab="overview"):
    from .song_details import SongDetailsState, SongDetailsView

    if getattr(getattr(ctx.bot, "utils", None), "aliases", None) is not None:
        from .song_search import discover_song

        return await discover_song(ctx, query, tab=tab)

    result = await ctx.find_songs(query, load_global_aliases=True)
    if result is None:
        return None
    route = session_for(ctx).route
    view = SongDetailsView(
        ctx, result.songs, synthesis_alt_jacket=ctx.user_config.synthesis_alt_jacket
    )
    view.state = SongDetailsState(
        tab=tab,
        difficulty=route.difficulty,
        network="chunithm_net",
    )
    await view.start()
    return view


async def restore_song_panel(ctx):
    """Recreate a closed reader without losing the selected canonical variant."""
    from .song_details import SongDetailsView

    saved = session_for(ctx).song_card
    if saved is None:
        return await show_panel(
            ctx, "chart", description=ui_text(ctx, "請先搜尋歌曲。")
        )
    await retire_previous(ctx)
    view = SongDetailsView(
        ctx,
        saved["songs"],
        variant_charts=saved["variant_charts"],
        synthesis_alt_jacket=ctx.user_config.synthesis_alt_jacket,
    )
    view.state = saved["state"]
    view.search_query = saved["search_query"]
    await view.start()
    return view


async def open_chart_result(ctx, interaction, chart, *, origin_view):
    """Open exactly the selected chart, never a fuzzy replacement from a list."""
    session = session_for(ctx)
    if interaction.user.id != session.owner_id or getattr(
        origin_view, "_panel_inactive", False
    ):
        await interaction.response.send_message(
            ui_text(ctx, "請使用自己的目前篩選結果。"), ephemeral=True
        )
        return
    if session.busy:
        await interaction.response.send_message(
            ui_text(ctx, "正在處理上一個操作，請稍候。"), ephemeral=True
        )
        return
    session.busy = True
    updated = component_context(ctx, interaction)
    try:
        await defer_panel(updated, interaction)
        await check_route(updated, "chart")
        async with ctx.bot.database.mapping_read_sessionmaker() as db:
            actual = await db.scalar(
                select(Chart)
                .where(Chart.id == chart.id)
                .options(joinedload(Chart.song))
            )
        if (
            actual is None
            or actual.song_id != chart.song_id
            or actual.difficulty != chart.difficulty
        ):
            await show_panel(
                updated,
                "chart",
                description=ui_text(ctx, "這張譜面已不存在，請重新篩選。"),
            )
            return
        session.chart_results = dict(
            charts=origin_view.charts,
            page=origin_view.page,
            title=origin_view.title,
            query_label=origin_view.query_label,
            route=session.route,
            parameters=copy.deepcopy(session.parameters),
        )
        from chuni_penguin.services.song_discovery import (
            DiscoveryResult,
            SongDiscoveryService,
        )

        from .processing import processing_response
        from .song_search import open_song_candidate

        async with processing_response(updated, "開啟選取譜面"):
            discovered = await SongDiscoveryService(
                ctx.bot.database, ctx.bot.utils.aliases
            ).search(actual.song.title, guild_id=ctx.guild.id if ctx.guild else None)
            candidate = next(
                (
                    candidate
                    for candidate in discovered.candidates
                    if any(song.id == actual.song_id for song in candidate.songs)
                ),
                None,
            )
            if candidate is None:
                raise commands.BadArgument(
                    ui_text(ctx, "選取譜面已無法對應歌曲，請重新篩選。")
                )
            selected = next(
                song for song in candidate.songs if song.id == actual.song_id
            )
            candidate = replace(
                candidate,
                song=selected,
                method="title",
                variants=tuple(
                    song for song in candidate.songs if song.id != actual.song_id
                ),
            )
            session.route = replace(
                session.route, query=actual.song.title, difficulty=actual.difficulty
            )
            await open_song_candidate(
                updated,
                DiscoveryResult(actual.song.title, (candidate,), False, False),
                0,
                tab="chart",
            )
    except (commands.CommandError, ValueError) as error:
        await show_panel(updated, "chart", description=str(error)[:1000])
    except Exception as error:
        await logger.awarning(
            "Opening selected chart failed", error_type=type(error).__name__
        )
        await show_panel(
            updated,
            "chart",
            description=ui_text(ctx, "此譜面暫時無法開啟，請返回篩選重試。"),
        )
    finally:
        session.busy = False


async def restore_chart_results(ctx):
    from .chart_results import ChartResultsView

    saved = session_for(ctx).chart_results
    if saved is None:
        return await show_panel(
            ctx, "chart", description=ui_text(ctx, "篩選結果已過期，請重新查詢。")
        )
    session = session_for(ctx)
    await retire_previous(ctx)
    session.route = saved["route"]
    session.parameters = copy.deepcopy(saved["parameters"])
    await check_route(ctx, session.route.section)
    view = ChartResultsView(
        ctx,
        saved["charts"],
        title=saved["title"],
        query_label=saved["query_label"],
        page=saved["page"],
    )
    await view.start()
    return view


async def refresh_account_parent(ctx):
    """Refresh only safe source status on a still-relevant private parent."""
    parent = getattr(ctx, "_account_parent", None)
    if parent is None or not private_message(getattr(parent, "response", None)):
        return
    if session_for(parent).closed:
        return
    if session_for(parent).route.section not in ("account", "account_settings", "sync"):
        return
    try:
        await show_account(parent)
    except discord.HTTPException:
        pass


async def show_song_aliases(ctx, *, notice=""):
    saved = session_for(ctx).song_card
    song = saved["songs"][saved["state"].song_index]
    rows = await ctx.bot.utils.aliases.for_song(song.id)
    visible = [
        row
        for row in rows
        if row.guild_id == 0 or ctx.guild is not None and row.guild_id == ctx.guild.id
    ]
    lines = [
        f"{ui_text(ctx, '全域') if row.guild_id == 0 else ui_text(ctx, '本伺服器')}：{discord.utils.escape_markdown(row.alias)}"
        for row in visible
    ]
    ctx._can_reload_alias = await ctx.bot.is_owner(ctx.author)
    description = (
        f"**{discord.utils.escape_markdown(song.title)} [{saved['state'].difficulty}]**\n"
        + ("\n".join(lines) if lines else ui_text(ctx, "尚無可用別名。"))
    )
    if notice:
        description = notice + "\n\n" + description
    await show_panel(ctx, "alias", description=description[:4000])


async def _render_route(ctx, action, values):
    from .components.score_card_embed import source_score_embed
    from .embeds import EmbedPaginationView

    session = session_for(ctx)
    route = session.route
    players = ctx.bot.get_cog("V2Players")
    if action == "song_return":
        await restore_song_panel(ctx)
    elif action == "return_results":
        await restore_chart_results(ctx)
    elif action == "song_home":
        session.route = replace(route, section="chart", query="")
        session.song_card = None
        session.chart_results = None
        await show_panel(ctx, "chart")
    elif action == "alias" and session.song_card is not None:
        await show_song_aliases(ctx)
    elif action == "alias_add" and session.song_card is not None:
        from chuni_penguin.services.alias_learning import AliasLearningService

        if ctx.guild is None:
            raise commands.NoPrivateMessage
        saved = session.song_card
        song = saved["songs"][saved["state"].song_index]
        try:
            result = await AliasLearningService(
                ctx.bot.database, ctx.bot.utils.aliases
            ).confirm(
                values["added_alias"],
                guild_id=ctx.guild.id,
                song_id=song.id,
                owner_id=ctx.author.id,
            )
        except ValueError as error:
            raise commands.BadArgument(
                ui_text(ctx, "請使用 1–100 字的一般文字作為別名。")
            ) from error
        if result.status not in ("added", "already_exists"):
            titles = "、".join(
                dict.fromkeys(conflict.title for conflict in result.conflicts)
            )
            raise commands.BadArgument(
                ui_text(ctx, "名稱已指向 {0}，請換個別名。", titles[:800])
            )
        await show_song_aliases(
            ctx,
            notice=ui_text(ctx, "已加入本伺服器共用別名。")
            if result.status == "added"
            else ui_text(ctx, "此別名已存在，未重複新增。"),
        )
    elif action in FORM_COMMANDS:
        await invoke_existing(ctx, FORM_COMMANDS[action][1], values)
        if action in ("alias_remove", "alias_reload") and session.song_card is not None:
            await show_song_aliases(ctx, notice=ui_text(ctx, "別名操作已完成。"))
    elif action in ("chart", "score", "source_scores"):
        if not route.query:
            await show_panel(ctx, action)
        elif action in ("chart", "score"):
            tab = values.pop("song_tab", "scores" if action == "score" else "view")
            await show_song(ctx, route.query, tab=tab)
        else:
            from .net_song_results import NetSongResults, missing_song_id

            missing = False
            try:
                rows = await players.matching_rows(ctx, route.query, "net")
            except SongNotFound:
                missing = True
                rows = []
            embeds = [source_score_embed(ctx, row, "net") for row in rows]
            if embeds:
                view = (
                    NetSongResults(ctx, embeds, rows[0]["song_id"])
                    if len(embeds) > 1
                    else EmbedPaginationView(ctx, embeds)
                )
                view._panel_own_navigation = True
                view.add_item(
                    PanelButton(
                        ctx,
                        t(get_chunithm_language(ctx), "Another song", "查下一首"),
                        "input:source_scores",
                        row=1,
                    )
                )
                view.add_item(
                    PanelButton(
                        ctx,
                        t(get_chunithm_language(ctx), "Account", "返回帳號"),
                        "account",
                        row=1,
                    )
                )
                session.active_view = view
                await view.start(ephemeral=True)
            else:
                language = get_chunithm_language(ctx)
                missing = missing or await missing_song_id(ctx, route.query)
                if missing is None:
                    notice = t(
                        language,
                        "No result for this NET lookup. Try another title or song ID.",
                        "這次 NET 查詢沒有結果。請改用其他曲名或歌曲 ID 查詢。",
                    )
                elif missing:
                    notice = t(
                        language,
                        "Song not found. Try another title or song ID.",
                        "找不到歌曲。請改用其他曲名或歌曲 ID 查詢。",
                    )
                else:
                    notice = t(
                        language,
                        "No NET score for this song. Try another song.",
                        "這首歌尚無 NET 成績。可以查詢下一首。",
                    )
                await show_panel(ctx, action, description=notice)
    elif action == "b50":
        await players.best._best50_inner(ctx, kamaitachi=False, chunithm_net=True)
    elif action == "all30":
        await players.best._catalog_b30(ctx, all30=True)
    elif action == "recent":
        await players.recent_native._recent_inner(
            ctx, kamaitachi=False, chunithm_net=True
        )
    elif action == "daily":
        await invoke_existing(ctx, "dailyupdate")
    elif action == "account":
        await show_account(ctx)
    elif action == "privacy":
        users = ctx.bot.services.users
        settings = await users.fetch_user_config(ctx.author.id)
        settings.privacy_mode = not settings.privacy_mode
        await users.save_user_config(
            settings, is_new=await users.stored_user_config(ctx.author.id) is None
        )
        await show_panel(ctx, "account_settings")
    elif action == "login":
        await invoke_existing(ctx, "login")
    elif action == "logout":
        # AuthCog owns the result, including a busy account or remote failure.
        await invoke_existing(ctx, "logout")
        await refresh_account_parent(ctx)
    elif action == "token":
        value = await ctx.bot.get_cog("Auth").token_value(ctx.author.id)
        await ctx.respond_or_edit(
            ui_text(ctx, "NET 憑證：||{0}||\n請勿提供給其他人。", value), ephemeral=True
        )
    elif action == "delete_account":
        text = await players.delete_own_data(ctx.author.id, ctx)
        await show_account(ctx, notice=text)
        await refresh_account_parent(ctx)
    elif action == "run_sync":
        from .entrypoints import panel_command

        command = panel_command(ctx.bot, "sync")
        for check in command.checks:
            if not await discord.utils.maybe_coroutine(check, ctx.interaction):
                raise commands.CheckFailure(ui_text(ctx, "此功能目前無法使用。"))
        text = await players.sync_native(ctx, "net")
        await show_panel(ctx, "sync", description=text)
    elif action == "tags":
        rows = await ctx.bot.phase1_charts.tag_matches(values["tag"])
        from .chart_results import ChartResultsView

        ids = list(dict.fromkeys(row["chart_id"] for _, row in rows))
        async with ctx.bot.database.mapping_read_sessionmaker() as db:
            charts = (
                list(
                    await db.scalars(
                        select(Chart)
                        .where(Chart.id.in_(ids))
                        .options(joinedload(Chart.song))
                    )
                )
                if ids
                else []
            )
        await ChartResultsView(
            ctx,
            charts,
            title=ui_text(ctx, "人工標籤"),
            query_label=ui_text(ctx, "配置標籤：{0}", values["tag"]),
        ).start()
    elif action == "compare":
        target = values.get("user_id", "")
        if not target or not route.query:
            await show_panel(ctx, "compare")
            return
        if not target.isdecimal() or not 0 < int(target) < 2**64:
            raise commands.BadArgument(ui_text(ctx, "請輸入有效的 Discord 玩家 ID。"))
        settings = await ctx.bot.services.users.fetch_user_config(int(target))
        if int(target) != ctx.author.id and settings.privacy_mode:
            raise SourceError(ui_text(ctx, "該玩家尚未允許分享成績。"))
        saved = session.song_card
        selected_song = (
            saved["songs"][saved["state"].song_index] if saved is not None else None
        )
        if selected_song is not None and route.query == selected_song.title:
            mine = [
                row
                for row in await players.source_rows(
                    ctx, route.source, song_id=selected_song.id
                )
                if row.get("song_id") == selected_song.id
                and row["diff"] == route.difficulty
            ]
            theirs = [
                row
                for row in await players.source_rows(
                    ctx,
                    route.source,
                    SimpleNamespace(id=int(target)),
                    song_id=selected_song.id,
                )
                if row.get("song_id") == selected_song.id
                and row["diff"] == route.difficulty
            ]
        else:
            mine = await players.matching_rows(
                ctx, route.query, route.source, route.difficulty
            )
            theirs = await players.matching_rows(
                ctx,
                route.query,
                route.source,
                route.difficulty,
                SimpleNamespace(id=int(target)),
            )
        theirs = {(r["id"], r["diff"]): r for r in theirs}
        pairs = [
            (r, theirs[(r["id"], r["diff"])])
            for r in mine
            if (r["id"], r["diff"]) in theirs
        ]
        lines = [
            ui_text(
                ctx,
                "**{0}** [{1}]\n{2:,} vs {3:,} · 差 {4:+,}",
                discord.utils.escape_markdown(a["title"][:150]),
                a["diff"],
                a["score"],
                b["score"],
                a["score"] - b["score"],
            )
            for a, b in pairs
        ]
        deltas = [a["score"] - b["score"] for a, b in pairs]
        summary = (
            ui_text(
                ctx,
                "共同譜面 {0} 張 · 領先 {1}／平手 {2}／落後 {3} · 平均分差 {4:+,.1f}\n\n",
                len(deltas),
                sum(d > 0 for d in deltas),
                sum(d == 0 for d in deltas),
                sum(d < 0 for d in deltas),
                sum(deltas) / len(deltas),
            )
            if deltas
            else ""
        )
        embeds = [
            discord.Embed(
                title=ui_text(ctx, "成績比較"),
                description=summary + "\n\n".join(lines[index : index + 5]),
            )
            for index in range(0, len(lines), 5)
        ]
        if embeds:
            await EmbedPaginationView(ctx, embeds).start()
        else:
            await show_panel(
                ctx,
                action,
                description=t(
                    get_chunithm_language(ctx), "No shared scores.", "尚無共同成績。"
                ),
            )
    else:
        await show_panel(ctx, action)


async def navigate(
    ctx, interaction, action, *, values=None, remember=True, search_form=None
):
    if action in ("menu", "help"):
        from .navigation import open_navigation

        return await open_navigation(ctx, interaction, action)
    session = session_for(ctx)
    origin_session = session
    if session.closed:
        await interaction.response.send_message(
            ui_text(ctx, "面板已關閉，請重新開啟對應指令。"), ephemeral=True
        )
        return
    if interaction.user.id != session.owner_id:
        await interaction.response.send_message(
            ui_text(ctx, "此面板只供開啟者操作。"), ephemeral=True
        )
        return
    current_group = group_for(session.route.section)
    target = (
        action.split(":", 1)[-1]
        if action.startswith(("input:", "confirm:"))
        else action
    )
    if (
        session.obsolete_source
        or session.route.source != "net"
        or target
        in {
            "mixed_scores",
            "import",
            "import_player",
            "link",
            "link_source",
            "unlink",
        }
    ):
        await interaction.response.send_message(
            t(get_chunithm_language(ctx), "Reopen /account.", "請重新開啟 /account。"),
            ephemeral=True,
        )
        return
    if action in ("logout", "delete_account") and (
        not isinstance(session.active_view, ConfirmPanel)
        or session.active_view.action != action
        or session.active_view.is_finished()
    ):
        await interaction.response.send_message(
            t(
                get_chunithm_language(ctx),
                "Confirm the action first.",
                "請先確認操作。",
            ),
            ephemeral=True,
        )
        return
    if action == "home":
        action = group_home(current_group)
        target = action
    if (
        current_group != "home"
        and action not in ("back", "refresh", "retry_last")
        and group_for(target) != current_group
    ):
        updated = component_context(ctx, interaction)
        await defer_panel(updated, interaction)
        await show_panel(
            updated,
            session.route.section,
            description=ui_text(
                ctx, "此功能屬於其他類別，請使用對應指令開啟獨立介面。"
            ),
        )
        return
    pending = session.pending_login
    if pending is not None and pending is not asyncio.current_task():
        session.pending_login = None
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
    if session.busy:
        await interaction.response.send_message(
            ui_text(ctx, "正在處理上一個操作，請稍候。"), ephemeral=True
        )
        return
    if action == "retry_last" and current_group == "net":
        action = "account"
    elif action == "retry_last":
        retry = session.retry_action
        if retry is None:
            action = "refresh"
        else:
            action, values = retry["action"], retry["values"]
    if current_group == "net" and (
        action == "back"
        or (action == "refresh" and session.route.section == "source_scores")
    ):
        action = "account"
    if action == "chart" and values and values.get("query"):
        session.chart_results = None
    if action.startswith("input:"):
        kind = action.split(":", 1)[1]
        fields = (("query", ui_text(ctx, "歌曲名稱或別名"), True),)
        await interaction.response.send_modal(
            PanelModal(ctx, kind, ui_text(ctx, "查詢歌曲與成績"), fields)
        )
        return
    if action in ("chart", "score", "source_scores") and (
        (action == "source_scores" and not (values or {}).get("query"))
        or (not session.route.query and values is None)
    ):
        await navigate(ctx, interaction, "input:" + action)
        return
    if action in FORM_COMMANDS and FORM_COMMANDS[action][2] and values is None:
        title, _, fields = FORM_COMMANDS[action]
        if action == "alias" and session.song_card is not None:
            fields = ()
        if action == "alias_add" and session.song_card is not None:
            fields = (("added_alias", ui_text(ctx, "新增別名（本伺服器共用）"), True),)
        if fields:
            await interaction.response.send_modal(
                PanelModal(ctx, action, title, fields)
            )
            return
    if action == "tags" and values is None:
        await interaction.response.send_modal(
            PanelModal(
                ctx,
                action,
                ui_text(ctx, "搜尋人工標籤"),
                (("tag", ui_text(ctx, "配置標籤"), True),),
            )
        )
        return
    if action.startswith("confirm:"):
        confirm_ctx = sensitive_context(ctx, interaction)
        target_action = action.split(":", 1)[1]
        view = ConfirmPanel(confirm_ctx, target_action)
        await retire_previous(confirm_ctx)
        prompt = {
            "logout": ui_text(ctx, "確定要登出自己的 NET 帳號嗎？"),
            "delete_account": t(
                get_chunithm_language(ctx),
                "Delete all local accounts, scores, preferences, reviews and reviewer profile?",
                "刪除全部本機帳號、成績、偏好、評價及評論者背景？",
            ),
        }[target_action]
        if private_message(interaction.message):
            await interaction.response.edit_message(
                content=None,
                embeds=[
                    discord.Embed(title=ui_text(ctx, "確認操作"), description=prompt)
                ],
                attachments=[],
                view=view,
            )
            view.message = interaction.message
            bind_panel_message(confirm_ctx, view.message)
        else:
            await interaction.response.send_message(
                embed=discord.Embed(title=ui_text(ctx, "確認操作"), description=prompt),
                view=view,
                ephemeral=True,
            )
            view.message = await interaction.original_response()
            bind_panel_message(confirm_ctx, view.message)
        session_for(confirm_ctx).active_view = view
        return
    session.busy = True
    retry_action = (
        None if group_for(action) == "net" else {"action": action, "values": values}
    )
    before, old_history = session.route, list(session.history)
    previous = session.active_view
    updated = component_context(ctx, interaction)
    try:
        destination = before.section if action == "refresh" else action
        if action == "back":
            destination = next(
                (
                    route.section
                    for route in reversed(session.history)
                    if group_for(route.section) == current_group
                ),
                group_home(current_group),
            )
        needs_private = group_for(destination) == "net" or destination in (
            "score",
            "compare",
        )
        if needs_private:
            updated = sensitive_context(ctx, interaction)
        if destination == "daily":
            # Daily reports own their controls. Keep the account card usable.
            updated.panel_session = PanelSession(updated)
            updated.response = None
            updated._panel_new_private = True
        if updated.panel_session is not session:
            session = updated.panel_session
            previous = None
            session.busy = True
        await defer_panel(updated, interaction)
        if search_form is not None and await search_form.reject_expired_search(
            interaction
        ):
            return
        updated.user_config = await ctx.bot.services.users.fetch_user_config(
            session.owner_id
        )
        if search_form is not None:
            # Do not move the route or change history until the last async check.
            if await search_form.reject_expired_search(interaction):
                return
            try:
                await check_route(
                    updated, "score" if action == "source_scores" else action
                )
            except Exception:
                if await search_form.reject_expired_search(interaction):
                    return
                raise
            if await search_form.reject_expired_search(interaction):
                return
        if action == "refresh":
            action = session.route.section
            remember = False
        session.move(action, remember=remember)
        if values and values.get("query"):
            current = session.route
            session.route = PanelRoute(
                current.section, values["query"], current.source, current.difficulty
            )
        target_name = {
            "home": "help",
            "tools": "calculate",
            "fun": "pick",
            "privacy": "privacy",
            "run_sync": "sync",
            "account": "account",
            "account_settings": "account",
            # All 30 is another best-plays view under the same permissions.
            "all30": "b50",
            "source_scores": "score",
            "daily": "dailyupdate",
            "delete_account": "account delete",
            "song_home": "chart",
            "song_return": "chart",
            "return_results": "chart",
        }.get(session.route.section, session.route.section)
        if target_name.startswith("alias_"):
            target_name = FORM_COMMANDS[target_name][1]
        if search_form is None:
            await check_route(updated, target_name)
        if session.route.section in (*PERSONAL_RECORDS, "run_sync"):
            from .account_state import load_account_state

            updated._account_state = await load_account_state(updated)
            if search_form is not None and await search_form.reject_expired_search(
                interaction
            ):
                return
            net = updated._account_state.source("net")
            if net is None or not net.can_sync:
                notice = (
                    ui_text(updated, "NET 尚未登入，請按下登入。")
                    if action == "all30" and (net is None or not net.linked)
                    else None
                )
                await show_account(updated, notice=notice)
                return
            from chuni_penguin.services.net_sync import sync_active

            if sync_active(
                getattr(ctx.bot.services, "database", None), session.owner_id
            ):
                await show_account(
                    updated,
                    notice=t(
                        get_chunithm_language(ctx),
                        "NET sync is in progress. Try again when it finishes.",
                        "NET 成績同步中，請等同步完成後再試。",
                    ),
                )
                return
        if previous is not None:
            await retire_previous(updated)
        if values:
            session.parameters[session.route.section] = {
                **session.parameters.get(session.route.section, {}),
                **values,
            }
        from .processing import processing_response

        session.retry_action = None
        progress_label = (
            "同步成績"
            if action == "run_sync"
            else dict(SECTIONS).get(session.route.section, "資料")
        )
        async with processing_response(updated, progress_label):
            await _render_route(
                updated,
                session.route.section,
                session.parameters.get(session.route.section, {}),
            )
        session.retry_action = None
    except AuthenticationError:
        await show_account(
            updated,
            notice=t(
                get_chunithm_language(ctx),
                "NET session changed or expired. Retry or use /login.",
                "NET 登入狀態已變更或過期。請重試或使用 /login 重新登入。",
            ),
        )
    except (MaintenanceError, TimeoutError) as error:
        session.route, session.history = before, old_history
        language = get_chunithm_language(ctx)
        if group_for(action) == "net":
            description = (
                t(
                    language,
                    "NET is under maintenance. Try again later.",
                    "NET 維護中，請稍後重試。",
                )
                if isinstance(error, MaintenanceError)
                else t(language, "NET timed out. Try again.", "NET 連線逾時，請重試。")
            )
            await show_account(updated, notice=description)
        else:
            session.retry_action = retry_action
            await show_panel(
                updated,
                before.section,
                description=ui_text(ctx, "資料來源暫時無法回應。"),
            )
    except (commands.CommandError, SourceError) as error:
        session.retry_action = retry_action
        session.route, session.history = before, old_history
        await show_panel(
            updated, before.section, description=ui_text(ctx, str(error))[:1500]
        )
    except discord.app_commands.CommandOnCooldown:
        session.retry_action = retry_action
        session.route, session.history = before, old_history
        await show_panel(
            updated,
            before.section,
            description=ui_text(ctx, "操作太頻繁，請稍後再試。"),
        )
    except Exception as error:
        session.retry_action = retry_action
        session.route, session.history = before, old_history
        await logger.awarning(
            "Panel action failed", action=action, error_type=type(error).__name__
        )
        await show_panel(
            updated,
            before.section,
            description=ui_text(ctx, "此操作暫時無法完成，請重新整理或切換功能。"),
        )
    finally:
        session.busy = False
        origin_session.busy = False
        if (
            previous is not None
            and session.active_view is not previous
            and not getattr(previous, "_navigation_retired", False)
        ):
            previous._panel_inactive = True
            previous.stop()


class ConfirmPanel(PenguinView):
    _panel_own_navigation = True

    def __init__(self, ctx, action):
        super().__init__(ctx, timeout=60)
        self.action = action
        self.add_item(
            PanelButton(
                ctx, ui_text(ctx, "確認操作"), action, style=discord.ButtonStyle.danger
            )
        )
        self.add_item(PanelButton(ctx, ui_text(ctx, "取消"), "account"))
        from .dismiss import ensure_close

        ensure_close(self, ctx.author.id, ctx=ctx)
