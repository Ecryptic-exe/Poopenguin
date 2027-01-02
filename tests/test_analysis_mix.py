"""The two public cohorts retain their own denominators and model estimates."""

import json
from dataclasses import replace
from pathlib import Path
from statistics import median
from types import SimpleNamespace

import pytest

from chuni_penguin.services.analysis_data import (
    ChartSample,
    Model,
    ModelPoint,
    Sample,
    SourceAnalysis,
)
from chuni_penguin.services.analysis_mix import compare


def group(cls, n=100, average: int | None = 1_000_000, sss=25):
    return Sample(n, average, (0, 0, sss, sss, n, n), cls=cls)


def part(provider, *bands, p50=999_000, **options):
    options.setdefault("constant", 15.2)
    sample = ChartSample(
        provider,
        2888,
        "MAS",
        "2888" if provider == "lib" else "54d0313d8b11d3bc",
        "2026-10-30" if provider == "lib" else "2026-10-04",
        Sample(sum(b.players for b in bands)),
        bands,
        **options,
    )
    points = tuple(
        ModelPoint(b.cls, b.players, b.average, {"P50": p50})
        for b in bands
        if b.average is not None
    )
    return SourceAnalysis(sample, Model(points))


def test_pairs_by_chart_and_class_not_position_or_provider_id():
    lib = part("lib", group(172), group(169), group(170, sss=0))
    rec = part(
        "rec", group(170, 300, 1_002_000, 90), group(171), group(172), p50=1_004_000
    )
    paired = compare((rec, lib))
    assert paired == compare((lib, rec))
    assert [pair.cls for pair in paired] == [170, 172]
    first = paired[0]
    assert first.averages == (1_000_000, 1_002_000)
    assert first.sss_rates == (0, 0.3)
    assert first.ranges == {"P50": (999_000, 1_004_000)}
    # 100 and 300 give normalized shares 2/5 and 3/5.
    assert first.reference == {"P50": pytest.approx(1_002_000)}
    assert paired[1].reference == {"P50": pytest.approx(1_001_500)}


def test_requires_exactly_one_source_of_each_kind_and_same_local_chart():
    lib = part("lib", group(170))
    rec = part("rec", group(170))
    for parts in [
        (),
        (lib,),
        (rec, rec),
        (lib, lib, rec),
        (lib, part("rec", group(171))),
    ]:
        assert compare(parts) == ()
    for fields in ({"song_id": 120}, {"difficulty": "EXP"}):
        different = replace(rec.sample, native_id=lib.sample.native_id, **fields)
        assert compare((lib, replace(rec, sample=different))) == ()


def test_blank_mean_and_missing_counts_are_not_zero_or_fitted():
    lib = part("lib", group(170, average=None), Sample(150, 999_000, cls=171))
    rec = part("rec", group(170), group(171))
    mean_missing, counts_missing = compare((lib, rec))
    assert mean_missing.averages is None
    assert mean_missing.sss_rates == (0.25, 0.25)
    assert counts_missing.averages == (999_000, 1_000_000)
    assert counts_missing.sss_rates is None
    assert not any(
        row.reference or row.ranges for row in (mean_missing, counts_missing)
    )


@pytest.mark.parametrize(
    "change",
    [
        {"cls": 169},
        {"players": 101},
        {"average": 1_000_001},
        {"estimates": {"P50": float("nan")}},
        {"estimates": {"P50": 1_010_001}},
        {"estimates": {"P50": -1}},
        {"estimates": {"P30": 995_000}},
    ],
)
def test_bad_or_unmatched_point_never_overrides_published_mean(change):
    lib = part("lib", group(170))
    rec = part("rec", group(170))
    point = replace(rec.model.points[0], **change)
    (row,) = compare((lib, replace(rec, model=Model((point,)))))
    assert row.averages == (1_000_000, 1_000_000)
    assert not row.reference and not row.ranges


def test_duplicate_or_blocked_model_never_supplies_a_fallback():
    lib = part("lib", group(170))
    rec = part("rec", group(170))
    for unavailable in [
        replace(rec, model=Model(rec.model.points * 2)),
        replace(rec, model=Model()),
        replace(rec, sample=replace(rec.sample, model_blocked=True)),
        replace(rec, model=Model(rec.model.points, minimum=101)),
        part("rec", group(170, 99)),
    ]:
        (row,) = compare((lib, unavailable))
        assert row.averages and row.sss_rates
        assert not row.reference and not row.ranges


def test_unreliable_comparison_keeps_per_source_range_only():
    lib = part("lib", group(170), constant=15.2, constant_verified=True)
    rec = part("rec", group(170), p50=998_000, constant=15.2)
    for incompatible in [
        replace(rec, model=replace(rec.model, reason="model_unavailable")),
        replace(rec, sample=replace(rec.sample, constant=15.1)),
        replace(rec, sample=replace(rec.sample, constant=None)),
        replace(rec, model=replace(rec.model, signals={"chart_constant": "15.1"})),
    ]:
        (row,) = compare((lib, incompatible))
        assert row.ranges == {"P50": (998_000, 999_000)}
        assert not row.reference


