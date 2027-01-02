"""Public grouped score estimates, including both archived #2888 MASTER tables."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import accumulate
from pathlib import Path

import pytest

from chuni_penguin.services.analysis_data import ChartSample, Sample
from chuni_penguin.services.analysis_engine import analyze

ROOT = Path(__file__).resolve().parents[1]
REC_ID = "54d0313d8b11d3bc"


def chart(*bands):
    return ChartSample(
        provider="lib",
        song_id=2888,
        difficulty="MAS",
        native_id="2888",
        observed_at="2026-10-01",
        overall=Sample(300),
        bands=bands,
        constant=15.2,
        constant_verified=True,
    )


def group(cls):
    # At the lowest possible mean, each grade is pinned to its lower edge.
    return Sample(100, 1_007_050, (10, 30, 60, 100, 100, 100), cls=cls)


def test_same_input_same_population_bands_and_signals_across_providers():
    lib = chart(group(168), group(169), group(170))
    rec = replace(lib, provider="rec", native_id=REC_ID)
    path = sys.path.copy()
    names = ("numeric_signals", "population_band_numeric", "plot_single_numeric_preview")
    originals = {name: sys.modules.get(name) for name in names}
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(analyze, (lib, rec), (15.2, 15.2))
    assert path == sys.path
    assert all(sys.modules.get(name) is mod for name, mod in originals.items())
    assert first == second
    assert first.reason is None and first.minimum == 100
    assert [p.cls for p in first.points] == [168, 169, 170]
    for point in first.points:
        assert (point.players, point.average) == (100, 1_007_050)
        # P30 spans ten SSS+ and ten SSS players, not the 30th player's score.
        assert point.estimates == pytest.approx(
            {
                "P5": 1_010_000,
                "P10": 1_009_500,
                "P30": 1_008_250,
                "P50": 1_007_500,
                "P70": 1_005_000,
            },
            abs=1e-6,
        )
    signals = first.signals
    assert signals["eating_central"]["intervals"][0]["cls"] == [168, 169, 170]
    row = signals["groups"][0]
    assert row["personal_spread"]["estimate"] == pytest.approx(4500)
    assert row["relative_specialization"]["estimate"] == pytest.approx(2450)


@pytest.mark.parametrize(
    "middle",
    [
        None,
        replace(group(169), average=None),
        replace(group(169), counts=None),
        replace(group(169), average=1_007_049),
        Sample(99, 1_010_000, (99,) * 6, cls=169),
    ],
    ids=["gap", "missing-mean", "missing-grades", "impossible-mean", "small"],
)
def test_missing_or_excluded_group_breaks_persistence(middle):
    rows = [group(168), group(170), group(171)]
    if middle is not None:
        rows.insert(1, middle)
    model = analyze(chart(*rows), 15.2)
    assert model.reason == "insufficient_data"
    assert [p.cls for p in model.points] == [168, 170, 171]
    for key in (
        "eating_central",
        "eating_familiar",
        "personal_spread",
        "relative_specialization",
    ):
        assert model.signals[key]["status"] == "insufficient_data"
        assert not model.signals[key]["intervals"]


def test_minimum_controls_eligibility_and_no_data_stays_unavailable():
    sample = chart(group(168), group(169), group(170))
    for model in (
        analyze(chart(), 15.2),
        analyze(sample, 15.2, minimum=101),
        analyze(replace(sample, model_blocked=True), 15.2),
    ):
        assert model.reason and not model.points and not model.signals
        assert model.domain is None


def test_missing_or_conflicting_local_constant_is_explicit():
    sample = chart(group(168), group(169), group(170))
    missing = analyze(sample, None)
    assert missing.reason == "missing_constant" and not missing.signals
    assert [p.cls for p in missing.points] == [168, 169, 170]
    conflict = analyze(sample, 15.1)
    assert conflict.reason == "constant_conflict"
    assert conflict.points == missing.points
    assert float(conflict.signals["chart_constant"]) == 15.1


def lib_sample():
    root = ROOT / "assets" / "tsaibee"
    totals = json.loads((root / "lib-stat-song.json").read_text(encoding="utf-8"))
    _, n, avg, *counts, aj, fc = next(r for r in totals["MAS"] if r[0] == 2888)
    groups = json.loads((root / "lib-stat-songr.json").read_text(encoding="utf-8"))
    bands = tuple(
        Sample(players, mean, tuple(grades), cls=round(rating * 10))
        for rating, players, mean, *grades in groups["MAS"]["2888"]
    )
    return replace(chart(*bands), overall=Sample(n, avg, tuple(counts), aj, fc))


def rec_sample():
    path = ROOT / "snapshots" / "statistics" / f"{REC_ID}_MAS" / "selected_stats.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    means = dict(data["avg_score"])

    def cumulative(row):
        grades = ("max", "sssp", "sss", "ssp", "ss", "s")
        return tuple(accumulate(row["rank"][g] for g in grades))

    bands = tuple(
        Sample(
            row["players"],
            means.get(f"{row['cls'] / 10:.2f}"),
            cumulative(row),
            cls=row["cls"],
        )
        for row in data["byr"]
    )
    return replace(
        chart(*bands),
        provider="rec",
        native_id=REC_ID,
        overall=Sample(data["players"], counts=cumulative(data)),
    )


@pytest.mark.parametrize(("load", "advantage"), [(lib_sample, 0.183), (rec_sample, 0.076)])
def test_archived_master_2888_eating_interval(load, advantage):
    model = analyze(load(), 15.2)
    row = next(r for r in model.signals["groups"] if r["cls"] == 170)
    assert row["eating_central"]["estimate"] == pytest.approx(advantage, abs=0.001)
    intervals = model.signals["eating_central"]["intervals"]
    assert any(i["cls"] == [170, 171, 172] for i in intervals)
    assert model.domain is not None and model.domain[0] <= 17 <= 17.2 <= model.domain[1]
