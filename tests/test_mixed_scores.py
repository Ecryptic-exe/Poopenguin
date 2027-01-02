"""Legacy storage remains readable while personal score routes require NET."""

import json
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from chuni_penguin.adapters.errors import AuthenticationError
from chuni_penguin.database import Chart, PersonalBest, PlayerSource, Song
from chuni_penguin.services import chunirec_lifecycle
from chuni_penguin.services.catalog import ScoreConversionService
from chuni_penguin.services.player_sources import (
    PlayerSourceService,
    SourceError,
    clean_records,
)
from chuni_penguin.services.song_details import MissingScoreSnapshot, SongDetailsData
from chuni_penguin.ui.imported_b50 import imported_b50_pages
from tests.test_phase1 import database as database_fixture
from tests.test_phase1 import record

database = database_fixture


def export_row(**changes):
    return {
        "idx": "226",
        "title": "Garakuta Doll Play",
        "difficulty": "Master",
        "score": 1004200,
        **changes,
    }


def player_data(*scores):
    return json.dumps({"score": scores}).encode()


@pytest_asyncio.fixture
async def catalog(database):
    async def insert(session):
        for key, title, artist, external in (
            (226, "Garakuta Doll Play", "t+pazolite", "3763d63650af415b"),
            (3038, "On And On!!", "ETIA. feat. Jenga", "81f5cd6464769f14"),
        ):
            song = Song(
                id=key,
                title=title,
                artist=artist,
                chunirec_id=external,
                genre="ORIGINAL",
                version="X-VERSE",
                chunithm_catcode=9,
                available=True,
                removed=False,
            )
            session.add(song)
            for diff, level, const in [("MAS", "15", 15.0), ("EXP", "13", 13.0)]:
                session.add(
                    Chart(
                        song=song,
                        difficulty=diff,
                        level=level,
                        const=const,
                        available=True,
                    )
                )

    await database.writer.execute_fn(insert)
    return database


async def save_chunirec(catalog, *rows, region="jp2"):
    await catalog.writer.add(
        PlayerSource(
            discord_id=11,
            source=f"chunirec:{region}",
            payload=json.dumps({"records": clean_records(list(rows))}),
            synced_at="2026-10-13T01:00:00+08:00",
            credential="fixture",
        )
    )


@pytest.mark.asyncio
async def test_retired_sync_keeps_local_scores_mixed_lookup_and_unlink(
    catalog, monkeypatch
):
    await save_chunirec(catalog, record(id="3763d63650af415b", score=1007500))
    service = PlayerSourceService(catalog)
    await service.import_chunilib(11, player_data(export_row(score=1007000)))
    original, before = await service.records(11, "chunirec:jp2")

    for offset in (-1, 0, 86400):
        now = chunirec_lifecycle.SHUTDOWN + offset
        monkeypatch.setattr(chunirec_lifecycle, "time", lambda: now)
        for token in (None, "replacement"):
            with pytest.raises(SourceError, match="CHUNITHM-NET"):
                await service.sync_chunirec(11, token=token)
        saved, after = await service.records(11, "chunirec:jp2")
        assert saved == original and after.synced_at == before.synced_at
        assert after.credential == before.credential
        mixed, _ = await service.records(11, "mixed")
        assert mixed["records"][0]["score_pair"] == (1007000, 1007500)

    await service.unlink(11, "chunirec:jp2")
    assert await service.get(11, "chunirec:jp2") is None
    assert await service.get(11, "chunilib:export") is not None


@pytest.mark.asyncio
async def test_catalog_update_skips_token_and_network_after_cutoff(
    monkeypatch, tmp_path
):
    from dbutils import chunirec

    monkeypatch.setattr(chunirec_lifecycle, "time", lambda: chunirec_lifecycle.SHUTDOWN)
    monkeypatch.setattr(chunirec, "config", None)
    with pytest.raises(SystemExit, match="shut down"):
        await chunirec.update_db(None)

    instants = iter([chunirec_lifecycle.SHUTDOWN - 1, chunirec_lifecycle.SHUTDOWN])
    monkeypatch.setattr(chunirec_lifecycle, "time", lambda: next(instants))
    config = SimpleNamespace(credentials=SimpleNamespace(chunirec_token="fixture"))
    monkeypatch.setattr(chunirec, "config", config)
    monkeypatch.setattr(chunirec, "SEEDS_DIR", tmp_path)
    (tmp_path / "songs.json").write_text("[]", encoding="utf-8")
    with pytest.raises(SystemExit, match="shut down"):
        await chunirec.update_db(None)


