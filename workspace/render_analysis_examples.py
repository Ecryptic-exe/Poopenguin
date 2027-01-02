"""Rebuild sample plots from the real analysis path without starting Discord."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

from chuni_penguin.services.chart_analysis import analyze_chart
from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from chuni_penguin.ui.analysis_plot import render_analysis
from workspace.audit_analysis import make_chart

PREVIEW = Path(__file__).resolve().parents[1] / "preview"
JOBS = (
    (2888, "MAS", "mixed", "auto", False, "chinese", "analysis-2888-mixed.png"),
    (2888, "MAS", "mixed", "curves", True, "english", "analysis-2888-full-en.png"),
    (2765, "MAS", "mixed", "rates", True, "chinese", "analysis-2765-rates.png"),
    (887, "ULT", "lib", "auto", False, "chinese", "analysis-887-lib.png"),
    (90, "MAS", "rec", "auto", False, "english", "analysis-90-rec.png"),
)


async def render(write: bool):
    bot = SimpleNamespace(tsaibee_statistics=TsaibeeStatistics(offline=True))
    catalog = load_catalog()
    for song_id, diff, source, kind, detailed, language, name in JOBS:
        chart = make_chart(*catalog.songs[song_id, diff])
        result = await analyze_chart(bot, chart, mode=source)
        if result.unavailable or not result.parts:
            raise ValueError((song_id, diff, result.unavailable))
        png = await asyncio.to_thread(
            render_analysis, result, language=language, detailed=detailed, kind=kind
        )
        if not png:
            raise ValueError(f"Expected a plot for {name}")
        path = PREVIEW / name
        if write:
            path.write_bytes(png)
        elif path.read_bytes() != png:
            raise ValueError(f"Different pixels or PNG encoding in {name}")
        print(name, len(png))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    asyncio.run(render(parser.parse_args().write))
