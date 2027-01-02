"""Alias management domain; existing policies and shared cache remain intact."""

from typing import TYPE_CHECKING, Annotated, override

import discord
from discord import app_commands
from discord.ext import commands
from discord.ext.commands import Context
from discord.utils import escape_markdown as emd

from chuni_penguin.context import PenguinContext
from chuni_penguin.converters import AliasNameConverter
from chuni_penguin.logging import logged_prefix_command
from chuni_penguin.ui.autocomplete import song_title_choices
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


class AliasesCog(commands.Cog, name="Aliases"):
    def __init__(self, bot: "ChuniBot") -> None:
        self.bot = bot
        self.settings = bot.settings
        self.autocomplete = bot.services.autocomplete
        self.aliases = bot.services.utils.aliases
        self._hoisted_commands: list[commands.Command] = []

    @override
    async def cog_load(self) -> None:
        hoist_commands = [
            (self.addalias, ("addalias",)),
            (self.removealias, ("removealias",)),
            (self.listalias, ("listalias", "listaliases", "aliases")),
            (self.reloadalias, ("reloadalias",)),
        ]

        try:
            for command, name_and_aliases in hoist_commands:
                name, *aliases = name_and_aliases

                new_command = command.copy()
                new_command.name = name
                new_command.parent = None
                new_command.cog = self
                new_command.hidden = True

                if len(aliases) > 0:
                    new_command.aliases = aliases

                new_command.app_command = None

                self.bot.add_command(new_command)
                self._hoisted_commands.append(new_command)
        except BaseException:
            # discord.py calls cog_load before its own registration rollback.
            await self.cog_unload()
            raise

    @override
    async def cog_unload(self) -> None:
        # Native remove_cog also needs to remove copies outside the alias group.
        for command in self._hoisted_commands:
            if self.bot.get_command(command.name) is command:
                self.bot.remove_command(command.name)
        self._hoisted_commands.clear()

    async def _song_title_autocomplete(
        self,
        interaction: "discord.Interaction[ChuniBot]",
        current: str,
    ):
        return song_title_choices(self.autocomplete, current, interaction.guild_id)

    @commands.hybrid_group("alias")
    @logged_prefix_command
    async def alias(self, ctx: Context):
        await ctx.send_help(ctx.command)

    @alias.command("add")
    @app_commands.autocomplete(song_title_or_alias=_song_title_autocomplete)
    @logged_prefix_command
    async def addalias(
        self,
        ctx: Context,
        song_title_or_alias: Annotated[str, AliasNameConverter],
        added_alias: Annotated[str, AliasNameConverter],
        *,
        global_alias: bool = False,
    ):
        """Manually add a song alias for this server.

        Aliases are case-insensitive.

        Parameters
        ----------
        song_title_or_alias: str
            The title (or an existing alias) of the song.
        added_alias: str
            The alias to add.
        global_alias: bool
            Whether to apply the alias globally. Only a few users can do this.

        Examples
        --------
        addalias Titania tritania
        addalias "祈 -我ら神祖と共に歩む者なり-" prayer
        """

        # this command is guild-only
        if not global_alias and ctx.guild is None:
            raise commands.NoPrivateMessage

        is_alias_manager = (
            ctx.author.id in self.settings.bot.alias_managers
            or ctx.author.id == self.bot.owner_id
        )

        language = get_chunithm_language(ctx)
        if global_alias and not is_alias_manager:
            msg = t(
                language, "No permission to add global aliases.", "無權新增全域別名。"
            )
            raise commands.CheckFailure(msg)

        added_alias_lower = added_alias.lower()

        if global_alias:
            guild_id = 0
        elif ctx.guild is not None:
            guild_id = ctx.guild.id
        else:
            msg = "ctx.guild == None and global_alias == True"
            raise RuntimeError(msg)

        async with ctx.typing():
            song = await self.aliases.resolve_add_source(
                song_title_or_alias,
                added_alias,
                guild_id=guild_id,
                global_alias=global_alias,
            )

            if global_alias:
                aliases = await self.aliases.global_conflicts(added_alias_lower)

                if len(aliases) > 0 and aliases[0].guild_id == 0:
                    title = emd(aliases[0].song.title)
                    msg = t(
                        language,
                        f"Global alias already used by {title}.",
                        f"全域別名已指向 {title}。",
                    )
                    raise commands.BadArgument(msg)

                if len(aliases) > 0 and aliases[0].guild_id != 0:
                    await self.aliases.promote_to_global(aliases, song.id)
                    return await ctx.reply(
                        t(
                            language,
                            f"**{emd(added_alias)}** is now global.",
                            f"**{emd(added_alias)}** 已改為全域別名。",
                        ),
                        mention_author=False,
                    )
                await self.aliases.create_alias(
                    added_alias,
                    guild_id=guild_id,
                    song_id=song.id,
                    owner_id=None,
                )
            else:
                from chuni_penguin.services.alias_learning import AliasLearningService

                try:
                    result = await AliasLearningService(
                        self.bot.database, self.aliases
                    ).confirm(
                        added_alias,
                        guild_id=guild_id,
                        song_id=song.id,
                        owner_id=ctx.author.id,
                    )
                except ValueError as error:
                    msg = t(
                        language,
                        "Use 1-100 plain-text characters.",
                        "別名限 1 至 100 個一般文字字元。",
                    )
                    raise commands.BadArgument(msg) from error
                if result.status != "added":
                    titles = "、".join(
                        dict.fromkeys(emd(c.title) for c in result.conflicts)
                    )
                    msg = t(
                        language,
                        f"Name already used by {titles[:1000]}.",
                        f"名稱已存在 · {titles[:1000]}",
                    )
                    raise commands.BadArgument(msg)

        label = (
            t(language, "Global alias added", "已新增全域別名")
            if global_alias
            else t(language, "Alias added", "已新增別名")
        )
        await ctx.reply(
            f"{label} · **{emd(added_alias)}** → {emd(song_title_or_alias)}",
            mention_author=False,
        )
        return None

    @alias.command("remove", aliases=["delete"])
    @logged_prefix_command
    async def removealias(
        self,
        ctx: Context,
        *,
        removed_alias: Annotated[str, AliasNameConverter],
    ):
        """Remove an alias for this server.

        The alias owner can always delete their own aliases. If someone
        has the Manage Server permissions then they can also delete it.

        Parameters
        ----------
        alias: str
            The alias to remove.
        """

        is_alias_manager = (
            ctx.author.id in self.settings.bot.alias_managers
            or ctx.author.id == self.bot.owner_id
        )

        if not is_alias_manager and ctx.guild is None:
            raise commands.NoPrivateMessage

        # If the person is not an alias manager, we already know that this
        # command must be run in a guild.
        bypass_ownership_check: bool = (
            is_alias_manager or ctx.author.guild_permissions.manage_guild  # pyright: ignore[reportAttributeAccessIssue]
        )

        language = get_chunithm_language(ctx)
        async with ctx.typing():
            alias = await self.aliases.removable_alias(
                removed_alias.lower(),
                is_alias_manager=is_alias_manager,
                guild_id=ctx.guild.id if ctx.guild is not None else None,
                author_id=ctx.author.id,
                bypass_ownership_check=bypass_ownership_check,
            )

            if alias is None:
                reason = (
                    t(language, "Alias not found.", "找不到別名。")
                    if bypass_ownership_check
                    else t(
                        language,
                        "Alias missing or not yours to remove.",
                        "沒有這個別名或無權移除。",
                    )
                )
                msg = f"**{emd(removed_alias)}** · {reason}"
                raise commands.CommandError(msg)

            # if there is a suitable alias, then we can definitely remove it, since we
            # have already matched all of the conditions above.
            await self.aliases.delete_alias(alias)

        label = (
            t(language, "Global alias removed", "已移除全域別名")
            if alias.guild_id == 0
            else t(language, "Alias removed", "已移除別名")
        )
        await ctx.reply(
            f"{label} · **{emd(removed_alias)}**",
            mention_author=False,
        )

    @alias.command("list")
    @logged_prefix_command
    async def listalias(
        self,
        ctx: PenguinContext,
        *,
        query: Annotated[str, AliasNameConverter(lower=True)],
    ):
        """List aliases for a given song

        Parameters
        ----------
        query: str
            The song to get aliases for. You don't have to be exact; this works
            the same way as `c>info`.
        """
        song, _, _ = await ctx.find_song(query)

        if song is None:
            return

        aliases = await self.aliases.for_song(song.id)

        language = get_chunithm_language(ctx)
        sections = [(0, t(language, "Global", "全域"))]
        if ctx.guild is not None:
            sections.append((ctx.guild.id, t(language, "Server", "本伺服器")))
        lines = []
        for guild_id, label in sections:
            names = [emd(row.alias) for row in aliases if row.guild_id == guild_id]
            if names:
                lines.append(f"**{label}**  {', '.join(names)}")
        embed = discord.Embed(
            title=f"{song.title} · {ui_text(language, '別名')}"[:256],
            description="\n".join(lines) or ui_text(language, "尚無可用別名。"),
            color=discord.Color.yellow(),
        )
        await ctx.reply(embed=embed, mention_author=False)

    @alias.command("reload", with_app_command=False, hidden=True)
    @commands.is_owner()
    @logged_prefix_command
    async def reloadalias(self, ctx: Context):
        async with ctx.typing():
            await self.aliases.reload()

            alias_count = sum([len(x) for x in self.aliases.alias_cache.values()])

            await ctx.reply(
                content=t(
                    get_chunithm_language(ctx),
                    f"Loaded {alias_count} aliases.",
                    f"已載入 {alias_count} 個別名。",
                ),
                mention_author=False,
            )


async def setup(bot: "ChuniBot"):
    await bot.add_cog(AliasesCog(bot))
