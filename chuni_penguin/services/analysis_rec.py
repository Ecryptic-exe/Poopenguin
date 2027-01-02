"""Read the approved Rec archive as data. Never run the page's JavaScript."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from itertools import accumulate
from pathlib import Path
from urllib.parse import unquote_plus

from .analysis_data import AnalysisUnavailable, ChartSample, Sample
from .chart_identity import ROOT, ChartIdentity

# Trust the reviewed index, not a replacement index packaged with changed data.
_INDEX_HASH = "9338d0afa43f8b25530ff616da33b3b34df606f1c265cfe7c2de15fe11800c86"
_CODES = {"B": "BAS", "A": "ADV", "E": "EXP", "M": "MAS"}
_INVALID = "invalid"
_MISSING = "missing"
_CONFLICT = "conflict"
_RANKS = ("max", "sssp", "sss", "ssp", "ss", "s")
_CONSTANT = re.compile(
    r'<span class="(BAS|ADV|EXP|MAS)">\1</span></div>\s*'
    r"<div [^>]+>[^<]*</div>\s*<div [^>]+>\s*"
    r'<span class="([^"]*)"><span>([\d.]+)</span></span>'
)


def _validate_counts(values):
    if any(type(n) is not int or n < 0 for n in values):
        raise AnalysisUnavailable(_INVALID)


def parse_sample(row, *, cls=None, average=None) -> Sample:
    """Rec publishes exclusive grades and a separate FC-only lamp bucket."""
    try:
        rank = row.get("rank")
        counts = None
        if rank is not None:
            values = [rank[key] for key in _RANKS]
            _validate_counts(values)
            counts = tuple(accumulate(values))
        lamps = row.get("lamp", {})
        aj, fc = lamps.get("aj"), lamps.get("fc")
        _validate_counts(n for n in (aj, fc) if n is not None)
        inclusive = aj + fc if aj is not None and fc is not None else None
        return Sample(row["players"], average, counts, aj, inclusive, cls)
    except (AttributeError, KeyError, ValueError, TypeError) as exc:
        raise AnalysisUnavailable(_INVALID) from exc


def _groups(raw):
    # The two series have different domains. In particular, some rows below
    # 15.00 have a histogram only. A null score is not a zero score.
    averages = {}
    for label, value in raw.get("avg_score") or ():
        if not re.fullmatch(r"\d{1,2}\.\d0", label):
            raise AnalysisUnavailable(_INVALID)
        cls = int(label.replace(".", "")) // 10
        if cls in averages:
            raise AnalysisUnavailable(_CONFLICT)
        if value is not None and (
            type(value) is not int or not 0 <= value <= 1_010_000
        ):
            raise AnalysisUnavailable(_INVALID)
        averages[cls] = value

    bands = {}
    issues = []
    for row in raw.get("byr") or ():
        cls = row["cls"]
        if type(cls) is not int or cls in bands:
            raise AnalysisUnavailable(_INVALID)
        average = averages.pop(cls, None)
        bands[cls] = parse_sample(row, cls=cls, average=average)
        if average is None:
            issues.append(f"missing_avg:{cls}")
    if sum(b.players for b in bands.values()) > raw["players"]:
        raise AnalysisUnavailable(_INVALID)
    # Sample requires a positive denominator. Keep unpaired published means
    # as evidence without inventing a player count or shifting nearby rows.
    unmatched = [f"missing_byr:{k}:{v}" for k, v in averages.items() if v is not None]
    if not bands:
        issues.append("missing_byr")
    if not any(b.average is not None for b in bands.values()):
        issues.append("missing_avg")
    return (
        tuple(bands[k] for k in sorted(bands)),
        tuple(issues + unmatched),
        bool(unmatched) or "missing_avg" in issues,
    )


def _verified(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise AnalysisUnavailable(_INVALID)
    return data


@lru_cache(maxsize=4)
def _index(path, stamp):
    rows = json.loads(_verified(path, _INDEX_HASH))
    result = {}
    for row in rows:
        key = (row["song_id"], row["chunirec_id"])
        charts = result.setdefault(key, {})
        code = row["difficulty"]
        if code in charts or row["folder"] != f"{key[1]}_{code}":
            raise AnalysisUnavailable(_CONFLICT)
        charts[code] = row
    return result


@lru_cache(maxsize=24)
def _page(html, embedded):
    # Identical captures are shared by multiple indexed difficulties.
    scripts = re.findall(
        r'<script id="urec_pdx" type="text/plain">(.*?)</script>', html, re.S
    )
    if len(scripts) != 1 or scripts[0].strip() != embedded.strip():
        raise AnalysisUnavailable(_INVALID)
    blocks = {}
    for part in scripts[0].strip().removesuffix("'").split("'"):
        code = _CODES[part[0]]
        if code in blocks:
            raise AnalysisUnavailable(_CONFLICT)
        blocks[code] = json.loads(part[1:])
    constants = {}
    for code, style, number in _CONSTANT.findall(html):
        if code in constants:
            raise AnalysisUnavailable(_CONFLICT)
        constants[code] = (float(number), "unknown-const" not in style)
    return blocks, constants


def _stamp(path):
    if path.is_symlink() or path.is_junction():
        raise AnalysisUnavailable(_INVALID)
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


@lru_cache(maxsize=96)
def _capture(folder, hashes, stamp):
    files = {name: _verified(folder / name, digest) for name, digest in hashes}
    manifest = json.loads(files["manifest.json"])
    blocks, constants = _page(
        files["source.html"].decode("utf-8"),
        files["embedded_stats.txt"].decode("utf-8"),
    )
    return manifest, blocks, constants, json.loads(files["selected_stats.json"])


def _read_sample(root, song_id, native, difficulty, title):
    path = root / "snapshots" / "statistics" / "index.json"
    if path.parent.resolve() != path.parent:
        raise AnalysisUnavailable(_INVALID)
    charts = _index(path, _stamp(path)).get((song_id, native))
    if not charts or difficulty not in _CODES.values():
        raise AnalysisUnavailable(_MISSING)
    # Prefer the indexed evidence for this difficulty. Extra blocks come from
    # the original MAS capture, never a fallback for a broken selected file.
    row = charts.get(difficulty, charts["MAS"])
    folder = path.parent / row["folder"]
    if folder.resolve() != folder:
        raise AnalysisUnavailable(_INVALID)
    hashes = tuple(row["hashes"].items())
    stamp = tuple(_stamp(folder / name) for name, _ in hashes)
    manifest, blocks, constants, selected = _capture(folder, hashes, stamp)
    code = row["difficulty"]
    fetch = manifest["fetches"][0]
    url = row["source_url"]
    info = manifest["chart"]
    if (
        url != manifest["source_url"]
        or url != fetch["final_url"]
        or not url.endswith("/" + native)
        or unquote_plus(url.split("/")[-2]) != manifest["title"]
        or (title and title != manifest["title"])
        or fetch["sha256"] != row["hashes"]["source.html"]
        or manifest["status"] != "complete"
        or row["observed_at"] not in (manifest["completed_at"], fetch["retrieved_at"])
        or info["difficulty_code"] != code
        or constants[code] != (float(info["const"]), info["const_confirmed"])
        or selected != blocks[code]
        or selected["players"] != row["players"]
        or selected["players"] != manifest["total_players"]
        or row["hashes"]["source.html"] != charts["MAS"]["hashes"]["source.html"]
    ):
        raise AnalysisUnavailable(_CONFLICT)
    raw = blocks[difficulty]
    constant, verified = constants[difficulty]
    overall = parse_sample(raw)
    bands, issues, blocked = _groups(raw)
    # Published totals and rating buckets sometimes disagree by a few plays.
    # Cumulative ranks hide some of those discrepancies (e.g. an excess at SS+).
    totals = overall.exclusive
    if totals is not None:
        rows = [band.exclusive for band in bands if band.counts is not None]
        if any(
            sum(row[i] for row in rows if row is not None) > n
            for i, n in enumerate(totals)
        ):
            issues += ("mismatched_rank_groups",)
            blocked = True
    if not verified:
        issues += ("constant_unverified",)
    observed = row["observed_at"] if difficulty == code else fetch["retrieved_at"]
    return ChartSample(
        provider="rec",
        song_id=song_id,
        difficulty=difficulty,
        native_id=native,
        observed_at=observed,
        overall=overall,
        bands=bands,
        constant=constant,
        constant_verified=verified,
        issues=issues,
        model_blocked=blocked,
        band_date=observed if bands else None,
        origin=url,
    )


def load_rec(chart, identity: ChartIdentity, *, root=ROOT) -> ChartSample:
    """Resolve a confirmed local chart without database access or live requests."""
    rec = identity.rec
    if not rec.confirmed:
        raise AnalysisUnavailable("conflict" if rec.status == "conflict" else "missing")
    fields = vars(chart)
    song = fields.get("song")
    local = vars(song) if song is not None else {}
    song_id, difficulty = identity.song_id, identity.difficulty
    if (
        type(song_id) is not int
        or type(fields.get("song_id", local.get("id"))) is not int
        or fields.get("song_id", local.get("id")) != song_id
        or local.get("id", song_id) != song_id
        or fields.get("difficulty") != difficulty
        or rec.difficulty != difficulty
        or not rec.id
        or str(local.get("chunirec_id", rec.id)).lower() != rec.id
    ):
        raise AnalysisUnavailable(_CONFLICT)
    try:
        sample = _read_sample(
            Path(root).resolve(), song_id, rec.id, difficulty, local.get("title")
        )
    except FileNotFoundError as exc:
        raise AnalysisUnavailable(_MISSING) from exc
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ) as exc:
        raise AnalysisUnavailable(_INVALID) from exc
    constant = fields.get("const")
    if constant is not None and constant != sample.constant:
        return replace(sample, issues=(*sample.issues, "constant_mismatch"))
    return sample
