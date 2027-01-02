"""Inspect both the PNG geometry and actual visible labels of the player plots."""

from io import BytesIO

import pytest
from PIL import Image, ImageColor, ImageDraw

from chuni_penguin.services.analysis_data import (
    BANDS,
    AnalysisResult,
    ChartSample,
    Comparison,
    Model,
    ModelPoint,
    Sample,
    SourceAnalysis,
)
from chuni_penguin.ui import analysis_plot as plot


def source(provider, classes=()):
    counts = (
        (0, 1, 7500, 9150, 9999, 10000)
        if provider == "lib"
        else (1, 70, 970, 1250, 1870, 2180)
    )
    total = Sample(10000 if provider == "lib" else 2200, 999987, counts, 10, 42)
    sample = ChartSample(provider, 120, "MAS", "x", "2026-10-30", total)
    return SourceAnalysis(
        sample,
        Model(
            tuple(
                ModelPoint(
                    cls,
                    120,
                    1003000,
                    {band: 1007000 - 2000 * i for i, band in enumerate(BANDS)},
                )
                for cls in classes
            )
        ),
    )


@pytest.fixture
def labels(monkeypatch):
    original = ImageDraw.ImageDraw.text
    visible = []

    def capture(self, xy, text, *args, **kw):
        visible.append(text)
        font = kw["font"]
        x0, y0, x1, y1 = self.textbbox(xy, text, font=font, anchor=kw["anchor"])
        assert 0 <= x0 < x1 <= self._image.width
        assert 0 <= y0 < y1 <= self._image.height
        return original(self, xy, text, *args, **kw)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", capture)
    return visible


def test_no_model_falls_back_to_independent_rate_bars(labels):
    result = AnalysisResult(120, "MAS", "mixed", (source("lib"), source("rec")))
    blob = plot.render_analysis(result, language="english")
    with Image.open(BytesIO(blob)) as img:
        assert img.format == "PNG" and img.width == 1120
    assert {"Chunilib", "Chunirec", "75.0%", "44.1%", "<0.1%", ">99.9%"} <= set(labels)
    assert not {"S", "P5", "P50"}.intersection(labels)
    assert plot.render_analysis(result, kind="curves") is None
    assert plot.render_analysis(result, detailed=True)
    assert {"S", "AJ", "FC", "實際達成率"} <= set(labels)


@pytest.mark.parametrize("language", ["chinese", "english"])
def test_detail_uses_all_population_bands_without_adding_sample_sizes(labels, language):
    a, b = source("lib", (167, 168, 169)), source("rec", (167, 168, 169))
    result = AnalysisResult(
        120,
        "MAS",
        "mixed",
        (a, b),
        paired=(Comparison(168, reference={"P50": 1001000}),),
    )
    assert plot.render_analysis(result, language=language)
    assert ("綜合 P50" if language == "chinese" else "P50 guide") in labels
    labels.clear()
    blob = plot.render_analysis(result, detailed=True, language=language)
    assert all(labels.count(band) == 2 for band in BANDS)
    assert {"Chunilib", "Chunirec"} <= set(labels)
    assert "12,200" not in labels
    with Image.open(BytesIO(blob)) as img:
        assert img.height > img.width
    labels.clear()
    assert plot.render_analysis(
        AnalysisResult(120, "MAS", "rec", (b,)), language=language
    )
    assert "Chunirec" in labels and "Chunilib" not in labels


def test_no_interpolation_over_a_missing_class_or_fabricated_plot_for_no_source():
    result = AnalysisResult(120, "MAS", "lib", (source("lib", (165, 167)),))
    with Image.open(BytesIO(plot.render_analysis(result))) as img:
        center = (plot._LEFT + plot._RIGHT) // 2
        middle = img.crop((center - 5, 130, center + 5, 530))
        colors = {rgb for _, rgb in middle.getcolors(middle.width * middle.height)}
        for color in plot._COLORS.values():
            assert ImageColor.getrgb(color) not in colors
    assert plot.render_analysis(AnalysisResult(120, "MAS", "rec")) is None
    with pytest.raises(ValueError):
        plot.render_analysis(result, kind="unknown")
