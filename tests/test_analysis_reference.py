"""Hand-checked October snapshots, independent of the full catalog audit."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from chuni_penguin.services import analysis_lib, analysis_rec
from chuni_penguin.services.analysis_data import AnalysisUnavailable
from chuni_penguin.services.analysis_lib import load_lib
from chuni_penguin.services.analysis_mix import compare
from chuni_penguin.services.analysis_rec import load_rec, parse_sample
from chuni_penguin.services.chart_analysis import analyze_chart
from chuni_penguin.services.chart_identity import resolve_chart
from chuni_penguin.services.tsaibee_statistics import (
    TsaibeeStatistics,
    parse_statistics,
)

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "assets/tsaibee"
REC = ROOT / "snapshots/statistics"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def songs():
    seeds = read(ROOT / "chuni_penguin/database/seeds/songs.json")
    return {s["id"]: s for s in seeds if s["id"] in (2888, 2765, 2966, 2880)}


def chart_for(songs, song_id, difficulty="MAS"):
    song = songs[song_id]
    fields = next(c for c in song["charts"] if c["difficulty"] == difficulty)
    return SimpleNamespace(song_id=song_id, song=SimpleNamespace(**song), **fields)


def offline():
    return TsaibeeStatistics(offline=True, fallback=LIB)


def band(sample, cls):
    (row,) = [row for row in sample.bands if row.cls == cls]
    return row


def test_identical_population_in_different_published_formats():
    # A synthetic 20-person population. Two players did not reach S.
    lib = parse_statistics(b'{"MAS":[[2888,20,995000,1,3,7,10,14,18,2,8]]}')[
        "MAS", 2888
    ]
    rec = parse_sample(
        {
            "players": 20,
            "rank": {"max": 1, "sssp": 2, "sss": 4, "ssp": 3, "ss": 4, "s": 4},
            "lamp": {"aj": 2, "fc": 6},
        }
    )
    assert lib.counts == rec.counts == (1, 3, 7, 10, 14, 18)
    assert rec.exclusive == (1, 2, 4, 3, 4, 4)
    assert lib.aj == rec.aj == 2 and lib.fc == rec.fc == 8
    assert rec.rate("SSS") == 7 / 20 and rec.rate("FC") == 8 / 20
    assert rec.average is None


def test_public_170_inputs_are_not_interchangeable():
    lib = read(LIB / "lib-stat-songr.json")["MAS"]["2888"]
    assert [r for r in lib if r[0] == 17] == [
        [17, 129, 1007173, 0, 2, 61, 121, 129, 129]
    ]
    raw = read(REC / "54d0313d8b11d3bc_MAS/selected_stats.json")
    (group,) = [r for r in raw["byr"] if r["cls"] == 170]
    assert group["players"] == 568
    assert group["rank"] == {
        "max": 0,
        "sssp": 5,
        "sss": 196,
        "ssp": 283,
        "ss": 80,
        "s": 4,
    }
    assert dict(raw["avg_score"])["17.00"] == 1006484


def check_170(sample):
    row = band(sample, 170)
    n, avg, counts, pct = {
        "lib": (129, 1007173, (0, 2, 61, 121, 129, 129), "47.29%"),
        "rec": (568, 1006484, (0, 5, 201, 484, 564, 568), "35.39%"),
    }[sample.provider]
    assert (row.players, row.average, row.counts) == (n, avg, counts)
    assert row.rate("SSS") == pytest.approx(counts[2] / n, abs=1e-12, rel=0)
    assert f"{row.rate('SSS'):.2%}" == pct
    assert row.rate("FC") is None and row.rate("AJ") is None
    assert sample.overall.cls is None and sample.song_id == 2888


@pytest.mark.asyncio
async def test_real_loaders_preserve_170_and_origin(songs):
    chart = chart_for(songs, 2888)
    identity = resolve_chart(chart)
    lib = await load_lib(offline(), chart, identity)
    rec = load_rec(chart, identity)
    assert (lib.provider, rec.provider) == ("lib", "rec")
    assert (lib.overall.players, rec.overall.players) == (1650, 7569)
    assert lib.constant == rec.constant == chart.const == 15.2
    assert lib.constant_verified and not rec.constant_verified
    check_170(lib)
    check_170(rec)


@pytest.mark.asyncio
async def test_2765_totals_are_not_band_sums_or_catalog_dates(songs):
    chart = chart_for(songs, 2765)
    identity = resolve_chart(chart)
    lib = await load_lib(offline(), chart, identity)
    rec = load_rec(chart, identity)
    assert (
        lib.observed_at == read(LIB / "statistics.json")["captured_on"] == "2026-10-30"
    )
    assert rec.observed_at == "2026-10-04T13:33:47.940087+08:00"
    assert (lib.overall.players, lib.overall.average, lib.overall.fc) == (
        1757,
        1003058,
        503,
    )
    assert (rec.overall.players, rec.overall.average, rec.overall.fc) == (
        9952,
        None,
        3692,
    )
    assert (band(lib, 170).players, band(rec, 170).players) == (130, 771)
    assert (band(lib, 170).average, band(rec, 170).average) == (1006931, 1007005)


@pytest.mark.asyncio
async def test_absent_group_unknown_average_and_observed_zero(songs):
    chart = chart_for(songs, 2966)
    identity = resolve_chart(chart)
    rec = load_rec(chart, identity)
    assert rec.overall.players == 2967
    assert {150, 151, 152, 154, 155}.isdisjoint(r.cls for r in rec.bands)
    row = band(rec, 170)
    assert (row.players, row.average, row.counts) == (
        239,
        985357,
        (0, 0, 0, 7, 109, 225),
    )
    assert row.rate("SSS") == 0 and row.rate("S") == 225 / 239
    lib = await load_lib(offline(), chart, identity)
    assert (band(lib, 170).players, band(lib, 170).rate("SSS")) == (97, 0)
    chart = chart_for(songs, 2880)
    rec = load_rec(chart, resolve_chart(chart))
    sparse = band(rec, 152)
    assert (sparse.players, sparse.average, sparse.rate("S")) == (1, None, 1)
    assert band(rec, 170).rate("SSS") == 1 / 423
    lib = await load_lib(offline(), chart, resolve_chart(chart))
    assert (band(lib, 170).players, band(lib, 170).rate("SSS")) == (127, 0)


@pytest.mark.asyncio
async def test_wrong_rec_owner_does_not_poison_lib(songs):
    chart = chart_for(songs, 2888)
    chart.song.chunirec_id = songs[2765]["chunirec_id"]
    identity = resolve_chart(chart)
    assert identity.rec.status == "conflict" and identity.lib_statistics.confirmed
    with pytest.raises(AnalysisUnavailable, match=r"^conflict$"):
        load_rec(chart, identity)
    check_170(await load_lib(offline(), chart, identity))


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["lib", "rec", "mixed"])
async def test_2888_selected_loaders_and_estimates(songs, monkeypatch, mode):
    calls = []
    original_lib, original_rec = analysis_lib.load_lib, analysis_rec.load_rec

    async def observe_lib(*args, **kwargs):
        calls.append("lib")
        return await original_lib(*args, **kwargs)

    def observe_rec(*args, **kwargs):
        calls.append("rec")
        return original_rec(*args, **kwargs)

    monkeypatch.setattr(analysis_lib, "load_lib", observe_lib)
    monkeypatch.setattr(analysis_rec, "load_rec", observe_rec)
    result = await analyze_chart(
        SimpleNamespace(tsaibee_statistics=offline()), chart_for(songs, 2888), mode=mode
    )
    expected = ["lib", "rec"] if mode == "mixed" else [mode]
    assert sorted(calls) == expected
    assert result.mode == mode and not result.unavailable
    assert [part.sample.provider for part in result.parts] == expected
    p50 = {}
    for part in result.parts:
        check_170(part.sample)
        measured = band(part.sample, 170)
        (point,) = [p for p in part.model.points if p.cls == 170]
        assert (point.players, point.average) == (measured.players, measured.average)
        assert set(point.estimates) == {"P5", "P10", "P30", "P50", "P70"}
        p50[part.sample.provider] = point.estimates["P50"]
        assert (
            0
            < point.estimates["P70"]
            <= point.estimates["P50"]
            <= point.estimates["P5"]
            <= 1010000
        )
    if mode != "mixed":
        assert not result.paired
        return
    (pair,) = [row for row in result.paired if row.cls == 170]
    assert pair.averages == (1007173, 1006484)
    assert pair.sss_rates == pytest.approx((61 / 129, 201 / 568), abs=1e-12, rel=0)
    assert pair.ranges["P50"] == tuple(sorted(p50.values()))
    # Normalize 129/229 and 568/668 by multiplying both by 229 * 668.
    left, right = 129 * 668, 568 * 229
    expected_score = (left * p50["lib"] + right * p50["rec"]) / (left + right)
    assert pair.reference["P50"] == pytest.approx(expected_score, abs=1e-6, rel=0)


@pytest.mark.asyncio
async def test_mixed_keeps_healthy_source_and_never_invents_a_pair(songs):
    chart = chart_for(songs, 2888)
    chart.song.chunirec_id = songs[2765]["chunirec_id"]
    result = await analyze_chart(SimpleNamespace(tsaibee_statistics=offline()), chart)
    assert result.unavailable == {"rec": "conflict"}
    (healthy,) = result.parts
    assert healthy.sample.provider == "lib"
    check_170(healthy.sample)
    assert not result.paired


@pytest.mark.asyncio
async def test_mixed_missing_fields_do_not_turn_into_zero(songs):
    result = await analyze_chart(
        SimpleNamespace(tsaibee_statistics=offline()), chart_for(songs, 2888)
    )
    lib, rec = result.parts
    # Remove only a single published field at a time, retaining the old model.
    # The other metric remains comparable, but stale estimates cannot be used.
    for field in ("average", "counts"):
        bands = tuple(
            replace(row, **{field: None}) if row.cls == 170 else row
            for row in rec.sample.bands
        )
        incomplete = replace(rec, sample=replace(rec.sample, bands=bands))
        pairs = compare((lib, incomplete))
        (pair,) = [row for row in pairs if row.cls == 170]
        assert not pair.reference and not pair.ranges
        if field == "average":
            assert pair.averages is None
            assert pair.sss_rates == pytest.approx(
                (61 / 129, 201 / 568), abs=1e-12, rel=0
            )
        else:
            assert pair.averages == (1007173, 1006484)
            assert pair.sss_rates is None


@pytest.mark.asyncio
async def test_2966_small_cohort_stays_observed_without_joint_estimate(songs):
    result = await analyze_chart(
        SimpleNamespace(tsaibee_statistics=offline()), chart_for(songs, 2966)
    )
    lib, rec = result.parts
    assert 170 not in {p.cls for p in lib.model.points}
    assert 170 in {p.cls for p in rec.model.points}
    (pair,) = [r for r in result.paired if r.cls == 170]
    assert pair.averages == (1000654, 985357)
    assert pair.sss_rates == (0, 0)
    assert not pair.ranges and not pair.reference


@pytest.mark.asyncio
async def test_expert_missing_denominator_and_disputed_constant(songs):
    bot = SimpleNamespace(tsaibee_statistics=offline())
    result = await analyze_chart(bot, chart_for(songs, 2966, "EXP"))
    lib, rec = result.parts
    assert rec.sample.overall.players == 2012
    assert rec.sample.issues and rec.sample.model_blocked and not rec.model.points
    assert 150 not in {row.cls for row in rec.sample.bands}
    assert band(rec.sample, 151).players == 3
    assert not lib.sample.bands and not result.paired
    local = chart_for(songs, 2880, "EXP")
    result = await analyze_chart(bot, local, mode="rec")
    (rec,) = result.parts
    assert local.const == 14.4 and rec.sample.constant == 14.3
    assert not rec.sample.constant_verified and rec.model.reason == "constant_conflict"
