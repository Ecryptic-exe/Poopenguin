"""Offline recovery across the download, JPEG and archive boundaries."""

from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from discord.ext.commands import CommandError
from PIL import Image

from chuni_penguin.services.chart_archive import load_layers, save_layers
from chuni_penguin.services.chart_identity import load_catalog, resolve_chart
from chuni_penguin.services.chart_view import fetch_chart_layers, fetch_chart_view


def _webp(color):
    with Image.new("RGBA", (8, 8), color) as image, BytesIO() as output:
        image.save(output, format="WEBP", lossless=True)
        return output.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("song_id", "difficulty", "folder", "native", "suffix", "viewer"),
    [
        (2765, "MAS", "10", "10071", "mst", "10071&diff=mst"),
        (8000, "WE", "end", "008", "end", "008&diff=we"),
        (8306, "WE", "end", "01052", "end2", None),
    ],
)
async def test_recovered_mirror_cannot_substitute_for_normal_archive(
    tmp_path, song_id, difficulty, folder, native, suffix, viewer
):
    song, row = load_catalog().songs[song_id, difficulty]
    chart = SimpleNamespace(
        song_id=song_id,
        song=SimpleNamespace(**song),
        sdvxin_chart_view=SimpleNamespace(
            song_id=song_id, difficulty=difficulty, **row["sdvxin"]
        ),
        **row,
    )
    identity = resolve_chart(chart)
    root = "https://sdvx.in/chunithm"
    base = f"{root}/{folder}"
    normal = f"{base}/obj/data{native}{suffix}.webp"
    mirror = f"{base}/obj/mrr{native}{suffix}.webp"
    sources = {
        f"{base}/bg/{native}bg.webp": _webp("blue"),
        f"{base}/bg/{native}bar.webp": _webp((0, 0, 0, 0)),
        normal: _webp("red"),
        mirror: _webp("lime"),
    }
    requests = []

    def respond(request):
        url = str(request.url)
        requests.append(url)
        raw = sources[url]
        if url == mirror and requests.count(mirror) == 1:
            raw = raw[:-1]  # Valid RIFF/WEBP signature, incomplete body.
        return httpx.Response(200, content=raw, headers={"Content-Type": "image/webp"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        front = await fetch_chart_layers(client, chart)
        first = save_layers(front, tmp_path)
        with pytest.raises(CommandError):
            await fetch_chart_layers(client, chart, mirror=True)
        assert resolve_chart(chart) == identity
        assert load_layers(first, expected=front.locator) == front

        back = await fetch_chart_layers(client, chart, mirror=True)
        second = save_layers(back, tmp_path)
        with pytest.raises(ValueError):
            load_layers(second, expected=front.locator)
        with pytest.raises(ValueError):
            load_layers(first, expected=back.locator)

        for path, layers, url, reflected, color in (
            (first, front, normal, False, (255, 0, 0)),
            (second, back, mirror, True, (0, 255, 0)),
        ):
            restored = load_layers(path, expected=layers.locator)
            assert restored == layers
            assert restored.objects == sources[url]
            assert restored.background == sources[f"{base}/bg/{native}bg.webp"]
            assert restored.bars == sources[f"{base}/bg/{native}bar.webp"]
            assert restored.locator.objects_url == url
            assert restored.locator.mirror is reflected
            link = f"{root}/_/viewer.php?id={viewer}" if viewer else None
            if link and reflected:
                link += "&mrr=1"
            assert restored.locator.viewer == link
            with await fetch_chart_view(client, chart, mirror=reflected) as output:
                with Image.open(output) as image:
                    assert image.format == "JPEG"
                    assert image.getpixel((4, 4)) == pytest.approx(color, abs=5)

        assert requests.count(normal) == 1
        assert requests.count(mirror) == 2
        (second / "objects.webp").write_bytes(front.objects)
        with pytest.raises(ValueError):
            load_layers(second, expected=back.locator)
        assert load_layers(first, expected=front.locator) == front
        assert resolve_chart(chart) == identity
