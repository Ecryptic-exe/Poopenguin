"""Check coverage thresholds and replay selected models on offline source data."""

import json
from dataclasses import replace

import pytest

from chuni_penguin.services.analysis_data import ChartSample, Sample
from workspace.audit_analysis import (
    OUTPUT,
    audit,
    candidate_classes,
    consecutive,
    focus_classes,
    intersection,
    rank_excess,
)


def sample(classes, *, players=100, provider="rec"):
    group = Sample(players, 995000, (1, 2, 3, 4, 5, 6))
    return ChartSample(
        provider,
        120,
        "MAS",
        "fixture",
        "2026-10-04",
        group,
        bands=tuple(replace(group, cls=cls) for cls in classes),
    )


def test_threshold_requires_three_adjacent_bucket_centres_without_interpolation():
    assert not consecutive({170, 171})
    assert not consecutive({168, 170, 171, 173})
    assert consecutive({169, 170, 171})
    row = sample([169, 170, 171])
    assert candidate_classes(row, 13.8, 100) == {169, 170, 171}
    assert not candidate_classes(row, 13.8, 200)
    assert not candidate_classes(replace(row, model_blocked=True), 13.8, 100)
    assert not candidate_classes(row, None, 100)


@pytest.mark.parametrize("missing", ["average", "counts"])
def test_missing_field_breaks_the_middle_bucket(missing):
    row = sample([170, 171, 172])
    left, middle, right = row.bands
    row = replace(row, bands=(left, replace(middle, **{missing: None}), right))
    assert not consecutive(candidate_classes(row, 13.8, 100))


def test_focus_limits_are_inclusive_and_use_local_constant():
    assert focus_classes({159, 160, 161, 171, 172}, 15.0) == {160, 161, 171}
    assert focus_classes({160, 161, 172, 173}, 15.05) == {161, 172}


def test_exclusive_overage_can_be_hidden_by_cumulative_counts():
    row = sample([170])
    row = replace(row, bands=(Sample(40, counts=(0, 2, 3, 4, 5, 6), cls=170),))
    assert not rank_excess(row, "counts")
    assert rank_excess(row) == {"SSS+": {"groups": 2, "overall": 1, "excess": 1}}


def test_two_runs_can_fail_to_share_an_interval():
    key = (120, "MAS")
    lib = {key: sample([169, 170, 171], provider="lib")}
    rec = {key: sample([170, 171, 172])}
    result = intersection(lib, rec, {key: 13.8})
    assert result["common_group_pairs"] == 2
    assert result["precheck"]["100"]["both_sites"] == 1
    assert result["precheck"]["100"]["same_classes"] == 0
    rec[key] = sample([169, 170, 171])
    assert intersection(lib, rec, {key: 13.8})["precheck"]["100"]["same_classes"] == 1


@pytest.mark.asyncio
async def test_pinned_sources_exclude_bad_ids_and_keep_partial_observations():
    report = await audit()
    assert report == json.loads(OUTPUT.read_text(encoding="utf-8"))
    assert report["lib"]["observed"] == 3322 and report["lib"]["grouped"] == 1714
    assert {(row["song_id"], row["difficulty"]) for row in report["unavailable"]} == {
        (key, diff) for key in (761, 921) for diff in ("EXP", "MAS")
    }
    assert report["lib"]["precheck"]["100"]["candidate_charts"] == 689
    assert report["lib"]["focus_precheck"]["100"]["candidate_charts"] == 166
    assert report["rec"]["observed"] == 48
    conflicts = report["rank_discrepancies"]
    assert len(conflicts) == 7
    assert sum(len(row["exclusive"]) for row in conflicts) == 8
    assert sum(row["missing_population"] for row in conflicts) == 5
    assert all(row["provider"] == "rec" and row["model_blocked"] for row in conflicts)
    assert report["rec"]["overall_fields"]["average"] == 0
    assert report["intersection"]["observed_both"] == 24
    assert report["intersection"]["common_group_pairs"] == 216

    extra = report["additional_rec"]
    assert len(extra) == 26
    assert [
        (r["song_id"], r["difficulty"]) for r in extra if 100 in r["precheck_minima"]
    ] == [(2880, "EXP")]
    cases = {(row["song_id"], row["difficulty"]): row for row in report["examples"]}
    assert cases[2966, "EXP"]["rec"]["model_blocked"]
    assert cases[2966, "EXP"]["rec"]["players"] == 2012
    assert cases[2880, "EXP"]["rec"]["model"]["reason"] == "constant_conflict"
    assert cases[2765, "MAS"]["lib"]["model"]["reason"] == "insufficient_data"
    assert len(cases[2765, "MAS"]["reference_classes"]) == 6
    for provider, gap in (("lib", 0.183), ("rec", 0.076)):
        model = cases[2888, "MAS"][provider]["model"]
        assert model["p50_advantage_at_17"] == pytest.approx(gap, abs=0.001)
        assert model["signals"]["eating_central"]["intervals"] == [[17.0, 17.2]]
