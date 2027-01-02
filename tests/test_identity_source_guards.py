"""Use public chart resolution with synthetic source records and no file writes."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from chuni_penguin.services.chart_identity import load_catalog, resolve_seed
from chuni_penguin.services.distribution_source import DistributionUnavailable
from chuni_penguin.services.phase1_charts import Phase1Charts


def test_duplicate_mate_keys_only_disable_ambiguous_constants(monkeypatch):
    root = Path(__file__).parent / "synthetic-catalog"
    counts = [1, 2, 3, 4, 5]
    songs = [
        {"id": "1", "title": "Alpha", "artist": "Test", "mas": counts},
        {"id": "2", "title": "Beta", "artist": "Test", "mas": counts, "exp": counts},
        {"id": "3", "title": "Gamma", "artist": "Test", "mas": counts},
    ]
    documents = {
        "lib/idx.json": json.dumps(songs).encode(),
        "lib/version.json": b'{"version":"test"}',
        "lib/mate.json": (
            b'{"Alpha":{"MAS":12},"Alpha":{"MAS":13},"Alpha":{"MAS":14},'
            b'"Beta":{"MAS":11,"MAS":13,"EXP":10},"Gamma":{"MAS":14.5}}'
        ),
    }
    files = {
        name: {
            "url": "https://chuni.tsaibee.org/data/"
            + name.removeprefix("lib/").replace("mate.json", "song-const/mate.json"),
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        for name, raw in documents.items()
    }
    documents["manifest.json"] = json.dumps(
        {"schema_version": 1, "version": "test", "files": files}
    ).encode()
    virtual = {root / "assets/chart_sources" / k: v for k, v in documents.items()}
    archive = root / "assets/tsaibee/catalog"
    virtual[archive / "version.json"] = b'{"version":"20261022v3"}'
    virtual[archive / "idx.json"] = documents["lib/idx.json"]
    virtual[archive / "mate.json"] = documents["lib/mate.json"]

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", lambda path: virtual.get(path, b""))
        catalog = load_catalog(root)

    for song, diff, expected in [
        (1, "MAS", None),
        (2, "MAS", None),
        (2, "EXP", 10),
        (3, "MAS", 14.5),
    ]:
        chart = {
            "difficulty": diff,
            "tap": 1,
            "hold": 2,
            "slide": 3,
            "air": 4,
            "flick": 5,
        }
        selected = {**songs[song - 1], "id": song}
        result = resolve_seed(selected, chart, catalog=catalog)
        assert result.lib.confirmed and result.lib_statistics.confirmed
        assert result.lib.constant == result.lib_statistics.constant == expected


@pytest.mark.parametrize(
    ("song_id", "title", "difficulty", "native"),
    [
        (900000001, "Not catalogued", "MAS", "1234567890abcdef"),
        (120, "四次元跳躍機関", "ULT", "d5de8eb4cf44eb8a"),
        (3069, "狂命", "MAS", "1234567890abcdef"),
    ],
)
@pytest.mark.asyncio
async def test_unverified_rec_never_reaches_analysis(
    song_id, title, difficulty, native
):
    song = {"id": song_id, "title": title, "chunirec_id": native}
    result = resolve_seed(song, {"difficulty": difficulty})
    assert result.rec.status == "candidate"
    assert result.rec.id == native
    chart = SimpleNamespace(
        song_id=song_id, difficulty=difficulty, song=SimpleNamespace(**song)
    )
    service = Phase1Charts(root=Path(__file__).parent)
    service._produce_analysis = AsyncMock(return_value=({}, b"unexpected"))
    try:
        with pytest.raises(DistributionUnavailable):
            await service.analysis(chart)
        service._produce_analysis.assert_not_awaited()
    finally:
        await service.close()


def test_archived_rec_charts_still_resolve_without_optional_artist():
    root = Path(__file__).resolve().parents[1] / "snapshots/statistics"
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    assert index
    for row in index:
        manifest = json.loads(
            (root / row["folder"] / "manifest.json").read_text(encoding="utf-8")
        )
        song = {"title": manifest["title"], "chunirec_id": row["chunirec_id"]}
        chart = {"song_id": row["song_id"], "difficulty": row["difficulty"]}
        result = resolve_seed(song, chart)
        assert result.rec.confirmed and result.rec.id == row["chunirec_id"]
