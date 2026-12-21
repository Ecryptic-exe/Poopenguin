"""Resolve YouTube search results and short-lived audio URLs with yt-dlp."""

import asyncio
import logging
import re
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit

from discord.ext import commands
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .i18n import text

_log = logging.getLogger(__name__)
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_CHUNK_BYTES = str(1024 * 1024)
_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}


@dataclass(frozen=True, slots=True)
class Track:
    video_id: str
    title: str
    duration: int | None
    channel: str

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


@lru_cache(maxsize=4)
def _range_options(ffmpeg: str) -> tuple[str, ...]:
    """Older FFmpeg builds reject request_size before opening the input."""
    try:
        help_text = subprocess.run(
            [ffmpeg, "-hide_banner", "-h", "protocol=https"],
            capture_output=True,
            timeout=4,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ()
    if b"-request_size " not in help_text:
        return ()
    return (
        "-multiple_requests",
        "1",
        "-request_size",
        _CHUNK_BYTES,
        "-short_seek_size",
        _CHUNK_BYTES,
    )


@dataclass(frozen=True, slots=True)
class Stream:
    track: Track
    url: str
    headers: str
    direct: bool = True
    live: bool = False

    @property
    def input_options(self) -> tuple[str, ...]:
        options = (
            "-protocol_whitelist",
            "http,https,tcp,tls,crypto",
            "-rw_timeout",
            "15000000",
        )
        return (*options, "-headers", self.headers) if self.headers else options

    async def playback_options(self, ffmpeg: str, frame: int) -> tuple[str, ...]:
        options = self.input_options
        if self.live:
            return options
        if self.direct:
            # Bounded ranges keep long YouTube downloads ahead of playback.
            ranges = await asyncio.to_thread(_range_options, ffmpeg)
            options += (
                *ranges,
                "-reconnect",
                "1",
                "-reconnect_on_network_error",
                "1",
                "-reconnect_on_http_error",
                "5xx",
                "-reconnect_delay_max",
                "3",
            )
        if frame:
            options += ("-ss", f"{frame / 50:.3f}")
        return options


def video_id_from_link(query: str, *, guild_id: int | None = None) -> str | None:
    """Return a video ID for YouTube links, or None for search terms."""
    value = query.strip().removeprefix("<").removesuffix(">")
    if value.split("/", 1)[0].lower() in _HOSTS:
        value = "https://" + value
    if "://" not in value:
        return None

    error = text(guild_id, "single_link")
    try:
        url = urlsplit(value)
    except ValueError as exc:
        raise commands.CommandError(error) from exc
    if url.scheme not in {"http", "https"} or url.hostname not in _HOSTS:
        raise commands.CommandError(error)

    path = url.path.strip("/").split("/")
    video_id = ""
    if url.hostname == "youtu.be" and len(path) == 1:
        video_id = path[0]
    elif path == ["watch"]:
        video_id = parse_qs(url.query).get("v", [""])[0]
    elif len(path) == 2 and path[0] in {"shorts", "live", "embed"}:
        video_id = path[1]
    if not _VIDEO_ID.fullmatch(video_id):
        raise commands.CommandError(error)
    return video_id


def _track(info: dict) -> Track | None:
    video_id = info.get("id", "")
    if not isinstance(video_id, str) or not _VIDEO_ID.fullmatch(video_id):
        return None
    duration = info.get("duration")
    return Track(
        video_id,
        " ".join((info.get("title") or video_id).split()),
        int(duration) if isinstance(duration, (float, int)) else None,
        " ".join((info.get("channel") or info.get("uploader") or "").split()),
    )


def _extract(query: str, *, search: bool) -> dict:
    with YoutubeDL(
        {
            "format": "bestaudio[protocol=https]/bestaudio/best",
            # Some videos list audio formats that their media server rejects.
            "check_formats": None if search else "selected",
            "extract_flat": search,
            "noplaylist": True,
            "cachedir": False,
            "logger": _log,
            "socket_timeout": 10,
            "extractor_retries": 1,
            "retries": 1,
        }
    ) as ydl:
        return ydl.extract_info(query, download=False) or {}


async def _lookup(query: str, *, search: bool, guild_id: int | None) -> dict:
    try:
        async with asyncio.timeout(35):
            return await asyncio.to_thread(_extract, query, search=search)
    except (DownloadError, TimeoutError) as exc:
        message = text(guild_id, "lookup_failed")
        raise commands.CommandError(message) from exc


async def search_youtube(query: str, *, guild_id: int | None = None) -> list[Track]:
    info = await _lookup(f"ytsearch5:{query}", search=True, guild_id=guild_id)
    tracks = {}
    for entry in info.get("entries", ()):
        if entry and (track := _track(entry)) is not None:
            tracks.setdefault(track.video_id, track)
    return list(tracks.values())


async def resolve_stream(video_id: str, *, guild_id: int | None = None) -> Stream:
    info = await _lookup(
        f"https://www.youtube.com/watch?v={video_id}", search=False, guild_id=guild_id
    )
    track = _track(info)
    url = info.get("url", "")
    if track is None or not url.startswith(("https://", "http://")):
        message = text(guild_id, "no_audio")
        raise commands.CommandError(message)
    # Forward the extractor's audio request headers without accepting line breaks.
    headers = "".join(
        f"{name}: {value}\r\n"
        for name, value in info.get("http_headers", {}).items()
        if name.lower()
        in {"user-agent", "referer", "origin", "accept", "accept-language"}
        and "\r" not in value
        and "\n" not in value
    )
    return Stream(
        track,
        url,
        headers,
        direct=info.get("protocol") in {"http", "https"},
        live=bool(info.get("is_live")),
    )
