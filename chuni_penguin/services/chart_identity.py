"""Resolve one local chart against independent, versioned public catalogs."""

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, TypeGuard

ROOT = Path(__file__).resolve().parents[2]
FIELDS = ("tap", "hold", "slide", "air", "flick")
CODES = {"BAS": "bsc", "ADV": "adv", "EXP": "exp", "MAS": "mst", "ULT": "ult"}
SDVX_FILES = (
    *(f"songs{i:02}.json" for i in range(1, 12)),
    "songs_del.json",
    "songs_we.json",
    "songs_wedel.json",
    "songs_wecourse.json",
    "songs_weuso.json",
)
Status = Literal["confirmed", "candidate", "conflict", "missing"]
Row = dict[str, Any]


@dataclass(frozen=True, slots=True)
class SourceMatch:
    status: Status
    reason: str
    difficulty: str
    id: str | None = None
    end_index: str = ""
    version: str | None = None
    title: str | None = None
    artist: str | None = None
    notes: tuple[int, ...] | None = None
    chart: str | None = None
    constant: float | None = None

    @property
    def confirmed(self) -> bool:
        return self.status == "confirmed"


@dataclass(frozen=True, slots=True)
class ChartIdentity:
    song_id: int | None
    difficulty: str
    lib: SourceMatch
    lib_statistics: SourceMatch
    rec: SourceMatch
    sdvx: SourceMatch


@dataclass(frozen=True, slots=True)
class _LocalChart:
    song_id: int
    difficulty: str
    title: str
    artist: str
    notes: tuple[int, ...] | None
    combo: int | None


def _digits(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and value.isascii() and value.isdecimal()


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFKC", value).split())


def _notes(values) -> tuple[int, ...] | None:
    if not isinstance(values, (list, tuple)) or len(values) < 5:
        return None
    result = tuple(values[:5])
    if any(type(v) is not int or v < 0 for v in result):
        return None
    return result


def _sdvx_notes(row: Row, difficulty: str) -> tuple[int, ...] | None:
    values = row.get(CODES.get(difficulty, "notes"))
    if not isinstance(values, dict):
        return None
    counts = []
    for key in FIELDS:
        value = values.get(key)
        # Four-column sheets omit FLICK; MAS and ULT publish all five fields.
        if key == "flick" and value in ("", None) and difficulty not in ("MAS", "ULT"):
            value = 0
        if _digits(value) and len(value) < 10:
            value = int(value)
        counts.append(value)
    return _notes(counts)


class _Library:
    def __init__(self, rows, version, constants):
        self.version = version
        self.rows = defaultdict(list)
        self.titles = Counter()
        self.chart_ids = Counter()
        self.constants = constants
        for row in rows:
            if not isinstance(row, dict) or not _digits(row.get("id")):
                continue
            self.rows[row["id"]].append(row)
            if isinstance(row.get("title"), str):
                self.titles[row["title"]] += 1
            if _digits(row.get("chart")):
                self.chart_ids[row["chart"]] += 1

    def match(self, local: _LocalChart) -> SourceMatch:
        song_id, difficulty = local.song_id, local.difficulty
        title, artist = local.title, local.artist
        notes, combo = local.notes, local.combo
        empty = SourceMatch("missing", "no_lib_chart", difficulty, version=self.version)
        rows = self.rows.get(str(song_id))
        if difficulty not in CODES or not rows:
            return empty
        if len(rows) != 1:
            return replace(empty, status="conflict", reason="duplicate_lib_id")
        row = rows[0]
        raw = row.get(difficulty.lower())
        if not raw:
            return empty
        source_notes = _notes(raw)
        source_title = row.get("title")
        source_artist = row.get("artist")
        path = row.get("chart", row.get(f"{difficulty.lower()}_chart"))
        constant = None
        if isinstance(source_title, str) and self.titles[source_title] == 1:
            constants = self.constants.get(source_title)
            value = constants.get(difficulty) if isinstance(constants, dict) else None
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and 0 < value < 20
            ):
                constant = value
        result = SourceMatch(
            "candidate",
            "incomplete_lib_evidence",
            difficulty,
            row["id"],
            version=self.version,
            title=source_title,
            artist=source_artist,
            notes=source_notes,
            chart=path,
            constant=constant,
        )
        if (
            not title
            or not artist
            or not _text(source_title)
            or not _text(source_artist)
        ):
            return result
        if (title, artist) != (_text(source_title), _text(source_artist)):
            return replace(result, status="conflict", reason="lib_metadata_mismatch")
        if source_notes is None:
            return result
        if (notes and notes != source_notes) or (
            combo is not None and sum(source_notes) != combo
        ):
            return replace(result, status="conflict", reason="lib_notes_mismatch")
        if notes is None:
            return result
        return replace(result, status="confirmed", reason="lib_metadata_and_notes")


