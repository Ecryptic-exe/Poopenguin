from typing import TYPE_CHECKING, Any, List, Mapping, Optional, override

import discord
from discord import app_commands
from discord.ext import commands
from discord.ext.commands import Cog, Command, Group
from discord.ext.commands.core import hooked_wrapped_callback
from rapidfuzz import fuzz, process

from chuni_penguin.constants import SIMILARITY_THRESHOLD
from chuni_penguin.context import PenguinContext
from chuni_penguin.ui.help_manual import (
    localize_command_description,
    localize_parameter_description,
)
from chuni_penguin.utils.chunithm_i18n import discord_language, get_chunithm_language
from chuni_penguin.utils.localization import t

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


class HelpCommand(commands.HelpCommand):
    COLOUR = discord.Colour.yellow()

    @property
    def prefix(self):
        return self.context.clean_prefix

    @override
    async def send_error_message(self, error: str, /) -> None:
        await self.context.reply(
            embed=discord.Embed(
                color=discord.Color.red(),
                title=t(get_chunithm_language(self.context), "Help", "指令說明"),
                description=error,
            ),
            mention_author=False,
        )

    @override
    async def command_callback(
        self, ctx: PenguinContext, /, *, command: str | None = None
    ):
        if command and ctx.bot.get_command(command) is None:
            target = ctx.bot.tree.get_command(command.strip().removeprefix("/"))
            if target is not None:
                from chuni_penguin.ui.help_manual import (
                    app_command_page,
                    get_manual_language,
                )

                ctx._standalone_ui = True
                await ctx.reply(
                    embed=app_command_page(ctx, target, get_manual_language(ctx)),
                    mention_author=False,
                )
                return
        await super().command_callback(ctx, command=command)

    async def send_bot_help(
        self, mapping: Mapping[Optional[Cog], List[Command[Any, ..., Any]]], /
    ) -> None:
        from chuni_penguin.ui.help_manual import show_help_manual

        visible_commands = []
        for command_list in mapping.values():
            visible_commands.extend(await self.filter_commands(command_list, sort=True))
        await show_help_manual(self.context, visible_commands)

    async def send_command_help(self, command: Command[Any, ..., Any], /) -> None:
        from chuni_penguin.ui.help_manual import (
            build_command_page,
            get_manual_language,
        )

        language = get_manual_language(self.context)
        children = None
        if isinstance(command, Group):
            children = await self.filter_commands(command.commands, sort=True)
        embed = build_command_page(
            self.context,
            command,
            language=language,
            children=children,
        )
        await self.context.reply(embed=embed, mention_author=False)

    @override
    async def send_group_help(self, group: Group[Any, ..., Any], /) -> None:
        from chuni_penguin.ui.help_manual import (
            build_command_page,
            get_manual_language,
        )

        language = get_manual_language(self.context)
        children = await self.filter_commands(group.commands, sort=True)
        embed = build_command_page(
            self.context,
            group,
            language=language,
            children=children,
        )
        await self.context.reply(embed=embed, mention_author=False)


async def help_command_autocomplete(
    interaction: discord.Interaction["ChuniBot"], current: str
) -> list[app_commands.Choice[str]]:
    current = current.strip().removeprefix("/")
    command_names = [
        command.qualified_name
        for command in interaction.client.tree.walk_commands()
        if isinstance(command, (app_commands.Command, app_commands.Group))
    ]
    if not current:
        return [app_commands.Choice(name=c, value=c) for c in command_names[:25]]
    if current in command_names:
        return [
            app_commands.Choice(name=name, value=name)
            for name in command_names
            if name == current or name.startswith(current + " ")
        ][:25]

    results = process.extract(
        current,
        command_names,
        scorer=fuzz.QRatio,
        limit=50,
        score_cutoff=SIMILARITY_THRESHOLD,
    )

    return [app_commands.Choice(name=c, value=c) for c, _, _ in results[:25]]


@app_commands.command(
    name="help",
    description="Display the list of commands, or help for a specific command.",
)
@app_commands.describe(command="The command to show help for.")
@app_commands.autocomplete(command=help_command_autocomplete)
async def help_slash(
    interaction: discord.Interaction["ChuniBot"], command: str | None = None
):
    if command is None:
        from chuni_penguin.ui.help_manual import show_help_manual

        await interaction.response.defer(thinking=True)
        ctx = await PenguinContext.from_interaction(interaction)
        await show_help_manual(ctx)
        return
    from chuni_penguin.ui.help_manual import app_command_page, get_manual_language

    command = command.strip().removeprefix("/")
    target = next(
        (
            c
            for c in interaction.client.tree.walk_commands()
            if c.qualified_name == command
        ),
        None,
    )
    if target is not None:
        ctx = await PenguinContext.from_interaction(interaction)
        ctx._standalone_ui = True
        await ctx.reply(
            embed=app_command_page(ctx, target, get_manual_language(ctx)),
            mention_author=False,
        )
        return

    if (help_command := interaction.client.help_command) is None:
        await interaction.response.send_message(
            content=t(
                get_chunithm_language(interaction),
                "Help unavailable.",
                "暫時無法顯示說明。",
            ),
            ephemeral=True,
        )
        return

    interaction._baton = ctx = await interaction.client.get_context(interaction)
    help_command = help_command.copy()
    help_command.context = ctx
    injected = hooked_wrapped_callback(
        help_command._command_impl, ctx, help_command.command_callback
    )

    try:
        await injected(ctx, command=command)
    except commands.errors.CommandError as e:
        await help_command._command_impl.dispatch_error(ctx, e)


@commands.command(name="menu", hidden=True)
async def menu_command(ctx: PenguinContext):
    """Open the main menu."""
    from chuni_penguin.ui.navigation import show_main_menu

    await ctx.defer()
    await show_main_menu(ctx)


def _voice_translator(bot: "ChuniBot") -> app_commands.Translator | None:
    return getattr(bot.get_cog("MediaVoice"), "voice_translator", None)


class HelpTranslator(app_commands.Translator):
    """Prefer voice metadata and use the manual for other descriptions."""

    def __init__(self, bot: "ChuniBot | None" = None):
        self.bot = bot

    async def translate(self, string, locale, context):
        language = discord_language(locale)
        if not language:
            return None

        if (
            language == "chinese"
            and self.bot is not None
            and (voice := _voice_translator(self.bot))
        ):
            translated = await voice.translate(string, locale, context)
            if translated is not None:
                return translated

        location = app_commands.TranslationContextLocation
        item = context.data
        if context.location in (
            location.command_description,
            location.group_description,
        ):
            description = localize_command_description(
                item.qualified_name, string.message, language
            )
        elif context.location is location.parameter_description:
            description = localize_parameter_description(
                item.name, string.message, language, command=item.command.qualified_name
            )
        else:
            return None
        return description[:100] or None


async def setup(bot: "ChuniBot"):
    if bot.tree.translator is None or bot.tree.translator is _voice_translator(bot):
        await bot.tree.set_translator(HelpTranslator(bot))
    bot.help_command = HelpCommand()
    bot.tree.add_command(help_slash)
    bot.add_command(menu_command.copy())


async def teardown(bot: "ChuniBot"):
    if isinstance(bot.tree.translator, HelpTranslator):
        await bot.tree.set_translator(_voice_translator(bot))
    bot.remove_command("menu")
    bot.help_command = None
    bot.tree.remove_command("help")
