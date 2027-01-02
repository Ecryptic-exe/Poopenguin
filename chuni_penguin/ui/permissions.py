from collections.abc import Sequence
from typing import override

import discord

from chuni_penguin.context import PenguinContext
from chuni_penguin.database import CommandPermission
from chuni_penguin.database.guilds import (
    PrimaryPermissionTarget,
    SecondaryPermissionTarget,
)
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language
from chuni_penguin.utils.localization import t

from ._pagination import FormatPageReturn, ListPageSource, PaginationView


def rule_text(
    language: str,
    target: str | None,
    kind: SecondaryPermissionTarget,
    name: str,
    *,
    is_allowed: bool,
) -> str:
    target = target or t(language, "Server", "伺服器")
    if kind == SecondaryPermissionTarget.all:
        scope = t(language, "All commands", "所有指令")
    elif kind == SecondaryPermissionTarget.group:
        scope = t(language, f"Group `{name}`", f"群組 `{name}`")
    else:
        scope = f"`{name}`"
    action = t(language, "Allow", "允許") if is_allowed else t(language, "Deny", "禁止")
    return f"{target} · {scope} · **{action}**"


class PermissionsPageSource(ListPageSource[CommandPermission]):
    def __init__(self, entries: list[CommandPermission], *, per_page: int) -> None:
        super().__init__(entries, per_page=per_page)

    @override
    async def format_page(
        self, menu: "PaginationView", page: Sequence[CommandPermission]
    ) -> FormatPageReturn:
        language = get_chunithm_language(menu.ctx)
        permission_list = []

        for permission in page:
            if permission.primary_target_type == PrimaryPermissionTarget.guild:
                primary = None
            elif permission.primary_target_type == PrimaryPermissionTarget.role:
                primary = f"<@&{permission.primary_target_id}>"
            elif permission.primary_target_type == PrimaryPermissionTarget.channel:
                primary = f"<#{permission.primary_target_id}>"
            elif permission.primary_target_type == PrimaryPermissionTarget.user:
                primary = f"<@{permission.primary_target_id}>"
            else:
                primary = f"#{permission.primary_target_id}"

            rule = rule_text(
                language,
                primary,
                permission.secondary_target_type,
                permission.secondary_target_name,
                is_allowed=permission.is_allowed,
            )
            permission_list.append(f"{permission.index + 1}. {rule}")

        return {
            "embed": discord.Embed(
                color=discord.Color.yellow(),
                title=t(language, "Command permissions", "指令權限"),
                description="\n".join(permission_list),
            )
        }


class PermissionListView(PaginationView):
    def __init__(self, ctx: PenguinContext, permissions: list[CommandPermission]):
        super().__init__(ctx, PermissionsPageSource(permissions, per_page=15))
