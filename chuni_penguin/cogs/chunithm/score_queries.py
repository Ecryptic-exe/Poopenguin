"""Song scores and message comparisons with explicit shared dependencies."""

import contextlib
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands
from discord.utils import escape_markdown

from chuni_penguin import flags
from chuni_penguin.adapters.errors import ChartNotFound, SongNotFound
from chuni_penguin.constants import INTERNATIONAL_JACKET_BASE, JACKET_BASE
from chuni_penguin.context import PenguinContext
from chuni_penguin.converters import (
    AliasNameConverter,
    AliasNameTransformer,
    MemberOrUserConverter,
)
from chuni_penguin.logging import logged_app_command, logged_prefix_command
from chuni_penguin.services.song_id import explicit_song_id
from chuni_penguin.types import Difficulty
from chuni_penguin.ui import EmbedPaginationView, ScoreCardEmbed, SelectToCompareView
from chuni_penguin.ui.autocomplete import song_title_choices
from chuni_penguin.ui.entrypoints import reject_obsolete_source, show_song_entry
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language
from chuni_penguin.utils.localization import t
from chuni_penguin.utils.score_messages import (
    extract_images_from_component,
    extract_images_from_message,
)

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot


async def net_song_records(ctx, song, user=None):
    """Only the owner uses the personal cache. Other players require an authorized NET session."""
    from chuni_penguin.adapters.chunithm_net.adapter import complete_score_read
    from chuni_penguin.services.net_scores import read_net_song, song_scores

    if user is None or user.id == ctx.author.id:
        return list((await song_scores(ctx, song)).records)
    song.raise_if_not_available()
    async with (
        ctx.bot.services.accounts.network(
            ctx, user.id, chunithm_net=True, allow_shared=True
        ) as client,
        complete_score_read(),
    ):
        return list(await read_net_song(client, song.id, song.title))


