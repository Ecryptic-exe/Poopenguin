"""Decode two independent audio inputs and mix them on Discord's audio thread."""

import asyncio
import subprocess
import sys
from collections import Counter
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing, suppress
from itertools import groupby
from queue import Empty, SimpleQueue
from typing import override
from unicodedata import name

import aiohttp
import audioop
import discord
import edge_tts

FRAME_BYTES = 3840  # 20 ms of 48 kHz stereo, signed 16-bit PCM
SILENCE = bytes(FRAME_BYTES)
DEFAULT_TTS_LANGUAGE = "auto"
MAX_TTS_MESSAGE_LENGTH = 4000
MAX_TTS_SECTIONS = 12
TTS_VOICES = {
    "auto": "en-US-AvaMultilingualNeural",
    "zh-tw": "zh-TW-HsiaoChenNeural",
    "zh-hk": "zh-HK-HiuGaaiNeural",
    "en": "en-US-AriaNeural",
    "ja": "ja-JP-NanamiNeural",
    "ko": "ko-KR-SunHiNeural",
}


def _section_voice(line: str) -> str:
    scripts = Counter(
        name(char, "").split(" ", 1)[0] for char in line if char.isalpha()
    )
    kana = scripts["HIRAGANA"] + scripts["KATAKANA"]
    hangul = scripts["HANGUL"]
    han = scripts["CJK"]
    if kana and not hangul:
        return TTS_VOICES["ja"]
    if hangul and not kana:
        return TTS_VOICES["ko"]
    if not scripts or (not kana and not hangul and han * 2 >= scripts.total()):
        # Shared Han characters can't reliably distinguish Chinese dialects.
        return TTS_VOICES["zh-tw"]
    return TTS_VOICES["auto"]


def speech_sections(text: str, language: str) -> list[tuple[str, str]]:
    if language != "auto":
        return [(TTS_VOICES[language], text)]
    lines = (line for line in text.splitlines() if line.strip())
    sections = [
        (voice, "\n".join(group)) for voice, group in groupby(lines, _section_voice)
    ]
    if len(sections) > MAX_TTS_SECTIONS:
        # Bound the number of separate syntheses for a single chat message.
        rest = "\n".join(section for _, section in sections[MAX_TTS_SECTIONS - 1 :])
        sections[MAX_TTS_SECTIONS - 1 :] = [(TTS_VOICES["auto"], rest)]
    return sections


class PCMInput:
    def __init__(
        self,
        *,
        capacity: int = 25,
        prebuffer: int = 1,
        refill: int | None = None,
        on_ready: Callable[[PCMInput], None] | None = None,
        on_underrun: Callable[[int], None] | None = None,
    ):
        if refill is None:
            refill = prebuffer
        if not 1 <= prebuffer <= refill <= capacity:
            message = "Invalid PCM buffer size"
            raise ValueError(message)
        self._loop = asyncio.get_running_loop()
        self._frames: SimpleQueue[bytes | None] = SimpleQueue()
        self._space = asyncio.Semaphore(capacity)
        self._prebuffer = prebuffer
        self._refill = refill
        self._on_ready = on_ready
        self._on_underrun = on_underrun
        self._buffering = True
        self._finished = False
        self._drained = asyncio.Event()
        self.frames_played = 0
        self.frames_written = 0

    def _start(self):
        if self._on_ready is not None:
            callback, self._on_ready = self._on_ready, None
            callback(self)

    async def put(self, frame: bytes):
        await self._space.acquire()
        self._frames.put(frame)
        self.frames_written += 1
        if self.frames_written == self._prebuffer:
            self._start()

    async def drain(self):
        self._frames.put(None)
        self._finished = True
        self._start()  # Short clips may be smaller than the prebuffer.
        await self._drained.wait()

    def read(self) -> bytes | None:
        if self._buffering:
            if not self._finished and self._frames.qsize() < self._prebuffer:
                return None
            self._buffering = False
        try:
            frame = self._frames.get_nowait()
        except Empty:
            self._buffering = True
            self._prebuffer = self._refill
            if self._on_underrun is not None:
                self._loop.call_soon_threadsafe(self._on_underrun, self.frames_played)
            return None
        if frame is None:
            self._loop.call_soon_threadsafe(self._drained.set)
        else:
            self.frames_played += 1
            self._loop.call_soon_threadsafe(self._space.release)
        return frame


