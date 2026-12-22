"""Resolve YouTube links, playlist entries, and short-lived audio URLs."""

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
_PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{2,128}")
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


@dataclass(frozen=True, slots=True)
class PlaylistLink:
    playlist_id: str


@dataclass(frozen=True, slots=True)
class Playlist:
    title: str
    tracks: list[Track]
    skipped: int
    limited: bool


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


def parse_youtube_link(
    query: str, *, playlists: bool = False, guild_id: int | None = None
) -> str | PlaylistLink | None:
    """Return the video ID or playlist link, or None for search terms."""
    value = query.strip().removeprefix("<").removesuffix(">")
    if value.split("/", 1)[0].lower() in _HOSTS:
        value = "https://" + value
    if "://" not in value:
        return None

    error = text(guild_id, "youtube_link" if playlists else "single_link")
    try:
        url = urlsplit(value)
    except ValueError as exc:
        raise commands.CommandError(error) from exc
    if url.scheme not in {"http", "https"} or url.hostname not in _HOSTS:
        raise commands.CommandError(error)

    path = url.path.strip("/").split("/")
    params = parse_qs(url.query)
    video_id = ""
    if url.hostname == "youtu.be" and len(path) == 1:
        video_id = path[0]
    elif path == ["watch"]:
        video_id = params.get("v", [""])[0]
    elif len(path) == 2 and path[0] in {"shorts", "live", "embed"}:
        video_id = path[1]
    playlist_id = params.get("list", [""])[0]
    playlist_path = path in (["playlist"], ["watch"]) or _VIDEO_ID.fullmatch(video_id)
    if playlists and playlist_id and playlist_path:
        if not _PLAYLIST_ID.fullmatch(playlist_id):
            raise commands.CommandError(error)
        return PlaylistLink(playlist_id)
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


def _extract(query: str, *, flat: bool, playlist_limit: int | None) -> dict:
    playlist_options = (
        {"playlist_items": f"1:{playlist_limit}"} if playlist_limit is not None else {}
    )
    with YoutubeDL(
        {
            "format": "bestaudio[protocol=https]/bestaudio/best",
            # Some videos list audio formats that their media server rejects.
            "check_formats": None if flat else "selected",
            "extract_flat": flat,
            "noplaylist": playlist_limit is None,
            "cachedir": False,
            "logger": _log,
            "socket_timeout": 10,
            "extractor_retries": 1,
            "retries": 1,
            **playlist_options,
        }
    ) as ydl:
        return ydl.extract_info(query, download=False) or {}


async def _lookup(
    query: str,
    *,
    flat: bool,
    guild_id: int | None,
    playlist_limit: int | None = None,
) -> dict:
    try:
        async with asyncio.timeout(35):
            return await asyncio.to_thread(
                _extract, query, flat=flat, playlist_limit=playlist_limit
            )
    except (DownloadError, TimeoutError) as exc:
        message = text(
            guild_id,
            "lookup_failed" if playlist_limit is None else "playlist_lookup_failed",
        )
        raise commands.CommandError(message) from exc


async def search_youtube(query: str, *, guild_id: int | None = None) -> list[Track]:
    info = await _lookup(f"ytsearch5:{query}", flat=True, guild_id=guild_id)
    tracks = {}
    for entry in info.get("entries", ()):
        if entry and (track := _track(entry)) is not None:
            tracks.setdefault(track.video_id, track)
    return list(tracks.values())


async def load_playlist(link: PlaylistLink, *, limit: int, guild_id: int) -> Playlist:
    info = await _lookup(
        f"https://www.youtube.com/playlist?list={link.playlist_id}",
        flat=True,
        guild_id=guild_id,
        playlist_limit=limit,
    )
    entries = (info.get("entries") or ())[:limit]
    tracks = []
    for entry in entries:
        if not entry or entry.get("availability") in (
            "private",
            "premium_only",
            "subscriber_only",
            "needs_auth",
        ):
            continue
        if (entry.get("title") or "").casefold() in (
            "[private video]",
            "[deleted video]",
        ):
            continue
        if (track := _track(entry)) is not None:
            tracks.append(track)
    if not tracks:
        message = text(guild_id, "playlist_empty")
        raise commands.CommandError(message)
    title = " ".join((info.get("title") or link.playlist_id).split())
    total = info.get("playlist_count")
    limited = total > limit if isinstance(total, int) else len(entries) == limit
    return Playlist(title, tracks, len(entries) - len(tracks), limited)


async def resolve_stream(video_id: str, *, guild_id: int | None = None) -> Stream:
    info = await _lookup(
        f"https://www.youtube.com/watch?v={video_id}", flat=False, guild_id=guild_id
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
