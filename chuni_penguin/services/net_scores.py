"""Owner-only, demand-driven NET song reads shared by cards and commands."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from unicodedata import normalize

from sqlalchemy import select

from chuni_penguin.adapters.chunithm_net.adapter import complete_score_read
from chuni_penguin.adapters.errors import AuthenticationError, NetworkError
from chuni_penguin.database import Cookie, Song

from .native_scores import AccountChanged
from .net_session import active_net_identity, net_identity
from .song_details import SongScores

_TTL = 3 * 60 * 60
_LIMIT = 512


@dataclass(slots=True)
class _Entry:
    title: str
    identity: bytes | None = None
    result: SongScores | None = None
    expires: float = 0
    pending: asyncio.Task | None = None
    waiters: int = 0


def _cache(database) -> OrderedDict[tuple[int, int], _Entry]:
    if not hasattr(database, "_net_song_scores"):
        database._net_song_scores = OrderedDict()
    return database._net_song_scores


def invalidate_net_database(database, user_id: int) -> None:
    cache = getattr(database, "_net_song_scores", {})
    for key in tuple(cache):
        if key[0] == user_id:
            del cache[key]


def invalidate_net_scores(bot, user_id: int) -> None:
    invalidate_net_database(bot.services.database, user_id)


def _title(name: str | None) -> str:
    # Preserve case so FLOWER and Flower remain distinct.
    return " ".join(normalize("NFKC", name or "").split())


def _changed():
    return AccountChanged("CHUNITHM-NET account or scores changed. Please retry.")


async def _identity(bot, uid: int) -> bytes:
    saved = await bot.services.database.cookies.get_by_discord_id(uid)
    cookie = saved.cookie if saved is not None else None
    identity = active_net_identity(bot.services.database, uid, cookie)
    if identity is None:
        raise _changed()
    return identity


async def read_net_song(client, song_id: int, title: str | None):
    """Check the document identity before the caller commits staged score rows."""
    records = tuple(
        await client.get_personal_bests_on_song(song_id, validate_page=True)
    )
    expected = _title(title)
    # The document parser assigns the requested idx. The title must agree too.
    if any(
        row.song.id != song_id or (expected and _title(row.song.title) != expected)
        for row in records
    ):
        msg = "CHUNITHM-NET returned records for another song."
        raise NetworkError(msg)
    return records


async def _fetch(ctx, key, entry: _Entry) -> SongScores:
    uid, sid = key
    bot = ctx.bot
    database = bot.services.database
    cache = _cache(database)

    async def validate_write(session):
        if session is not None:
            cookie = await session.scalar(
                select(Cookie.cookie).where(Cookie.discord_id == uid)
            )
            if active_net_identity(database, uid, cookie) != entry.identity:
                raise _changed()
        if cache.get(key) is not entry:
            raise _changed()

    async with asyncio.timeout(20):
        async with bot.chunithm_networks.network(
            ctx, uid, kamaitachi=False, chunithm_net=True
        ) as client:
            if cache.get(key) is not entry or getattr(client, "discord_id", uid) != uid:
                raise _changed()
            async with complete_score_read(validate_write=validate_write):
                records = await read_net_song(client, sid, entry.title)
                if (
                    await _identity(bot, uid) != entry.identity
                    or cache.get(key) is not entry
                ):
                    raise _changed()
            # AccountService persists the refreshed jar on context exit.
            refreshed = getattr(client, "lwp_cookie_jar", None)
            expected = net_identity(refreshed) or entry.identity
        current = await _identity(bot, uid)
        if cache.get(key) is not entry or current not in (entry.identity, expected):
            raise _changed()
        entry.identity = current
        return SongScores(client.NAME, records, saved_at=datetime.now(UTC))


async def song_scores(ctx, song: Song) -> SongScores:
    bot = ctx.bot
    uid = ctx.author.id
    key = (uid, song.id)
    song.raise_if_not_available()
    cache = _cache(bot.services.database)
    title = _title(song.title)
    entry = cache.get(key)
    if entry is None or entry.title != title:
        cache[key] = entry = _Entry(title)
    cache.move_to_end(key)
    if len(cache) > _LIMIT:
        cache.popitem(last=False)

    # Reserve before the first await so even a delayed cookie read cannot
    # resurrect a generation removed by logout or sync.
    try:
        identity = await _identity(bot, uid)
    except AuthenticationError:
        if cache.get(key) is entry:
            invalidate_net_scores(bot, uid)
        raise
    if cache.get(key) is not entry:
        raise _changed()
    if entry.identity is not None and entry.identity != identity:
        cache[key] = entry = _Entry(title)
    entry.identity = identity
    if entry.result is not None and monotonic() < entry.expires:
        return entry.result

    if entry.pending is None:
        entry.pending = asyncio.create_task(_fetch(ctx, key, entry))
    task = entry.pending
    entry.waiters += 1
    try:
        result = await asyncio.shield(task)
        if cache.get(key) is not entry:
            raise _changed()
        if entry.result is not result:
            entry.result = result
            entry.expires = monotonic() + _TTL
        return result
    finally:
        entry.waiters -= 1
        if not entry.waiters:
            entry.pending = None
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def cached_song_result(database, user_id: int, song_id: int) -> SongScores | None:
    """Capture this exact result, without extending its lifetime or fetching."""
    entry = getattr(database, "_net_song_scores", {}).get((user_id, song_id))
    if entry is None or monotonic() >= entry.expires:
        return None
    return entry.result


async def song_result_current(ctx, song_id: int, result: SongScores | None) -> bool:
    if result is None:
        return False
    uid = ctx.author.id
    database = ctx.bot.services.database
    try:
        identity = await _identity(ctx.bot, uid)
    except AuthenticationError:
        return False
    # Sync/logout may have removed or replaced the result during the cookie read.
    entry = getattr(database, "_net_song_scores", {}).get((uid, song_id))
    return (
        entry is not None
        and entry.identity == identity
        and cached_song_result(database, uid, song_id) is result
    )