class ScoreQueriesCog(commands.Cog, name="ScoreQueries"):
    def __init__(self, bot: "ChuniBot"):
        self.bot = bot
        self.settings = bot.settings
        self.autocomplete = bot.services.autocomplete
        self.score_queries = bot.services.utils.score_queries
        self.compare_context_menu = app_commands.ContextMenu(
            name="View your score", callback=self.compare_context_menu_callback
        )

    async def cog_load(self):
        self.bot.tree.add_command(self.compare_context_menu)

    async def cog_unload(self):
        menu = self.compare_context_menu
        if self.bot.tree.get_command(menu.name, type=menu.type) is menu:
            self.bot.tree.remove_command(menu.name, type=menu.type)

    async def _compare_from_message(
        self,
        ctx: PenguinContext,
        message: discord.Message,
        message_images: list[str] | None = None,
        user: discord.User | discord.Member | None = None,
    ):
        language = get_chunithm_language(ctx)
        if ctx.interaction is not None:
            ctx._standalone_ui = True
        if message_images is None:
            message_images = extract_images_from_message(message)

        if len(message_images) == 0:
            msg = t(
                language,
                "No chart found in this message.",
                "這則訊息沒有可辨識的譜面。",
            )
            raise commands.BadArgument(msg)

        embeds = message.embeds.copy()
        containers = [
            component
            for component in message.components
            if isinstance(component, discord.components.Container)
        ]

        for snapshot in message.message_snapshots:
            embeds.extend(snapshot.embeds)
            containers.extend(
                [
                    component
                    for component in snapshot.components
                    if isinstance(component, discord.components.Container)
                ]
            )

        async with ctx.typing():
            jackets = await self.score_queries.jackets_for_images(message_images)

            if len(jackets) == 0:
                msg = t(language, "Song not found.", "找不到這首歌。")
                raise commands.CommandError(msg)

            if len(jackets) > 1:
                options = []

                for i, jacket in enumerate(jackets):
                    displayed_option = jacket.song.title

                    if jacket.song.id >= 8000:
                        displayed_option += f" [{jacket.song.charts[0].level}]"

                    options.append((displayed_option, i))

                view = SelectToCompareView(
                    ctx,
                    options,
                    placeholder=t(language, "Choose a score", "選擇要比較的成績"),
                )
                await ctx.respond_or_edit(view=view)

                await view.wait()

                if view.value is None:
                    await ctx.respond_or_edit(
                        content=t(language, "Selection expired.", "選擇已逾時。"),
                        view=None,
                    )
                    return

                jacket = jackets[int(view.value)]
                song = jacket.song
            else:
                jacket = jackets[0]
                song = jacket.song

            displayed_song = escape_markdown(song.title)

            if song.id >= 8000 and len(song.charts) > 0:
                displayed_song += f" [{escape_markdown(song.charts[0].level)}]"

            try:
                records = await net_song_records(ctx, song, user)
            except (SongNotFound, ChartNotFound):
                msg = t(
                    language,
                    f"**{displayed_song}** is unavailable.",
                    f"未收錄 **{displayed_song}**。",
                )
                raise commands.CommandError(msg) from None
            except NotImplementedError:
                msg = t(
                    language,
                    "Single-song scores are unavailable.",
                    "不支援單曲查分。",
                )
                raise commands.CommandError(msg) from None

            display_name = (user or ctx.author).display_name

            if len(records) == 0:
                reason = t(language, "No scores", "尚無成績")
                await ctx.respond_or_edit(
                    f"{escape_markdown(display_name)} · **{displayed_song}** · {reason}",
                    view=None,
                )
                return

            records.sort(key=lambda r: r.chart.difficulty.value)

            page = 0
            difficulty = None
            embed_color = 0

            try:
                selected_embed = next(
                    x
                    for x in embeds
                    if jacket.jacket_url in {x.thumbnail.url, x.image.url}
                )
                embed_color = (
                    selected_embed.color.value
                    if selected_embed.color is not None
                    else 0
                )
            except StopIteration:
                for c in containers:
                    if jacket.jacket_url in extract_images_from_component(c):
                        embed_color = (
                            c.accent_color.value if c.accent_color is not None else 0
                        )
                        break

            with contextlib.suppress(ValueError):
                # embed_color may exist with invalid value
                difficulty = Difficulty.from_embed_color(embed_color)
                page = next(
                    (
                        i
                        for i, record in enumerate(records)
                        if record.chart.difficulty == difficulty
                    ),
                    0,
                )

            direct = ctx.interaction is not None
            matching = (
                difficulty is not None and records[page].chart.difficulty == difficulty
            )
            cards = [
                ScoreCardEmbed(
                    record,
                    synthesis_alt_jacket=ctx.user_config.synthesis_alt_jacket,
                    detailed=not direct,
                    compact=direct,
                    language=language,
                )
                for record in ([records[page]] if direct and matching else records)
            ]
            content = escape_markdown(display_name)

        if direct:
            if matching or (difficulty is None and len(records) == 1):
                embed = cards[0]
                chart = records[page].chart
                label = f"{chart.difficulty} {chart.level or ''}".strip()
                embed.set_author(name=f"{song.title[:210]} [{label}]"[:256])
            else:
                # Don't present the first difficulty as the requested chart.
                embed = discord.Embed(title=song.title[:256])
                embed.set_thumbnail(url=cards[0].thumbnail.url)
                if difficulty is not None:
                    embed.color = difficulty.color()
                    embed.description = t(
                        language, f"No {difficulty} score.", f"{difficulty} 尚無成績。"
                    )
                for record, card in zip(records, cards, strict=True):
                    values = [card.description, card.footer.text]
                    embed.add_field(
                        name=str(record.chart.difficulty),
                        value="\n".join(filter(None, values)),
                        inline=False,
                    )
            await ctx.respond_or_edit(content=content, embed=embed, view=None)
            return

        view = EmbedPaginationView(ctx, cards)
        view.current_page = page
        if ctx.response is not None:
            await view.start_from(ctx.response, content=content)
        else:
            await view.start(content=content)

    async def _compare_inner(
        self,
        ctx: PenguinContext,
        user: discord.User | discord.Member | None = None,
    ):
        if (
            ctx.interaction is None
            and ctx.guild is not None
            and ctx.user_config.privacy_mode
            and (user is None or user.id == ctx.author.id)
        ):
            await ctx.reply(
                t(
                    get_chunithm_language(ctx),
                    "Use /compare for a private comparison.",
                    "請用 /compare 私下比較。",
                ),
                mention_author=False,
            )
            return
        url_whitelist = [JACKET_BASE, INTERNATIONAL_JACKET_BASE]
        image_urls_by_message: dict[int, list[str]] = {}

        if self.settings.web.serve_assets and self.settings.web.base_url:
            url_whitelist.append(self.settings.web.base_url)

        if (message := await ctx.resolve_message_reference()) is None:
            try:

                def check(m: discord.Message):
                    if m.author != self.bot.user:
                        return False

                    # Secondary check needed when searching from message cache
                    if m.channel.id != ctx.channel.id:
                        return False

                    image_urls = extract_images_from_message(m, url_whitelist)

                    if len(image_urls) <= 0:
                        return False

                    image_urls_by_message[m.id] = image_urls
                    return True

                # Perform lookup in message cache first, which is faster and also
                # avoids a potential Read Message History permission error
                # cached_messages is internally is a deque, newer messages are at the end,
                # so a reverse is needed
                message = discord.utils.find(check, reversed(ctx.bot.cached_messages))

                if message is None:
                    message = await discord.utils.find(
                        check, ctx.channel.history(limit=50)
                    )
            except discord.errors.Forbidden as e:
                msg = t(
                    get_chunithm_language(ctx),
                    "I need Read Message History to find a score.",
                    "缺少讀取歷史訊息的權限。",
                )

                if ctx.interaction is None:
                    msg += t(
                        get_chunithm_language(ctx),
                        f" Reply to a score with `{ctx.clean_prefix}compare`.",
                        f"請用 `{ctx.clean_prefix}compare` 回覆成績訊息。",
                    )

                raise commands.CheckFailure(msg) from e

            if message is None:
                msg = t(
                    get_chunithm_language(ctx),
                    "No recent score. Use /score first.",
                    "找不到近期成績。請先使用 /score。",
                )
                raise commands.CommandError(msg)

        await self._compare_from_message(
            ctx,
            message,
            image_urls_by_message.get(message.id),
            user,
        )

    @flags.command("compare", aliases=["c", "mog", "gap"], ignore_extra=False)
    @flags.argument("user", nargs="?", default=None, type=MemberOrUserConverter)
    @logged_prefix_command
    async def compare(
        self,
        ctx: PenguinContext,
        *,
        user: discord.Member | discord.User | None = None,
    ):
        """Compare your best score with another score.

        By default, it's the most recently posted score. You can reply to another
        user's score to compare with that instead. If there are multiple scores in
        said message, you will be prompted to select one.

        **Tip**: This command also works with some other bots (<@986651489529397279> and <@604641359416131585>
        to name a few). However, you will need to explicitly reply to those other bots' messages.
        If you don't reply, only recent scores *from this bot* will be checked.

        **Parameters**
        `user`: The user to compare with (defaults to you).
        """

        await self._compare_inner(ctx, user)

    @app_commands.command(
        name="compare", description="Compare your best score with another score."
    )
    @app_commands.describe(
        user="The user to compare with (defaults to you)",
    )
    @logged_app_command
    async def compare_slash(
        self,
        interaction: discord.Interaction["ChuniBot"],
        user: discord.User | discord.Member | None = None,
    ):
        if await reject_obsolete_source(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ctx = await PenguinContext.from_interaction(interaction)
        ctx._panel_private = True
        await self._compare_inner(ctx, user)

    async def compare_context_menu_callback(
        self, interaction: discord.Interaction["ChuniBot"], message: discord.Message
    ):
        await interaction.response.defer(ephemeral=True, thinking=True)
        ctx = await PenguinContext.from_interaction(interaction)
        ctx._panel_private = True
        await self._compare_from_message(ctx, message)

    async def song_title_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if explicit_song_id(current) is not None:
            return []
        return song_title_choices(self.autocomplete, current, interaction.guild_id)

    async def _scores_inner(
        self,
        ctx: PenguinContext,
        query: str,
        user: discord.User | discord.Member | None = None,
    ):
        if user is None or user.id == ctx.author.id:
            await show_song_entry(ctx, query, section="score", tab="scores")
            return
        language = get_chunithm_language(ctx)
        async with ctx.typing():
            if explicit_song_id(query) is not None:
                from chuni_penguin.services.song_discovery import SongDiscoveryService

                found = await SongDiscoveryService(
                    ctx.bot.database, ctx.bot.utils.aliases
                ).search(query)
                candidates = [candidate.song for candidate in found.candidates]
            else:
                result = await ctx.find_songs(query, load_charts=True)
                if result is None:
                    return
                candidates = result.songs
            if not candidates:
                msg = t(language, "Song not found.", "找不到這首歌。")
                raise commands.BadArgument(msg)
            songs = [song for song in candidates if song.available]

            if len(songs) > 1:
                options = []

                for i, x in enumerate(songs):
                    if x.genre == "WORLD'S END":
                        title = f"{x.title} [{x.charts[0].level}]"
                    else:
                        title = x.title

                    options.append((title, i))
                view = SelectToCompareView(
                    ctx,
                    options=options,
                    placeholder=t(language, "Choose a song", "選擇歌曲"),
                )
                await ctx.respond_or_edit(view=view)

                await view.wait()

                if view.value is None:
                    await ctx.respond_or_edit(
                        content=t(language, "Selection expired.", "選擇已逾時。"),
                        view=None,
                    )
                    return

                song = songs[int(view.value)]
            elif len(songs) > 0:
                song = songs[0]
            else:
                closest = escape_markdown(candidates[0].title)
                msg = t(
                    language,
                    f"No playable match. Closest title **{closest}**.",
                    f"沒有符合的可玩歌曲。最接近的是 **{closest}**。",
                )
                raise commands.BadArgument(msg)

            displayed_song = escape_markdown(song.title)

            if song.id >= 8000 and len(song.charts) > 0:
                displayed_song += f" [{escape_markdown(song.charts[0].level)}]"

            display_name = user.display_name
            try:
                records = await net_song_records(ctx, song, user)
            except (SongNotFound, ChartNotFound):
                msg = t(
                    language,
                    f"**{displayed_song}** is unavailable.",
                    f"未收錄 **{displayed_song}**。",
                )
                raise commands.CommandError(msg) from None

            if len(records) == 0:
                reason = t(language, "No scores", "尚無成績")
                msg = (
                    f"{escape_markdown(display_name)} · **{displayed_song}** · {reason}"
                )

                await ctx.respond_or_edit(msg)
                return

            records.sort(key=lambda r: r.chart.difficulty.value)

            view = EmbedPaginationView(
                ctx,
                [
                    ScoreCardEmbed(
                        r,
                        synthesis_alt_jacket=ctx.user_config.synthesis_alt_jacket,
                        detailed=True,
                        language=language,
                    )
                    for r in records
                ],
            )
            content = escape_markdown(display_name)

        if ctx.response is not None:
            await view.start_from(ctx.response, content=content)
        else:
            await view.start(content=content)

    @flags.command("scores", aliases=["score"], ignore_extra=False)
    @flags.argument(
        "user",
        nargs=flags.OPTIONAL_INVISIBLE,
        default=None,
        type=MemberOrUserConverter,
    )
    @flags.argument("query", nargs="*")
    @logged_prefix_command
    async def scores(
        self,
        ctx: PenguinContext,
        *,
        user: discord.Member | discord.User | None = None,
        query: list[str] | None = None,
    ):
        """Get a player's scores for a specific song.

        **Parameters**:
        `user` (not required): The user to get scores for. Must go first if specified.
        `query` (required): The song to search for. You don't have to be exact; try things out!
        """

        if query is None or len(query) <= 0:
            await self._compare_inner(ctx, user=user)
            return
        query_text = await AliasNameConverter(lower=True).convert(ctx, " ".join(query))
        await self._scores_inner(ctx, query_text, user)

    @app_commands.command(
        name="scores",
        description="Get personal bests for a specific song",
    )
    @app_commands.describe(
        query="The song to search for. You don't have to be exact; try things out!",
        user="The user to get scores for.",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.autocomplete(query=song_title_autocomplete)
    @logged_app_command
    async def scores_slash(
        self,
        interaction: discord.Interaction["ChuniBot"],
        query: app_commands.Transform[str, AliasNameTransformer(lower=True)],
        user: discord.User | discord.Member | None = None,
    ):
        if await reject_obsolete_source(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ctx = await PenguinContext.from_interaction(interaction)
        ctx._panel_private = True
        await self._scores_inner(ctx, query, user)


async def setup(bot: "ChuniBot"):
    cog = ScoreQueriesCog(bot)
    try:
        await bot.add_cog(cog)
    except BaseException:
        await cog.cog_unload()
        raise
