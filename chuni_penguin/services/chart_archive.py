"""Explicit local archives of the three original sdvx.in WebP layers."""

import json
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from PIL import Image

from .chart_identity import load_catalog
from .chart_locator import ChartLocator, locate_chart
from .chart_view import ChartLayers

_ROLES = ("background", "objects", "bars")
_MANIFEST = "manifest.json"
_FILES = {_MANIFEST, *(f"{role}.webp" for role in _ROLES)}
_MAX_BYTES = 16 * 1024 * 1024
_MAX_PIXELS = 12_000_000
_INVALID = "Invalid chart layer archive."
_WRONG_KEY = "Chart layers do not match the confirmed chart key."


def _version(locator: ChartLocator) -> str | None:
    """Rebuild the public key from this release, never from supplied URLs."""
    if (
        type(locator) is not ChartLocator
        or type(locator.song_id) is not int
        or type(locator.difficulty) is not str
        or type(locator.mirror) is not bool
    ):
        raise ValueError(_WRONG_KEY)
    try:
        song, row = load_catalog().songs[locator.song_id, locator.difficulty]
        view = row.get("sdvxin")
        chart = SimpleNamespace(
            **row,
            song=SimpleNamespace(**song),
            sdvxin_chart_view=SimpleNamespace(**view) if view else None,
        )
        canonical = locate_chart(chart, mirror=locator.mirror)
    except (KeyError, NotImplementedError) as exc:
        raise ValueError(_WRONG_KEY) from exc
    if canonical != locator:
        raise ValueError(_WRONG_KEY)
    return row.get("version") or song.get("version")


def _name(key: ChartLocator) -> str:
    side = "mirror" if key.mirror else "normal"
    suffix = f"-end{key.end_index}" if key.end_index else ""
    return f"{key.song_id}-{key.id}-{key.difficulty}{suffix}-{side}"


def _dimensions(raw: bytes) -> tuple[int, int]:
    if (
        type(raw) is not bytes
        or len(raw) > _MAX_BYTES
        or raw[:4] != b"RIFF"
        or raw[8:12] != b"WEBP"
        or int.from_bytes(raw[4:8], "little") + 8 != len(raw)
    ):
        raise ValueError(_INVALID)
    try:
        with Image.open(BytesIO(raw), formats=["WEBP"]) as image:
            if (
                image.is_animated
                or image.n_frames != 1
                or image.width * image.height > _MAX_PIXELS
            ):
                raise ValueError(_INVALID)
            image.load()
            return image.size
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(_INVALID) from exc


def _manifest(layers: ChartLayers) -> bytes:
    version = _version(layers.locator)
    records = {}
    dimensions = set()
    for role in _ROLES:
        data = getattr(layers, role)
        width, height = _dimensions(data)
        dimensions.add((width, height))
        records[role] = {
            "file": f"{role}.webp",
            "width": width,
            "height": height,
            "size": len(data),
            "sha256": sha256(data).hexdigest(),
        }
    if len(dimensions) != 1:
        raise ValueError(_INVALID)
    metadata = {
        "schema": 1,
        "project_version": "2027.1",
        "game_version": version,
        "locator": asdict(layers.locator),
        "layers": records,
    }
    return (
        json.dumps(metadata, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def save_layers(layers: ChartLayers, directory: Path) -> Path:
    """Publish a complete bundle once. Never merge it into an existing directory."""
    if type(layers) is not ChartLayers:
        raise ValueError(_INVALID)
    manifest = _manifest(layers)
    directory = Path(directory)
    if directory.is_symlink() or directory.is_junction():
        raise ValueError(_INVALID)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / _name(layers.locator)
    if target.exists() or target.is_symlink() or target.is_junction():
        raise FileExistsError(target)
    with TemporaryDirectory(dir=directory, prefix=".layers-") as staging:
        bundle = Path(staging) / target.name
        bundle.mkdir()
        for role in _ROLES:
            (bundle / f"{role}.webp").write_bytes(getattr(layers, role))
        (bundle / _MANIFEST).write_bytes(manifest)
        bundle.rename(target)
    return target


def _read(path: Path, limit: int) -> bytes:
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise ValueError(_INVALID)
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(_INVALID)
    return data


def load_layers(
    path: Path,
    *,
    expected: ChartLocator | None = None,
    manifest_sha256: str | None = None,
) -> ChartLayers:
    """Verify a saved bundle, optionally against a separately retained receipt."""
    path = Path(path)
    try:
        if (
            path.is_symlink()
            or path.is_junction()
            or {p.name for p in path.iterdir()} != _FILES
        ):
            raise ValueError(_INVALID)
        raw = _read(path / _MANIFEST, 32 * 1024)
        if manifest_sha256 is not None and sha256(raw).hexdigest() != manifest_sha256:
            raise ValueError(_INVALID)
        key = ChartLocator(**json.loads(raw.decode("utf-8"))["locator"])
        if expected is not None and key != expected:
            raise ValueError(_WRONG_KEY)
        # Only fixed local names are opened. Rebuilding the canonical manifest
        # binds every role to its bytes, dimensions, public URLs and chart key.
        layers = ChartLayers(
            key, *(_read(path / f"{r}.webp", _MAX_BYTES) for r in _ROLES)
        )
        if raw != _manifest(layers) or path.name != _name(key):
            raise ValueError(_INVALID)
    except (KeyError, OSError, TypeError, RecursionError) as exc:
        raise ValueError(_INVALID) from exc
    return layers
