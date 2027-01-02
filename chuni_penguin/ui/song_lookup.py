"""Private, paged PP catalog search with an explicit handoff to song details."""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

import discord
from discord.ext import commands
from sqlalchemy import select

from chuni_penguin.context import PenguinContext
from chuni_penguin.database import Song
from chuni_penguin.services.rating_catalog import LocalRatings
from chuni_penguin.services.rating_search import DIFF_CODES, rating_matches
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t
from vendor.rating_bot.ratingbot.catalog import Song as CatalogSong
from vendor.rating_bot.ratingbot.catalog import normalize

from .song_details import SongDetailsView

_SIZE = 5
_SHORT = {name: code for code, name in DIFF_CODES.items()}


def _text(value, limit):
    text = " ".join(value.split()).replace("@", "@\u200b")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _match(index, query):
    if not query:
        return []
    exact = rating_matches(index, query, exact_only=True)
    return exact or rating_matches(index, query, limit=len(index.songs))


@dataclass(frozen=True)
class Results:
    local: LocalRatings
    origin: discord.Interaction
    query: str
    songs: list[CatalogSong]
    artists: dict[str, str]
    language: str


async def lookup(local, origin, query):
    query = query.strip()
    index = await local.index(origin.guild_id)
    songs = await asyncio.to_thread(_match, index, query)
    titles = Counter(song.title for song in songs)
    duplicates = [int(s.song_id) for s in songs if titles[s.title] > 1]
    artists = {}
    if duplicates:
        async with local.bot.begin_db_read() as db:
            rows = await db.execute(
                select(Song.id, Song.artist).where(Song.id.in_(duplicates))
            )
            artists = {str(key): artist for key, artist in rows if artist}
    return SongLookup(
        Results(local, origin, query, songs, artists, get_chunithm_language(origin))
    )