def _view_key(view, difficulty):
    return view["id"], difficulty, view.get("end_index") or ""


def _valid_view(view, song_id, difficulty):
    return (
        isinstance(view, dict)
        and _digits(view.get("id"))
        and len(view["id"]) in ((3, 5) if difficulty == "WE" else (5,))
        and (view.get("song_id") in (None, song_id))
        and (view.get("difficulty") in (None, difficulty))
        and (
            view.get("end_index", "") == ""
            or (
                difficulty == "WE"
                and len(view["id"]) == 5
                and _digits(view.get("end_index"))
            )
        )
    )


class ChartCatalog:
    """Index source identities once. An ID may be meaningful in just one source."""

    def __init__(
        self,
        *,
        songs=(),
        lib=(),
        sdvx=(),
        version=None,
        constants=None,
        lib_statistics=(),
        statistics_version=None,
        statistics_constants=None,
    ):
        self.lib = _Library(lib, version, constants or {})
        self.lib_statistics = _Library(
            lib_statistics, statistics_version, statistics_constants or {}
        )
        self.songs = {}
        self.duplicate_charts = set()
        self.rec_owners = defaultdict(set)
        self.view_owners = defaultdict(set)
        self.views = defaultdict(list)
        for song in songs:
            if not isinstance(song, dict) or type(song.get("id")) is not int:
                continue
            song_id = song["id"]
            native = song.get("chunirec_id")
            charts = song.get("charts")
            if not isinstance(charts, (list, tuple)):
                continue
            for chart in charts:
                if not isinstance(chart, dict) or not isinstance(
                    chart.get("difficulty"), str
                ):
                    continue
                difficulty = chart["difficulty"]
                if (song_id, difficulty) in self.songs:
                    self.duplicate_charts.add((song_id, difficulty))
                self.songs[song_id, difficulty] = song, chart
                if isinstance(native, str):
                    self.rec_owners[native.lower(), difficulty].add(song_id)
                view = chart.get("sdvxin")
                if _valid_view(view, song_id, difficulty):
                    self.view_owners[_view_key(view, difficulty)].add(song_id)
        for row in sdvx:
            if (
                not isinstance(row, dict)
                or not _digits(row.get("id"))
                or not _text(row.get("title"))
            ):
                continue
            self.views[isinstance(row.get("levels"), str), row["id"]].append(row)

    def rec_match(self, local: _LocalChart, native, seed) -> SourceMatch:
        song_id, difficulty = local.song_id, local.difficulty
        if difficulty not in CODES or not native:
            return SourceMatch("missing", "no_rec_id", difficulty)
        if not isinstance(native, str) or not re.fullmatch(r"[a-fA-F0-9]{16}", native):
            return SourceMatch("conflict", "invalid_rec_id", difficulty)
        native = native.lower()
        if self.rec_owners.get((native, difficulty), set()) - {song_id}:
            return SourceMatch("conflict", "rec_id_ownership", difficulty, native)
        expected = seed.get("chunirec_id")
        if (
            (expected and str(expected).lower() != native)
            or (seed and local.title and local.title != _text(seed.get("title")))
            or (
                local.artist
                and seed.get("artist")
                and local.artist != _text(seed["artist"])
            )
        ):
            return SourceMatch("conflict", "rec_seed_mismatch", difficulty, native)
        if not local.title or not isinstance(expected, str) or not expected:
            return SourceMatch(
                "candidate", "incomplete_rec_evidence", difficulty, native
            )
        return SourceMatch("confirmed", "local_rec_binding", difficulty, native)

    def sdvx_match(
        self, local: _LocalChart, view, level, lib: SourceMatch, *, trusted_seed: bool
    ) -> SourceMatch:
        song_id, difficulty = local.song_id, local.difficulty
        title, artist = local.title, local.artist
        notes, combo = local.notes, local.combo
        we = difficulty == "WE"
        if difficulty not in CODES and not we:
            return SourceMatch("missing", "unsupported_difficulty", difficulty)
        if view is not None and not _valid_view(view, song_id, difficulty):
            return SourceMatch("conflict", "invalid_view_binding", difficulty)
        linked = lib.chart if lib.confirmed else None
        if linked is not None and not (_digits(linked) and len(linked) == 5):
            return SourceMatch("conflict", "invalid_lib_view_id", difficulty)
        native = view["id"] if view else linked
        if not native:
            return SourceMatch("missing", "no_view_binding", difficulty)
        end = view.get("end_index", "") if view else ""
        match = SourceMatch("candidate", "unverified_view", difficulty, native, end)
        if linked and (native != linked or self.lib.chart_ids[linked] > 1):
            return replace(match, status="conflict", reason="lib_view_mismatch")
        key = (native, difficulty, end)
        if self.view_owners.get(key, set()) - {song_id}:
            return replace(match, status="conflict", reason="shared_view_id")
        sources = self.views.get((we, native), ())
        if not sources:
            # Legacy WE layers have a five-digit song ID plus an independent suffix.
            # A regular listing with that ID does not establish a WE binding.
            if (
                we
                and len(native) == 5
                and trusted_seed
                and self.view_owners.get(key) == {song_id}
            ):
                return replace(match, status="confirmed", reason="archived_view")
            return match
        row = _unique_view(sources, difficulty)
        if row is None:
            return replace(match, status="conflict", reason="duplicate_view_id")
        levels = row.get("levels")
        code = CODES.get(difficulty)
        published = (
            levels if we else levels.get(code) if isinstance(levels, dict) else None
        )
        if not isinstance(published, str) or not published or published.startswith("_"):
            return replace(match, status="missing", reason="unpublished_view")
        if we and (not isinstance(level, str) or not level):
            return match
        if we and published != level[0] + str(level.count("\u2606")):
            return replace(match, status="conflict", reason="we_variant_mismatch")
        observed = _sdvx_notes(row, difficulty)
        match = replace(
            match, title=row.get("title"), artist=row.get("artist"), notes=observed
        )
        if observed is None or not title or not artist or not _text(match.artist):
            return match
        if (notes and observed != notes) or (
            combo is not None and sum(observed) != combo
        ):
            return replace(match, status="conflict", reason="view_notes_mismatch")
        if _view_text(title) != _view_text(match.title):
            return replace(match, status="conflict", reason="view_title_mismatch")
        if _view_text(artist) != _view_text(match.artist):
            if (
                not trusted_seed
                or not _credit(artist)
                or _credit(artist) != _credit(match.artist)
            ):
                return replace(match, status="conflict", reason="view_artist_mismatch")
            return replace(match, status="confirmed", reason="verified_credit_variant")
        if notes is None:
            return match
        reason = "verified_local_view" if view else "verified_lib_view"
        return replace(match, status="confirmed", reason=reason)


