"""Offline Rec checks against the public October 2026 captures."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from chuni_penguin.services.analysis_data import AnalysisUnavailable
from chuni_penguin.services.analysis_rec import load_rec, parse_sample
from chuni_penguin.services.chart_identity import load_catalog, resolve_seed

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def chart_pair():
    catalog = load_catalog(ROOT)
    path = ROOT / "chuni_penguin/database/seeds/songs.json"
    songs = {s["id"]: s for s in json.loads(path.read_text(encoding="utf-8"))}

    def get(song_id, difficulty):
        song = songs[song_id]
        row = next(c for c in song["charts"] if c["difficulty"] == difficulty)
        chart = SimpleNamespace(song_id=song_id, song=SimpleNamespace(**song), **row)
        return chart, resolve_seed(song, row, catalog=catalog)

    return get


def test_all_indexed_and_additional_charts_keep_their_own_population(chart_pair):
    # BAS, ADV, EXP, MAS totals transcribed from each page's urec_pdx.
    populations = {
        90: (622, 1000, 7979, 18897),
        972: (581, 2002, 18253, 20702),
        2035: (333, 417, 14946, 21707),
        2660: (249, 399, 11550, 13733),
        2765: (198, 206, 1127, 9952),
        2799: (246, 319, 5209, 12168),
        2880: (451, 881, 5264, 6179),
        2888: (195, 215, 1900, 7569),
        2892: (198, 209, 2033, 8122),
        2907: (135, 149, 2023, 9248),
        2919: (303, 438, 3808, 4904),
        2966: (88, 179, 2012, 2967),
    }
    index = ROOT / "snapshots/statistics/index.json"
    rows = json.loads(index.read_text(encoding="utf-8"))
    selected = {(r["song_id"], r["difficulty"]) for r in rows}
    assert len(selected) == len(rows) == 22
    found = set()
    for key, totals in populations.items():
        for diff, n in zip(("BAS", "ADV", "EXP", "MAS"), totals, strict=True):
            chart, identity = chart_pair(key, diff)
            result = load_rec(chart, identity, root=ROOT)
            assert result.provider == "rec"
            assert result.native_id == chart.song.chunirec_id
            assert (result.song_id, result.difficulty) == (key, diff)
            assert result.overall.players == n
            assert result.observed_at.startswith("2026-10-04")
            found.add((result.song_id, result.difficulty))
    assert selected <= found
    assert len(found - selected) == 26


@pytest.mark.parametrize(
    ("song_id", "counts", "aj", "fc"),
    [
        (2888, (1, 1868, 4450, 5737, 6786, 7537), 533, 1774),
        (2765, (57, 3129, 6093, 7506, 8775, 9885), 1601, 3692),
    ],
)
def test_exclusive_ranks_become_cumulative_and_fc_includes_aj(
    chart_pair, song_id, counts, aj, fc
):
    overall = load_rec(*chart_pair(song_id, "MAS")).overall
    assert overall.counts == counts
    assert (overall.aj, overall.fc) == (aj, fc)
    assert overall.rate("SSS") == pytest.approx(counts[2] / overall.players)


def test_join_by_class_preserves_missing_values(chart_pair):
    result = load_rec(*chart_pair(2888, "MAS"))
    rows = {row.cls: row for row in result.bands}
    assert rows[150].average is None
    assert rows[150].players == 1
    assert rows[151].average == 970478
    assert rows[151].players == 2
    assert rows[151].aj is None and rows[151].fc is None

    partial = load_rec(*chart_pair(2966, "EXP"))
    assert partial.model_blocked and partial.issues
    assert partial.overall.players == 2012
    groups = {row.cls: row for row in partial.bands}
    assert 150 not in groups
    assert groups[151].average == 987036
    assert groups[151].players == 3


def test_unverified_constant_cannot_overwrite_local_chart(chart_pair):
    chart, identity = chart_pair(2880, "EXP")
    result = load_rec(chart, identity)
    assert chart.const == 14.4
    assert result.constant == 14.3 and not result.constant_verified
    assert result.issues


def test_mismatched_binding_cannot_reuse_cached_chart(chart_pair):
    chart, identity = chart_pair(2888, "MAS")
    before = load_rec(chart, identity)
    other = chart_pair(2765, "MAS")[1]
    for wrong in (
        other,
        chart_pair(2888, "EXP")[1],
        replace(identity, rec=replace(identity.rec, id=other.rec.id)),
        replace(identity, rec=replace(identity.rec, status="conflict")),
    ):
        with pytest.raises(AnalysisUnavailable, match="^conflict$"):
            load_rec(chart, wrong)
    assert load_rec(chart, identity) == before


def test_rank_sum_over_population_is_invalid_even_for_a_single_band():
    rank = {"max": 1, "sssp": 1, "sss": 0, "ssp": 0, "ss": 0, "s": 0}
    row = {"players": 1, "rank": rank}
    for cls in (None, 151):
        with pytest.raises(AnalysisUnavailable, match="^invalid$"):
            parse_sample(row, cls=cls)


def test_comparing_cumulative_totals_alone_would_hide_disputed_groups(chart_pair):
    sample = load_rec(*chart_pair(2660, "BAS"))
    assert sample.overall.players > 0 and sample.overall.counts is not None
    assert sample.bands and "mismatched_rank_groups" in sample.issues
    assert sample.model_blocked
    assert sum(group.exclusive[2] for group in sample.bands) == 3
    assert sample.overall.exclusive[2] == 2
    assert "mismatched_rank_groups" not in load_rec(*chart_pair(2660, "MAS")).issues
