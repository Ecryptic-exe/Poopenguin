"""Cross-check local catalog identities against both dated, public Lib revisions."""

import json
from pathlib import Path

import pytest

from chuni_penguin.services.chart_identity import load_catalog, resolve_seed
from workspace.audit_chart_identity import OUTPUT, audit

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def resolve():
    catalog = load_catalog(ROOT)
    seeds = ROOT / "chuni_penguin/database/seeds/songs.json"
    songs = {song["id"]: song for song in json.loads(seeds.read_text(encoding="utf-8"))}

    def get(song_id, difficulty, *, artist=None, view=None):
        song = songs[song_id]
        chart = next(c for c in song["charts"] if c["difficulty"] == difficulty)
        if artist is not None:
            song = {**song, "artist": artist}
        if view is not None:
            chart = {**chart, "sdvxin": view}
        return resolve_seed(song, chart, catalog=catalog)

    return get


def test_same_title_and_legacy_shared_chart_are_not_interchangeable(resolve):
    first, second = resolve(203, "EXP"), resolve(2663, "EXP")
    assert first.sdvx.confirmed and first.sdvx.id == "01039"
    assert second.sdvx.confirmed and second.sdvx.id == "09167"
    assert second.lib.chart == "09167"
    assert second.lib_statistics.chart == "01/01039exp"
    assert first.lib_statistics.confirmed and second.lib_statistics.confirmed
    assert first.rec.id != second.rec.id


def test_equal_combo_cannot_hide_a_note_mixup_or_invalidate_other_sources(resolve):
    image_conflict = resolve(270, "MAS")
    assert image_conflict.lib.confirmed and image_conflict.lib_statistics.confirmed
    assert image_conflict.sdvx.status == "conflict"
    assert sum(image_conflict.sdvx.notes) == sum(image_conflict.lib.notes)
    assert image_conflict.sdvx.notes != image_conflict.lib.notes

    lib_conflict = resolve(2844, "MAS")
    assert lib_conflict.lib.status == "conflict"
    assert lib_conflict.lib_statistics.confirmed and lib_conflict.sdvx.confirmed


def test_current_mapping_does_not_relabel_wrong_artist_in_historical_statistics(
    resolve,
):
    match = resolve(3038, "MAS")
    assert match.lib.confirmed and match.lib.version == "20261224v1"
    assert match.sdvx.confirmed and match.sdvx.id == "11039"
    assert match.lib_statistics.version == "20261022v3"
    assert not match.lib_statistics.confirmed


@pytest.mark.parametrize("difficulty", ["EXP", "MAS"])
def test_verified_layers_can_fill_a_missing_seed_without_inventing_rec(
    resolve, difficulty
):
    match = resolve(3069, difficulty)
    assert match.lib.confirmed
    assert match.sdvx.confirmed and match.sdvx.id == "11073"
    assert not match.rec.confirmed
    for song_id in (50, 81):
        missing = resolve(song_id, difficulty)
        assert not missing.sdvx.confirmed
        assert not missing.rec.confirmed
        assert missing.lib_statistics.confirmed


@pytest.mark.parametrize(
    ("song_id", "view_id", "end_index"),
    [
        (8000, "008", ""),
        (8001, "013", ""),
        (8218, "214", ""),
        (8299, "288", ""),
        (8306, "01052", "2"),
    ],
)
def test_worlds_end_keeps_its_own_view_and_suffix(resolve, song_id, view_id, end_index):
    match = resolve(song_id, "WE")
    assert match.sdvx.confirmed and match.sdvx.difficulty == "WE"
    assert (match.sdvx.id, match.sdvx.end_index) == (view_id, end_index)
    assert not match.lib.confirmed


def test_removed_view_preserves_the_published_difficulty(resolve):
    view = resolve(595, "MAS").sdvx
    assert view.confirmed and view.id == "03152"


def test_unpublished_worlds_end_does_not_borrow_a_normal_view(resolve):
    assert not resolve(8326, "WE").sdvx.confirmed


@pytest.mark.parametrize(
    ("view_id", "end_index"),
    [("01052", ""), ("01039", "2"), ("11000", "2"), ("999", "2"), ("000", "")],
)
def test_archived_worlds_end_rejects_unrelated_ids_and_suffixes(
    resolve, view_id, end_index
):
    view = {"id": view_id, "end_index": end_index}
    assert not resolve(8306, "WE", view=view).sdvx.confirmed


def test_rec_reference_rejects_another_composer_with_same_title_and_id(resolve):
    actual = resolve(120, "MAS")
    assert actual.rec.confirmed and actual.rec.id == "d5de8eb4cf44eb8a"
    assert not resolve(120, "MAS", artist="Wrong composer").rec.confirmed


def test_recomputed_exception_report_is_complete_and_current():
    report = audit()
    assert report == json.loads(OUTPUT.read_text(encoding="utf-8"))
    assert report["legacy_active_reasons"] == {
        "missing_local_view": 6,
        "different_view_id": 16,
        "shared_view_id": 7,
    }
    assert {
        (r["song_id"], r["difficulty"]) for r in report["rejected_legacy_differences"]
    } == {(3038, "EXP"), (3038, "MAS")}
    counts = report["counts"]
    assert counts["eligible"]["charts"] == 3298
    assert counts["legacy_active"]["charts"] == 29
    assert counts["legacy_conflicts"]["charts"] == 66
    assert counts["legacy_union"]["charts"] == 79
    assert counts["legacy_union"]["sdvx"]["confirmed"] == 75
    excluded = {
        (r["song_id"], r["difficulty"])
        for r in report["exceptions"]
        if (r["legacy_active_reason"] or r["legacy_conflict"])
        and r["sdvx"]["status"] != "confirmed"
    }
    assert excluded == {(k, diff) for k in (50, 81) for diff in ("EXP", "MAS")}