def _view_text(value) -> str:
    text = _text(value).translate(
        str.maketrans("\u2018\u2019\u201c\u201d\u2665", "''\"\"\u2661")
    )
    return "".join(text.split()).replace("''", '"').replace("\u2015", "~")


def _credit(value) -> str:
    # Archived credits sometimes omit the trailing show name or cast list.
    text = re.sub(
        r"/?(?:TVアニメ)?(?:「[^「」]+」|『[^『』]+』)$", "", _view_text(value)
    )
    text = re.sub(r"\(CV[:.][^()]+\)", "", text).casefold()
    text = text.replace("\u00d7", "x").replace("、", "").replace("・", "")
    return re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFD", text))


def _unique_view(rows, difficulty):
    if len(rows) == 1:
        return rows[0]
    # songs_del repeats some regular rows with an older difficulty listing.
    # Only use the current record when both documents identify the same sheet.
    if len(rows) == 2 and difficulty in CODES:
        current = [r for r in rows if not r.get("removed")]
        if (
            len(current) == 1
            and rows[0].get("title") == rows[1].get("title")
            and rows[0].get("artist") == rows[1].get("artist")
            and _sdvx_notes(rows[0], difficulty) == _sdvx_notes(rows[1], difficulty)
        ):
            return current[0]
    return None


