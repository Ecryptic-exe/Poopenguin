"""Offline chart location against the public Phase 1 seed and pinned indexes."""

from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import pytest

from chuni_penguin.services.chart_identity import load_catalog, resolve_chart
from chuni_penguin.services.chart_locator import ChartLocator, locate_chart, sdvxin_link
from chuni_penguin.utils.formatting import sdvxin_link as legacy_link

ROOT = "https://sdvx.in/chunithm"


def chart_for(song_id, difficulty):
    song, row = load_catalog().songs[song_id, difficulty]
    view = row.get("sdvxin")
    return SimpleNamespace(
        song_id=song_id,
        song=SimpleNamespace(**song),
        sdvxin_chart_view=SimpleNamespace(
            song_id=song_id, difficulty=difficulty, **view
        )
        if view
        else None,
        **row,
    )


@pytest.mark.parametrize(
    ("song_id", "difficulty", "native", "folder", "code", "suffix"),
    [
        (2765, "MAS", "10071", "10", "mst", "mst"),
        (120, "MAS", "01105", "01", "mst", "mst"),
        (3, "ULT", "01046", "01", "ult", "ult"),
        (8000, "WE", "008", "end", "we", "end"),
        (8009, "WE", "012", "end", "we", "end"),
    ],
)
@pytest.mark.parametrize("mirror", [False, True])
def test_exact_viewer_and_layers(
    song_id, difficulty, native, folder, code, suffix, mirror
):
    chart = chart_for(song_id, difficulty)
    found = locate_chart(chart, mirror=mirror)
    prefix = "mrr" if mirror else "data"
    viewer = f"{ROOT}/_/viewer.php?id={native}&diff={code}"
    if mirror:
        viewer += "&mrr=1"
    assert found == ChartLocator(
        song_id=song_id,
        id=native,
        difficulty=difficulty,
        end_index="",
        mirror=mirror,
        viewer=viewer,
        background_url=f"{ROOT}/{folder}/bg/{native}bg.webp",
        objects_url=f"{ROOT}/{folder}/obj/{prefix}{native}{suffix}.webp",
        bars_url=f"{ROOT}/{folder}/bg/{native}bar.webp",
    )
    assert sdvxin_link(chart.sdvxin_chart_view, mirror=mirror) == viewer
    if not mirror:
        assert legacy_link(chart.sdvxin_chart_view) == viewer


def test_archived_key_does_not_borrow_the_modern_worlds_end_id():
    chart = chart_for(8306, "WE")
    found = locate_chart(chart)
    assert (found.song_id, found.id, found.end_index) == (8306, "01052", "2")
    assert found.viewer is None
    assert legacy_link(chart.sdvxin_chart_view) is None
    assert found.objects_url == f"{ROOT}/end/obj/data01052end2.webp"
    assert (
        locate_chart(chart, mirror=True).objects_url
        == f"{ROOT}/end/obj/mrr01052end2.webp"
    )
    with pytest.raises(FrozenInstanceError):
        found.end_index = ""
    for native, end in [("012", ""), ("01052", ""), ("01052", "3")]:
        chart.sdvxin_chart_view.id = native
        chart.sdvxin_chart_view.end_index = end
        with pytest.raises(NotImplementedError):
            locate_chart(chart)


@pytest.mark.parametrize(
    ("difficulty", "code"), [("BAS", "bsc"), ("ADV", "adv"), ("EXP", "exp")]
)
def test_viewer_syntax_does_not_claim_public_availability(difficulty, code):
    view = SimpleNamespace(id="10071", difficulty=difficulty, end_index="")
    assert sdvxin_link(view) == f"{ROOT}/_/viewer.php?id=10071&diff={code}"


@pytest.mark.parametrize(
    ("native", "difficulty", "end"),
    [
        ("1105", "MAS", ""),
        (1105, "MAS", ""),
        ("０１１０５", "MAS", ""),  # noqa: RUF001 - Unicode digits are not URL keys
        ("01/05", "MAS", ""),
        ("01105", "MAS", "1"),
        ("01105", "UNKNOWN", ""),
        ("008", "MAS", ""),
        ("008", "WE", "2"),
        ("01052", "WE", ""),
        ("01052", "WE", "2"),
    ],
)
def test_unrepresentable_view_never_gets_a_link(native, difficulty, end):
    view = SimpleNamespace(id=native, difficulty=difficulty, end_index=end)
    assert sdvxin_link(view) is None
    assert legacy_link(view) is None


def test_unpublished_basic_is_not_a_downloadable_chart():
    chart = chart_for(2765, "BAS")
    assert resolve_chart(chart).sdvx.reason == "unpublished_view"
    with pytest.raises(NotImplementedError):
        locate_chart(chart)


@pytest.mark.parametrize(
    ("field", "value"),
    [("song_id", 2765), ("difficulty", "ULT"), ("id", "10071")],
)
def test_reject_wrong_song_or_difficulty(field, value):
    chart = chart_for(120, "MAS")
    setattr(chart.sdvxin_chart_view, field, value)
    assert resolve_chart(chart).sdvx.status == "conflict"
    with pytest.raises(NotImplementedError):
        locate_chart(chart)


def test_candidate_and_unknown_chart_types_never_resolve():
    chart = chart_for(120, "MAS")
    chart.song = None
    assert resolve_chart(chart).sdvx.status == "candidate"
    with pytest.raises(NotImplementedError):
        locate_chart(chart)
    chart = chart_for(120, "MAS")
    chart.difficulty = "UNKNOWN"
    with pytest.raises(NotImplementedError):
        locate_chart(chart)


@pytest.mark.parametrize("status", ["candidate", "conflict", "missing", "unknown"])
def test_unconfirmed_match_never_publishes_a_well_formed_key(status):
    verified = resolve_chart(chart_for(120, "MAS")).sdvx
    assert sdvxin_link(verified) == f"{ROOT}/_/viewer.php?id=01105&diff=mst"
    untrusted = replace(verified, status=status)
    assert sdvxin_link(untrusted) is None
    assert legacy_link(untrusted) is None


def test_archived_worlds_end_without_a_suffix_is_still_not_a_viewer():
    found = locate_chart(chart_for(8085, "WE"))
    assert (found.id, found.end_index, found.viewer) == ("02043", "", None)
    assert found.objects_url == f"{ROOT}/end/obj/data02043end.webp"
