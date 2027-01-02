from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from chuni_penguin.services.tsaibee_statistics import (
    ChartStatistics,
    SongStatistics,
    StatisticsSource,
    TsaibeeStatistics,
)
from chuni_penguin.ui.observed_rates import render_rates


@pytest.fixture
def labels(monkeypatch):
    """Record the visible text while Pillow still renders the actual PNG."""
    original = ImageDraw.ImageDraw.text
    printed = []

    def record(self, xy, text, *args, **kwargs):
        printed.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    return printed


@pytest.mark.asyncio
async def test_focus_shows_observed_rates_from_ss_to_max(labels):
    stats = await TsaibeeStatistics(offline=True).chart(3, "MAS")
    image = render_rates(stats, detailed=False)
    with Image.open(BytesIO(image)) as png:
        assert png.format == "PNG" and png.width >= 320
        png.verify()
    assert labels == [
        "SS",
        "58.3%",
        "SS+",
        "37.4%",
        "SSS",
        "26.4%",
        "SSS+",
        "17.3%",
        "MAX",
        "1.1%",
    ]


@pytest.mark.asyncio
async def test_detail_keeps_s_without_inventing_expert_bands(labels):
    stats = await TsaibeeStatistics(offline=True).chart(3, "EXP")
    render_rates(stats, detailed=True)
    assert labels[:2] == ["S", "92.1%"]
    assert labels[-2:] == ["MAX", "0.4%"]
    assert "BEST30" not in labels


def test_detail_uses_each_groups_sample_and_keeps_empty_groups_blank(labels):
    overall = SongStatistics(5000, 999000, (0, 1, 10, 2500, 4999, 5000))
    bands = (
        SongStatistics(0, 0, (0,) * 6, best30=Decimal("16.0")),
        SongStatistics(300, 999000, (0, 1, 30, 150, 299, 300), best30=Decimal("16.1")),
    )
    stats = ChartStatistics(overall, StatisticsSource({}, "2026-10-30"), bands)
    render_rates(stats, detailed=True)
    assert labels[:4] == ["S", "100.0%", "SS", ">99.9%"]
    assert labels[8:12] == ["SSS+", "<0.1%", "MAX", "0.0%"]
    assert labels[labels.index("16.0") :] == [
        "16.0",
        "16.1",
        "300",
        "100%",
        ">99%",
        "50%",
        "10%",
        "<1%",
        "0%",
    ]
