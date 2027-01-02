"""Public snapshots and synthetic service responses only. No HTTP or player state."""

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from chuni_penguin.services.analysis_data import AnalysisUnavailable
from chuni_penguin.services.analysis_lib import load_lib
from chuni_penguin.services.chart_identity import load_catalog, resolve_seed
from chuni_penguin.services.tsaibee_statistics import (
    ChartStatistics,
    SongStatistics,
    StatisticsSource,
    TsaibeeStatistics,
)

pytestmark = pytest.mark.asyncio
SAVED = "2026-10-30"
LIVE = "2027-01-02T01:00:00+00:00"


def target(song_id, difficulty="MAS"):
    catalog = load_catalog()
    song, chart = catalog.songs[song_id, difficulty]
    local = SimpleNamespace(song_id=song_id, song=SimpleNamespace(**song), **chart)
    return local, resolve_seed(song, chart, catalog=catalog)


@pytest.fixture(scope="module")
def archive():
    return TsaibeeStatistics(offline=True)


def synthetic(song_id=3, *, saved=True, grouped=True, overall=None, bands=None):
    """Reproduce TsaibeeStatistics.chart's boundary, including source metadata."""
    key = ("MAS", song_id)
    overall = overall or SongStatistics(100, 997000, (1, 3, 7, 10, 14, 98), 5, 15)
    source = StatisticsSource({key: overall}, SAVED if saved else LIVE, saved, saved)
    if bands is None:
        bands = (
            SongStatistics(20, 996000, (0, 1, 3, 4, 5, 18), best30=Decimal("16.1")),
            SongStatistics(30, 998000, (1, 2, 4, 5, 9, 30), best30=Decimal("17.0")),
        )
    groups = replace(source, rows={key: bands}) if grouped else None
    return ChartStatistics(overall, source, bands if grouped else (), groups)


def fixture_service(response):
    def no_request(request):
        pytest.fail("The fixture must not make HTTP requests")

    service = TsaibeeStatistics(offline=True, transport=httpx.MockTransport(no_request))
    service.chart = AsyncMock(return_value=response)
    return service


async def test_saved_master_cumulative_grades_lamps_and_best30(archive):
    sample = await load_lib(archive, *target(3))
    assert (sample.provider, sample.song_id, sample.difficulty) == ("lib", 3, "MAS")
    assert sample.archived and sample.observed_at == sample.band_date == SAVED
    assert sample.constant == 12.5 and sample.constant_verified
    row = sample.overall
    assert (row.cls, row.players, row.average) == (None, 1267, 997203)
    assert row.counts == (14, 219, 334, 474, 739, 1151)
    assert row.exclusive == (14, 205, 115, 140, 265, 412)
    assert row.rate("SSS") == pytest.approx(334 / 1267)
    assert row.rate("AJ") == pytest.approx(190 / 1267)
    assert row.rate("FC") == pytest.approx(327 / 1267)
    groups = {b.cls: b for b in sample.bands}
    assert set(groups) == set(range(160, 178))
    assert (groups[160].players, groups[160].average) == (25, 987372)
    assert groups[177].counts == (6, 11, 11, 11, 13, 13)
    assert groups[177].aj is groups[177].fc is None
    assert not sample.model_blocked


async def test_saved_expert_preserves_measurement_without_master_bands(archive):
    sample = await load_lib(archive, *target(3, "EXP"))
    assert sample.difficulty == "EXP"
    assert (sample.overall.players, sample.overall.average) == (820, 997662)
    assert sample.overall.counts == (3, 98, 193, 301, 485, 755)
    assert not sample.bands and sample.band_date is None


@pytest.mark.parametrize(
    ("song_id", "players", "sss", "constant"),
    [(2765, 1757, 801, 14.8), (2888, 1650, 748, 15.2)],
)
async def test_other_saved_masters(archive, song_id, players, sss, constant):
    sample = await load_lib(archive, *target(song_id))
    assert sample.song_id == song_id and sample.overall.players == players
    assert sample.overall.rate("SSS") == pytest.approx(sss / players)
    assert sample.constant == constant
    assert len(sample.bands) == 18


@pytest.mark.parametrize("song_id", [50, 81])
async def test_unmapped_image_does_not_block_verified_historical_chart(archive, song_id):
    chart, identity = target(song_id)
    assert identity.lib_statistics.confirmed and not identity.sdvx.confirmed
    with pytest.raises(AnalysisUnavailable, match="missing"):
        await load_lib(archive, chart, identity)
    service = fixture_service(synthetic(song_id, grouped=False))
    sample = await load_lib(service, chart, identity)
    assert sample.overall.players == 100
    assert sample.constant is None and not sample.constant_verified


