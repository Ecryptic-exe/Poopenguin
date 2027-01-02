"""Revalidate the bundled public catalogs and aggregate inputs, without network or a bot."""

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vendor.rating_bot.engine import analyze_chunirec_numeric as core  # noqa: E402


def distinct_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Repeated field or ambiguous title in a source file")
    return data


def read(path):
    return json.loads(
        path.read_text(encoding="utf-8-sig"), object_pairs_hook=distinct_keys
    )


def check_file(root, name, digest, size=None):
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"Missing public file: {name}")
    raw = path.read_bytes()
    if (size is not None and size != len(raw)) or hashlib.sha256(
        raw
    ).hexdigest() != digest:
        raise ValueError(f"Public file changed: {name}")


def audit(root=ROOT):
    public = root / "assets/chart_sources"
    manifest = read(public / "manifest.json")
    if manifest["schema_version"] != 1:
        raise ValueError("Unknown public catalog schema")
    lib_site = "https://chuni.tsaibee.org/data/"
    urls = {
        "lib/idx.json": lib_site + "idx.json",
        "lib/version.json": lib_site + "version.json",
        "lib/mate.json": lib_site + "song-const/mate.json",
    }
    for name, ref in manifest["files"].items():
        url = urls.get(name)
        if name.startswith("sdvx/"):
            url = "https://sdvx.in/chunithm/_/json/" + name[5:]
        if not url or url != ref["url"]:
            raise ValueError(f"Unexpected catalog source: {name}")
        check_file(public, name, ref["sha256"], ref["bytes"])
        read(public / name)
    lib = public / "lib"
    if read(lib / "version.json")["version"] != manifest["version"]:
        raise ValueError("Inconsistent Lib catalog version")
    new = read(lib / "idx.json")
    if len({row["id"] for row in new}) != len(new):
        raise ValueError("Duplicate current Lib song ID")
    folders = {row["chart"][:2] for row in new}
    required = {"lib/idx.json", "lib/version.json", "lib/mate.json"}
    required.update(f"sdvx/songs{v}.json" for v in folders)
    required.update(
        f"sdvx/songs_{v}.json" for v in ("del", "we", "wedel", "wecourse", "weuso")
    )
    changed = required ^ manifest["files"].keys()
    if changed:
        raise ValueError(f"Unexpected public catalog files: {sorted(changed)}")
    history = root / "assets/tsaibee"
    old = read(public / "historical.json")
    if set(old["files"]) != {"version.json", "idx.json", "mate.json"}:
        raise ValueError("Incomplete historical catalog")
    for name, ref in old["files"].items():
        check_file(history / "catalog", name, ref["sha256"], ref["bytes"])
        read(history / "catalog" / name)
    if old["version"] != read(history / "catalog/version.json")["version"]:
        raise ValueError("Inconsistent historical Lib catalog version")
    for name, digest in read(history / "statistics.json")["hashes"].items():
        check_file(history, name, digest)
    legacy = {row["id"] for row in read(history / "catalog/idx.json")}
    current = {row["id"] for row in new}
    base = root / "snapshots/statistics"
    index = read(base / "index.json")
    seen = set()
    embedded = {}
    codes = {"B": "BAS", "A": "ADV", "E": "EXP", "M": "MAS", "U": "ULT"}
    for entry in index:
        path = (base / entry["folder"]).resolve()
        if not path.is_relative_to(base):
            raise ValueError("Unexpected statistics folder")
        for name, digest in entry["hashes"].items():
            check_file(path, name, digest)
        info, _, _, hashes = core.load_input(path)
        key = (entry["song_id"], entry["difficulty"])
        if (
            key in seen
            or info["chart"]["difficulty_code"] != key[1]
            or info["source_url"].split("/")[-1] != entry["chunirec_id"]
            or hashes != entry["hashes"]
        ):
            raise ValueError(f"Inconsistent Rec index: {key}")
        seen.add(key)
        blocks = core.selected_from_embedded(
            (path / "embedded_stats.txt").read_text(encoding="utf-8")
        )
        for code, block in blocks.items():
            chart = key[0], codes[code]
            if embedded.setdefault(chart, block) != block:
                raise ValueError(f"Different content for repeated Rec chart: {chart}")
    return {
        "catalog": manifest["version"],
        "catalog_files": len(manifest["files"]),
        "lib_historical_catalog": old["version"],
        "lib_historical_files": len(old["files"]),
        "lib_old": len(legacy),
        "lib_new": len(current),
        "lib_added": len(current - legacy),
        "lib_historical_only": len(legacy - current),
        "lib_statistics": len(read(history / "statistics.json")["hashes"]),
        "rec_indexed": len(seen),
        "rec_files": sum(len(row["hashes"]) for row in index),
        "rec_unique_aggregates": len(embedded),
        "rec_unindexed": dict(
            sorted(Counter(d for _, d in embedded.keys() - seen).items())
        ),
    }


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
