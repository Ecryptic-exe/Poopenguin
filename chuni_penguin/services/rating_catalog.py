"""One Rating Bot BM25 catalog per visible alias set, using PP song IDs."""

import asyncio
from collections import defaultdict
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from chuni_penguin.database import Chart, Song
from chuni_penguin.services.rating_search import DIFF_CODES
from vendor.rating_bot.ratingbot.catalog import Catalog
from vendor.rating_bot.ratingbot.catalog import Song as CatalogSong

_CODES = {name: code for code, name in DIFF_CODES.items()}


async def _catalog_builder(bot, global_aliases):
    async with bot.begin_db_read() as session:
        rows = (
            await session.execute(
                select(Song.id, Song.title, Chart.difficulty)
                .join(Chart)
                .where(Chart.difficulty.in_(DIFF_CODES))
                .order_by(Song.id)
            )
        ).all()

    by_id = {}
    for song_id, title, difficulty in rows:
        song = by_id.setdefault(
            song_id,
            {
                "song_id": str(song_id),
                "title": title,
                "difficulties": [],
                "aliases": [],
            },
        )
        song["difficulties"].append(DIFF_CODES[difficulty])
    for song in by_id.values():
        song["difficulties"].sort(key=tuple(_CODES).index)
    for alias in global_aliases:
        if alias.id is not None and alias.song_id in by_id:
            by_id[alias.song_id]["aliases"].append(alias.alias)
    metadata = {"schema_version": 1, "songs": list(by_id.values())}

    @lru_cache(maxsize=4)
    def build(aliases):
        extra = defaultdict(list)
        for song_id, name in aliases:
            extra[str(song_id)].append(name)
        return Catalog(metadata, extra)

    return build


class LocalRatings:
    def __init__(self, bot):
        self.bot = bot
        self._lock = asyncio.Lock()
        self._global = None
        self._build = None

    async def index(self, guild_id):
        async with self._lock:
            cache = self.bot.utils.alias_cache
            # AliasService.reload replaces the public list on each alias change.
            if self._global is not cache[0]:
                aliases = cache[0]
                self._build = await _catalog_builder(self.bot, aliases)
                self._global = aliases
            private = tuple(
                (alias.song_id, alias.alias) for alias in cache.get(guild_id, ())
            )
            return await asyncio.to_thread(self._build, private)

    async def selected_song(
        self, candidate: CatalogSong, difficulty: str
    ) -> Song | None:
        """Recheck a local index hit after the user has chosen a chart."""
        async with self.bot.begin_db_read() as db:
            return await db.scalar(
                select(Song)
                .join(Chart)
                .where(
                    Song.id == int(candidate.song_id),
                    Song.title == candidate.title,
                    Chart.difficulty == _CODES[difficulty],
                )
                .options(joinedload(Song.aliases))
            )


def local_ratings(bot):
    search = bot.get_cog("RatingSearch")
    return search.local if search is not None else LocalRatings(bot)
