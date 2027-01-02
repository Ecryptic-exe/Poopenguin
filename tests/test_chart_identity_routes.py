"""Offline Discord checks for independent chart, score and analysis sources."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import update

from chuni_penguin.cogs.chunithm.rating_analysis import RatingAnalysisCog
from chuni_penguin.database import Chart, SdvxinChartView, Song
from chuni_penguin.services.distribution_source import DistributionUnavailable
from chuni_penguin.services.phase1_charts import Phase1Charts
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from chuni_penguin.ui.entrypoints import chart_entry, score_entry, song_entry
from tests.test_explicit_song_id import ctx as context_fixture
from tests.test_panels import interaction
from tests.upstream.test_chart_view import assert_jpeg, respond_layer, seed_record

ctx = context_fixture
pytestmark = pytest.mark.asyncio


async def seed_chart(ctx, view_id, *, artist="koutaq"):
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        await db.execute(
            update(Song)
            .where(Song.id == 120)
            .values(
                title="四次元跳躍機関",
                artist=artist,
                chunirec_id="d5de8eb4cf44eb8a",
                jacket="a84a31e562efd7a0.jpg",
                bpm=135,
                version="CHUNITHM",
            )
        )
        await db.execute(
            update(Chart)
            .where(Chart.song_id == 120)
            .values(
                tap=884,
                hold=57,
                slide=152,
                air=213,
                flick=47,
                maxcombo=1353,
                level="13+",
                const=13.8,
            )
        )
        if view_id:
            db.add(
                SdvxinChartView(id=view_id, song_id=120, difficulty="MAS", end_index="")
            )
    await ctx.bot.utils.reload_alias_cache()


async def request_chart(ctx, song_id, *, html=False):
    requests = []

    def respond(request):
        requests.append(request.url.path)
        if html and "/obj/" in request.url.path:
            return httpx.Response(
                200,
                text="<html>missing view</html>",
                headers={"Content-Type": "text/html"},
            )
        return respond_layer(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        ctx.bot.caching_http_client = client
        await chart_entry.callback(ctx.interaction, f"id:{song_id}")
    return requests, ctx.message.payloads[-1]


@pytest.mark.parametrize("view_id", ["01039", "01105", None])
async def test_chart_only_requests_verified_layers(ctx, view_id):
    await seed_chart(ctx, view_id)
    requests, reply = await request_chart(ctx, 120)
    embed = reply["embeds"][0]
    assert embed.title == "四次元跳躍機関"
    if view_id == "01039":
        assert not requests
        assert "暫無視譜" in embed.description
        assert not embed.url and not reply.get("files")
    else:
        assert sorted(requests) == [
            "/chunithm/01/bg/01105bar.webp",
            "/chunithm/01/bg/01105bg.webp",
            "/chunithm/01/obj/data01105mst.webp",
        ]
        assert "id=01105&diff=mst" in embed.url
        assert_jpeg(reply["files"][0].fp.getvalue())


@pytest.mark.parametrize(
    ("song_id", "difficulty", "layer", "viewer"),
    [
        (3069, "MAS", "11/obj/data11073mst.webp", "id=11073&diff=mst"),
        (3, "ULT", "01/obj/data01046ult.webp", "id=01046&diff=ult"),
        (8000, "WE", "end/obj/data008end.webp", "id=008&diff=we"),
        (8306, "WE", "end/obj/data01052end2.webp", None),
    ],
)
async def test_chart_handles_verified_gap_and_legacy_worlds_end(
    ctx, song_id, difficulty, layer, viewer
):
    chart = seed_record(song_id, difficulty)
    title = chart.song.title
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        db.add(chart.song)
    requests, reply = await request_chart(ctx, song_id)
    assert len(requests) == 3 and f"/chunithm/{layer}" in requests
    embed = reply["embeds"][0]
    assert embed.title == title
    assert embed.url == (
        f"https://sdvx.in/chunithm/_/viewer.php?{viewer}" if viewer else None
    )
    assert embed.image.url == "attachment://chart.jpg"
    assert reply["files"][0].filename == "chart.jpg"
    assert_jpeg(reply["files"][0].fp.getvalue())


async def test_html_on_old_worlds_end_does_not_create_an_attachment_or_viewer(ctx):
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        db.add(seed_record(8306, "WE").song)
    requests, reply = await request_chart(ctx, 8306, html=True)
    assert [path for path in requests if "/obj/" in path] == [
        "/chunithm/end/obj/data01052end2.webp"
    ]
    assert not reply.get("files")
    embed = reply["embeds"][0]
    assert embed.description and not embed.image.url
    assert "sdvx.in/" not in str(embed.to_dict())


async def test_image_conflict_never_leaks_into_song_links_or_blocks_score(ctx):
    await seed_chart(ctx, "01039")
    await song_entry.callback(ctx.interaction, "id:120")
    view = ctx.message.payloads[-1]["view"]
    for tab in ("overview", "links"):
        if tab == "links":
            await view.transition(interaction(ctx), tab=tab)
        embed = ctx.message.payloads[-1]["embeds"][0]
        assert "sdvx.in/" not in str(embed.to_dict())

    await score_entry.callback(interaction(ctx), "id:120")
    ctx.net.get_personal_bests_on_song.assert_awaited_once_with(120, validate_page=True)
    assert ctx.message.payloads[-1]["embeds"][0].title == "四次元跳躍機関"


@pytest.mark.parametrize("artist", ["koutaq", "Different artist"])
async def test_song_and_rating_verify_statistics_independently_of_image(ctx, artist):
    await seed_chart(ctx, "01039", artist=artist)
    stats = TsaibeeStatistics(offline=True)
    stats.chart = AsyncMock(wraps=stats.chart)
    ctx.bot.tsaibee_statistics = stats
    await song_entry.callback(ctx.interaction, "id:120")
    await ctx.message.payloads[-1]["view"].transition(interaction(ctx), tab="rating")
    panel = ctx.message.payloads[-1]["embeds"][0]
    rating = RatingAnalysisCog(ctx.bot)
    await rating.rating_chart.callback(rating, interaction(ctx), "id:120", "MASTER")
    response = ctx.message.payloads[-1]
    second = response["embeds"][0]
    for card in (panel, second):
        assert "四次元跳躍機関" in card.title
        if artist == "koutaq":
            assert "984" in str(card.to_dict())
            assert card.image.url == "attachment://rating_120_MASTER.png"
        else:
            assert "984" not in str(card.to_dict()) and not card.image.url
    if artist == "koutaq":
        assert [call.args for call in stats.chart.await_args_list] == [(120, "MAS")] * 2
    else:
        stats.chart.assert_not_awaited()
    assert response["view"].state.difficulty == "MAS"
    await response["view"].deactivate()


@pytest.mark.parametrize("order", ["invalid_first", "concurrent"])
async def test_rec_mismatch_neither_poisons_retry_nor_shares_valid_analysis(order):
    def chart(title):
        song = SimpleNamespace(
            id=120, title=title, artist="koutaq", chunirec_id="d5de8eb4cf44eb8a"
        )
        return SimpleNamespace(song_id=120, song=song, difficulty="MAS")

    service = Phase1Charts(root=Path(__file__).parent)
    service._produce_analysis = AsyncMock(return_value=({}, b"confirmed"))
    valid = chart("四次元跳躍機関")
    invalid = chart("Different song")
    try:
        if order == "invalid_first":
            with pytest.raises(DistributionUnavailable):
                await service.analysis(invalid)
            result = await service.analysis(valid)
        else:
            result, error = await asyncio.gather(
                service.analysis(valid),
                service.analysis(invalid),
                return_exceptions=True,
            )
            assert isinstance(error, DistributionUnavailable)
        assert result == ({}, b"confirmed")
    finally:
        await service.close()