async def test_saved_fallback_rejects_current_artist_even_with_live_service():
    chart, identity = target(3038)
    assert identity.lib.confirmed and identity.lib_statistics.status == "conflict"
    service = fixture_service(synthetic(3038))
    service.offline = False
    with pytest.raises(AnalysisUnavailable, match="conflict"):
        await load_lib(service, chart, identity)
    service.chart.return_value = synthetic(3038, saved=False)
    sample = await load_lib(service, chart, identity)
    assert not sample.archived and sample.observed_at == LIVE
    assert {band.cls for band in sample.bands} == {161, 170}


@pytest.mark.parametrize("saved", [True, False])
async def test_partial_fallback_never_blends_live_and_saved_bands(saved):
    response = synthetic(saved=saved)
    other = synthetic(saved=not saved)
    service = fixture_service(replace(response, band_source=other.band_source))
    service.offline = False
    sample = await load_lib(service, *target(3))
    assert sample.archived is saved and sample.overall.players == 100
    assert not sample.bands and sample.issues


async def test_duplicate_class_cannot_count_twice_or_erase_overall():
    row = synthetic().bands[0]
    service = fixture_service(synthetic(bands=(row, replace(row, players=23))))
    sample = await load_lib(service, *target(3))
    assert sample.overall.players == 100 and sample.issues and sample.model_blocked
    assert len({b.cls for b in sample.bands}) == len(sample.bands)


async def test_missing_average_grade_and_lamps_are_not_zeros():
    partial = SongStatistics(100, None, (1, 3, 7, 10, 14), aj=None, fc=None)
    sample = await load_lib(fixture_service(synthetic(overall=partial)), *target(3))
    assert sample.overall.players == 100 and sample.issues
    assert sample.overall.average is sample.overall.counts is None
    assert sample.overall.rate("S") is sample.overall.rate("FC") is None


async def test_invalid_lamp_order_does_not_invent_a_clear_rate():
    row = replace(synthetic().overall, aj=20, fc=10)
    sample = await load_lib(fixture_service(synthetic(overall=row)), *target(3))
    assert sample.overall.average == 997000 and sample.issues
    assert sample.overall.aj is sample.overall.fc is None


async def test_wrong_catalog_version_cannot_authorize_saved_counts():
    chart, identity = target(3)
    wrong = replace(identity.lib_statistics, version=identity.lib.version)
    with pytest.raises(AnalysisUnavailable, match=r"conflict|invalid"):
        await load_lib(
            fixture_service(synthetic()), chart, replace(identity, lib_statistics=wrong)
        )


async def test_sparse_saved_chart_preserves_only_published_classes(archive):
    sample = await load_lib(archive, *target(3030))
    assert sample.overall.players == 39
    assert len(sample.bands) == 9
    assert {b.cls: b.players for b in sample.bands} == {
        167: 1, 169: 1, 171: 2, 172: 3, 173: 6, 174: 8, 175: 4, 176: 7, 177: 7,
    }


async def test_wrong_band_date_keeps_only_published_overall():
    response = synthetic()
    older = replace(response.band_source, observed_at="2026-10-29")
    service = fixture_service(replace(response, band_source=older))
    sample = await load_lib(service, *target(3))
    assert sample.observed_at == SAVED and sample.overall.players == 100
    assert not sample.bands and sample.band_date is None
    assert sample.issues and sample.model_blocked


async def test_wrong_song_key_cannot_supply_overall():
    response = synthetic()
    unrelated = replace(response.source, rows={("MAS", 2765): response.overall})
    service = fixture_service(replace(response, source=unrelated))
    with pytest.raises(AnalysisUnavailable, match=r"conflict|invalid"):
        await load_lib(service, *target(3))


async def test_local_constant_does_not_replace_historical_value(archive):
    chart, identity = target(3)
    chart.const = 12.7
    sample = await load_lib(archive, chart, identity)
    assert sample.constant == 12.5
    assert "constant_mismatch" in sample.issues


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"players": 71}, id="population"),
        pytest.param({"counts": (1, 1, 3, 4, 5, 18)}, id="cumulative-max"),
    ],
)
async def test_groups_exceeding_overall_block_estimation(change):
    first, second = synthetic().bands
    service = fixture_service(synthetic(bands=(replace(first, **change), second)))
    sample = await load_lib(service, *target(3))
    assert sample.overall.players == 100 and sample.overall.counts[0] == 1
    assert sample.issues and sample.model_blocked
