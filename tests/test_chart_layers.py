"""Exercise the viewer service entirely through local models and synthetic WebP."""

import asyncio
from dataclasses import FrozenInstanceError
from io import BytesIO

import httpx
import pytest
from discord.ext.commands import CommandError
from PIL import Image

from chuni_penguin.database import Chart, SdvxinChartView, Song
from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.services.chart_view import (
    compose_chart_view,
    fetch_chart_layers,
    fetch_chart_view,
    invalidate_chart_cache,
)


def model(song_id=2765, difficulty="MAS"):
    song, seed = load_catalog().songs[song_id, difficulty]
    fields = dict(seed)
    mapping = fields.pop("sdvxin")
    chart = Chart(song_id=song_id, **fields)
    chart.song = Song(id=song_id, title=song["title"], artist=song["artist"])
    if mapping:
        chart.sdvxin_chart_view = SdvxinChartView(
            song_id=song_id, difficulty=difficulty, **mapping
        )
    return chart


def layer(color, box=None, *, size=(96, 64), fmt="WEBP"):
    with Image.new("RGBA", size, (0, 0, 0, 0)) as image:
        image.paste(color, box or (0, 0, *size))
        output = BytesIO()
        image.save(output, format=fmt, lossless=True)
        return output.getvalue()


@pytest.fixture
def layers():
    return {
        "/chunithm/10/bg/10071bg.webp": layer("blue"),
        "/chunithm/10/obj/data10071mst.webp": layer("red", (16, 0, 80, 64)),
        "/chunithm/10/obj/mrr10071mst.webp": layer("lime", (16, 0, 80, 64)),
        "/chunithm/10/bg/10071bar.webp": layer("yellow", (32, 16, 64, 48)),
    }


def webp(data):
    return httpx.Response(200, content=data, headers={"Content-Type": "image/webp"})


@pytest.mark.asyncio
async def test_preserves_originals_and_draws_bars_above_normal_and_mirror(layers):
    paths = []

    def respond(request):
        assert request.url.host == "sdvx.in"
        paths.append(request.url.path)
        return webp(layers[request.url.path])

    chart = model()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for mirror, prefix, color in [
            (False, "data", (255, 0, 0)),
            (True, "mrr", (0, 255, 0)),
        ]:
            raw = await fetch_chart_layers(client, chart, mirror=mirror)
            assert raw.locator.mirror is mirror
            assert raw.background == layers["/chunithm/10/bg/10071bg.webp"]
            assert raw.objects == layers[f"/chunithm/10/obj/{prefix}10071mst.webp"]
            assert raw.bars == layers["/chunithm/10/bg/10071bar.webp"]
            with pytest.raises(FrozenInstanceError):
                raw.objects = b""
            with await fetch_chart_view(client, chart, mirror=mirror) as output:
                assert output.tell() == 0
                with Image.open(output) as image:
                    assert (image.format, image.mode, image.size) == (
                        "JPEG",
                        "RGB",
                        (96, 64),
                    )
                    for x, expected in [
                        (8, (0, 0, 255)),
                        (24, color),
                        (48, (255, 255, 0)),
                        (72, color),
                        (88, (0, 0, 255)),
                    ]:
                        assert image.getpixel((x, 32)) == pytest.approx(
                            expected, abs=10
                        )
        assert len(paths) == 6
        assert set(paths) == set(layers)
        invalidate_chart_cache(client)
        await fetch_chart_layers(client, chart)
        assert len(paths) == 9


@pytest.mark.asyncio
async def test_special_models_and_distinct_chart_keys():
    paths = []
    data = layer("blue")

    def respond(request):
        paths.append(request.url.path)
        return webp(data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for song_id, difficulty, obj in [
            (3, "ULT", "01/obj/data01046ult.webp"),
            (8000, "WE", "end/obj/data008end.webp"),
            (8306, "WE", "end/obj/data01052end2.webp"),
            (3069, "EXP", "11/obj/data11073exp.webp"),
            (3069, "MAS", "11/obj/data11073mst.webp"),
        ]:
            paths.clear()
            raw = await fetch_chart_layers(client, model(song_id, difficulty))
            assert f"/chunithm/{obj}" in paths
            assert raw.locator.song_id == song_id
            if song_id == 8306:
                assert raw.locator.end_index == "2"
                assert raw.locator.viewer is None
        paths.clear()
        with pytest.raises(NotImplementedError):
            await fetch_chart_layers(client, model(2765, "BAS"))
        assert not paths


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        "html",
        "mime",
        "redirect",
        "missing",
        "timeout",
        "png",
        "broken",
        "size",
        "truncated",
    ],
)
async def test_failed_last_layer_is_not_cached(layers, failure):
    paths = []
    broken = True

    def respond(request):
        path = request.url.path
        paths.append(path)
        data = layers[path]
        if not broken or not path.endswith("bar.webp"):
            return webp(data)
        if failure == "timeout":
            message = "offline"
            raise httpx.ReadTimeout(message, request=request)
        if failure == "redirect":
            return httpx.Response(
                302, headers={"Location": "/chunithm/10/bg/10071bg.webp"}
            )
        if failure == "missing":
            return httpx.Response(404)
        if failure in ("html", "mime"):
            return httpx.Response(
                200,
                content=b"<html/>" if failure == "html" else data,
                headers={"Content-Type": "text/html"},
            )
        if failure == "png":
            return webp(layer("blue", fmt="PNG"))
        if failure == "size":
            return webp(layer("red", size=(95, 64)))
        return webp(data[:-6] if failure == "truncated" else b"<html/>")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as client:
        chart = model()
        with pytest.raises(CommandError):
            await fetch_chart_layers(client, chart)
        broken = False
        paths.clear()
        raw = await fetch_chart_layers(client, chart)
        assert raw.bars == layers["/chunithm/10/bg/10071bar.webp"]
        assert len(paths) == 3
        assert await fetch_chart_layers(client, chart) == raw
        assert len(paths) == 3


def test_compose_rejects_oversized_or_misaligned_layers():
    data = layer("red")
    with pytest.raises(CommandError):
        compose_chart_view(data, layer("red", size=(97, 64)), data)
    oversized = layer("blue", size=(4001, 3000))
    with pytest.raises(CommandError):
        compose_chart_view(oversized, oversized, oversized)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_last", [False, True])
async def test_shared_request_lives_until_last_waiter_cancels(layers, cancel_last):
    started, release, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    paths = []

    async def respond(request):
        path = request.url.path
        paths.append(path)
        if path.endswith("bar.webp"):
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
        return webp(layers[path])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        chart = model()
        async with asyncio.timeout(5):
            first = asyncio.create_task(fetch_chart_layers(client, chart))
            second = asyncio.create_task(fetch_chart_layers(client, chart))
            await started.wait()
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            assert not cancelled.is_set()
            if cancel_last:
                second.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await second
                await cancelled.wait()
                paths.clear()
                release.set()
                result = await fetch_chart_layers(client, chart)
            else:
                release.set()
                result = await second
            assert result.bars == layers["/chunithm/10/bg/10071bar.webp"]
            assert len(paths) == 3
