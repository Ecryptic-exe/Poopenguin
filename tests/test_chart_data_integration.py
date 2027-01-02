"""Raw and rendered chart data must share one verified view across song cards."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import httpx
import pytest
from discord.ext import commands
from PIL import Image
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from chuni_penguin.database import Chart, SdvxinChartView, Song
from chuni_penguin.database.base import Base
from chuni_penguin.services.chart_archive import load_layers
from chuni_penguin.services.chart_identity import load_catalog, resolve_chart
from chuni_penguin.services.chart_view import invalidate_chart_cache
from chuni_penguin.services.song_details import SongDetailsData
from chuni_penguin.ui import _lb_chart_view, lb_chart

if TYPE_CHECKING:
    from chuni_penguin.context import PenguinContext


pytestmark = pytest.mark.asyncio


def selected(song_id=120, difficulty="MAS"):
    source, row = load_catalog().songs[song_id, difficulty]
    song = Song(
        **{k: v for k, v in source.items() if k not in ("charts", "jackets", "aliases")}
    )
    chart = Chart(
        song=song, song_id=song_id, **{k: v for k, v in row.items() if k != "sdvxin"}
    )
    if row["sdvxin"]:
        chart.sdvxin_chart_view = SdvxinChartView(
            **row["sdvxin"], song_id=song_id, difficulty=difficulty
        )
    return chart


def webp(color, size=(32, 24)):
    with Image.new("RGBA", size, color) as image, BytesIO() as buffer:
        image.save(buffer, format="WEBP", lossless=True)
        return buffer.getvalue()


class Layers:
    def __init__(self):
        self.paths = []
        self.background = webp("blue")
        self.objects = webp("red")
        self.mirror = webp("lime")
        self.bars = webp((0, 0, 0, 0))

    def __call__(self, request):
        path = request.url.path
        self.paths.append(path)
        if path.endswith("bar.webp"):
            raw = self.bars
        elif path.endswith("bg.webp"):
            raw = self.background
        elif "/obj/mrr" in path:
            raw = self.mirror
        else:
            raw = self.objects
        return httpx.Response(200, content=raw, headers={"Content-Type": "image/webp"})


def context(client, **kw):
    return cast(
        "PenguinContext",
        SimpleNamespace(bot=SimpleNamespace(caching_http_client=client, **kw)),
    )


def check_jpeg(raw, channel):
    with Image.open(BytesIO(raw)) as image:
        assert image.format == "JPEG" and image.size == (32, 24)
        assert image.getpixel((12, 12))[channel] > 240


async def test_old_and_current_entrypoints_share_bytes_and_invalidation():
    layers, chart = Layers(), selected()
    async with httpx.AsyncClient(transport=httpx.MockTransport(layers)) as client:
        first = lb_chart.SongDetailsData(context(client))
        second = SongDetailsData(context(client))
        jpeg = await first.chart_image(chart)
        check_jpeg(jpeg, 0)
        assert await second.chart_image(chart) == jpeg
        with await _lb_chart_view.fetch_chart_view(client, chart) as old:
            assert old.getvalue() == jpeg
        assert sorted(layers.paths) == [
            "/chunithm/01/bg/01105bar.webp",
            "/chunithm/01/bg/01105bg.webp",
            "/chunithm/01/obj/data01105mst.webp",
        ]
        mirrored = await second.chart_layers(chart, mirror=True)
        assert mirrored.objects == layers.mirror
        assert mirrored.locator.viewer == lb_chart.sdvxin_link(
            chart.sdvxin_chart_view, mirror=True
        )
        assert mirrored.locator.viewer is not None
        assert mirrored.locator.viewer.endswith("diff=mst&mrr=1")
        check_jpeg(await first.chart_image(chart, mirror=True), 1)
        assert len(layers.paths) == 6
        assert await first.chart_image(chart) == jpeg
        layers.objects = webp("blue")
        invalidate_chart_cache(client)
        check_jpeg(await first.chart_image(chart), 2)
        assert len(layers.paths) == 9
        await first.close()
        await second.close()


async def test_export_uses_the_original_three_layers_even_after_eviction(tmp_path):
    layers, chart = Layers(), selected(8306, "WE")
    async with httpx.AsyncClient(transport=httpx.MockTransport(layers)) as client:
        data = SongDetailsData(context(client))
        raw = await data.chart_layers(chart)
        assert raw.locator.end_index == "2" and raw.locator.viewer is None
        assert "/chunithm/end/obj/data01052end2.webp" in layers.paths
        check_jpeg(await data.chart_image(chart), 0)
        assert len(layers.paths) == 3 and not list(tmp_path.iterdir())
        invalidate_chart_cache(client)
    output = await data.save_chart_layers(raw, tmp_path)
    assert output.exists()
    with pytest.raises(FileExistsError):
        await data.save_chart_layers(raw, tmp_path)
    assert load_layers(output, expected=raw.locator) == raw
    assert {p.read_bytes() for p in tmp_path.rglob("*.webp")} == {
        layers.background,
        layers.objects,
        layers.bars,
    }
    assert len(layers.paths) == 3
    await data.close()


async def test_card_hits_must_recheck_the_native_mapping():
    layers, chart = Layers(), selected()
    async with httpx.AsyncClient(transport=httpx.MockTransport(layers)) as client:
        data = SongDetailsData(context(client))
        check_jpeg(await data.chart_image(chart), 0)
        assert chart.sdvxin_chart_view is not None
        chart.sdvxin_chart_view.id = "01039"
        with pytest.raises(NotImplementedError):
            await data.chart_image(chart)
        with pytest.raises(NotImplementedError):
            await data.chart_layers(chart)
        assert len(layers.paths) == 3
        await data.close()


async def test_detached_rejection_is_distinct_from_a_truly_missing_mapping():
    layers = Layers()
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as db:
            await db.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        wrong = selected()
        assert wrong.sdvxin_chart_view is not None
        wrong.sdvxin_chart_view.id = "01039"
        absent = selected(3069, "MAS")
        async with sessions.begin() as db:
            db.add_all([wrong, absent])
        async with httpx.AsyncClient(transport=httpx.MockTransport(layers)) as client:
            data = SongDetailsData(context(client, begin_db_read=sessions))
            (blocked,) = await data.charts(wrong.song)
            assert blocked.sdvxin_chart_view is None
            identity = resolve_chart(blocked)
            assert identity.sdvx.status == "conflict"
            assert identity.lib_statistics.confirmed and identity.rec.confirmed
            with pytest.raises(NotImplementedError):
                await data.chart_image(blocked)
            assert not layers.paths
            (found,) = await data.charts(absent.song)
            raw = await data.chart_layers(found)
            assert raw.locator.id == "11073"
            assert len(layers.paths) == 3
            await data.close()
    finally:
        await engine.dispose()


async def test_bad_layer_is_not_cached_or_silently_repositioned():
    layers, chart = Layers(), selected(3, "ULT")
    layers.bars = webp("black", (30, 24))
    async with httpx.AsyncClient(transport=httpx.MockTransport(layers)) as client:
        data = lb_chart.SongDetailsData(context(client))
        with pytest.raises(commands.CommandError):
            await data.chart_image(chart)
        layers.bars = webp((0, 0, 0, 0))
        raw = await data.chart_layers(chart)
        check_jpeg(await data.chart_image(chart), 0)
        assert raw.bars == layers.bars
        assert layers.paths.count("/chunithm/01/obj/data01046ult.webp") == 2
        assert len(layers.paths) == 6
        await data.close()


async def test_closing_one_card_does_not_abandon_the_other_waiter():
    layers, chart = Layers(), selected()
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(request):
        started.set()
        await release.wait()
        return layers(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(delayed)) as client:
        one = SongDetailsData(context(client))
        other = lb_chart.SongDetailsData(context(client))
        waiting = asyncio.create_task(one.chart_image(chart))
        remaining = asyncio.create_task(other.chart_layers(chart))
        try:
            await asyncio.wait_for(started.wait(), timeout=8)
            await one.close()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        finally:
            release.set()
        assert (await remaining).objects == layers.objects
        assert len(layers.paths) == 3
        with pytest.raises(RuntimeError):
            await one.chart_image(chart)
        with pytest.raises(RuntimeError):
            await one.chart_layers(chart)
        await other.close()


async def test_last_card_closed_releases_each_layer_and_allows_a_fresh_download():
    layers, chart = Layers(), selected()
    all_started = asyncio.Event()
    open_paths = set()
    retry = False

    async def respond(request):
        if retry:
            return layers(request)
        path = request.url.path
        open_paths.add(path)
        if len(open_paths) == 3:
            all_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            open_paths.remove(path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first = SongDetailsData(context(client))
        waiting = asyncio.create_task(first.chart_layers(chart))
        try:
            await asyncio.wait_for(all_started.wait(), timeout=8)
        finally:
            await first.close()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert not open_paths
        retry = True
        second = SongDetailsData(context(client))
        check_jpeg(await second.chart_image(chart), 0)
        assert len(layers.paths) == 3
        await second.close()
