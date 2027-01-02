"""Synthetic offline captures through both loaders, the real model and Discord cards."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from chuni_penguin.services import analysis_rec, chart_analysis
from chuni_penguin.services.analysis_data import BANDS
from chuni_penguin.services.chart_identity import ChartIdentity, SourceMatch
from chuni_penguin.services.tsaibee_statistics import (
    ChartStatistics,
    SongStatistics,
    StatisticsSource,
)
from chuni_penguin.ui import analysis_card

pytestmark = pytest.mark.asyncio
_DATE = "2026-10-30"
_NATIVE = "0123456789abcdef"
_KEY = ("MAS", 42)


def lib_table(sizes):
    def row(n, cls=None):
        return SongStatistics(
            n, 1_008_000, (0, 0, n, n, n, n), 0, 0,
            best30=None if cls is None else Decimal(cls) / 10,
        )

    total = row(sum(sizes.values()))
    bands = tuple(row(n, cls) for cls, n in sizes.items())
    return ChartStatistics(
        total, StatisticsSource({_KEY: total}, _DATE, saved=True),
        bands, StatisticsSource({_KEY: bands}, _DATE, saved=True),
    )


def rec_capture(sizes):
    def row(n):
        return dict(players=n, rank=dict(max=0, sssp=0, sss=n, ssp=0, ss=0, s=0))

    raw = row(sum(sizes.values()))
    raw["byr"] = [dict(row(n), cls=cls) for cls, n in sizes.items()]
    raw["avg_score"] = [(f"{cls / 10:.2f}", 1_008_200) for cls in sizes]
    url = f"https://example.invalid/Fixture/{_NATIVE}"
    record = dict(
        folder="fixture", difficulty="MAS", source_url=url, observed_at=_DATE,
        hashes={"source.html": "fixture"}, players=raw["players"],
    )
    manifest = dict(
        source_url=url, title="Fixture", status="complete", completed_at=_DATE,
        fetches=[dict(final_url=url, sha256="fixture", retrieved_at=_DATE)],
        chart=dict(difficulty_code="MAS", const=15.2, const_confirmed=True),
        total_players=raw["players"],
    )
    return record, (manifest, {"MAS": raw}, {"MAS": (15.2, True)}, raw)


@pytest.fixture
def archives(monkeypatch):
    # Replace only identity, disk/transport reads and plotting. Neither loader,
    # nor the evidence checks, model, comparison or card text are stubbed.
    chart = SimpleNamespace(
        song_id=42, difficulty="MAS", const=15.2,
        song=SimpleNamespace(id=42, title="Fixture", chunirec_id=_NATIVE),
    )
    lib = SourceMatch("confirmed", "fixture", "MAS", "42", version="20261022v3", constant=15.2)
    rec = SourceMatch("confirmed", "fixture", "MAS", _NATIVE, constant=15.2)
    identity = ChartIdentity(42, "MAS", lib, lib, rec, SourceMatch("missing", "fixture", "MAS"))
    monkeypatch.setattr(chart_analysis, "resolve_chart", lambda _: identity)
    monkeypatch.setattr(analysis_card, "render_analysis", lambda *args, **kwargs: None)
    monkeypatch.setattr(analysis_rec, "_stamp", lambda _: 1)

    def make(sizes):
        record, capture = rec_capture(sizes)
        index = Mock(return_value={(42, _NATIVE): {"MAS": record}})
        monkeypatch.setattr(analysis_rec, "_index", index)
        monkeypatch.setattr(analysis_rec, "_capture", lambda *_: capture)
        service = SimpleNamespace(offline=True, chart=AsyncMock(return_value=lib_table(sizes)))
        host = SimpleNamespace(tsaibee_statistics=service)

        async def request(mode="mixed"):
            return await chart_analysis.analyze_chart(host, chart, mode=mode)

        return chart, request, service.chart, index, capture[-1]

    return make


async def fields(result, chart, section="summary"):
    card = await analysis_card.build_analysis_card(result, chart, section=section)
    return {f.name: f.value for page in card.pages for embed in page for f in embed.fields}


async def test_split_denominators_and_incomplete_rows_never_create_a_run(archives):
    # Two valid buckets, then 60 + 60, then a histogram with no Rec mean.
    chart, request, _, _, raw = archives({168: 100, 169: 100, 170: 60, 171: 110})
    raw["avg_score"].pop()
    result = await request()
    lib, rec = result.parts
    assert [p.cls for p in lib.model.points] == [168, 169, 171]
    assert [p.cls for p in rec.model.points] == [168, 169]
    assert rec.sample.bands[-1].players == 110 and rec.sample.bands[-1].average is None
    assert [p.cls for p in result.paired if p.reference] == [168, 169]
    for part in result.parts:
        assert part.model.signals["personal_spread"]["status"] == "insufficient_data"
    summary = await fields(result, chart)
    for name in ("Chunilib", "Chunirec"):
        text = next(v for k, v in summary.items() if k.startswith(name))
        assert "個人差" in text and "資料不足" in text
        assert "沒有個人差" not in text and "未達持續門檻" not in text
    observed = await fields(result, chart, "groups")
    assert observed["Rating 17.0"].count("n=60") == 2
    assert "均分 —" in observed["Rating 17.1"]
    estimates = await fields(result, chart, "estimates")
    assert "Rating 17.0" not in estimates
    assert "平衡參考" in estimates["Rating 16.9"]
    assert "Chunilib" in estimates["Rating 17.1"] and "Chunirec" not in estimates["Rating 17.1"]


async def test_mean_without_population_does_not_borrow_lib_denominator(archives):
    chart, request, _, _, raw = archives({168: 100, 169: 100, 170: 100})
    raw["byr"].pop(1)
    result = await request()
    lib, rec = result.parts
    assert "missing_byr:169:1008200" in rec.sample.issues
    assert [b.cls for b in rec.sample.bands] == [168, 170]
    assert rec.sample.model_blocked and not rec.model.points
    assert not lib.model.reason and len(lib.model.points) == 3
    assert [p.cls for p in result.paired] == [168, 170]
    assert all(not p.reference for p in result.paired)
    summary = await fields(result, chart)
    assert "16.9 組缺人數" in summary["資料說明"]
    assert "沒有個人差" not in " ".join(summary.values())
    assert "Chunirec" not in (await fields(result, chart, "groups"))["Rating 16.9"]


@pytest.mark.parametrize(("bad", "good"), [("rec", "lib"), ("lib", "rec")])
async def test_damaged_archive_isolated_across_mode_switches(archives, bad, good):
    chart, request, lib_read, rec_read, _ = archives({168: 100, 169: 100, 170: 100})
    reads = {"lib": lib_read, "rec": rec_read}
    reads[bad].side_effect = ValueError("damaged snapshot")
    single = await request(good)
    reads[bad].assert_not_called()
    (part,) = single.parts
    assert part.sample.provider == good and not part.model.reason
    assert len(part.model.points) == 3
    assert set(part.model.points[0].estimates) == set(BANDS)
    assert "P50" in (await fields(single, chart, "estimates"))["Rating 16.9"]
    reads[good].reset_mock()
    failed = await request(bad)
    reads[good].assert_not_called()
    assert not failed.parts and failed.unavailable == {bad: "invalid"}
    empty = await analysis_card.build_analysis_card(failed, chart)
    assert empty.sections == ("summary",) and "資料異常" in empty.pages[0][0].description
    mixed = await request()
    assert mixed.parts == single.parts and not mixed.paired
    assert mixed.unavailable == failed.unavailable
    assert "資料異常" in (await fields(mixed, chart))["資料說明"]
    assert "P50" in (await fields(mixed, chart, "estimates"))["Rating 16.9"]
