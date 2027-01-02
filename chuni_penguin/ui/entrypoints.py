"""Discord shortcuts backed by the existing CHUNITHM callbacks."""

from dataclasses import replace

import discord
from discord import app_commands
from discord.ext import commands

from chuni_penguin.context import PenguinContext
from chuni_penguin.services.song_id import explicit_song_id
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, ui_text
from chuni_penguin.utils.localization import t

MOVED_ROOTS = frozenset(
    {
        "account",
        "chart",
        "chartview",
        "compare",
        "login",
        "logout",
        "privacy",
        "score",
        "sync",
        "token",
    }
)


def panel_command(bot, name):
    return (
        getattr(bot, "panel_commands", {}).get(name)
        or bot.get_command(name)
        or bot.tree.get_command(name)
    )


async def reject_obsolete_source(interaction, *, form=None):
    """An old Discord command payload must not silently trigger a NET lookup."""
    origin = form.origin if form is not None else interaction
    options = getattr(origin, "namespace", None)
    payload = getattr(origin, "data", None) or {}
    if (
        getattr(form, "source", None) in (None, "net")
        and getattr(options, "source", None) in (None, "net")
        and not getattr(options, "kamaitachi", False)
        and getattr(options, "export", None) is None
        and not any(
            item["name"] == "export"
            or (item["name"] == "source" and item.get("value") != "net")
            or (item["name"] == "kamaitachi" and item.get("value"))
            for item in payload.get("options", ())
        )
    ):
        return False
    await interaction.response.send_message(
        t(
            get_chunithm_language(interaction),
            "This option has expired. Reopen the command to use CHUNITHM-NET.",
            "這個選項已失效。請重新開啟 CHUNITHM-NET 指令。",
        ),
        ephemeral=True,
    )
    return True


@app_commands.command(name="account", description="Manage your accounts and records")
async def account_entry(interaction: discord.Interaction):
    from .panel import show_account

    await interaction.response.defer(ephemeral=True, thinking=True)
    ctx = await PenguinContext.from_interaction(interaction)
    ctx._panel_private = True
    await show_account(ctx)


@app_commands.command(name="login", description="Link your CHUNITHM-NET account")
async def login_entry(interaction: discord.Interaction):
    from .panel import invoke_existing, session_for

    await interaction.response.defer(ephemeral=True, thinking=True)
    ctx = await PenguinContext.from_interaction(interaction)
    ctx._panel_private = ctx._panel_edit = True
    session = session_for(ctx)
    session.move("login", remember=False)
    session.busy = True
    try:
        await invoke_existing(ctx, "login")
    finally:
        session.busy = False


class SongQuery(discord.ui.Modal):
    def __init__(self, origin, section, tab):
        super().__init__(
            title=t(get_chunithm_language(origin), "Song search", "搜尋歌曲"),
            timeout=300,
        )
        self.origin, self.section, self.tab = origin, section, tab
        self.query = discord.ui.TextInput(max_length=100)
        self.add_item(
            discord.ui.Label(
                text=ui_text(origin, "歌曲名稱或簡寫"), component=self.query
            )
        )

    async def on_submit(self, interaction):
        query = self.query.value.strip()
        if interaction.user.id != self.origin.user.id or not query:
            await interaction.response.send_message(
                ui_text(interaction, "請先搜尋歌曲。"), ephemeral=True
            )
            return
        private = self.section == "score"
        if private and await reject_obsolete_source(interaction, form=self):
            return
        await interaction.response.defer(ephemeral=private, thinking=True)
        # Modal submits have no application command. Keep its command context
        # but send the reply through the new interaction.
        ctx = await PenguinContext.from_interaction(self.origin)
        ctx.interaction, ctx.response, ctx._panel_private = interaction, None, private
        try:
            if not await ctx.bot.services.permissions.check(ctx):
                raise commands.CheckFailure
        except commands.CommandError:
            await interaction.followup.send(
                ui_text(ctx, "此功能目前無法使用。"), ephemeral=True
            )
            return
        await show_song_entry(ctx, query, section=self.section, tab=self.tab)


async def open_song_entry(interaction, query, *, section, tab):
    if not query or not query.strip():
        await interaction.response.send_modal(SongQuery(interaction, section, tab))
        return None
    private = section == "score"
    await interaction.response.defer(thinking=True, ephemeral=private)
    ctx = await PenguinContext.from_interaction(interaction)
    ctx._panel_private = private
    return await show_song_entry(ctx, query.strip(), section=section, tab=tab)


