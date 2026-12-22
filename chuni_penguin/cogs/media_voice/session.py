"""Playback state for one voice connection."""

import asyncio
import logging
import random
from collections import deque
from collections.abc import Callable, Coroutine, Sequence
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import aiohttp
import discord
from discord.ext import commands
from edge_tts.exceptions import EdgeTTSException

from .audio import DEFAULT_TTS_LANGUAGE, PCMInput, VoiceMix, decode_pcm, synthesize
from .i18n import text
from .youtube import Stream, Track, resolve_stream

_log = logging.getLogger(__name__)
_PLAYBACK_ERRORS = (
    commands.CommandError,
    discord.ClientException,
    discord.opus.OpusError,
    discord.opus.OpusNotLoaded,
    OSError,
    TimeoutError,
)
_TTS_ERRORS = (*_PLAYBACK_ERRORS, aiohttp.ClientError, EdgeTTSException)
MAX_PENDING_TRACKS = 200


class PlaybackMode(StrEnum):
    OFF = "mode_off"
    ONE = "mode_one"
    SHUFFLE = "mode_shuffle"


@dataclass(frozen=True, slots=True)
class QueueEntry:
    track: Track
    notify: discord.abc.Messageable | None


@dataclass(eq=False, slots=True)
class _Speech:
    text: str
    queued_at: float
    language: str
    task: asyncio.Task[None] | None = None
    ready: PCMInput | None = None


