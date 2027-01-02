"""Offline coverage for the two public statistics archives.

Run python -B -X utf8 -m workspace.audit_analysis to verify the report.
Pass --write to refresh it after a reviewed change of data or method.
"""

import argparse
import asyncio
import json
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from chuni_penguin.services.analysis_data import (
    GRADES,
    AnalysisUnavailable,
    ChartSample,
)
from chuni_penguin.services.analysis_lib import load_lib
from chuni_penguin.services.analysis_rec import load_rec
from chuni_penguin.services.chart_identity import load_catalog, resolve_seed
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from vendor.rating_bot.engine.analyze_chunirec_numeric import selected_from_embedded

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/evidence/analysis-coverage.json"
LIB = ROOT / "assets/tsaibee"
REC = ROOT / "snapshots/statistics"
MINIMA = (50, 100, 200)
EXAMPLES = (
    (2888, "MAS"),
    (2966, "MAS"),
    (2966, "EXP"),
    (2880, "EXP"),
    (2765, "MAS"),
    (2765, "EXP"),
)


def consecutive(classes: set[int]) -> bool:
    """Three consecutive Rating tenths span 0.2 between bucket centres."""
    return any(cls + 1 in classes and cls + 2 in classes for cls in classes)


def candidate_classes(sample: ChartSample, constant, minimum: int) -> set[int]:
    """Preconditions only. No mean feasibility, focus, or numerical fit is implied."""
    if sample.model_blocked or constant is None or not 5 < constant < 20:
        return set()
    return {
        row.cls
        for row in sample.bands
        if row.players >= minimum and row.average is not None and row.counts is not None
    }


def focus_classes(classes, constant):
    if constant is None:
        return set()
    lower = Decimal(str(constant)) + Decimal("1.00")
    upper = Decimal(str(constant)) + Decimal("2.15")
    return {cls for cls in classes if lower <= Decimal(cls) / 10 <= upper}


def rank_excess(sample, field="exclusive"):
    """Only a positive excess is evidence. Groups need not cover all players."""
    totals = getattr(sample.overall, field)
    if totals is None:
        return {}
    rows = [getattr(band, field) for band in sample.bands if band.counts is not None]
    result = {}
    for i, grade in enumerate(GRADES):
        count = sum(row[i] for row in rows)
        if count > totals[i]:
            result[grade] = {
                "groups": count,
                "overall": totals[i],
                "excess": count - totals[i],
            }
    return result


def field_counts(rows):
    return {
        field: sum(getattr(row, field) is not None for row in rows)
        for field in ("players", "average", "counts", "aj", "fc")
    }


