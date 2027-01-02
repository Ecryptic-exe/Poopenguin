# ruff: noqa: RUF001
"""Discord controls for the current voice session and YouTube results."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Literal, override

import discord
from discord.ext import commands

from chuni_penguin.ui.owner_view import send_view_message
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language

from .i18n import text as tr
from .session import PlaybackMode, VoiceSession
from .youtube import Track

if TYPE_CHECKING:
    from . import MediaVoice, PlaybackTarget

_log = logging.getLogger(__name__)
NO_MENTIONS = discord.AllowedMentions.none()


def _duration(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02}"


def now_playing(session: VoiceSession, language: str | None = None) -> str:
    language = language or get_chunithm_language(session.channel)
    if session.closed:
        return tr(language, "left")
    if session.current is None:
        return tr(
            language, "reconnecting" if session.reconnecting else "nothing_playing"
        )

    track = session.current.track
    status = "playing" if session.mix.music is not None else "loading"
    if session.reconnecting:
        status = "reconnecting"
    elif session.mix.music_paused:
        status = "paused"
    position = _duration(session.elapsed)
    if track.duration is not None:
        position += f" / {_duration(track.duration)}"
    title = discord.utils.escape_markdown(track.title[:150])
    return f"**[{title}]({track.url})**\n{tr(language, status)} · `{position}`"


def queue_embed(session: VoiceSession, language: str | None = None) -> discord.Embed:
    lines = []
    width = min(110, 3500 // max(1, len(session.queue)) - 8)
    for index, entry in enumerate(session.queue, 1):
        title = discord.utils.escape_markdown(entry.track.title)
        if len(title) > width:
            title = title[:width].rstrip("\\") + "…"
        lines.append(f"{index}. {title}")
    language = language or get_chunithm_language(session.channel)
    description = now_playing(session, language)
    if lines:
        description += "\n\n" + "\n".join(lines)
    return discord.Embed(
        title=f"{tr(language, 'queue')} · {len(lines)}",
        description=description,
    ).set_footer(text=tr(language, session.mode))


async def _report_error(interaction: discord.Interaction, error: Exception):
    if isinstance(error, commands.CommandError):
        text = str(error)
    else:
        _log.error("Voice interaction failed", exc_info=error)
        text = tr(interaction, "error")
    send = (
        interaction.followup.send
        if interaction.response.is_done()
        else interaction.response.send_message
    )
    with suppress(discord.HTTPException):
        await send(text, ephemeral=True, allowed_mentions=NO_MENTIONS)


class VoiceView(discord.ui.View):
    message: discord.Message | None = None

    @override
    async def on_error(
        self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item
    ):
        await _report_error(interaction, error)


class ControlView(VoiceView):
    def __init__(self, cog: MediaVoice, session: VoiceSession):
        super().__init__(timeout=300)
        self.cog = cog
        self.session = session
        self._revision = 0
        self._refresh_task: asyncio.Task[None] | None = None

    def render(self) -> discord.Embed:
        session = self.session
        language = get_chunithm_language(session.channel)
        self.leave.label = tr(language, "leave")
        self.mode.label = tr(language, session.mode)
        self.mode.emoji = {
            PlaybackMode.OFF: "➡️",
            PlaybackMode.ONE: "🔂",
            PlaybackMode.SHUFFLE: "🔀",
        }[session.mode]
        self.mode.style = (
            discord.ButtonStyle.secondary
            if session.mode is PlaybackMode.OFF
            else discord.ButtonStyle.primary
        )
        self.previous.disabled = not session.history
        self.pause.disabled = self.skip.disabled = session.current is None
        self.pause.label = tr(
            language, "resume" if session.mix.music_paused else "pause"
        )
        self.pause.emoji = "▶️" if session.mix.music_paused else "⏸️"
        embed = discord.Embed(
            description=now_playing(session, language),
            color=discord.Color.blurple(),
        )
        if not session.closed:
            embed.set_footer(
                text=tr(
                    language,
                    "footer",
                    count=len(session.queue),
                    state=tr(language, "on" if session.tts_enabled else "off"),
                    language=tr(language, f"voice_{session.tts_language}"),
                )
            )
        return embed

    def refresh(self):
        self._revision += 1
        self.refresh_if_changed()

    def refresh_if_changed(self):
        if (
            self._revision
            and self.message is not None
            and (self._refresh_task is None or self._refresh_task.done())
        ):
            self._refresh_task = asyncio.create_task(self._edit_panel_message())

    async def _edit_panel_message(self):
        assert self.message is not None
        while True:
            revision = self._revision
            try:
                await self.message.edit(
                    embed=self.render(),
                    view=None if self.session.closed or self.is_finished() else self,
                    allowed_mentions=NO_MENTIONS,
                )
            except discord.HTTPException:
                self.stop()
            if self.session.closed or self.is_finished():
                self.stop()
                self.cog.forget_panel(self)
                return
            if self._revision == revision:
                return

    @override
    async def on_timeout(self):
        self.cog.forget_panel(self)
        self.refresh()

    def _member(self, interaction: discord.Interaction, command: str) -> discord.Member:
        member = self.cog.component_member(interaction, command)
        self.cog.require_session(member, expected=self.session)
        return member

    async def _change(
        self, interaction: discord.Interaction, command: str, action: Callable[[], str]
    ):
        self._member(interaction, command)
        action()
        await interaction.response.defer()

    @discord.ui.button(emoji="⏮️", row=0)
    async def previous(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await self._change(interaction, "previous", self.session.previous)

    @discord.ui.button(emoji="⏸️", row=0)
    async def pause(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._change(interaction, "pause", self.session.toggle_pause)

    @discord.ui.button(emoji="⏭️", row=0)
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._change(interaction, "next", self.session.skip)

    @discord.ui.button(emoji="✖️", style=discord.ButtonStyle.danger, row=0)
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = self._member(interaction, "leave")
        await interaction.response.defer()
        await self.cog.leave_session(member, expected=self.session)

    @discord.ui.button(emoji="📋", row=1)
    async def queue(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._member(interaction, "queue")
        await interaction.response.send_message(
            embed=queue_embed(self.session, get_chunithm_language(interaction)),
            ephemeral=True,
            allowed_mentions=NO_MENTIONS,
        )

    @discord.ui.button(emoji="🎵", row=1)
    async def now(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._member(interaction, "nowplaying")
        await interaction.response.send_message(
            now_playing(self.session, get_chunithm_language(interaction)),
            ephemeral=True,
            allowed_mentions=NO_MENTIONS,
        )

    @discord.ui.button(emoji="➕", row=1)
    async def add(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = self._member(interaction, "add")
        await interaction.response.send_modal(
            TrackForm(
                self.cog,
                self.cog.playback_target(member),
                "add",
                get_chunithm_language(interaction),
            )
        )

    @discord.ui.button(emoji="🔍", row=1)
    async def search(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = self._member(interaction, "search")
        await interaction.response.send_modal(
            TrackForm(
                self.cog,
                self.cog.playback_target(member),
                "search",
                get_chunithm_language(interaction),
            )
        )

    @discord.ui.button(emoji="➡️", row=1)
    async def mode(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._change(interaction, "playmode", self.session.cycle_mode)


class TrackForm(discord.ui.Modal):
    def __init__(
        self,
        cog: MediaVoice,
        target: PlaybackTarget,
        command: Literal["add", "search"],
        language: str | None = None,
    ):
        language = language or get_chunithm_language(target.channel)
        super().__init__(
            title=tr(language, "add" if command == "add" else "search_title"),
            timeout=120,
        )
        self.cog = cog
        self.target = target
        self.command = command
        self.query = discord.ui.TextInput(
            label=tr(language, "link" if command == "add" else "keywords"),
            max_length=500,
        )
        self.add_item(self.query)

    @override
    async def on_submit(self, interaction: discord.Interaction):
        member = self.cog.component_member(interaction, self.command)
        await interaction.response.defer(thinking=True, ephemeral=True)
        text, view = await self.cog.request_track(
            member,
            interaction.channel,
            self.query.value,
            self.command,
            self.target,
            language=get_chunithm_language(interaction),
        )
        if view is None:
            await interaction.followup.send(
                text, ephemeral=True, allowed_mentions=NO_MENTIONS
            )
        else:
            await send_view_message(
                interaction,
                content=text,
                view=view,
                ephemeral=True,
                allowed_mentions=NO_MENTIONS,
            )

    @override
    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await _report_error(interaction, error)


class SearchResults(VoiceView):
    def __init__(
        self,
        cog: MediaVoice,
        target: PlaybackTarget,
        tracks: list[Track],
        owner_id: int,
        command: str,
        language: str | None = None,
    ):
        super().__init__(timeout=120)
        self.cog = cog
        self.target = target
        self.tracks = tracks
        self.owner_id = owner_id
        self.command = command
        self._selecting = False
        self.select = discord.ui.Select(
            placeholder=tr(language or target.channel, "select"),
            options=[
                discord.SelectOption(
                    label=track.title[:100],
                    value=str(index),
                    description=" · ".join(
                        part
                        for part in (
                            track.channel,
                            _duration(track.duration)
                            if track.duration is not None
                            else None,
                        )
                        if part
                    )[:100]
                    or None,
                )
                for index, track in enumerate(tracks)
            ],
        )
        self.select.callback = self._choose
        self.add_item(self.select)

    @override
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                tr(interaction, "owner_only"), ephemeral=True
            )
            return False
        if self._selecting:
            await interaction.response.send_message(
                tr(interaction, "selecting"), ephemeral=True
            )
            return False
        return True

    async def _choose(self, interaction: discord.Interaction):
        member = self.cog.component_member(interaction, self.command)
        track = self.tracks[int(self.select.values[0])]
        self._selecting = True
        try:
            await interaction.response.defer()
            confirmation = await self.cog.add_video(
                member,
                interaction.channel,
                self.target,
                track,
                language=get_chunithm_language(interaction),
            )
            self.stop()
            await interaction.edit_original_response(
                content=confirmation, view=None, allowed_mentions=NO_MENTIONS
            )
        finally:
            self._selecting = False

    @override
    async def on_timeout(self):
        if self.message is not None:
            with suppress(discord.HTTPException):
                await self.message.edit(view=None)
