"""YouTube playback and TTS for Poopenguin's voice channels."""

import asyncio
import logging
import re
import shutil
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, override

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from chuni_penguin.context import PenguinContext, PenguinGuildContext
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language

from .audio import MAX_TTS_MESSAGE_LENGTH, TTS_VOICES
from .i18n import VoiceTranslator, voice_localizations
from .i18n import text as tr
from .session import MAX_PENDING_TRACKS, QueueEntry, VoiceSession
from .transport import MediaVoiceClient, VoiceEncryptionTimeout
from .views import NO_MENTIONS, ControlView, SearchResults, now_playing, queue_embed
from .youtube import (
    PlaylistLink,
    Track,
    load_playlist,
    parse_youtube_link,
    resolve_stream,
    search_youtube,
)

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot

_log = logging.getLogger(__name__)
_NON_SPEECH = re.compile(r"https?://\S+|<a?:\w+:\d+>")


def _voice_choice(code: str) -> app_commands.Choice[str]:
    choice = app_commands.Choice(
        name=app_commands.locale_str(
            tr("english", f"voice_{code}"), media_voice_code=code
        ),
        value=code,
    )
    choice.name_localizations = voice_localizations(code)
    return choice


@dataclass(frozen=True, slots=True)
class PlaybackTarget:
    channel: discord.VoiceChannel
    session: VoiceSession | None