def ratio(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def summarize(samples, constants):
    overall = [s.overall for s in samples.values()]
    grouped = [s for s in samples.values() if s.bands]
    groups = [b for s in grouped for b in s.bands]
    thresholds = {}
    focused = {}
    for minimum in MINIMA:
        eligible = {
            key
            for key, sample in samples.items()
            if consecutive(candidate_classes(sample, constants[key], minimum))
        }
        passing = len(eligible)
        focus = {
            key
            for key in eligible
            if consecutive(
                focus_classes(
                    candidate_classes(samples[key], constants[key], minimum),
                    constants[key],
                )
            )
        }
        focused[str(minimum)] = {
            "players_and_mean": sum(
                consecutive(
                    focus_classes(
                        {
                            g.cls
                            for g in sample.bands
                            if g.players >= minimum and g.average is not None
                        },
                        constants[key],
                    )
                )
                for key, sample in samples.items()
            ),
            "candidate_charts": len(focus),
            "candidate_by_difficulty": dict(Counter(k[1] for k in focus)),
            "fraction_of_observed": ratio(len(focus), len(samples)),
            "fraction_of_grouped": ratio(len(focus), len(grouped)),
        }
        thresholds[str(minimum)] = {
            "players_only": sum(
                consecutive({b.cls for b in s.bands if b.players >= minimum})
                for s in grouped
            ),
            "candidate_charts": passing,
            "candidate_by_difficulty": dict(Counter(k[1] for k in eligible)),
            "candidate_constant_disagreements": sum(
                samples[k].constant is not None and samples[k].constant != constants[k]
                for k in eligible
            ),
            "fraction_of_observed": ratio(passing, len(samples)),
            "fraction_of_grouped": ratio(passing, len(grouped)),
        }
    return {
        "observed": len(samples),
        "by_difficulty": dict(Counter(s.difficulty for s in samples.values())),
        "observed_dates": sorted({s.observed_at[:10] for s in samples.values()}),
        "overall_fields": field_counts(overall),
        "grouped": len(grouped),
        "grouped_by_difficulty": dict(Counter(s.difficulty for s in grouped)),
        "band_rows": len(groups),
        "band_fields": field_counts(groups),
        "blocked_by_source": sum(s.model_blocked for s in samples.values()),
        "issue_charts": dict(
            Counter(
                reason
                for s in samples.values()
                for reason in {i.split(":")[0] for i in s.issues}
            )
        ),
        "source_constants_verified": sum(s.constant_verified for s in samples.values()),
        "constant_disagreements": sum(
            s.constant is not None
            and constants[k] is not None
            and s.constant != constants[k]
            for k, s in samples.items()
        ),
        "precheck": thresholds,
        "focus_precheck": focused,
    }


def intersection(lib, rec, constants):
    common = lib.keys() & rec.keys()
    overlap = {
        key: {b.cls for b in lib[key].bands} & {b.cls for b in rec[key].bands}
        for key in common
    }
    thresholds = {}
    for minimum in MINIMA:
        both = same = focused = 0
        for key in common:
            left = candidate_classes(lib[key], constants[key], minimum)
            right = candidate_classes(rec[key], constants[key], minimum)
            both += consecutive(left) and consecutive(right)
            same += consecutive(left & right)
            focused += consecutive(focus_classes(left & right, constants[key]))
        thresholds[str(minimum)] = {
            "both_sites": both,
            "same_classes": same,
            "same_focus_classes": focused,
        }
    return {
        "observed_union": len(lib.keys() | rec.keys()),
        "observed_both": len(common),
        "lib_only": len(lib.keys() - common),
        "rec_only": len(rec.keys() - common),
        "with_common_groups": sum(bool(groups) for groups in overlap.values()),
        "common_group_pairs": sum(map(len, overlap.values())),
        "precheck": thresholds,
    }


def inventory(service):
    overall = service._saved("lib-stat-song").rows
    grouped = service._saved("lib-stat-songr").rows
    lib = {(song_id, diff) for diff, song_id in overall}
    lib_groups = {(song_id, diff) for diff, song_id in grouped}
    if not lib_groups <= lib:
        msg = "Orphaned historical Lib band table"
        raise ValueError(msg)
    index = json.loads((REC / "index.json").read_text(encoding="utf-8"))
    indexed = {(row["song_id"], row["difficulty"]) for row in index}
    codes = {"B": "BAS", "A": "ADV", "E": "EXP", "M": "MAS", "U": "ULT"}
    rec = {}
    for row in index:
        path = (REC / row["folder"] / "embedded_stats.txt").resolve()
        if not path.is_relative_to(REC):
            msg = "Unexpected Rec folder"
            raise ValueError(msg)
        # Only enumerate keys here. All observation fields come from load_rec.
        for code, block in selected_from_embedded(
            path.read_text(encoding="utf-8")
        ).items():
            key = row["song_id"], codes[code]
            if rec.setdefault(key, block) != block:
                msg = f"Inconsistent duplicate Rec observation {key}"
                raise ValueError(msg)
    if len(indexed) != len(index) or not indexed <= rec.keys():
        msg = "Rec index and snapshot contents disagree"
        raise ValueError(msg)
    return lib, lib_groups, set(rec), indexed


def make_chart(song, row):
    view = row["sdvxin"]
    return SimpleNamespace(
        song_id=song["id"],
        song=SimpleNamespace(**song),
        sdvxin_chart_view=SimpleNamespace(**view) if view else None,
        **row,
    )


def sample_detail(sample, constant):
    return {
        "id": sample.native_id,
        "date": sample.observed_at,
        "players": sample.overall.players,
        "average": sample.overall.average,
        "counts": list(sample.overall.counts) if sample.overall.counts else None,
        "aj": sample.overall.aj,
        "fc": sample.overall.fc,
        "groups": len(sample.bands),
        "complete_groups": sum(
            g.counts is not None and g.average is not None for g in sample.bands
        ),
        "source_constant": sample.constant,
        "constant_verified": sample.constant_verified,
        "issues": list(sample.issues),
        "model_blocked": sample.model_blocked,
        "players_only_minima": [
            n
            for n in MINIMA
            if consecutive({g.cls for g in sample.bands if g.players >= n})
        ],
        "focus_precheck_minima": [
            n
            for n in MINIMA
            if consecutive(
                focus_classes(candidate_classes(sample, constant, n), constant)
            )
        ],
        "precheck_minima": [
            n for n in MINIMA if consecutive(candidate_classes(sample, constant, n))
        ],
    }


def model_detail(model):
    if model.reason == "model_unavailable":
        msg = "A representative model did not run."
        raise ValueError(msg)
    centre = next((g for g in model.signals.get("groups", ()) if g["cls"] == 170), None)
    p50 = centre["eating_central"]["estimate"] if centre else None
    point = next((p for p in model.points if p.cls == 170), None)
    return {
        "minimum": model.minimum,
        "reason": model.reason,
        "domain": list(model.domain) if model.domain is not None else None,
        "points": len(model.points),
        "population_band_scores_at_17": {
            k: round(v, 3) for k, v in point.estimates.items()
        }
        if point
        else None,
        "p50_advantage_at_17": round(p50, 6) if p50 is not None else None,
        "signals": {
            key: {
                "status": model.signals[key]["status"],
                "intervals": [
                    [row["rating_min"], row["rating_max"]]
                    for row in model.signals[key]["intervals"]
                ],
            }
            for key in (
                "eating_central",
                "eating_familiar",
                "personal_spread",
                "relative_specialization",
            )
            if key in model.signals
        },
    }


async def audit():
    from chuni_penguin.services.chart_analysis import analyze_chart

    catalog = load_catalog(ROOT)
    service = TsaibeeStatistics(offline=True, fallback=LIB)
    lib_keys, lib_groups, rec_keys, indexed = inventory(service)
    sites = {"lib": {}, "rec": {}}
    constants = {}
    rejected = []
    additional = []
    discrepancies = []
    for key in sorted(lib_keys | rec_keys):
        song, row = catalog.songs[key]
        constants[key] = row["const"]
        chart = make_chart(song, row)
        identity = resolve_seed(song, row, catalog=catalog)
        for provider, keys, match in (
            ("lib", lib_keys, identity.lib_statistics),
            ("rec", rec_keys, identity.rec),
        ):
            if key not in keys:
                continue
            try:
                sample = (
                    await load_lib(service, chart, identity)
                    if provider == "lib"
                    else load_rec(chart, identity, root=ROOT)
                )
            except AnalysisUnavailable as exc:
                rejected.append(
                    {
                        "song_id": key[0],
                        "difficulty": key[1],
                        "provider": provider,
                        "identity": match.reason,
                        "reason": str(exc),
                    }
                )
                continue
            if (
                not match.confirmed
                or not sample.archived
                or (
                    sample.song_id,
                    sample.difficulty,
                    sample.provider,
                    sample.native_id,
                )
                != (*key, provider, match.id)
            ):
                msg = f"Wrong source or identity for {key} {provider}"
                raise ValueError(msg)
            sites[provider][key] = sample
            excess = rank_excess(sample)
            if excess:
                entry = {
                    "provider": provider,
                    "song_id": key[0],
                    "difficulty": key[1],
                    "title": song["title"],
                    "exclusive": excess,
                    "cumulative": rank_excess(sample, "counts"),
                    "missing_population": any(
                        i.startswith("missing_byr") for i in sample.issues
                    ),
                    "model_blocked": sample.model_blocked,
                }
                if provider == "rec":
                    folder = f"{sample.native_id}_{key[1] if key in indexed else 'MAS'}"
                    entry["evidence"] = (
                        (REC / folder / "embedded_stats.txt")
                        .relative_to(ROOT)
                        .as_posix()
                    )
                discrepancies.append(entry)
            if provider == "rec" and key not in indexed:
                additional.append(
                    {
                        "song_id": key[0],
                        "difficulty": key[1],
                        "title": song["title"],
                        "local_constant": chart.const,
                        **sample_detail(sample, chart.const),
                    }
                )

    examples = []
    bot = SimpleNamespace(tsaibee_statistics=service)
    for key in EXAMPLES:
        chart = make_chart(*catalog.songs[key])
        result = await analyze_chart(bot, chart, mode="mixed")
        if result.unavailable or [part.sample for part in result.parts] != [
            site[key] for site in sites.values()
        ]:
            msg = f"Representative mixed result did not preserve its observations for {key}"
            raise ValueError(msg)
        examples.append(
            {
                "song_id": key[0],
                "difficulty": key[1],
                "title": chart.song.title,
                "local_constant": chart.const,
                "paired_classes": [p.cls for p in result.paired],
                "reference_classes": [p.cls for p in result.paired if p.reference],
                **{
                    part.sample.provider: {
                        **sample_detail(part.sample, chart.const),
                        "model": model_detail(part.model),
                    }
                    for part in result.parts
                },
            }
        )

    files = (
        "chuni_penguin/database/seeds/songs.json",
        "assets/chart_sources/historical.json",
        "assets/tsaibee/statistics.json",
        "snapshots/statistics/index.json",
    )
    return {
        "inputs": {
            name: sha256((ROOT / name).read_bytes()).hexdigest() for name in files
        },
        "scope": {
            "observations": "One chart per local song and difficulty after source-specific identity checks. Counts are cumulative MAX, SSS+, SSS, SS+, SS, S. FC includes AJ.",
            "classes": "Rating times ten. A run needs at least three consecutive classes spanning at least 0.2.",
            "precheck": "players_only tests only the group size. Candidates also need counts, means, no source block and a supported local constant. Source constant discrepancies remain separate. Neither count proves a numerical fit or sustained signal.",
            "focus_precheck": "Rating bucket centres in [local constant + 1.00, local constant + 2.15]. players_and_mean counts three adjacent buckets with the required population and a published mean. Candidates additionally apply the full precheck.",
            "rank_discrepancies": "Compare each exclusive grade separately. A cumulative check alone can hide a grade excess. Source totals are preserved.",
            "models": "Only the listed examples use the numerical model. P5 to P70 estimate population-band means. No player populations are combined.",
        },
        "historical_lib_version": catalog.lib_statistics.version,
        "local_charts": len(catalog.songs),
        "raw": {
            "lib": len(lib_keys),
            "lib_grouped": len(lib_groups),
            "rec_indexed": len(indexed),
            "rec_distinct": len(rec_keys),
            "rec_additional": len(rec_keys - indexed),
        },
        "lib": summarize(sites["lib"], constants),
        "rec": summarize(sites["rec"], constants),
        "rec_additional": summarize(
            {k: s for k, s in sites["rec"].items() if k not in indexed}, constants
        ),
        "intersection": intersection(sites["lib"], sites["rec"], constants),
        "unavailable": rejected,
        "rank_discrepancies": discrepancies,
        "additional_rec": additional,
        "examples": examples,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write", action="store_true")
    group.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(audit())
    if args.write:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(
            json.dumps(
                report, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
    elif (
        not OUTPUT.exists() or json.loads(OUTPUT.read_text(encoding="utf-8")) != report
    ):
        msg = "Analysis coverage differs from the saved report."
        raise SystemExit(msg)
    print("Wrote" if args.write else "Verified", OUTPUT.relative_to(ROOT))
    print("Minimum players per group", *MINIMA)
    for name in ("lib", "rec", "rec_additional"):
        data = report[name]
        print(name, "observed", data["observed"], "grouped", data["grouped"])
        for field in ("precheck", "focus_precheck"):
            print(
                "  ", field, *(data[field][str(n)]["candidate_charts"] for n in MINIMA)
            )
    print("Charts with inconsistent rank totals", len(report["rank_discrepancies"]))
    print("Mixed model examples", len(report["examples"]))


if __name__ == "__main__":
    main()