@pytest.mark.asyncio
async def test_import_links_only_exact_catalog_id_title_artist_and_difficulty(catalog):
    service = PlayerSourceService(catalog)
    payload = await service.import_chunilib(
        11,
        player_data(
            export_row(const=2.1),
            export_row(idx=3038, title="On And On!!"),
            export_row(idx=226, difficulty="Expert", title="Wrong title"),
            export_row(idx=999, title="Garakuta Doll Play"),
        ),
    )
    assert (payload["mapped"], payload["unmapped"]) == (1, 3)
    data, _ = await service.records(11, "chunilib:export")
    winner, *unmatched = data["records"]
    assert winner["song_id"] == 226
    assert winner["source_const"] == 15.0
    assert [row["id"] for row in unmatched] == ["3038", "226", "999"]
    assert all(r["song_id"] is None and "source_const" not in r for r in unmatched)
    best = imported_b50_pages("english", data, "chunilib:export", None)
    assert len(best) == 1
    assert "1,004,200" in best[0].description
    assert "On And On!!" not in best[0].description


def ctx_for(database, owner=11):
    return SimpleNamespace(
        author=SimpleNamespace(id=owner),
        bot=SimpleNamespace(
            begin_db_read=database.read_sessionmaker,
            services=SimpleNamespace(database=database),
            utils=ScoreConversionService(database),
        ),
    )


@pytest.mark.asyncio
async def test_legacy_chunilib_b50_counts_each_bound_chart_once(catalog):
    source = "chunilib:export"
    row = {"id": "226", "diff": "MAS", "title": "Garakuta Doll Play"}
    saved = json.dumps(
        {
            "records": [
                {**row, "score": 1009000, "is_alljustice": True},
                {**row, "id": "00226", "score": 1009500},
                {**row, "diff": "EXP", "score": 990000},
                {
                    **row,
                    "id": "00226",
                    "diff": "EXP",
                    "score": 990000,
                    "is_fullcombo": True,
                },
                {**row, "id": "0226", "title": "Wrong title", "score": 1010000},
                {**row, "id": "888888", "title": "Unknown", "score": 1010000},
            ]
        }
    )
    await catalog.writer.add(PlayerSource(discord_id=11, source=source, payload=saved))
    service = PlayerSourceService(catalog)
    data, _ = await service.records(11, source)
    page = imported_b50_pages("english", data, source, None)[0]
    assert page.description.count("Garakuta Doll Play") == 2
    assert "1,009,500" in page.description and "1,009,000" not in page.description
    assert "1,010,000" not in page.description
    assert (data["mapped"], data["unmapped"]) == (2, 2)
    master, expert, *unmatched = data["records"]
    assert not master.get("is_alljustice")
    assert set(master["source_ids"]) == {"226", "00226"}
    assert expert["is_fullcombo"]
    assert [r["title"] for r in unmatched] == ["Wrong title", "Unknown"]
    async with catalog.read_sessionmaker() as session:
        song = await session.get(Song, 226)
    with pytest.raises(MissingScoreSnapshot):
        await SongDetailsData(ctx_for(catalog)).scores(song, source)
    assert (await service.get(11, source)).payload == saved


