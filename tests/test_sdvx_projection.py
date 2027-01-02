"""Detached projections must keep the original view decision, even on a retry."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from chuni_penguin.database import LinkedGate, Song
from chuni_penguin.repositories.linked_verse import LinkedVerseRepository
from chuni_penguin.services.chart_identity import load_catalog, resolve_chart
from chuni_penguin.services.chart_locator import locate_chart
from chuni_penguin.services.song_details import SongDetailsData
from tests.test_chart_identity_routes import seed_chart
from tests.test_explicit_song_id import ctx as context_fixture

ctx = context_fixture


@pytest.mark.asyncio
@pytest.mark.parametrize("view_id", ["01105", None, "01039"])
async def test_view_decision_is_stable_after_card_projection(ctx, view_id):
    await seed_chart(ctx, view_id)
    data = SongDetailsData(ctx)
    async with ctx.bot.begin_db_read() as session:
        song = await session.get(Song, 120)
    (chart,) = await data.charts(song)
    assert chart is data.cached_charts(song)[0]
    identity = resolve_chart(chart)
    assert identity.lib_statistics.confirmed and identity.rec.confirmed
    if view_id == "01039":
        assert chart.sdvxin_chart_view is None
        assert identity.sdvx.status == "conflict"
        with pytest.raises(NotImplementedError):
            locate_chart(chart)
    else:
        assert identity.sdvx.confirmed
        assert locate_chart(chart).id == "01105"
    await data.close()


@pytest.mark.asyncio
async def test_linked_gate_has_detached_song_and_chart_identity(ctx):
    await seed_chart(ctx, "01105")
    async with ctx.bot.database.read_sessionmaker.begin() as session:
        session.add(
            LinkedGate(
                id=900,
                name="Fixture",
                color="#ffcc00",
                song_id=120,
                open_condition="Fixture",
                unlock_condition="Fixture",
                available=True,
            )
        )
    (gate,) = await LinkedVerseRepository(ctx.bot.database).by_id(900)
    (chart,) = gate.song.charts
    assert chart.song is gate.song
    assert locate_chart(chart).viewer.endswith("?id=01105&diff=mst")


def test_live_header_sample_matches_the_offline_url_contract():
    # The receipt contains metadata only. This test never contacts the site.
    path = Path(__file__).resolve().parents[1] / "docs/evidence/viewer-resources.json"
    rows = json.loads(path.read_text(encoding="utf-8"))["metadata"]
    song, raw = load_catalog().songs[2765, "MAS"]
    chart = SimpleNamespace(
        **raw,
        song_id=2765,
        song=SimpleNamespace(**song),
        sdvxin_chart_view=SimpleNamespace(**raw["sdvxin"]),
    )
    front = locate_chart(chart)
    mirror = locate_chart(chart, mirror=True)
    assert [r["url"] for r in rows] == [
        front.background_url,
        front.objects_url,
        front.bars_url,
        mirror.objects_url,
    ]
    assert mirror.viewer.endswith("id=10071&diff=mst&mrr=1")
    assert all(
        r["content_type"] == "image/webp" and r["dimensions"] == [4450, 1968]
        for r in rows
    )
    assert all(r["range"] == f"bytes 0-63/{r['container_bytes']}" for r in rows)