async def show_song_entry(ctx, query, *, section, tab):
    from .panel import session_for, show_panel, show_song
    from .processing import processing_response

    if section == "score" and ctx.interaction is None and ctx.guild is not None:
        await ctx.reply(
            t(
                get_chunithm_language(ctx),
                "Use /score to view your score privately.",
                "請用 /score 私下查看自己的成績。",
            ),
            mention_author=False,
        )
        return None
    if not query:
        return await show_panel(ctx, section)
    if getattr(ctx, "interaction", None) is not None:
        ctx._song_mode = "browse" if section == "song" else "direct"
        ctx._standalone_ui = ctx._song_mode == "direct"
    session = session_for(ctx)
    session.route = replace(session.route, query=query)
    session.parameters.clear()
    async with processing_response(ctx, ui_text(ctx, "搜尋歌曲")):
        return await show_song(ctx, query, tab=tab)


@app_commands.command(name="song", description="Browse song details and charts")
async def song_entry(interaction: discord.Interaction, query: str | None = None):
    await open_song_entry(interaction, query, section="song", tab="overview")


@app_commands.command(name="chart", description="View a song's chart")
async def chart_entry(interaction: discord.Interaction, query: str | None = None):
    await open_song_entry(interaction, query, section="chart", tab="view")


@app_commands.command(name="score", description="View your score for a song")
async def score_entry(interaction: discord.Interaction, query: str | None = None):
    if not await reject_obsolete_source(interaction):
        await open_song_entry(interaction, query, section="score", tab="scores")


@chart_entry.autocomplete("query")
async def chart_query_complete(interaction: discord.Interaction, current: str):
    from .autocomplete import song_title_choices

    if explicit_song_id(current) is not None:
        return []
    return song_title_choices(
        interaction.client.services.autocomplete, current, interaction.guild_id
    )


score_entry.autocomplete("query")(chart_query_complete)
song_entry.autocomplete("query")(chart_query_complete)


@commands.command(name="tools", hidden=True)
async def tools_prefix(ctx: PenguinContext):
    """Open the calculator panel."""
    from .panel import show_panel

    await show_panel(ctx, "tools")


@commands.command(name="account")
async def account_prefix(ctx: PenguinContext):
    """Manage your accounts and records."""
    from .panel import show_account

    if ctx.guild is not None:
        await ctx.reply(
            t(
                get_chunithm_language(ctx),
                "Open `/account` privately.",
                "請用 `/account` 私下查看。",
            ),
            mention_author=False,
        )
        return
    await show_account(ctx)


@app_commands.command(
    name="compare", description="Compare personal bests with recent score messages"
)
async def compare_entry(
    interaction: discord.Interaction,
    user: discord.User | None = None,
):
    from chuni_penguin.cogs.chunithm.score_queries import ScoreQueriesCog

    if await reject_obsolete_source(interaction):
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    ctx = await PenguinContext.from_interaction(interaction)
    ctx._standalone_ui = ctx._panel_private = True
    native = getattr(
        interaction.client, "panel_score_queries", None
    ) or ScoreQueriesCog(interaction.client)
    await native._compare_inner(ctx, user)


def configure_entrypoints(bot):
    """Only alters the local tree. Calling Discord sync is a separate action."""
    players = bot.get_cog("V2Players")
    search = bot.get_cog("Search")
    entries = (
        (account_entry, players),
        (login_entry, bot.get_cog("Auth")),
        (song_entry, search),
        (chart_entry, search),
        (score_entry, players),
        (compare_entry, players or bot.get_cog("ScoreQueries")),
    )
    cached = getattr(bot, "panel_commands", {})
    cached.pop("account link", None)
    cached.pop("account unlink", None)
    for command in list(bot.tree.get_commands()):
        if command.name not in MOVED_ROOTS:
            continue
        if any(command is entry for entry, _ in entries):
            continue
        cached[command.name] = command
        if isinstance(command, app_commands.Group):
            for child in command.walk_commands():
                cached[child.qualified_name] = child
        bot.tree.remove_command(command.name)
    bot.panel_commands = cached
    for command, provider in (
        (tools_prefix, bot.get_cog("Calculators")),
        (account_prefix, players),
    ):
        if provider is not None and bot.get_command(command.name) is None:
            bot.add_command(command.copy())
    for command, provider in entries:
        if provider is not None:
            bot.tree.add_command(command, override=True)
    if players is not None:
        from chuni_penguin.cogs.chunithm.score_queries import ScoreQueriesCog

        native = bot.get_cog("ScoreQueries") or ScoreQueriesCog(bot)
        bot.panel_score_queries = native
        if bot.get_command("compare") is None:
            prefix = native.compare.copy()
            prefix.cog = native
            bot.add_command(prefix)
        bot.tree.add_command(native.compare_context_menu, override=True)