def resolve_seed(
    song: Row, chart: Row, *, catalog: ChartCatalog | None = None
) -> ChartIdentity:
    """Evaluate a local (song, difficulty) without modifying a catalog or ORM row."""
    catalog = catalog or load_catalog()
    song_id = chart.get("song_id", song.get("id"))
    difficulty = chart.get("difficulty", "")
    if type(song_id) is not int or song_id < 0 or song.get("id") not in (None, song_id):
        invalid = SourceMatch("conflict", "wrong_song", difficulty)
        return ChartIdentity(song_id, difficulty, invalid, invalid, invalid, invalid)
    if (song_id, difficulty) in catalog.duplicate_charts:
        invalid = SourceMatch("conflict", "duplicate_local_chart", difficulty)
        return ChartIdentity(song_id, difficulty, invalid, invalid, invalid, invalid)
    seed, seed_chart = catalog.songs.get((song_id, difficulty), ({}, {}))
    title, artist = _text(song.get("title")), _text(song.get("artist"))
    notes = _notes([chart.get(k) for k in FIELDS])
    combo = chart.get("maxcombo")
    same_song = bool(title and artist) and (title, artist) == (
        _text(seed.get("title")),
        _text(seed.get("artist")),
    )
    if notes is None and same_song:
        notes = _notes(
            [
                chart.get(k) if chart.get(k) is not None else seed_chart.get(k)
                for k in FIELDS
            ]
        )
    local = _LocalChart(song_id, difficulty, title, artist, notes, combo)
    lib = catalog.lib.match(local)
    view = chart.get("sdvxin")
    trusted_seed = (
        same_song
        and notes is not None
        and notes == tuple(seed_chart.get(k) for k in FIELDS)
        and (combo is None or sum(notes) == combo)
        and _valid_view(view, song_id, difficulty)
        and _view_key(view, difficulty) in catalog.view_owners
        and chart.get("level") == seed_chart.get("level")
    )
    return ChartIdentity(
        song_id,
        difficulty,
        lib,
        catalog.lib_statistics.match(local),
        catalog.rec_match(local, song.get("chunirec_id"), seed),
        catalog.sdvx_match(
            local, view, chart.get("level"), lib, trusted_seed=trusted_seed
        ),
    )


def resolve_chart(chart, *, catalog: ChartCatalog | None = None) -> ChartIdentity:
    """Only inspect loaded ORM attributes. Resolution must never start lazy I/O."""
    fields = vars(chart)
    song = fields.get("song")
    view = fields.get("sdvxin_chart_view")
    identity = resolve_seed(
        vars(song) if song is not None else {},
        {**fields, "sdvxin": vars(view) if view is not None else None},
        catalog=catalog,
    )
    # A card hides a rejected relation before rendering it. A second lookup
    # must not reinterpret that explicit conflict as a gap that Lib can fill.
    rejected = fields.get("_rejected_sdvxin")
    if view is None and isinstance(rejected, SourceMatch) and not rejected.confirmed:
        return replace(identity, sdvx=rejected)
    return identity


def _unique_constants(pairs):
    """Drop ambiguous title or difficulty values without losing unrelated ratings."""
    constants = {}
    for key, value in pairs:
        constants[key] = None if key in constants else value
    return constants


def _read(path: Path, expected_type, *, metadata=None, url=None):
    try:
        raw = path.read_bytes()
        if url is not None and (
            not isinstance(metadata, dict)
            or metadata.get("url") != url
            or metadata.get("bytes") != len(raw)
            or metadata.get("sha256") != hashlib.sha256(raw).hexdigest()
        ):
            return expected_type()
        hook = _unique_constants if path.name == "mate.json" else None
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=hook)
    except (OSError, ValueError):
        return expected_type()
    return value if isinstance(value, expected_type) else expected_type()


@lru_cache(maxsize=4)
def load_catalog(root: Path = ROOT) -> ChartCatalog:
    """Load fixed files only. A missing source never substitutes a different vintage."""
    root = Path(root)
    base = root / "assets/chart_sources"
    manifest = _read(base / "manifest.json", dict)
    files = manifest.get("files")
    if manifest.get("schema_version") != 1 or not isinstance(files, dict):
        files = {}

    def pinned(name, expected_type, url):
        return _read(base / name, expected_type, metadata=files.get(name), url=url)

    lib_url = "https://chuni.tsaibee.org/data/"
    version = pinned("lib/version.json", dict, lib_url + "version.json").get("version")
    lib, constants = [], {}
    if isinstance(version, str) and version and version == manifest.get("version"):
        lib = pinned("lib/idx.json", list, lib_url + "idx.json")
        constants = pinned("lib/mate.json", dict, lib_url + "song-const/mate.json")
    else:
        version = None
    sdvx = []
    for name in SDVX_FILES:
        rows = pinned(f"sdvx/{name}", list, "https://sdvx.in/chunithm/_/json/" + name)
        kind = str if name.startswith("songs_we") else dict
        sdvx.extend(
            row
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("levels"), kind)
        )
    historic = root / "assets/tsaibee/catalog"
    historic_version = _read(historic / "version.json", dict).get("version")
    return ChartCatalog(
        songs=_read(root / "chuni_penguin/database/seeds/songs.json", list),
        lib=lib,
        constants=constants,
        version=version,
        sdvx=sdvx,
        lib_statistics=_read(historic / "idx.json", list)
        if historic_version == "20261022v3"
        else (),
        statistics_version=historic_version,
        statistics_constants=_read(historic / "mate.json", dict),
    )