class VoiceMix(discord.AudioSource):
    def __init__(self):
        self.music: PCMInput | None = None
        self.speech: PCMInput | None = None
        self.music_paused = False

    @property
    def active(self) -> bool:
        return self.speech is not None or (
            self.music is not None and not self.music_paused
        )

    @override
    def read(self) -> bytes:
        music = None if self.music_paused else self.music
        speech = self.speech
        if music is None and speech is None:
            return b""

        # An empty buffer is an underrun on that input. The other input can
        # still be read on time, and neither decoder runs on the voice thread.
        song_frame = music.read() if music is not None else None
        speech_frame = speech.read() if speech is not None else None
        music_pcm = audioop.mul(song_frame, 2, 0.35) if song_frame else SILENCE
        if speech_frame is None:
            return music_pcm
        return audioop.add(music_pcm, audioop.mul(speech_frame, 2, 0.65), 2)


async def synthesize(
    text: str, connector: aiohttp.BaseConnector, *, language: str
) -> AsyncGenerator[bytes]:
    for voice, section in speech_sections(text, language):
        speech = edge_tts.Communicate(
            section, voice, connector=connector, connect_timeout=5, receive_timeout=8
        )
        async with aclosing(speech.stream()) as stream:
            async for chunk in stream:
                if chunk["type"] == "audio" and chunk["data"]:
                    yield chunk["data"]


async def _write_mp3(pipe: asyncio.StreamWriter, speech: AsyncGenerator[bytes]):
    try:
        # Limit time to first audio, not total speech duration. A full PCM
        # buffer may legitimately hold the writer while a previous line plays.
        async with asyncio.timeout(8) as startup, aclosing(speech):
            async for chunk in speech:
                if startup.when() is not None:
                    startup.reschedule(None)
                pipe.write(chunk)
                await pipe.drain()
    finally:
        pipe.close()


async def decode_pcm(
    target: PCMInput,
    ffmpeg: str,
    source: str,
    *,
    input_options: tuple[str, ...] = (),
    speech: AsyncGenerator[bytes] | None = None,
    read_timeout: float = 30,
):
    if speech is not None:
        # Edge always returns MP3. Avoid probing seconds of a live pipe.
        input_options = ("-f", "mp3", "-probesize", "32", "-analyzeduration", "1")
    process = await asyncio.create_subprocess_exec(
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        *input_options,
        "-i",
        source,
        "-vn",
        "-sn",
        "-dn",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-f",
        "s16le",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE
        if speech is not None
        else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    assert process.stdout is not None
    writer = (
        asyncio.create_task(_write_mp3(process.stdin, speech))
        if process.stdin is not None and speech is not None
        else None
    )
    produced_audio = False
    try:
        while True:
            try:
                # Time only FFmpeg reads, never a paused or full PCM queue.
                async with asyncio.timeout(read_timeout if produced_audio else 30):
                    frame = await process.stdout.readexactly(FRAME_BYTES)
            except asyncio.IncompleteReadError as exc:
                if exc.partial:
                    await target.put(exc.partial.ljust(FRAME_BYTES, b"\0"))
                    produced_audio = True
                break
            await target.put(frame)
            produced_audio = True
        if writer is not None:
            await writer
        if await process.wait() != 0 or not produced_audio:
            message = "FFmpeg 無法解碼音訊。"
            raise OSError(message)
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
        if writer is not None:
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
        await process.communicate()
