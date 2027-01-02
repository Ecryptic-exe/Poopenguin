"""Use real chart identities and offline WebP layers for both renderer entry points."""

from functools import lru_cache
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from discord.ext import commands
from PIL import Image

from chuni_penguin.database import Chart, SdvxinChartView, Song
from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.services.chart_view import fetch_chart_layers, fetch_chart_view
from chuni_penguin.ui.lb_chart import SongDetailsData, sdvxin_link

# The same aspect ratio as the 4450 x 1968 source, at half resolution.
SIZE = (2225, 984)
CASES = [
    (226, "MAS", "01142", "01", "mst", "mst"),
    (2765, "MAS", "10071", "10", "mst", "mst"),
    (2765, "EXP", "10071", "10", "exp", "exp"),
    (3, "ULT", "01046", "01", "ult", "ult"),
    (8000, "WE", "008", "end", "end", "we"),
    (8306, "WE", "01052", "end", "end2", None),
]
pytestmark = pytest.mark.asyncio


def seed_record(song_id, difficulty):
    raw, row = load_catalog().songs[song_id, difficulty]
    song = Song(
        **{k: v for k, v in raw.items() if k not in ("charts", "aliases", "jackets")}
    )
    chart = Chart(
        song=song, song_id=song_id, **{k: v for k, v in row.items() if k != "sdvxin"}
    )
    if row["sdvxin"]:
        chart.sdvxin_chart_view = SdvxinChartView(
            song_id=song_id, difficulty=difficulty, **row["sdvxin"]
        )
    return chart


@lru_cache(maxsize=4)
def webp(kind):
    output = BytesIO()
    with Image.new("RGBA", SIZE, "blue" if kind == "bg" else (0, 0, 0, 0)) as layer:
        if kind in ("data", "mrr"):
            layer.paste("lime" if kind == "mrr" else "red", (480, 128, 1728, 856))
        elif kind == "bar":
            layer.paste("yellow", (1024, 0, 1200, SIZE[1]))
        layer.save(output, format="WEBP", lossless=True, method=0)
    return output.getvalue()


def respond_layer(request):
    assert request.url.host == "sdvx.in"
    path = request.url.path
    if path.endswith("bg.webp"):
        kind = "bg"
    elif path.endswith("bar.webp"):
        kind = "bar"
    elif "/obj/data" in path:
        kind = "data"
    elif "/obj/mrr" in path:
        kind = "mrr"
    else:
        pytest.fail(f"Unexpected chart layer {path}")
    return httpx.Response(
        200, content=webp(kind), headers={"Content-Type": "image/webp"}
    )


def assert_jpeg(data, *, mirror=False):
    with Image.open(BytesIO(data)) as image:
        assert image.format == "JPEG" and image.mode == "RGB"
        assert image.size == SIZE
        assert image.getpixel((96, 480))[2] > 240
        assert image.getpixel((768, 480))[1 if mirror else 0] > 240
        red, green, blue = image.getpixel((1104, 480))
        assert min(red, green) > 240 and blue < 16


@pytest.mark.parametrize(
    ("song_id", "difficulty", "key", "folder", "suffix", "viewer"), CASES
)
async def test_chart_layers_use_verified_ids_and_keep_mirror_distinct(
    song_id, difficulty, key, folder, suffix, viewer
):
    chart = seed_record(song_id, difficulty)
    requests = []

    def respond(request):
        requests.append(request.url.path)
        return respond_layer(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        data = SongDetailsData(
            SimpleNamespace(bot=SimpleNamespace(caching_http_client=client))
        )
        try:
            for mirror, prefix in ((False, "data"), (True, "mrr")):
                start = len(requests)
                with await fetch_chart_view(client, chart, mirror=mirror) as output:
                    rendered = output.read()
                assert_jpeg(rendered, mirror=mirror)
                root = f"/chunithm/{folder}"
                assert sorted(requests[start:]) == [
                    f"{root}/bg/{key}bar.webp",
                    f"{root}/bg/{key}bg.webp",
                    f"{root}/obj/{prefix}{key}{suffix}.webp",
                ]
                layers = await fetch_chart_layers(client, chart, mirror=mirror)
                assert (layers.background, layers.objects, layers.bars) == (
                    webp("bg"),
                    webp(prefix),
                    webp("bar"),
                )
                with Image.open(BytesIO(layers.objects)) as objects:
                    assert objects.getpixel((96, 480))[3] == 0
                    assert objects.getpixel((768, 480))[3] == 255
                link = None
                if viewer:
                    link = (
                        f"https://sdvx.in/chunithm/_/viewer.php?id={key}&diff={viewer}"
                    )
                    if mirror:
                        link += "&mrr=1"
                assert layers.locator.viewer == link
                assert sdvxin_link(chart.sdvxin_chart_view, mirror=mirror) == link
                assert await data.chart_image(chart, mirror=mirror) == rendered
                assert len(requests) == start + 3
        finally:
            await data.close()


async def test_archived_worlds_end_rejects_html_and_retries_the_exact_key():
    chart = seed_record(8306, "WE")
    requested = []

    def respond(request):
        if "/obj/" in request.url.path:
            requested.append(request.url.path)
            if len(requested) == 1:
                return httpx.Response(
                    200,
                    text="<html>not a chart</html>",
                    headers={"Content-Type": "text/html"},
                )
        return respond_layer(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(commands.CommandError):
            await fetch_chart_layers(client, chart)
        layers = await fetch_chart_layers(client, chart)
        assert layers.objects == webp("data")
        assert layers.locator.viewer is None
    assert requested == ["/chunithm/end/obj/data01052end2.webp"] * 2


async def test_unpublished_basic_never_requests_layers():
    chart = seed_record(2765, "BAS")
    # Even a supplied, correctly shaped view key must respect the unpublished level.
    chart.sdvxin_chart_view = SdvxinChartView(
        song_id=2765, id="10071", difficulty="BAS", end_index=""
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: pytest.fail(str(request.url)))
    ) as client:
        with pytest.raises(NotImplementedError):
            await fetch_chart_view(client, chart)
