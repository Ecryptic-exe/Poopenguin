"""Export actual, offline SongDetailsView payloads for a browser without Discord."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from chuni_penguin.config import Config, use_config

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "preview/analysis.html"
TEMPLATE = Path(__file__).with_name("analysis_preview.html")
EXAMPLES = (
    (2888, "MAS"),
    (2765, "MAS"),
    (887, "ULT"),
    (3, "EXP"),
    (2966, "EXP"),
    (2880, "EXP"),
    (50, "MAS"),
)


def make_song(catalog, song_id):
    from chuni_penguin.database import Chart, SdvxinChartView, Song

    seed, _ = catalog.songs[song_id, "MAS"]
    song = Song(
        **{
            key: value
            for key, value in seed.items()
            if key not in ("aliases", "charts", "jackets")
        }
    )
    charts = []
    for row in seed["charts"]:
        chart = Chart(
            **{k: v for k, v in row.items() if k != "sdvxin"}, song_id=song_id
        )
        if row.get("sdvxin"):
            chart.sdvxin_chart_view = SdvxinChartView(
                **row["sdvxin"], song_id=song_id, difficulty=chart.difficulty
            )
        charts.append(chart)
    song.charts = charts
    return song


def context(bot, language):
    user = SimpleNamespace(id=11, display_name="Reader")
    return SimpleNamespace(
        bot=bot,
        author=user,
        user=user,
        guild=None,
        _song_mode="browse",
        interaction=SimpleNamespace(
            locale="zh-TW" if language == "zh" else "en-US", user=user
        ),
        command=SimpleNamespace(qualified_name="rating_chart"),
        user_config=SimpleNamespace(synthesis_alt_jacket=None),
    )


def capture(view, rendered, family, frames, assets):
    for page in range(len(rendered.pages)):
        frame = replace(rendered, state=replace(rendered.state, page=page))
        payload = view._kwargs(frame, editing=True)
        files = payload.pop("attachments", [])
        asset = None
        for file in files:
            try:
                image = file.fp.getvalue()
                asset = assets.setdefault(image, len(assets))
            finally:
                file.close()
        embeds = [e.to_dict() for e in payload["embeds"]]
        for embed in embeds:
            # No remote artwork or links, including underlying site URLs.
            for key in ("thumbnail", "url"):
                embed.pop(key, None)
            if "author" in embed:
                embed["author"] = {"name": embed["author"]["name"]}
            if "footer" in embed:
                embed["footer"] = {"text": embed["footer"]["text"]}
        rows = []
        for row in view.to_components():
            controls = []
            for item in row["components"]:
                cid = item.get("custom_id", "")
                if re.fullmatch("[0-9a-f]{32}", cid):
                    cid = ""
                controls.append(
                    {
                        "id": cid,
                        "text": item.get("label") or item.get("placeholder", ""),
                        "disabled": item.get("disabled", False),
                        "style": item.get("style"),
                        "options": [
                            [o["value"], o["label"], o.get("default", False)]
                            for o in item.get("options", [])
                        ],
                    }
                )
            rows.append(controls)
        frames[f"{family}/{page}"] = dict(embeds=embeds, rows=rows, asset=asset)


async def build(*, examples=EXAMPLES):
    from chuni_penguin.services.chart_analysis import analyze_chart
    from chuni_penguin.services.chart_identity import load_catalog
    from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
    from chuni_penguin.ui.song_details import SongDetailsState, SongDetailsView

    bot = SimpleNamespace(tsaibee_statistics=TsaibeeStatistics(offline=True))
    catalog = load_catalog()
    frames, assets = {}, {}
    titles = []
    for sid, initial in examples:
        song = make_song(catalog, sid)
        titles.append([sid, song.title, initial])

        async def charts(selected):
            return selected.charts

        for chart in song.charts:
            diff = chart.difficulty
            if diff == "WE":
                continue
            for mode in ("mixed", "lib", "rec"):
                result = await analyze_chart(bot, chart, mode=mode)
                for language in ("zh", "en"):
                    ctx = context(bot, language)
                    view = SongDetailsView(
                        ctx,
                        [song],
                        analysis_source=mode,
                        difficulty=diff,
                        initial_tab="rating",
                    )
                    view.data.charts = charts
                    view.search_query = f"id:{sid}"
                    view._analysis_result = result
                    try:
                        key = f"{language}/{sid}/{diff}/{mode}"
                        if mode == "mixed":
                            info = await view.render(
                                SongDetailsState(tab="overview", difficulty=diff)
                            )
                            capture(
                                view,
                                info,
                                f"{language}/{sid}/{diff}/song/summary/0",
                                frames,
                                assets,
                            )
                        base = SongDetailsState(
                            tab="rating", difficulty=diff, analysis_source=mode
                        )
                        summary = await view.render(base)
                        capture(view, summary, key + "/summary/0", frames, assets)
                        for section in summary.sections:
                            for full in (0, 1):
                                if not full and section == "summary":
                                    continue
                                if full and section not in ("summary", "rates"):
                                    continue
                                if full and section == "summary" and not summary.image:
                                    continue
                                state = replace(
                                    base,
                                    analysis_section=section,
                                    tab="rating_model" if full else "rating",
                                )
                                rendered = await view.render(state)
                                capture(
                                    view,
                                    rendered,
                                    f"{key}/{section}/{full}",
                                    frames,
                                    assets,
                                )
                    finally:
                        await view.deactivate()
    return {
        "songs": titles,
        "frames": frames,
        "images": [base64.b64encode(blob).decode("ascii") for blob in assets],
    }


def export(data):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    return TEMPLATE.read_text(encoding="utf-8").replace("/* SAMPLES */", raw)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    with use_config(Config.from_mapping({})):
        data = asyncio.run(build())
    result = export(data)
    if parser.parse_args().write:
        OUTPUT.write_text(result, encoding="utf-8", newline="\n")
    elif result != OUTPUT.read_text(encoding="utf-8"):
        raise SystemExit("Rebuild the mobile analysis preview with the same runtime.")
    print(len(data["frames"]), "offline states,", len(data["images"]), "unique charts")
