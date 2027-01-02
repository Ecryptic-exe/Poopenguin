"""Rank human song abbreviations without changing canonical identities."""

import re
import unicodedata
from dataclasses import dataclass

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from chuni_penguin.database import Song
from chuni_penguin.services.song_id import explicit_song_id, local_song_id


def search_key(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def compact(value):
    return "".join(character for character in search_key(value) if character.isalnum())


def abbreviation_score(query, value):
    query, value = search_key(query), search_key(value)
    if query == value:
        return 100.0
    short, full = compact(query), compact(value)
    if not short or not full:
        return 0.0
    if short == full:
        return 99.0
    score = float(fuzz.WRatio(query, value))
    words = re.findall(r"[a-z0-9]+", re.sub(r"['\u2019]s\b", "", value))
    initials = "".join(word[0] for word in words)
    if len(short) >= 2 and len(words) >= 2 and short == initials:
        score = max(score, 96.0)
    if len(short) >= 2 and full.startswith(short):
        score = max(score, 92.0)
    return score


@dataclass(frozen=True)
class SongCandidate:
    song: Song
    score: float
    method: str
    variants: tuple[Song, ...] = ()

    @property
    def songs(self) -> tuple[Song, ...]:
        return (self.song, *self.variants)


@dataclass(frozen=True)
class DiscoveryResult:
    query: str
    candidates: tuple[SongCandidate, ...]
    needs_choice: bool
    exact_alias: bool


class SongDiscoveryService:
    def __init__(self, database, aliases):
        self.database, self.aliases = database, aliases

    async def search(
        self,
        query,
        *,
        guild_id=None,
        ignore_exact=False,
        exclude_song_id=None,
        excluded_song_ids=(),
    ):
        query = search_key(query)
        excluded = set(excluded_song_ids)
        if exclude_song_id is not None:
            excluded.add(exclude_song_id)
        identifier = explicit_song_id(query)
        if identifier is not None:
            song_id = local_song_id(identifier)
            if song_id is None or song_id in excluded:
                return DiscoveryResult(query, (), needs_choice=False, exact_alias=False)
            async with self.database.mapping_read_sessionmaker() as session:
                song = await session.get(
                    Song,
                    song_id,
                    options=(selectinload(Song.aliases), selectinload(Song.charts)),
                )
            candidates = (SongCandidate(song, 100.0, "id"),) if song is not None else ()
            return DiscoveryResult(
                query, candidates, needs_choice=False, exact_alias=False
            )

        if not query or len(query) > 100:
            msg = "請輸入 1\u2013100 字的歌曲名稱或簡寫。"
            raise ValueError(msg)
        cached = (
            [
                *self.aliases.alias_cache.get(0, []),
                *self.aliases.alias_cache.get(guild_id, []),
            ]
            if guild_id
            else list(self.aliases.alias_cache.get(0, []))
        )
        # A title hit covers all namesakes. Alias and artist hits belong
        # only to the indexed song, even when another title is identical.
        title_scores = {}
        target_scores = {}
        exact_aliases = set()
        for entry in cached:
            alias = search_key(entry.alias)
            is_title = entry.id is None and alias == search_key(entry.title)
            if not is_title and entry.song_id in excluded:
                continue
            if ignore_exact and entry.id is not None and alias == query:
                continue
            score = abbreviation_score(query, alias)
            if score < 45:
                continue
            if is_title:
                title_scores[entry.title] = (score, "title")
                continue
            key = (entry.song_id, entry.title)
            method = "alias" if entry.id is not None else "artist"
            previous = target_scores.get(key)
            if (
                previous is None
                or score > previous[0]
                or (score == previous[0] and method == "alias")
            ):
                target_scores[key] = (score, method)
            if method == "alias" and alias == query:
                exact_aliases.add(key)

        titles = set(title_scores)
        titles.update(title for _, title in target_scores)
        if not titles:
            return DiscoveryResult(query, (), needs_choice=False, exact_alias=False)
        async with self.database.mapping_read_sessionmaker() as session:
            # Validate before ranking so a dead exact alias never crowds out
            # a real suggestion. Only hydrate the shortlisted titles.
            lookup = select(Song.id, Song.title).where(Song.title.in_(titles))
            if excluded:
                lookup = lookup.where(Song.id.not_in(excluded))
            ranked = {}
            for song_id, title in await session.execute(lookup):
                for hit in (
                    title_scores.get(title),
                    target_scores.get((song_id, title)),
                ):
                    if hit is not None:
                        ranked[title] = max(ranked.get(title, 0), hit[0])
            if not ranked:
                return DiscoveryResult(query, (), needs_choice=False, exact_alias=False)
            best = max(ranked.values())
            threshold = 100 if best == 100 and not ignore_exact else max(45, best - 12)
            shortlist = sorted(
                (title for title, score in ranked.items() if score >= threshold),
                key=lambda title: (-ranked[title], title),
            )[:25]
            statement = (
                select(Song)
                .where(Song.title.in_(shortlist))
                .options(selectinload(Song.aliases), selectinload(Song.charts))
            )
            if excluded:
                statement = statement.where(Song.id.not_in(excluded))
            songs = list(await session.scalars(statement))
        families = {}
        for song in songs:
            families.setdefault(
                (search_key(song.title), search_key(song.artist)), []
            ).append(song)
        grouped = []
        for family in families.values():
            normal = [song for song in family if song.genre != "WORLD'S END"]
            # Multiple ordinary records may represent distinct editions. Do not
            # infer they are interchangeable merely from matching title/artist.
            batches = [family] if len(normal) <= 1 else [[song] for song in family]
            for members in batches:
                matched = []
                for song in members:
                    metrics = [
                        value
                        for value in (
                            title_scores.get(song.title),
                            target_scores.get((song.id, song.title)),
                        )
                        if value is not None
                    ]
                    if metrics:
                        matched.append(
                            (
                                song,
                                *max(
                                    metrics,
                                    key=lambda value: (value[0], value[1] == "title"),
                                ),
                            )
                        )
                if not matched:
                    continue
                best_match = max(matched, key=lambda row: (row[1], row[2] == "title"))
                score, method = best_match[1:]
                ordered = sorted(
                    members,
                    key=lambda song: (
                        song.genre == "WORLD'S END",
                        not song.available,
                        song.removed,
                        song.id,
                    ),
                )
                representative = ordered[0]
                if method == "alias":
                    # A specific WE alias must still open that exact record.
                    representative = next(
                        song
                        for song in ordered
                        if any(
                            row[0].id == song.id and row[1:] == (score, method)
                            for row in matched
                        )
                    )
                grouped.append(
                    SongCandidate(
                        representative,
                        score,
                        method,
                        tuple(song for song in ordered if song.id != representative.id),
                    )
                )
        candidates = tuple(
            sorted(
                (row for row in grouped if row.score >= threshold),
                key=lambda row: (-row.score, row.song.id),
            )[:25]
        )
        if not candidates:
            return DiscoveryResult(query, (), needs_choice=False, exact_alias=False)
        exact_alias = any(
            (song.id, song.title) in exact_aliases
            for candidate in candidates
            for song in candidate.songs
        )
        # Multiple exact aliases/titles and near ties require a real selection.
        clear = len(candidates) == 1 or (
            candidates[0].score - candidates[1].score >= 10
        )
        needs_choice = ignore_exact or not clear or candidates[0].score < 90
        return DiscoveryResult(query, candidates, needs_choice, exact_alias)
