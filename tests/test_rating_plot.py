import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageDraw

from chuni_penguin.services.rating_runtime import RatingRuntime
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from chuni_penguin.ui.rating_plot import localize_plot
from chuni_penguin.ui.tsaibee_statistics import distribution_embeds

ROOT = Path(__file__).resolve().parents[1]


def test_other_images_keep_their_original_bytes():
    unrelated = BytesIO()
    Image.new("RGB", (1600, 880), "white").save(unrelated, format="PNG")
    for image in (b"fake", unrelated.getvalue()):
        assert localize_plot(image, "english") == image


@pytest.mark.asyncio
@pytest.mark.parametrize("detailed", [False, True])
async def test_english_distribution_keeps_the_source_plot_and_tick_labels(
    tmp_path, monkeypatch, detailed
):
    runtime = RatingRuntime(ROOT / "vendor/rating_bot")
    seed = ROOT / "snapshots/statistics/5b5402d31e6ee21e_MAS"
    manifest = json.loads((seed / "manifest.json").read_text(encoding="utf-8"))
    song = runtime.catalog.Song("2765", manifest["title"], ("MASTER",))
    settings = runtime.module("config").Settings(offline=True, cache_dir=tmp_path)
    worker = runtime.module("service").ChartService(settings)
    try:
        result = await worker.get_chart(song, "MASTER", seed, detailed=detailed)
    finally:
        await worker.close()
    original = Path(result["image"]).read_bytes()
    assert localize_plot(original, "chinese") == original

    labels = []
    text = ImageDraw.ImageDraw.text

    def capture(self, xy, label, *args, **kwargs):
        labels.append(label)
        return text(self, xy, label, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", capture)
    origin = {"players": manifest["total_players"], "observed_at": "2026-10-04"}
    bot = SimpleNamespace(
        phase1_charts=SimpleNamespace(
            analysis=AsyncMock(return_value=(origin, original))
        ),
        tsaibee_statistics=TsaibeeStatistics(offline=True),
    )
    _, english = await distribution_embeds(
        SimpleNamespace(bot=bot, locale="en-US"),
        SimpleNamespace(id=2765, title=song.title),
        SimpleNamespace(difficulty="MAS"),
        detailed=detailed,
    )
    assert "Rating (BEST average)" in labels and "Observed mean" in labels
    assert sum("(est.)" in label for label in labels) == 4
    assert any("SSS+ dashed" in label for label in labels) == detailed
    data = (0, 0, 1600, 723)
    with Image.open(BytesIO(original)) as source, Image.open(BytesIO(english)) as plot:
        assert source.size == plot.size == (1600, 880)
        assert source.crop(data).tobytes() == plot.crop(data).tobytes()
    assert Path(result["image"]).read_bytes() == original