class VoiceSession:
    def __init__(
        self,
        voice: discord.VoiceClient,
        channel: discord.VoiceChannel,
        ffmpeg: str,
        changed: Callable[[VoiceSession], None],
    ):
        self.voice = voice
        self.channel = channel
        self.ffmpeg = ffmpeg
        self.closed = False
        self.reconnecting = False
        self.current: QueueEntry | None = None
        self.queue: deque[QueueEntry] = deque()
        self.history: deque[QueueEntry] = deque(maxlen=50)
        self.tts_enabled = True
        self.tts_language = DEFAULT_TTS_LANGUAGE
        self.mode = PlaybackMode.OFF
        self.mix = VoiceMix()
        self._speech_queue: deque[_Speech] = deque()
        self._tts_connector: aiohttp.TCPConnector | None = None
        self._music_task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._loop = asyncio.get_running_loop()
        self._output_running = False
        self._changed = changed

    @property
    def elapsed(self) -> int:
        music = self.mix.music
        return music.frames_played // 50 if music is not None else 0

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[None]):
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            _log.error("Voice session task failed", exc_info=error)

    def _start_output(self):
        if self._output_running or not self.mix.active or self.closed:
            return
        if not self.voice.is_connected():
            self.connection_lost()
            return
        self.voice.play(self.mix, after=self._after_output)
        self._output_running = True

    def connection_lost(self):
        if self.closed or self.reconnecting:
            return
        self.reconnecting = True
        self.clear_speech()
        _log.warning(
            "Waiting for Discord voice to recover, %d tracks pending", len(self.queue)
        )
        self._changed(self)

    def resume_connection(self):
        if self.closed or not self.reconnecting or not self.voice.is_connected():
            return
        self.reconnecting = False
        try:
            self._start_output()
        except _PLAYBACK_ERRORS as exc:
            self._pause_on_error(exc)
        else:
            _log.info("Discord voice recovered, %d tracks pending", len(self.queue))
            self._changed(self)

    def _pause_on_error(self, error: Exception):
        _log.warning("Discord audio output stopped", exc_info=error)
        self.voice.stop()
        self.clear_speech()
        # Avoid an immediate retry loop on persistent encoder errors.
        self.mix.music_paused = self.current is not None
        self._changed(self)

    def _after_output(self, error: Exception | None):
        with suppress(RuntimeError):  # The bot's event loop may have shut down.
            self._loop.call_soon_threadsafe(self._output_finished, error)

    def _output_finished(self, error: Exception | None):
        self._output_running = False
        if self.closed:
            return
        if not self.voice.is_connected():
            self.connection_lost()
            return
        if error is None:
            # An input can arrive just after the audio thread ran out of work.
            try:
                self._start_output()
            except _PLAYBACK_ERRORS as exc:
                error = exc
            else:
                return
        self._pause_on_error(error)

    def add(self, entry: QueueEntry, stream: Stream | None = None) -> bool:
        return self.add_many((entry,), stream)

    @property
    def queue_slots(self) -> int:
        slots = MAX_PENDING_TRACKS - len(self.queue)
        if self.current is None:
            slots += 1  # One track can start immediately.
        return max(0, slots)

    def add_many(
        self, entries: Sequence[QueueEntry], stream: Stream | None = None
    ) -> bool:
        if not entries:
            return False
        idle = self.current is None
        if len(entries) > self.queue_slots:
            message = text(self.channel, "queue_full", limit=MAX_PENDING_TRACKS)
            raise commands.CommandError(message)
        self.queue.extend(entries)
        if idle and stream is not None:
            self._start_track(self.queue.popleft(), stream)
        elif idle:
            self._advance()
        else:
            self._changed(self)
        return idle

    def cycle_mode(self) -> str:
        modes = tuple(PlaybackMode)
        self.mode = modes[(modes.index(self.mode) + 1) % len(modes)]
        self._changed(self)
        return text(self.channel, "mode_changed", mode=text(self.channel, self.mode))

    def _advance(self):
        if not self.queue:
            self._start_track(None)
            return
        # Draw without replacement. Switching back to FIFO preserves the order
        # of the remaining requests, including duplicate titles.
        index = (
            random.randrange(len(self.queue))
            if self.mode is PlaybackMode.SHUFFLE
            else 0
        )
        entry = self.queue[index]
        del self.queue[index]
        self._start_track(entry)

    def _music_ready(self, pcm: PCMInput):
        if self.closed or self._music_task is not asyncio.current_task():
            return
        self.mix.music = pcm
        self._start_output()
        self._changed(self)

    async def _decode_stream(self, stream: Stream, pcm: PCMInput):
        options = await stream.playback_options(self.ffmpeg, pcm.frames_written)
        await decode_pcm(
            pcm,
            self.ffmpeg,
            stream.url,
            input_options=options,
            read_timeout=10 if not stream.live else 30,
        )
        duration = stream.track.duration
        if (
            not stream.live
            and duration is not None
            and pcm.frames_written < (duration - 2) * 50
        ):
            # A truncated HTTP response can still give FFmpeg exit code 0.
            message = "YouTube 串流提前結束。"
            raise OSError(message)

    async def _stream_music(self, track: Track, stream: Stream | None) -> Stream:
        # Leave room for a stalled decoder (10s), backoff and a fresh URL
        # lookup (up to 35s). 60s of PCM costs ~11 MiB per long recording.
        long_recording = (track.duration or 0) >= 300 and not (stream and stream.live)

        def underrun(frame: int):
            _log.warning(
                "YouTube %s buffer empty at %.2fs, waiting for audio",
                track.video_id,
                frame / 50,
            )

        pcm = PCMInput(
            capacity=(60 if long_recording else 12) * 50,
            prebuffer=2 * 50,
            refill=(6 if long_recording else 2) * 50,
            on_ready=self._music_ready,
            on_underrun=underrun,
        )
        retries = 0
        while True:
            # One FIFO spans retries. Seek past queued frames too, otherwise
            # reconnecting replays everything still waiting in the buffer.
            offset = pcm.frames_written
            try:
                stream = stream or await resolve_stream(track.video_id)
                await self._decode_stream(stream, pcm)
            except (OSError, commands.CommandError) as exc:
                if pcm.frames_written - offset >= 30 * 50:
                    retries = 0
                if retries >= 3:
                    raise
                retries += 1
                _log.warning(
                    "YouTube %s interrupted at %.2fs (%s), refreshing stream (%d/3)",
                    track.video_id,
                    pcm.frames_written / 50,
                    type(exc).__name__,
                    retries,
                )
                stream = None
                await asyncio.sleep(2 ** (retries - 1))
            else:
                await pcm.drain()
                return stream

    def _start_track(self, entry: QueueEntry | None, stream: Stream | None = None):
        if (
            self._music_task is not None
            and self._music_task is not asyncio.current_task()
        ):
            self._music_task.cancel()
        self.mix.music = None
        self.mix.music_paused = False
        self.current = entry
        self._music_task = self._spawn(self._play(entry, stream)) if entry else None
        self._changed(self)

    async def _play(self, entry: QueueEntry, stream: Stream | None):
        failure = None
        repeat = False
        try:
            stream = await self._stream_music(entry.track, stream)
        except _PLAYBACK_ERRORS as exc:
            failure = exc
            _log.warning(
                "Could not play YouTube video %s", entry.track.video_id, exc_info=exc
            )
        else:
            repeat = self.mode is PlaybackMode.ONE
            if not repeat:
                self.history.append(entry)
        finally:
            if self._music_task is asyncio.current_task() and not self.closed:
                if repeat:
                    self._start_track(entry, stream)
                else:
                    self._advance()
        if failure is not None and not self.closed and entry.notify is not None:
            title = discord.utils.escape_markdown(entry.track.title[:150])
            with suppress(discord.HTTPException):
                await entry.notify.send(
                    text(self.channel, "failed", title=title),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

    def previous(self) -> str:
        if not self.history:
            message = text(self.channel, "no_previous")
            raise commands.CommandError(message)
        # A shuffle draw is consumed when selected. Stepping back replays
        # history, and the next draw still comes from the unplayed entries.
        if self.current is not None and self.mode is not PlaybackMode.SHUFFLE:
            self.queue.appendleft(self.current)
        self._start_track(self.history.pop())
        return text(self.channel, "went_back")

    def toggle_pause(self) -> str:
        if self.current is None:
            message = text(self.channel, "nothing_playing")
            raise commands.CommandError(message)
        self.mix.music_paused = not self.mix.music_paused
        self._start_output()
        self._changed(self)
        return text(
            self.channel, "music_paused" if self.mix.music_paused else "music_resumed"
        )

    def skip(self) -> str:
        if self.current is None:
            message = text(self.channel, "no_skip")
            raise commands.CommandError(message)
        self.history.append(self.current)
        self._advance()
        return text(self.channel, "skipped")

    def speak(self, text: str):
        if (
            self.closed
            or self.reconnecting
            or not self.tts_enabled
            or len(self._speech_queue) >= 11
        ):
            return
        self._speech_queue.append(_Speech(text, self._loop.time(), self.tts_language))
        self._pump_speech()

    def _pump_speech(self):
        # Only the head may reach the mixer. Prepare at most one more line.
        for index in range(min(2, len(self._speech_queue))):
            line = self._speech_queue[index]
            if line.task is None:
                line.task = self._spawn(self._speak(line))
        if not self._speech_queue or self.mix.speech is not None:
            return
        head = self._speech_queue[0]
        if head.ready is not None:
            self.mix.speech = head.ready
            self._start_output()

    async def _speak(self, line: _Speech):
        started = self._loop.time()

        def ready(pcm: PCMInput):
            if line not in self._speech_queue:
                return
            line.ready = pcm
            elapsed = self._loop.time() - started
            if elapsed >= 2:
                _log.info(
                    "Voice chat TTS slow: %.2fs to first decoded audio, %.2fs queued",
                    elapsed,
                    started - line.queued_at,
                )
            self._pump_speech()

        try:
            if self._tts_connector is None:
                self._tts_connector = aiohttp.TCPConnector(limit=2, ttl_dns_cache=300)
            speech = synthesize(line.text, self._tts_connector, language=line.language)
            pcm = PCMInput(capacity=150, prebuffer=5, on_ready=ready)
            await decode_pcm(pcm, self.ffmpeg, "pipe:0", speech=speech)
            await pcm.drain()
        except _TTS_ERRORS as exc:
            _log.warning(
                "Voice chat TTS failed after %.2fs (%s)",
                self._loop.time() - started,
                type(exc).__name__,
            )
        finally:
            if line in self._speech_queue:
                self._speech_queue.remove(line)
                if self.mix.speech is line.ready:
                    self.mix.speech = None
                self._pump_speech()

    def clear_speech(self):
        for line in self._speech_queue:
            if line.task is not None:
                line.task.cancel()
        self._speech_queue.clear()
        self.mix.speech = None

    def set_tts(self, *, enabled: bool):
        self.tts_enabled = enabled
        if not enabled:
            self.clear_speech()
        self._changed(self)

    def set_tts_language(self, language: str):
        self.tts_language = language
        self._changed(self)

    async def close(self):
        self.closed = True
        self.voice.stop()
        self.mix.music = None
        self.clear_speech()
        self.current = None
        self.queue.clear()
        self.history.clear()
        self._changed(self)
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._tts_connector is not None:
            await self._tts_connector.close()
            self._tts_connector = None
