"""Run sdvx.in requests through the same HTTP cache controller as the bot, offline."""

from collections import Counter
from io import BytesIO
from types import SimpleNamespace

import hishel
import httpx
import pytest
from discord.ext import commands
from PIL import Image, ImageDraw

from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.services.chart_view import fetch_chart_layers, invalidate_chart_cache


def _sheet(ink):
    with Image.new("RGBA", (32, 24)) as image, BytesIO() as output:
        ImageDraw.Draw(image).rectangle((10, 5, 20, 12), fill=ink)
        image.save(output, "WEBP", lossless=True)
        return output.getvalue()


@pytest.mark.asyncio
async def test_200_html_recovery_and_invalidation_cross_http_cache():
    song, row = load_catalog().songs[2765, "MAS"]
    chart = SimpleNamespace(
        **row,
        song_id=2765,
        song=SimpleNamespace(**song),
        sdvxin_chart_view=SimpleNamespace(**row["sdvxin"]),
    )
    attempts = Counter()
    bg = _sheet("#153352")
    bars = _sheet("#d0d0d0")
    obj = [_sheet("#158876"), _sheet("#aa3355")]
    old = b"<html>file is not available</html>"

    def reply(request):
        name = request.url.path.split("/")[-1]
        attempts[name] += 1
        body = {"10071bg.webp": bg, "10071bar.webp": bars}.get(name)
        if body is None:
            assert name == "data10071mst.webp"
            body = [old, *obj][attempts[name] - 1]
        return httpx.Response(
            200,
            content=body,
            headers={
                "content-type": "text/html" if body is old else "image/webp",
                "cache-control": "public, max-age=86400",
            },
        )

    async with hishel.AsyncCacheClient(
        transport=httpx.MockTransport(reply),
        controller=hishel.Controller(
            cacheable_methods=["GET", "HEAD"], allow_heuristics=True, allow_stale=True
        ),
        storage=hishel.AsyncInMemoryStorage(),
        follow_redirects=True,
    ) as client:
        with pytest.raises(commands.CommandError):
            await fetch_chart_layers(client, chart)
        layers = await fetch_chart_layers(client, chart)
        assert layers.objects == obj[0]
        assert await fetch_chart_layers(client, chart) == layers
        assert attempts["data10071mst.webp"] == 2
        invalidate_chart_cache(client)
        assert (await fetch_chart_layers(client, chart)).objects == obj[1]
        assert attempts["data10071mst.webp"] == 3


@pytest.mark.asyncio
async def test_expiry_and_byte_pressure_revalidate_the_whole_layer_set(monkeypatch):
    from chuni_penguin.services import chart_view
    from tests.upstream.test_chart_view import seed_record

    chart = seed_record(2765, "MAS")
    now = 1000.0
    monkeypatch.setattr(chart_view, "monotonic", lambda: now)
    requests = Counter()
    colors = [_sheet("#bfbfc0"), _sheet("#410983"), _sheet("#029382")]

    def respond(request):
        path = request.url.path
        requests[path] += 1
        color = 0 if path.endswith("bg.webp") else 1 if "/obj/" in path else 2
        return httpx.Response(
            200, content=colors[color], headers={"content-type": "image/webp"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first = await fetch_chart_layers(client, chart)
        now += 899.99
        assert (await fetch_chart_layers(client, chart)) is first
        assert sum(requests.values()) == 3
        now = 1900
        assert (await fetch_chart_layers(client, chart)) is not first
        assert sum(requests.values()) == 6
        monkeypatch.setattr(chart_view, "_MAX_ENTRIES", 1)
        await fetch_chart_layers(client, chart, mirror=True)
        await fetch_chart_layers(client, chart)
        assert sum(requests.values()) == 12
        invalidate_chart_cache(client)
        monkeypatch.setattr(chart_view, "_MAX_CACHE_BYTES", len(colors[0]))
        await fetch_chart_layers(client, chart)
        await fetch_chart_layers(client, chart)
        assert sum(requests.values()) == 18