class MediaVoice(
    commands.Cog, name="MediaVoice", command_attrs={"extras": {"invoke_on_edit": False}}
):
    def __init__(self, bot: ChuniBot):
        self.bot = bot
        self.voice_translator = VoiceTranslator()
        self.sessions: dict[int, VoiceSession] = {}
        self._watchers: dict[int, asyncio.Task[None]] = {}
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._panels: defaultdict[VoiceSession, set[ControlView]] = defaultdict(set)
        self._unloading = False

    @override
    async def cog_unload(self):
        self._unloading = True
        for guild_id, lock in tuple(self._locks.items()):
            async with lock:
                if (session := self.sessions.get(guild_id)) is not None:
                    await self._close_session(session)

    def _refresh_panels(self, session: VoiceSession):
        for panel in self._panels.get(session, ()):
            panel.refresh()

    def forget_panel(self, panel: ControlView):
        if (panels := self._panels.get(panel.session)) is not None:
            panels.discard(panel)
            if not panels:
                del self._panels[panel.session]

    @staticmethod
    def _voice_channel(member: discord.Member) -> discord.VoiceChannel:
        channel = member.voice.channel if member.voice is not None else None
        if not isinstance(channel, discord.VoiceChannel):
            message = tr(member, "join_first")
            raise commands.CommandError(message)
        return channel

    def require_session(
        self, member: discord.Member, *, expected: VoiceSession | None = None
    ) -> VoiceSession:
        session = self.sessions.get(member.guild.id)
        if session is None or (expected is not None and session is not expected):
            message = tr(member, "no_session")
            raise commands.CommandError(message)
        if self._voice_channel(member) != session.channel:
            message = tr(member, "same_channel")
            raise commands.CommandError(message)
        return session

    def playback_target(self, member: discord.Member) -> PlaybackTarget:
        target = PlaybackTarget(
            self._voice_channel(member), self.sessions.get(member.guild.id)
        )
        self._check_target(member, target)
        return target

    def _check_target(
        self, member: discord.Member, target: PlaybackTarget
    ) -> VoiceSession | None:
        if self._unloading or self._voice_channel(member) != target.channel:
            message = tr(member, "changed")
            raise commands.CommandError(message)
        session = self.sessions.get(member.guild.id)
        if target.session is not None and session is not target.session:
            message = tr(member, "ended")
            raise commands.CommandError(message)
        if session is not None and session.channel != target.channel:
            message = tr(member, "other_channel")
            raise commands.CommandError(message)
        return session

    def _check_permission(self, member: discord.Member, channel_id: int, command: str):
        permissions = self.bot.permissions
        ban, _ = permissions.get_denylist_entry(member.id, member.guild)
        if ban is not None:
            message = tr(member, "denied")
            raise commands.CommandError(message)
        if member.guild_permissions.manage_guild:
            return
        permission = permissions.get_permission(
            self.qualified_name,
            command,
            member.guild.id,
            channel_id,
            member.id,
            {role.id for role in member.roles},
        )
        if permission is not None and not permission.is_allowed:
            message = tr(member, "disabled")
            raise commands.CommandError(message)

    def component_member(
        self, interaction: discord.Interaction, command: str
    ) -> discord.Member:
        member = interaction.user
        if not isinstance(member, discord.Member) or interaction.channel_id is None:
            raise commands.NoPrivateMessage
        self._check_permission(member, interaction.channel_id, command)
        return member

    async def _join_locked(
        self, member: discord.Member, target: PlaybackTarget
    ) -> VoiceSession:
        session = self._check_target(member, target)
        if session is not None:
            if not session.voice.is_connected():
                message = tr(member, "reconnecting")
                raise commands.CommandError(message)
            return session
        if member.guild.voice_client is not None:
            message = tr(member, "busy")
            raise commands.CommandError(message)

        channel = target.channel
        me = channel.guild.me
        if me is None:
            message = tr(member, "missing_bot")
            raise commands.CommandError(message)
        permissions = channel.permissions_for(me)
        missing = [
            name
            for name in ("view_channel", "connect", "speak")
            if not getattr(permissions, name)
        ]
        if missing:
            raise commands.BotMissingPermissions(missing)
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            message = tr(member, "ffmpeg")
            raise commands.CommandError(message)

        try:
            voice = await channel.connect(
                cls=MediaVoiceClient, timeout=30, self_deaf=True
            )
        except VoiceEncryptionTimeout as exc:
            message = tr(member, "encryption_timeout")
            raise commands.CommandError(message) from exc
        except aiohttp.ClientConnectorDNSError as exc:
            _log.warning("Discord voice DNS lookup failed for channel %s", channel.id)
            message = tr(member, "join_dns")
            raise commands.CommandError(message) from exc
        except TimeoutError as exc:
            _log.warning(
                "Discord voice connection timed out for channel %s", channel.id
            )
            message = tr(member, "join_timeout")
            raise commands.CommandError(message) from exc
        except (
            discord.ClientException,
            discord.HTTPException,
            RuntimeError,
            OSError,
        ) as exc:
            _log.warning(
                "Could not connect to Discord voice channel %s",
                channel.id,
                exc_info=exc,
            )
            message = tr(member, "connect_failed")
            raise commands.CommandError(message) from exc

        session = VoiceSession(voice, channel, ffmpeg, self._refresh_panels)
        self.sessions[member.guild.id] = session
        if (
            self._unloading
            or member.voice is None
            or member.voice.channel != channel
            or voice.channel != channel
        ):
            await self._close_session(session)
            message = tr(member, "changed")
            raise commands.CommandError(message)
        self._watchers[member.guild.id] = asyncio.create_task(
            self._watch_voice(session)
        )
        return session

    async def _watch_voice(self, session: VoiceSession):
        # discord.py may reconnect without sending another channel change.
        # Wait for its existing client only. Never rejoin after a kick.
        guild = session.channel.guild
        loop = asyncio.get_running_loop()
        deadline = None
        while not session.closed:
            await asyncio.sleep(1)
            if guild.voice_client is session.voice:
                if session.voice.is_connected():
                    deadline = None
                    if session.reconnecting:
                        session.resume_connection()
                    continue
                session.connection_lost()
                if deadline is None:
                    deadline = loop.time() + 60
                if loop.time() < deadline:
                    continue
            async with self._locks[guild.id]:
                if self.sessions.get(guild.id) is not session:
                    return
                if guild.voice_client is session.voice and session.voice.is_connected():
                    continue
                _log.warning(
                    "Voice connection ended, closing session with %d pending tracks",
                    len(session.queue),
                )
                await self._close_session(
                    session, disconnect=guild.voice_client is session.voice
                )
                return

    async def _close_session(self, session: VoiceSession, *, disconnect: bool = True):
        guild_id = session.channel.guild.id
        self.sessions.pop(guild_id, None)
        watcher = self._watchers.pop(guild_id, None)
        if watcher is not None and watcher is not asyncio.current_task():
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        await session.close()
        if disconnect:
            with suppress(discord.HTTPException):
                await session.voice.disconnect(force=True)

    async def leave_session(
        self, member: discord.Member, *, expected: VoiceSession | None = None
    ):
        async with self._locks[member.guild.id]:
            await self._close_session(self.require_session(member, expected=expected))

    async def add_video(
        self,
        member: discord.Member,
        origin: discord.abc.Messageable | None,
        target: PlaybackTarget,
        video: str | Track,
        *,
        language: str | None = None,
    ) -> str:
        self._check_target(member, target)
        # A search result already has the metadata we need to queue it.
        # Resolve the short-lived stream only when its turn comes.
        if isinstance(video, Track):
            track, stream = video, None
        else:
            stream = await resolve_stream(video, guild_id=member.guild.id)
            track = stream.track
        async with self._locks[member.guild.id]:
            joined = member.guild.id not in self.sessions
            session = await self._join_locked(member, target)
            started = session.add(QueueEntry(track, origin), stream)
            count = len(session.queue)
        _log.info(
            "YouTube %s %s, %d pending",
            track.video_id,
            "starting" if started else "queued",
            count,
        )
        title = discord.utils.escape_markdown(track.title[:150])
        language = language or get_chunithm_language(member)
        if started:
            status = tr(
                language, "starting" if stream is None else "started", title=title
            )
        else:
            status = tr(language, "queued", title=title, count=count)
        if joined:
            status += "\n" + tr(
                language,
                "notice",
                language=tr(language, f"voice_{session.tts_language}"),
            )
        return status

    async def add_playlist(
        self,
        member: discord.Member,
        origin: discord.abc.Messageable | None,
        target: PlaybackTarget,
        link: PlaylistLink,
        *,
        language: str | None = None,
    ) -> str:
        guild_id = member.guild.id
        playlist = await load_playlist(
            link, limit=MAX_PENDING_TRACKS, guild_id=guild_id
        )
        async with self._locks[guild_id]:
            joined = guild_id not in self.sessions
            session = await self._join_locked(member, target)
            slots = session.queue_slots
            if not slots:
                message = tr(member, "queue_full", limit=MAX_PENDING_TRACKS)
                raise commands.CommandError(message)
            entries = [QueueEntry(track, origin) for track in playlist.tracks[:slots]]
            session.add_many(entries)
            pending = len(session.queue)

        _log.info(
            "Imported YouTube playlist %s, %d songs, %d pending",
            link.playlist_id,
            len(entries),
            pending,
        )
        language = language or get_chunithm_language(member)
        status = tr(
            language,
            "playlist_added",
            title=discord.utils.escape_markdown(playlist.title[:150]),
            added=len(entries),
            pending=pending,
        )
        if playlist.skipped:
            status += "\n" + tr(language, "playlist_skipped", count=playlist.skipped)
        if playlist.limited:
            status += "\n" + tr(language, "playlist_limit", limit=MAX_PENDING_TRACKS)
        if omitted := len(playlist.tracks) - len(entries):
            status += "\n" + tr(
                language, "playlist_overflow", count=omitted, limit=MAX_PENDING_TRACKS
            )
        if joined:
            status += "\n" + tr(
                language,
                "notice",
                language=tr(language, f"voice_{session.tts_language}"),
            )
        return status

    async def request_track(
        self,
        member: discord.Member,
        origin: discord.abc.Messageable | None,
        query: str,
        mode: Literal["play", "add", "search"],
        target: PlaybackTarget,
        *,
        language: str | None = None,
    ) -> tuple[str, SearchResults | None]:
        self._check_target(member, target)
        query = query.strip()
        if not query or len(query) > 500:
            message = tr(member, "bad_query")
            raise commands.CommandError(message)
        link = parse_youtube_link(query, guild_id=member.guild.id)
        if mode == "search" and link is not None:
            message = tr(member, "keyword_only")
            raise commands.CommandError(message)
        if isinstance(link, PlaylistLink):
            return await self.add_playlist(
                member, origin, target, link, language=language
            ), None
        if link is not None:
            return await self.add_video(
                member, origin, target, link, language=language
            ), None
        if mode == "add":
            message = tr(member, "youtube_link")
            raise commands.CommandError(message)

        results = await search_youtube(query, guild_id=member.guild.id)
        self._check_target(member, target)
        if not results:
            return tr(language or member, "no_results"), None
        return tr(language or member, "choose"), SearchResults(
            self, target, results, member.id, mode, language
        )

    async def _request(
        self,
        ctx: PenguinGuildContext,
        query: str,
        mode: Literal["play", "add", "search"],
    ):
        await ctx.defer()
        text, view = await self.request_track(
            ctx.author,
            ctx.channel,
            query,
            mode,
            self.playback_target(ctx.author),
            language=get_chunithm_language(ctx),
        )
        if view is None:
            await ctx.send(text, allowed_mentions=NO_MENTIONS)
        else:
            view.message = await commands.Context.send(
                ctx, text, view=view, allowed_mentions=NO_MENTIONS
            )

    @commands.hybrid_command(name="join", aliases=["j"])
    @commands.guild_only()
    async def join(self, ctx: PenguinGuildContext):
        """Join your voice channel and read its chat aloud."""
        await ctx.defer()
        async with self._locks[ctx.guild.id]:
            session = await self._join_locked(
                ctx.author, self.playback_target(ctx.author)
            )
        notice = tr(
            ctx,
            "notice" if session.tts_enabled else "tts_off",
            language=tr(ctx, f"voice_{session.tts_language}"),
        )
        await ctx.send(
            tr(ctx, "joined", channel=session.channel.mention, notice=notice),
            allowed_mentions=NO_MENTIONS,
        )

    @commands.hybrid_command(name="play", aliases=["p"])
    @app_commands.describe(query="YouTube video link, playlist link, or search terms")
    @commands.guild_only()
    async def play(self, ctx: PenguinGuildContext, *, query: str):
        """Play a YouTube video, playlist, or search result."""
        await self._request(ctx, query, "play")

    @commands.hybrid_command(name="add", aliases=["addsong"])
    @app_commands.describe(link="YouTube video or playlist link")
    @commands.guild_only()
    async def add(self, ctx: PenguinGuildContext, *, link: str):
        """Queue a YouTube video or playlist."""
        await self._request(ctx, link, "add")

    @commands.hybrid_command(name="search", aliases=["ytsearch"])
    @app_commands.describe(query="Song title or search terms")
    @commands.guild_only()
    async def search(self, ctx: PenguinGuildContext, *, query: str):
        """Search YouTube and pick a track."""
        await self._request(ctx, query, "search")

    @commands.hybrid_command(name="control", aliases=["ctl"])
    @commands.guild_only()
    async def control(self, ctx: PenguinGuildContext):
        """Open the playback controls."""
        session = self.require_session(ctx.author)
        panel = ControlView(self, session)
        self._panels[session].add(panel)
        try:
            # Send the shared panel with its own two rows and voice membership checks.
            panel.message = await commands.Context.send(
                ctx, embed=panel.render(), view=panel, allowed_mentions=NO_MENTIONS
            )
        finally:
            if panel.message is None:
                self.forget_panel(panel)
        panel.refresh_if_changed()

    @commands.hybrid_command(name="previous", aliases=["prev"])
    @commands.guild_only()
    async def previous(self, ctx: PenguinGuildContext):
        """Play the previous track."""
        await ctx.send(self.require_session(ctx.author).previous())

    @commands.hybrid_command(name="pause", aliases=["pp"])
    @commands.guild_only()
    async def pause(self, ctx: PenguinGuildContext):
        """Pause or resume music."""
        await ctx.send(self.require_session(ctx.author).toggle_pause())

    @commands.hybrid_command(name="next", aliases=["mnext"])
    @commands.guild_only()
    async def next_track(self, ctx: PenguinGuildContext):
        """Skip to the next track."""
        await ctx.send(self.require_session(ctx.author).skip())

    @commands.hybrid_command(name="playmode", aliases=["pmode", "loop"])
    @commands.guild_only()
    async def playmode(self, ctx: PenguinGuildContext):
        """Cycle through in order, repeat one, and shuffle."""
        await ctx.send(self.require_session(ctx.author).cycle_mode())

    @commands.hybrid_command(name="queue", aliases=["q"])
    @commands.guild_only()
    async def queue(self, ctx: PenguinGuildContext):
        """Show the queue."""
        await ctx.send(
            embed=queue_embed(
                self.require_session(ctx.author), get_chunithm_language(ctx)
            ),
            allowed_mentions=NO_MENTIONS,
        )

    @commands.hybrid_command(name="nowplaying", aliases=["np"])
    @commands.guild_only()
    async def now(self, ctx: PenguinGuildContext):
        """Show the current track and progress."""
        await ctx.send(
            now_playing(self.require_session(ctx.author), get_chunithm_language(ctx)),
            allowed_mentions=NO_MENTIONS,
        )

    @commands.hybrid_command(name="tts", aliases=["readchat"])
    @app_commands.describe(
        enabled="Choose whether to enable TTS or leave blank to toggle it"
    )
    @commands.guild_only()
    async def tts(self, ctx: PenguinGuildContext, *, enabled: bool | None = None):
        """Turn chat TTS on or off."""
        session = self.require_session(ctx.author)
        session.set_tts(enabled=not session.tts_enabled if enabled is None else enabled)
        await ctx.send(
            tr(
                ctx,
                "tts_on" if session.tts_enabled else "tts_off",
                language=tr(ctx, f"voice_{session.tts_language}"),
            )
        )

    @commands.hybrid_command(name="ttslang", aliases=["ttsvoice"])
    @app_commands.choices(language=[_voice_choice(code) for code in TTS_VOICES])
    @app_commands.describe(
        language="Choose a language or automatic detection, or leave blank to see the current setting"
    )
    @commands.guild_only()
    async def ttslang(self, ctx: PenguinGuildContext, *, language: str | None = None):
        """Show or set the voice channel's TTS language."""
        session = self.require_session(ctx.author)
        options = ", ".join(f"`{code}`" for code in TTS_VOICES)
        if language is None:
            await ctx.send(
                tr(
                    ctx,
                    "tts_language_list",
                    language=tr(ctx, f"voice_{session.tts_language}"),
                    options=options,
                )
            )
            return
        language = language.strip().casefold()
        if language not in TTS_VOICES:
            message = tr(ctx, "tts_language_invalid", options=options)
            raise commands.BadArgument(message)
        session.set_tts_language(language)
        await ctx.send(
            tr(
                ctx,
                "tts_language_set",
                language=tr(ctx, f"voice_{session.tts_language}"),
            )
        )

    async def _leave(self, ctx: PenguinGuildContext):
        await ctx.defer()
        await self.leave_session(ctx.author)
        await ctx.send(tr(ctx, "left"))

    @commands.hybrid_command(name="leave", aliases=["dc"])
    @commands.guild_only()
    async def leave(self, ctx: PenguinGuildContext):
        """Leave the voice channel."""
        await self._leave(ctx)

    @commands.hybrid_command(name="fuckoff", aliases=["fo"])
    @commands.guild_only()
    async def fuckoff(self, ctx: PenguinGuildContext):
        """Leave the voice channel."""
        await self._leave(ctx)

    @commands.hybrid_command(name="stop", aliases=["st"])
    async def stop(self, ctx: PenguinContext):
        """Leave voice or stop radio or the guessing game."""
        member = ctx.author
        if isinstance(member, discord.Member):
            await ctx.defer()
            async with self._locks[member.guild.id]:
                session = self.sessions.get(member.guild.id)
                if (
                    session is not None
                    and member.voice is not None
                    and member.voice.channel == session.channel
                ):
                    await self._close_session(session)
                else:
                    session = None
            if session is not None:
                await ctx.send(tr(ctx, "left"))
                return
        legacy = self.bot.get_command("radiostop")
        if legacy is not None and await legacy.can_run(ctx):
            await ctx.invoke(legacy)
            return
        message = tr(ctx, "nothing_to_stop")
        raise commands.CommandError(message)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        author = message.author
        if not isinstance(author, discord.Member) or author.bot or message.is_system():
            return
        session = self.sessions.get(author.guild.id)
        if (
            session is None
            or session.channel.id != message.channel.id
            or not session.tts_enabled
        ):
            return
        with suppress(commands.CommandError):
            self._check_permission(author, message.channel.id, "tts")
            ctx = await commands.Bot.get_context(self.bot, message)
            if (
                ctx.prefix is not None
                or self.sessions.get(author.guild.id) is not session
            ):
                return
            if (
                session.channel.id != message.channel.id
                or not session.voice.is_connected()
            ):
                return
            cleaned = discord.utils.remove_markdown(
                _NON_SPEECH.sub("", message.clean_content)
            )
            text = "\n".join(
                " ".join(line.split()) for line in cleaned.splitlines()
            ).strip()
            text = text[:MAX_TTS_MESSAGE_LENGTH]
            if text:
                session.speak(text)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if (
            self.bot.user is None
            or member.id != self.bot.user.id
            or before.channel == after.channel
        ):
            return
        session = self.sessions.get(member.guild.id)
        if session is None:
            return
        async with self._locks[member.guild.id]:
            if (
                self.sessions.get(member.guild.id) is not session
                or session.channel != before.channel
            ):
                return
            if isinstance(after.channel, discord.VoiceChannel):
                session.clear_speech()
                session.channel = after.channel
                self._refresh_panels(session)
            elif member.guild.voice_client is session.voice:
                # A transient channel=None is also emitted during reconnect.
                session.connection_lost()
            else:
                await self._close_session(session, disconnect=False)


async def setup(bot: ChuniBot):
    cog = MediaVoice(bot)
    await bot.add_cog(cog)
    if bot.tree.translator is None:
        await bot.tree.set_translator(cog.voice_translator)


async def teardown(bot: ChuniBot):
    if isinstance(bot.tree.translator, VoiceTranslator):
        await bot.tree.set_translator(None)