@pytest.mark.asyncio
async def test_legacy_snapshot_and_current_scores_merge_one_whole_play(catalog):
    """Old records stored without a song binding must work without an import."""
    saved = json.dumps(
        {
            "records": [
                {
                    "id": "226",
                    "title": "Garakuta Doll Play",
                    "diff": "MAS",
                    "score": 1009900,
                    "song_id": None,
                },
                {
                    "id": "226",
                    "title": "Garakuta Doll Play",
                    "diff": "EXP",
                    "score": 961000,
                    "song_id": None,
                    "is_alljustice": True,
                },
                {
                    "id": "900000001",
                    "title": "Offline fixture",
                    "diff": "MAS",
                    "score": 1010000,
                    "song_id": None,
                },
            ],
            "unmapped": 3,
            "mapped": 0,
            "rating": None,
        }
    )
    await catalog.writer.add(
        PlayerSource(discord_id=11, source="chunilib:export", payload=saved)
    )
    external = "3763d63650af415b"
    service = PlayerSourceService(catalog)
    await save_chunirec(
        catalog,
        record(id=external, score=1009000, is_alljustice=True),
        record(id=external, diff="EXP", score=1005000, is_fullcombo=True),
        record(id="official-id", score=1007000),
        record(id="bad-id", score=1009000),
    )
    data, meta = await service.records(11, "mixed")
    assert data["rating"] is None and meta.synced_at is None
    records = {(r["song_id"], r["diff"]): r for r in data["records"]}
    assert len(records) == len(data["records"]) == 3
    master = records[226, "MAS"]
    assert master["score_pair"] == (1009900, 1009000)
    assert master["score"] == 1009900 and not master.get("is_alljustice")
    assert master["id"] == "226" and master["source_const"] == 15.0
    assert set(master["source_ids"]) == {"226", external}
    expert = records[226, "EXP"]
    assert expert["score_pair"] == (961000, 1005000)
    assert expert["score"] == 1005000 and expert["is_fullcombo"]
    assert not expert.get("is_alljustice") and expert["source_const"] == 13.0
    assert records[900000001, "MAS"]["score"] == 1007000
    assert "score_pair" not in records[900000001, "MAS"]
    pages = imported_b50_pages("english", data, "mixed", meta.synced_at)
    assert pages[0].description.count("Garakuta Doll Play") == 2
    assert "1,009,900" in pages[0].description
    assert "1,009,000" not in pages[0].description
    alone, _ = await service.records(11, "chunilib:export")
    assert (alone["mapped"], alone["unmapped"]) == (2, 1)
    assert alone["records"][2]["id"] == "900000001"
    assert (await service.get(11, "chunilib:export")).payload == saved
    assert await service.get(11, "mixed") is None
    with pytest.raises(SourceError):
        await service.records(12, "mixed")


@pytest.mark.asyncio
async def test_saved_achievements_remain_local_without_net_login(catalog):
    saved = json.dumps(
        {
            "records": [
                {
                    "id": "226",
                    "title": "Garakuta Doll Play",
                    "diff": "MAS",
                    "score": 1009500,
                    "is_alljustice": True,
                    "song_id": None,
                },
                {
                    "id": "226",
                    "title": "Garakuta Doll Play",
                    "diff": "BAS",
                    "score": 990000,
                    "song_id": None,
                },
            ],
            "unmapped": 2,
        }
    )
    await catalog.writer.add(
        PlayerSource(discord_id=11, source="chunilib:export", payload=saved)
    )
    service = PlayerSourceService(catalog)
    await save_chunirec(
        catalog,
        record(id="3763d63650af415b", score=1009500, is_fullcombo=True),
        record(id="3763d63650af415b", diff="EXP", score=1007500),
    )
    mixed, _ = await service.records(11, "mixed")
    rows = {r["diff"]: r for r in mixed["records"] if r.get("song_id") == 226}
    assert rows["MAS"]["score_pair"] == (1009500, 1009500)
    assert rows["MAS"]["is_alljustice"]
    assert rows["EXP"]["score"] == 1007500
    async with catalog.read_sessionmaker() as session:
        song = await session.get(Song, 226)
    for owner in (11, 12):
        card = SongDetailsData(ctx_for(catalog, owner))
        with pytest.raises(AuthenticationError):
            await card.scores(song)
        for source in ("mixed", "chunilib:export", "chunirec:jp2"):
            with pytest.raises(MissingScoreSnapshot):
                await card.scores(song, source)
    assert (await service.get(11, "chunilib:export")).payload == saved