class SongLookup(discord.ui.View):
    def __init__(self, results: Results, page=0):
        super().__init__(timeout=300)
        self.results = results
        self.page = page
        self.busy = False
        start = page * _SIZE
        self.visible = results.songs[start : start + _SIZE]
        language = results.language
        self.retry.label = t(language, "Search again", "重新搜尋")
        lines = []
        options = []
        query = normalize(results.query)
        for song in self.visible:
            title = _text(song.title, 78)
            artist = _text(results.artists.get(song.song_id, ""), 36)
            alias = next((a for a in song.aliases if normalize(a) == query), None)
            if alias and normalize(song.title) != query:
                title += f" ({_text(alias, 28)})"
            diffs = song.difficulties
            levels = (
                ", ".join(diffs)
                if len(diffs) <= 2
                else " ".join(_SHORT[d] for d in diffs)
            )
            label = f"**{discord.utils.escape_markdown(title)}**"
            if artist:
                label += f" · {discord.utils.escape_markdown(artist)}"
            lines.append(f"{label} · {levels} · `id:{song.song_id}`")
            options.append(
                discord.SelectOption(
                    label=title[:100],
                    description=f"id:{song.song_id} · {artist or levels}",
                    value=song.song_id,
                )
            )
        if options:
            self.choose.options = options
            self.choose.placeholder = t(language, "Open a song", "選一首歌開啟")
        else:
            self.remove_item(self.choose)
        total = len(results.songs)
        if total > _SIZE:
            self.prev.disabled = not page
            self.next_page.disabled = start + _SIZE >= total
            self.prev.label = t(language, "Previous", "上一頁")
            self.next_page.label = t(language, "Next", "下一頁")
            lines.append(f"{start + 1}-{start + len(self.visible)} / {total}")
        else:
            self.remove_item(self.prev)
            self.remove_item(self.next_page)
        self.content = "\n".join(lines) or t(language, "No matches.", "查無歌曲。")

    async def interaction_check(self, interaction):
        if (
            self.is_finished()
            or self.busy
            or interaction.user.id != self.results.origin.user.id
        ):
            await interaction.response.send_message(
                t(
                    self.results.language,
                    "Use /song_search to start a new search.",
                    "請用 /song_search 重新搜尋。",
                ),
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self):
        self.stop()
        with suppress(discord.HTTPException):
            await self.results.origin.edit_original_response(view=None)

    async def _authorized_context(self, interaction):
        ctx = await PenguinContext.from_interaction(self.results.origin)
        ctx.interaction = interaction
        ctx._panel_private = True
        try:
            if not await ctx.bot.services.permissions.check(ctx):
                raise commands.CheckFailure
        except commands.CommandError:
            await interaction.followup.send(
                t(self.results.language, "Song unavailable.", "目前無法開啟歌曲。"),
                ephemeral=True,
            )
            return None
        return ctx

    @asynccontextmanager
    async def replacing(self):
        # ViewStore removes bindings by message and custom ID. Retire the old
        # handlers before registering a successor that reuses those IDs.
        self.stop()
        try:
            yield
        except Exception:
            restored = SongLookup(self.results, self.page)
            with suppress(discord.HTTPException):
                await self.results.origin.edit_original_response(
                    content=restored.content,
                    view=restored,
                    embeds=[],
                    attachments=[],
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            raise

    async def _move(self, interaction, page):
        if not await self.interaction_check(interaction):
            return
        if not 0 <= page * _SIZE < len(self.results.songs):
            return
        view = SongLookup(self.results, page)
        async with self.replacing():
            await interaction.response.edit_message(
                content=view.content,
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )

    @discord.ui.button(custom_id="song_lookup:prev", row=1)
    async def prev(self, interaction, button):
        await self._move(interaction, self.page - 1)

    @discord.ui.button(custom_id="song_lookup:next", row=1)
    async def next_page(self, interaction, button):
        await self._move(interaction, self.page + 1)

    @discord.ui.button(custom_id="song_lookup:retry", row=1)
    async def retry(self, interaction, button):
        if await self.interaction_check(interaction):
            await interaction.response.send_modal(LookupModal(self))

    @discord.ui.select(custom_id="song_lookup:select", row=0)
    async def choose(self, interaction, selector):
        if not await self.interaction_check(interaction):
            return
        candidate = next(
            (s for s in self.visible if selector.values == [s.song_id]), None
        )
        language = self.results.language
        if candidate is None:
            await interaction.response.send_message(
                t(language, "Choose from the current page.", "請從目前這頁選曲。"),
                ephemeral=True,
            )
            return
        self.busy = True
        try:
            await interaction.response.defer()
            song = await self.results.local.selected_song(
                candidate, candidate.difficulties[0]
            )
            if song is None:
                await interaction.followup.send(
                    t(
                        language,
                        "Song unavailable. Search again.",
                        "歌曲已變更。請重新搜尋。",
                    ),
                    ephemeral=True,
                )
                return
            ctx = await self._authorized_context(interaction)
            if ctx is None or self.is_finished():
                return
            card = LookupDetails(ctx, song, self.results, self.page)
            async with self.replacing():
                await card.start_analysis(interaction)
        finally:
            self.busy = False


class LookupModal(discord.ui.Modal):
    def __init__(self, view):
        language = view.results.language
        super().__init__(title=t(language, "Search again", "重新搜尋"), timeout=300)
        self.source = view
        self.query = discord.ui.TextInput(
            default=view.results.query[:300], max_length=300
        )
        self.add_item(
            discord.ui.Label(
                text=t(language, "Title, alias or id:120", "曲名、別名或 id:120"),
                component=self.query,
            )
        )

    async def on_submit(self, interaction):
        view = self.source
        if not await view.interaction_check(interaction):
            return
        query = self.query.value.strip()
        if not query:
            await interaction.response.send_message(
                t(
                    view.results.language,
                    "Enter a song title or ID.",
                    "請輸入曲名或編號。",
                ),
                ephemeral=True,
            )
            return
        view.busy = True
        try:
            await interaction.response.defer()
            if await view._authorized_context(interaction) is None:
                return
            fresh = await lookup(view.results.local, view.results.origin, query)
            if not view.is_finished():
                async with view.replacing():
                    await interaction.edit_original_response(
                        content=fresh.content,
                        view=fresh,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
        finally:
            view.busy = False


class LookupDetails(SongDetailsView):
    def __init__(self, ctx, song, results, page):
        super().__init__(ctx, [song], initial_tab="overview")
        self.results = results
        self.lookup_page = page
        self.search_query = results.query

    def _controls(self, rendered):
        selected = super()._controls(rendered)
        if self.state.tab == "overview":
            self.back.label = t(
                self.results.language, "Back to results", "返回搜尋結果"
            )
            self.add_item(self.back)
        return selected

    @discord.ui.button(custom_id="song_lookup:back", row=4)
    async def back(self, interaction, button):
        from .panel import session_for

        if not await self.interaction_check(interaction):
            return
        session = session_for(self.ctx)
        if self.is_finished() or session.closed or session.active_view is not self:
            await interaction.response.send_message(
                t(self.results.language, "Search expired.", "搜尋已逾時。"),
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        await self.deactivate()
        restored = SongLookup(self.results, self.lookup_page)
        await interaction.edit_original_response(
            content=restored.content,
            embeds=[],
            attachments=[],
            view=restored,
            allowed_mentions=discord.AllowedMentions.none(),
        )
