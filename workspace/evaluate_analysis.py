"""Measure numerical coverage at the shipping threshold, using only local data."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path

from chuni_penguin.services.analysis_data import MIN_PLAYERS, AnalysisUnavailable
from chuni_penguin.services.analysis_engine import analyze
from chuni_penguin.services.analysis_lib import load_lib
from chuni_penguin.services.analysis_rec import load_rec
from chuni_penguin.services.chart_identity import load_catalog, resolve_seed
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from workspace.audit_analysis import inventory, make_chart

OUTPUT = Path(__file__).resolve().parents[1] / "docs/evidence/model-coverage.json"


async def measure():
    """Count real fits, never treating unavailable or discontinuous data as negative evidence."""
    library = TsaibeeStatistics(offline=True)
    _, groups, rec, _ = inventory(library)
    catalog = load_catalog()
    report = {
        "minimum_per_group": MIN_PLAYERS,
        "scope": "Archived charts with at least one published rating bucket, no interpolation.",
    }
    for site, keys in (("lib", groups), ("rec", rec)):
        totals = Counter()
        reasons = Counter()
        examples = {}
        rejected = []
        for song_id, difficulty in sorted(keys):
            song, row = catalog.songs[song_id, difficulty]
            chart = make_chart(song, row)
            identity = resolve_seed(song, row, catalog=catalog)
            try:
                sample = (
                    await load_lib(library, chart, identity)
                    if site == "lib"
                    else load_rec(chart, identity)
                )
            except AnalysisUnavailable as exc:
                rejected.append([song_id, difficulty, exc.args[0]])
                continue
            model = analyze(sample, row["const"])
            totals["accepted_rows"] += 1
            totals["with_points"] += bool(model.points)
            totals["groups_fitted"] += len(model.points)
            totals["with_two_or_more_points"] += len(model.points) >= 2
            reasons[model.reason or "valid"] += 1
            if model.reason is not None:
                continue
            for metric in (
                "eating_central",
                "eating_familiar",
                "personal_spread",
                "relative_specialization",
            ):
                signal = model.signals[metric]
                if signal.get("intervals"):
                    totals[metric] += 1
                    examples.setdefault(metric, [song_id, difficulty, song["title"]])
        report[site] = {
            "counts": dict(totals),
            "model_status": dict(reasons),
            "unavailable": rejected,
            "examples": examples,
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = asyncio.run(measure())
    if args.write:
        OUTPUT.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    elif result != json.loads(OUTPUT.read_text(encoding="utf-8")):
        raise SystemExit("Model coverage has changed. Review before updating.")
    print(json.dumps(result, ensure_ascii=False, indent=2))
