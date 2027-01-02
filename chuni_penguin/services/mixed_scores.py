"""Resolve imported bests against the same charts used by /song."""

import asyncio
import json
from collections import Counter
from functools import cache
from pathlib import Path
from typing import NamedTuple

from sqlalchemy import select

from chuni_penguin.database import Chart, PersonalBest, PlayerSource, Song


def source_key(song_id, *, chunilib):
    # A zero-padded export index and its integer form identify the same song.
    song_id = str(song_id).strip()
    if chunilib and song_id.isascii() and song_id.isdecimal():
        return song_id.lstrip("0") or "0"
    return song_id


class _ChartRef(NamedTuple):
    song_id: int
    title: str
    constant: float | None


@cache
def _chunilib_charts():
    """Local and export IDs can coincide without identifying the same song."""
    path = Path(__file__).resolve().parents[2] / "assets/tsaibee/catalog/idx.json"
    songs = json.loads(path.read_bytes())
    counts = Counter(song["id"] for song in songs)
    return {
        (song["id"], difficulty): (song["title"], song["artist"])
        for song in songs
        if counts[song["id"]] == 1
        for difficulty in ("BAS", "ADV", "EXP", "MAS", "ULT")
        if song.get(difficulty.lower())
    }


def matches_chunilib_chart(song_id, title, artist, difficulty):
    return _chunilib_charts().get((str(song_id), difficulty)) == (title, artist)


class ImportCatalog:
    def __init__(self, rows, *, include_chunilib):
        self.chunirec: dict[tuple[str, str], _ChartRef | None] = {}
        self.chunilib: dict[tuple[str, str], _ChartRef] = {}
        for song_id, title, artist, external_id, difficulty, constant in rows:
            chart = _ChartRef(song_id, title, constant)
            if external_id:
                key = (external_id, difficulty)
                self.chunirec[key] = None if key in self.chunirec else chart
            if include_chunilib and matches_chunilib_chart(
                song_id, title, artist, difficulty
            ):
                self.chunilib[str(song_id), difficulty] = chart

    @classmethod
    async def load(cls, session, *, include_chunilib=True, song=None):
        query = select(
            Song.id,
            Song.title,
            Song.artist,
            Song.chunirec_id,
            Chart.difficulty,
            Chart.const,
        ).join(Chart)
        if song is not None:
            # Keep duplicate external IDs visible even in a single-song lookup.
            condition = Song.id == song.id
            if song.chunirec_id:
                condition |= Song.chunirec_id == song.chunirec_id
            query = query.where(condition)
        rows = (await session.execute(query)).all()
        return await asyncio.to_thread(cls, rows, include_chunilib=include_chunilib)

    def match(self, source, row):
        if source == "chunilib:export":
            key = (source_key(row.get("id", ""), chunilib=True), row["diff"])
            chart = self.chunilib.get(key)
            if chart and chart.title == row["title"].strip():
                return chart
            return None
        return self.chunirec.get((str(row.get("id", "")).strip(), row["diff"]))

    def bind(self, source, payload):
        mapped = 0
        for row in payload["records"]:
            chart = self.match(source, row)
            row["song_id"] = chart.song_id if chart else None
            if source == "chunilib:export":
                row.pop("source_const", None)
                if chart and chart.constant is not None:
                    row["source_const"] = chart.constant
            mapped += chart is not None
        payload["mapped"] = mapped
        payload["unmapped"] = len(payload["records"]) - mapped


def personal_best(owner, source, record):
    return PersonalBest(
        discord_id=owner,
        network=source,
        song_id=record["song_id"],
        difficulty=record["diff"],
        score=record["score"],
        clear_lamp=1 if record.get("is_clear") else 0,
        combo_lamp=2
        if record.get("is_alljustice")
        else (1 if record.get("is_fullcombo") else 0),
    )


class ImportedMeta(NamedTuple):
    synced_at: str | None


def play_quality(row):
    """Ties prefer confirmed achievements on that same play, never copied lamps."""
    return (
        row["score"],
        row.get("is_alljustice") is True,
        row.get("is_fullcombo") is True,
        row.get("is_clear") is True,
        "is_clear" in row,
    )


def _project(snapshots, source, catalog, song_id):
    library = snapshots.get("chunilib:export")
    if source == "chunilib:export":
        payload = json.loads(library.payload)
        catalog.bind(source, payload)
        # Older snapshots can contain "00226" and "226" for the same chart.
        # Only merge after binding so a mismatched title stays searchable.
        groups = {}
        for index, row in enumerate(payload["records"]):
            if song_id is not None and row["song_id"] != song_id:
                continue
            key = (row["song_id"], row["diff"]) if row["song_id"] is not None else index
            groups.setdefault(key, []).append(row)
        records = []
        for plays in groups.values():
            best = max(plays, key=play_quality)
            if len(plays) > 1:
                best["source_ids"] = tuple(p["id"] for p in plays)
            records.append(best)
        payload["records"] = records
        payload["mapped"] = sum(r["song_id"] is not None for r in records)
        payload["unmapped"] = len(records) - payload["mapped"]
        return payload, ImportedMeta(library.synced_at)

    # jp and jp2 are independent profiles. Never top up jp2 with old jp plays.
    rec = snapshots.get("chunirec:jp2") or snapshots.get("chunirec:jp")
    grouped = {}
    unmatched = 0
    for snapshot in (library, rec):
        if snapshot is None:
            continue
        for row in json.loads(snapshot.payload)["records"]:
            chart = catalog.match(snapshot.source, row)
            if chart is None:
                unmatched += 1
                continue
            if song_id is not None and chart.song_id != song_id:
                continue
            key = (chart, row["diff"])
            plays = grouped.setdefault(key, {})
            old = plays.get(snapshot.source)
            if old is None or play_quality(row) > play_quality(old):
                plays[snapshot.source] = row

    records = []
    for (chart, _), plays in grouped.items():
        winner = max(plays.values(), key=play_quality)
        record = {
            **winner,
            "id": str(chart.song_id),
            "song_id": chart.song_id,
            "title": chart.title,
            "source_ids": tuple(str(p["id"]) for p in plays.values()),
            "source_titles": tuple(p["title"] for p in plays.values()),
            "source_const": chart.constant,
        }
        if len(plays) == 2:
            record["score_pair"] = tuple(p["score"] for p in plays.values())
        records.append(record)
    return {
        "records": records,
        "mapped": len(records),
        "unmapped": unmatched if song_id is None else 0,
        "rating": None,
        "history_supported": False,
    }, ImportedMeta(None)


async def imported_records(session, user_id, source, *, song=None):
    """Rebind existing imports at read time, including rows saved before mapping."""
    keys = (
        ("chunilib:export", "chunirec:jp2", "chunirec:jp")
        if source == "mixed"
        else (source,)
    )
    rows = await session.execute(
        select(PlayerSource.source, PlayerSource.payload, PlayerSource.synced_at).where(
            PlayerSource.discord_id == user_id, PlayerSource.source.in_(keys)
        )
    )
    snapshots = {row.source: row for row in rows if row.payload}
    if not snapshots:
        return None
    catalog = await ImportCatalog.load(
        session, include_chunilib="chunilib:export" in snapshots, song=song
    )
    return await asyncio.to_thread(
        _project, snapshots, source, catalog, song.id if song else None
    )
