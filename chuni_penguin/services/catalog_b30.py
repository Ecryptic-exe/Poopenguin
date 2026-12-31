"""Rank International NET scores against a selected catalog snapshot."""

from collections.abc import Iterable
from dataclasses import replace

from chuni_penguin.calculation import calculate_rating
from chuni_penguin.constants import ASSETS_DIR
from chuni_penguin.providers.models import CatalogSnapshot
from chuni_penguin.types import PersonalBest

CATALOG_DIR = ASSETS_DIR / "tsaibee"
# List bundled Japanese releases newest first. All 30 and /b30 share the default.
B30_VERSIONS = {"mateplus": "Mate+"}
LATEST_JP_VERSION = next(iter(B30_VERSIONS))
B30_SIZE = 30


def _order(record: PersonalBest):
    return (record.rating, record.score, record.combo_lamp, record.chart.internal_level)


def rank_catalog_scores(
    records: Iterable[PersonalBest], catalog: CatalogSnapshot
) -> list[PersonalBest]:
    constants = {
        (int(song.ref.id), song.title, chart.ref.difficulty): float(chart.constant)
        for song in catalog.songs
        for chart in song.charts
        if chart.constant is not None
    }
    ranked: dict[tuple[int, str, str], PersonalBest] = {}
    for record in records:
        key = (record.song.id, record.song.title, record.chart.difficulty.short())
        constant = constants.get(key)
        if constant is None or record.score <= 0:
            continue

        play = replace(
            record,
            chart=replace(record.chart, internal_level=constant),
            rating=calculate_rating(record.score, constant),
        )
        previous = ranked.get(key)
        if previous is None or _order(play) > _order(previous):
            ranked[key] = play

    return sorted(ranked.values(), key=_order, reverse=True)[:B30_SIZE]
