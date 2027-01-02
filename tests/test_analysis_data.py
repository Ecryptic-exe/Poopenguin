"""Public samples must retain their definitions after normalization."""

from dataclasses import replace

import pytest

from chuni_penguin.services.analysis_data import ChartSample, Sample


def test_cumulative_rates_and_unknown_groups_are_distinct():
    total = Sample(400, 997123, (0, 15, 105, 233, 299, 365), 6, 24)
    assert total.exclusive == (0, 15, 90, 128, 66, 66)
    assert total.rate("SSS") == 105 / 400
    assert total.rate("FC") == 24 / 400
    assert total.rate("MAX") == 0
    group = Sample(22, 998000, cls=170)
    assert group.rate("SSS") is None
    assert group.rate("AJ") is None
    assert group.exclusive is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"players": 0},
        {"players": True},
        {"players": -1},
        {"average": float("nan")},
        {"average": 1010001},
        {"average": True},
        {"counts": (5, 4, 15, 33, 40, 50)},
        {"counts": (0, 1, 3, 4, 5)},
        {"counts": (0, 1, 2, 3, 4, 101)},
        {"counts": (True, 1, 2, 3, 4, 6)},
        {"aj": 22, "fc": 21},
        {"aj": True},
        {"fc": 101},
        {"cls": 17.1},
    ],
)
def test_sample_rejects_malformed_counts_and_invalid_values(overrides):
    with pytest.raises(ValueError):
        replace(Sample(100), **overrides)


def test_group_identity_and_origin_are_required_but_unknown_constant_is_valid():
    sample = ChartSample("lib", 1, "MAS", "1", "2026-10-30", Sample(100))
    group = Sample(40, 999000, cls=165)
    assert replace(sample, bands=(group,)).constant is None
    for bad in (
        dict(bands=(group, group)),
        dict(bands=(Sample(4),)),
        dict(overall=group),
        dict(observed_at=""),
        dict(native_id=""),
        dict(provider="net"),
        dict(song_id=True),
        dict(difficulty="WE"),
        dict(constant=-1),
    ):
        with pytest.raises(ValueError):
            replace(sample, **bad)