@pytest.mark.asyncio
async def test_mixed_profiles_prefer_jp2_and_preserve_legacy_jp(catalog):
    service = PlayerSourceService(catalog)
    item = record(id="3763d63650af415b", score=1010000)
    await save_chunirec(catalog, item, region="jp")
    data, _ = await service.records(11, "mixed")
    assert [r["score"] for r in data["records"]] == [1010000]
    await save_chunirec(catalog, {**item, "score": 995000})
    data, _ = await service.records(11, "mixed")
    assert [r["score"] for r in data["records"]] == [995000]
    await service.import_chunilib(11, player_data(export_row()))
    data, _ = await service.records(11, "mixed")
    assert data["records"][0]["score_pair"] == (1004200, 995000)
    await service.unlink(11, "chunirec:jp2")
    data, _ = await service.records(11, "mixed")
    assert data["records"][0]["score_pair"] == (1004200, 1010000)
    await service.unlink(11, "chunirec:jp")
    data, _ = await service.records(11, "mixed")
    assert [r["score"] for r in data["records"]] == [1004200]
    await service.unlink(11, "chunilib:export")
    with pytest.raises(SourceError):
        await service.records(11, "mixed")


@pytest.mark.asyncio
async def test_export_variants_keep_explicit_played_zero_and_one_best_per_chart(
    catalog,
):
    service = PlayerSourceService(catalog)
    imported = await service.import_chunilib(
        11,
        player_data(
            {
                "id": "00226",
                "diff": "EXPERT",
                "title": "Garakuta Doll Play",
                "score": 0,
                "isPlayed": True,
            },
            export_row(idx="00226", score=990000),
            export_row(idx=226, score=999000, isClear=True),
            export_row(idx=3038, score=0, isPlayed=False),
        ),
    )
    assert imported["mapped"] == 2 and imported["unmapped"] == 0
    data, _ = await service.records(11, "mixed")
    scores = {r["diff"]: r for r in data["records"]}
    assert scores["MAS"]["score"] == 999000 and scores["MAS"]["is_clear"]
    assert scores["EXP"]["score"] == 0
    assert scores["EXP"]["source_ids"] == ("00226",)
    async with catalog.read_sessionmaker() as session:
        rows = (await session.scalars(select(PersonalBest))).all()
    assert sorted(r.score for r in rows) == [0, 999000]


def test_personal_commands_offer_no_source_switch():
    from chuni_penguin.cogs.v2_players import PlayersCog

    for command in (
        PlayersCog.b50,
        PlayersCog.recent,
        PlayersCog.sync,
        PlayersCog.compare,
        PlayersCog.score,
    ):
        assert command.get_parameter("source") is None


@pytest.mark.asyncio
async def test_account_lookup_rejects_old_sources_even_for_owner(catalog):
    from chuni_penguin.cogs.v2_players import PlayersCog

    service = PlayerSourceService(catalog)
    await save_chunirec(catalog, record(id="3763d63650af415b", score=1007500))
    await service.import_chunilib(
        11, player_data(export_row(idx="00226", score=1006000))
    )
    mixed, _ = await service.records(11, "mixed")
    assert mixed["records"][0]["score_pair"] == (1006000, 1007500)
    ctx = ctx_for(catalog)
    cog = PlayersCog.__new__(PlayersCog)
    cog.bot = ctx.bot
    cog.sources = service
    for source in ("mixed", "chunilib:export", "chunirec:jp2", "chunirec:jp"):
        with pytest.raises(SourceError, match="CHUNITHM-NET"):
            await cog.source_rows(ctx, source)
        for query in ("id:226", "#226", "00226", "3763d63650af415b", "doll play"):
            with pytest.raises(SourceError, match="CHUNITHM-NET"):
                await cog.matching_rows(ctx, query, source, "MAS")
    with pytest.raises(AuthenticationError):
        await cog.matching_rows(ctx, "id:226", "net", "MAS")


@pytest.mark.asyncio
async def test_old_card_cannot_read_replaced_imports(catalog):
    service = PlayerSourceService(catalog)
    async with catalog.read_sessionmaker() as session:
        song = await session.get(Song, 226)
    card = SongDetailsData(ctx_for(catalog))
    for score in (1004200, 1007700):
        await service.import_chunilib(11, player_data(export_row(score=score)))
        mixed, _ = await service.records(11, "mixed")
        assert mixed["records"][0]["score"] == score
        with pytest.raises(MissingScoreSnapshot):
            await card.scores(song, "mixed")
        with pytest.raises(AuthenticationError):
            await card.scores(song)