def test_larger_sample_gets_more_weight_without_drowning_the_other_source():
    lib = part("lib", group(170, 100), p50=995_000)
    rec = part("rec", group(170, 10_000), p50=1_005_000)
    (row,) = compare((lib, rec))
    assert row.reference["P50"] == pytest.approx(1_001_644.518272, abs=1e-6)
    assert row.ranges == {"P50": (995_000, 1_005_000)}


def test_local_estimate_survives_a_gap_without_inventing_a_trend():
    lib = part("lib", group(168), group(170))
    rec = part("rec", group(170), group(169), group(168), p50=1_001_000)
    limited = replace(lib, model=replace(lib.model, reason="insufficient_data"))
    result = compare((limited, rec))
    assert [row.cls for row in result] == [168, 170]
    assert all(row.reference == {"P50": 1_000_000} for row in result)
    assert limited.model.reason == "insufficient_data" and not limited.model.signals


def test_lower_experimental_minimum_does_not_relax_reference_threshold():
    small = part("lib", group(170, 99))
    below = replace(small, model=replace(small.model, minimum=50))
    (paired,) = compare((below, part("rec", group(170))))
    assert paired.ranges and not paired.reference


@pytest.mark.asyncio
async def test_public_weight_study():
    """Reproduce docs/evidence/mixing-study.md from the bundled aggregate tables."""
    from chuni_penguin.database import Chart, Song
    from chuni_penguin.services.analysis_data import BANDS
    from chuni_penguin.services.chart_analysis import analyze_chart
    from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics

    root = Path(__file__).resolve().parents[1]
    songs = root / "chuni_penguin/database/seeds/songs.json"
    index = root / "snapshots/statistics/index.json"
    seeds = {s["id"]: s for s in json.loads(songs.read_text(encoding="utf-8"))}
    entries = json.loads(index.read_text(encoding="utf-8"))
    bot = SimpleNamespace(tsaibee_statistics=TsaibeeStatistics(offline=True))
    charts = set()
    observed = 0
    trend_limited = 0
    weights = []
    shifts = []
    for entry in entries:
        sid, diff = entry["song_id"], entry["difficulty"]
        song = seeds[sid]
        raw = next(c for c in song["charts"] if c["difficulty"] == diff)
        chart = Chart(
            song=Song(
                id=sid,
                title=song["title"],
                artist=song["artist"],
                chunirec_id=song["chunirec_id"],
            ),
            song_id=sid,
            **{k: v for k, v in raw.items() if k != "sdvxin"},
        )
        result = await analyze_chart(bot, chart)
        assert compare(tuple(reversed(result.parts))) == result.paired
        if diff != "MAS":
            assert not result.paired
            continue
        assert result.paired and not result.unavailable
        charts.add((sid, diff))
        lib, rec = result.parts
        left = {p.cls: p for p in lib.model.points}
        right = {p.cls: p for p in rec.model.points}
        for pair in result.paired:
            observed += 1
            assert pair.averages is not None and pair.sss_rates is not None
            if not pair.reference:
                continue
            if any(p.model.reason == "insufficient_data" for p in result.parts):
                trend_limited += 1
            a, b = left[pair.cls], right[pair.cls]
            n, m = a.players, b.players
            assert n >= 100 and m >= 100
            # Cross-multiply the two reliability fractions for an independent check.
            x, y = n * (m + 100), m * (n + 100)
            shares = (0.5, n / (n + m), x / (x + y))
            weights.append(tuple(min(s, 1 - s) for s in shares))
            assert set(pair.reference) == set(pair.ranges) == set(BANDS)
            for band in BANDS:
                u, v = a.estimates[band], b.estimates[band]
                assert pair.ranges[band] == (min(u, v), max(u, v))
                assert pair.reference[band] == pytest.approx(
                    (x * u + y * v) / (x + y), abs=1e-6, rel=0
                )
            scores = tuple(
                s * a.estimates["P50"] + (1 - s) * b.estimates["P50"] for s in shares
            )
            shifts.append(
                (abs(scores[0] - scores[2]), abs(scores[1] - scores[2]), sid, pair.cls)
            )
            if (sid, pair.cls) == (2888, 170):
                assert (n, m) == (129, 568)
                assert pair.averages == (1_007_173, 1_006_484)
                assert pair.sss_rates == pytest.approx((61 / 129, 201 / 568))
                assert scores == pytest.approx(
                    (1_007_147.510147, 1_006_978.478567, 1_007_093.027706),
                    abs=1e-6,
                    rel=0,
                )
                print("2888 MAS 17.0", shares, scores)

    assert (len(entries), len(charts), observed, len(weights)) == (22, 12, 216, 67)
    assert trend_limited == 17
    print(
        "indexed, paired charts, observations, references",
        len(entries),
        len(charts),
        observed,
        len(weights),
    )
    for profile in zip(*weights, strict=True):
        print(
            "smaller weight min, median, max",
            min(profile),
            median(profile),
            max(profile),
        )
    for i in (0, 1):
        largest = max(shifts, key=lambda item: item[i])
        print(
            "P50 shift median, max, song, cls",
            median(r[i] for r in shifts),
            largest[i],
            *largest[2:],
        )
