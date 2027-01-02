"""Rebuild the chart identity audit from public local catalogs, with no bot or network.

Run from the project root with python -B -m workspace.audit_chart_identity.
Use --write to refresh the JSON and --check to verify it without writing.
"""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from chuni_penguin.services.chart_identity import load_catalog, resolve_seed

ROOT = Path(__file__).resolve().parents[1]
SEEDS = ROOT / "chuni_penguin/database/seeds/songs.json"
HISTORICAL = ROOT / "assets/tsaibee/catalog"
CURRENT = ROOT / "assets/chart_sources"
OUTPUT = ROOT / "docs/evidence/chart-identity.json"
SOURCES = ("lib", "lib_statistics", "rec", "sdvx")
SUFFIX = {"EXP": "exp", "MAS": "mst", "ULT": "ult"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_sources():
    manifest = read_json(CURRENT / "manifest.json")
    paths = sorted((CURRENT / "sdvx").glob("songs*.json"))
    files = [
        CURRENT / "lib" / name for name in ("idx.json", "version.json", "mate.json")
    ]
    files.extend(paths)
    if set(manifest["files"]) != {
        path.relative_to(CURRENT).as_posix() for path in files
    }:
        msg = "Public chart source files differ from the manifest."
        raise ValueError(msg)
    for path in files:
        entry = manifest["files"][path.relative_to(CURRENT).as_posix()]
        if entry["sha256"] != digest(path) or entry["bytes"] != path.stat().st_size:
            msg = f"Changed public chart source {path.name}"
            raise ValueError(msg)
    if read_json(CURRENT / "lib/version.json")["version"] != manifest["version"]:
        msg = "Lib version differs from the manifest."
        raise ValueError(msg)
    tables = {}
    for path in paths:
        rows = read_json(path)
        tables[path.name] = {
            "songs": sum(bool(row["title"]) for row in rows),
            "ignored_blank_ids": [row["id"] for row in rows if not row["title"]],
        }
    return {
        "seed_sha256": digest(SEEDS),
        "historical_lib_version": read_json(HISTORICAL / "version.json")["version"],
        "historical_lib_sha256": digest(HISTORICAL / "idx.json"),
        "current_lib_version": manifest["version"],
        "manifest_sha256": digest(CURRENT / "manifest.json"),
        "verified_files": len(files),
        "sdvx_tables": tables,
    }


def legacy_links(songs, historical):
    """Reconstruct the original cross-reference independently of the live resolver."""
    index = {row["id"]: row for row in historical}
    if len(index) != len(historical):
        msg = "Historical Lib IDs are ambiguous."
        raise ValueError(msg)
    paths = {}
    owners = defaultdict(set)
    rejected = []
    for song in songs:
        row = index.get(str(song["id"]))
        if not row:
            continue
        same_song = (row["title"], row["artist"]) == (song["title"], song["artist"])
        for chart in song["charts"]:
            diff = chart["difficulty"]
            if diff not in SUFFIX or not row.get(diff.lower()):
                continue
            path = row.get(f"{diff.lower()}_chart")
            if not path:
                continue
            match = re.fullmatch(r"([0-9]+)" + SUFFIX[diff], path.rsplit("/", 1)[-1])
            if not match:
                msg = f"Unexpected historical chart path {path}"
                raise ValueError(msg)
            if not same_song:
                local = (chart.get("sdvxin") or {}).get("id")
                if local and song.get("chunirec_id") and local != match[1]:
                    rejected.append(
                        {
                            "song_id": song["id"],
                            "difficulty": diff,
                            "seed_view_id": local,
                            "old_lib_path": path,
                            "seed_title": song["title"],
                            "old_title": row["title"],
                            "seed_artist": song["artist"],
                            "old_artist": row["artist"],
                        }
                    )
                continue
            paths[song["id"], diff] = (path, match[1])
            owners[match[1], diff].add(song["id"])
    return paths, owners, rejected


def source_evidence(match, song, chart):
    result = {"id": match.id, "status": match.status, "reason": match.reason}
    if match.status == "conflict":
        if match.artist is not None and match.artist != song["artist"]:
            result["source_artist"] = match.artist
        if match.notes is not None:
            keys = ("tap", "hold", "slide", "air", "flick")
            result["note_differences"] = {
                key: {"seed": chart.get(key), "source": value}
                for key, value in zip(keys, match.notes, strict=True)
                if chart.get(key) != value
            }
    return result


def audit():
    provenance = verify_sources()
    songs = read_json(SEEDS)
    paths, owners, rejected = legacy_links(songs, read_json(HISTORICAL / "idx.json"))
    catalog = load_catalog(ROOT)
    groups = {
        name: []
        for name in (
            "all",
            "eligible",
            "worlds_end",
            "legacy_active",
            "legacy_conflicts",
            "legacy_union",
        )
    }
    exceptions = []
    unresolved_we = []
    reasons = Counter()
    for song in songs:
        for chart in song["charts"]:
            key, diff = song["id"], chart["difficulty"]
            seed_id = (chart.get("sdvxin") or {}).get("id")
            old_path, old_id = paths.get((key, diff), (None, None))
            others = sorted(owners.get((seed_id, diff), set()) - {key})
            active = (
                song["available"]
                and not song["removed"]
                and chart["available"]
                and diff in SUFFIX
            )
            different = bool(old_id and seed_id and old_id != seed_id)
            conflict = bool(song.get("chunirec_id") and different)
            reason = None
            if active:
                if not seed_id:
                    reason = "missing_local_view"
                elif different:
                    reason = "different_view_id"
                elif others:
                    reason = "shared_view_id"

            resolved = resolve_seed(song, chart, catalog=catalog)
            groups["all"].append(resolved)
            if diff == "WE":
                groups["worlds_end"].append(resolved)
                if not resolved.sdvx.confirmed:
                    unresolved_we.append(
                        {
                            "song_id": key,
                            "title": song["title"],
                            "seed": chart.get("sdvxin"),
                            "artist": song["artist"],
                            "sdvx": source_evidence(resolved.sdvx, song, chart),
                        }
                    )
            if active:
                groups["eligible"].append(resolved)
            if reason:
                groups["legacy_active"].append(resolved)
                reasons[reason] += 1
            if conflict:
                groups["legacy_conflicts"].append(resolved)
            if reason or conflict:
                groups["legacy_union"].append(resolved)
            elif not active or all(
                getattr(resolved, source).confirmed for source in SOURCES
            ):
                continue

            matches = {
                source: source_evidence(getattr(resolved, source), song, chart)
                for source in SOURCES
            }
            exceptions.append(
                {
                    "song_id": key,
                    "difficulty": diff,
                    "title": song["title"],
                    "artist": song["artist"],
                    "eligible": active,
                    "legacy_active_reason": reason,
                    "legacy_conflict": conflict,
                    "seed_view_id": seed_id,
                    "old_lib_path": old_path,
                    "old_lib_other_claimants": others,
                    "current_lib_chart": resolved.lib.chart,
                    **matches,
                }
            )

    counts = {}
    for name, group in groups.items():
        counts[name] = {
            "charts": len(group),
            **{
                source: dict(
                    sorted(
                        Counter(getattr(row, source).status for row in group).items()
                    )
                )
                for source in SOURCES
            },
        }
    return {
        "sources": provenance,
        "songs": len(songs),
        "scope": {
            "eligible": "Available, not removed, available chart, EXP/MAS/ULT.",
            "legacy_active": "Eligible charts with a missing seed view, different historical Lib chart ID or another Lib claimant for the same view and difficulty.",
            "legacy_conflicts": "All charts with a Rec ID and a historical Lib ID/title/artist/difficulty match whose view ID differs from the seed. Ignore folder names.",
            "exceptions": "Legacy union plus eligible charts with any unconfirmed source. Source status covers identity only, not network availability.",
        },
        "counts": counts,
        "legacy_active_reasons": dict(sorted(reasons.items())),
        "rejected_legacy_differences": rejected,
        "unresolved_worlds_end": unresolved_we,
        "exceptions": exceptions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = audit()
    if args.write:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    if args.check and read_json(OUTPUT) != report:
        msg = "Chart identity evidence is stale."
        raise SystemExit(msg)
    print(json.dumps(report["counts"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
