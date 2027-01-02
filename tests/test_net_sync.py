"""Synthetic foreground requests only. Never open an HTTP session."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from chuni_penguin.adapters.chunithm_net import ChunithmNetAdapter
from chuni_penguin.adapters.errors import AuthenticationError, MaintenanceError
from chuni_penguin.database import PlayerSource
from chuni_penguin.services.dailyupdate import History, SnapshotStorageError
from chuni_penguin.services.native_scores import PartialScoreSync
from chuni_penguin.services.net_sync import SyncBusy
from chuni_penguin.services.player_sources import PlayerSourceService, SourceError
from tests.test_dailyupdate import context, make_cog, snapshot
from tests.test_phase1 import database as database_fixture

database = database_fixture
pytestmark = pytest.mark.asyncio


class Client(ChunithmNetAdapter):
    def __init__(self, database, owner):
        self.database = database
        self.discord_id = owner
        self.get_minimal_profile = AsyncMock()
        self.get_recent_scores = AsyncMock(return_value=[])
        self.get_all_personal_bests = AsyncMock(return_value=[])

    @asynccontextmanager
    async def connect(self):
        yield self


async def test_manual_daily_exclusion_and_invalidation(database, tmp_path, monkeypatch):
    cog, _ = make_cog(tmp_path)
    cog.accounts.database = database
    service = PlayerSourceService(database)
    entered, release = asyncio.Event(), asyncio.Event()

    async def fetch(*args):
        entered.set()
        await release.wait()
        return snapshot()

    monkeypatch.setattr("chuni_penguin.cogs.chunithm.dailyupdate.fetch_snapshot", fetch)
    monkeypatch.setattr(cog, "_cookie", AsyncMock(return_value="synthetic"))
    task = asyncio.create_task(cog._capture(123, context()))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        assert service.native_sync_active(123)
        with pytest.raises(SourceError, match="already in progress"):
            await service.sync_native(123, "net", Client(database, 123).connect())
        with pytest.raises(SyncBusy):
            await cog._capture(123, context())
        other = Client(database, 456)
        assert await service.sync_native(456, "net", other.connect()) == (
            other.NAME,
            0,
            0,
        )
        assert (await service.get(456, "net")).synced_at
        database._net_song_scores = {(123, 9): object(), (456, 9): object()}
    finally:
        release.set()
        await task
    assert list(database._net_song_scores) == [(456, 9)]
    assert not service.native_sync_active(123)


@pytest.mark.parametrize(
    "error",
    [TimeoutError, MaintenanceError, AuthenticationError, asyncio.CancelledError],
)
async def test_failed_reads_keep_last_success_and_imports(database, error):
    service = PlayerSourceService(database)
    client = Client(database, 123)
    for source in ("net", "chunilib:export", "chunirec:jp2"):
        await database.writer.add(
            PlayerSource(
                discord_id=123,
                source=source,
                status="synced",
                synced_at="old",
                payload="{}",
            )
        )
    client.get_recent_scores.side_effect = error()
    with pytest.raises(error):
        await service.sync_native(123, "net", client.connect())
    for source in ("net", "chunilib:export", "chunirec:jp2"):
        row = await service.get(123, source)
        assert row.status == ("failed" if source == "net" else "synced")
        assert row.synced_at == "old" and row.payload == "{}"
    assert not service.native_sync_active(123)


async def test_interrupted_best_list_discards_staged_plays(database, monkeypatch):
    client = Client(database, 123)
    service = PlayerSourceService(database)
    hydrate = AsyncMock(return_value=[object()])
    process = AsyncMock()
    monkeypatch.setattr(
        "chuni_penguin.adapters.chunithm_net.adapter.hydrate_records", hydrate
    )
    monkeypatch.setattr(
        "chuni_penguin.adapters.chunithm_net.adapter.process_records", process
    )

    async def recent():
        return await client._process_records([object()])

    client.get_recent_scores = recent
    client.get_detailed_recent_score = AsyncMock()
    client.get_all_personal_bests.side_effect = TimeoutError
    with pytest.raises(PartialScoreSync):
        await service.sync_native(123, "net", client.connect())
    hydrate.assert_awaited_once()
    process.assert_not_awaited()
    row = await service.get(123, "net")
    assert row.status.startswith("partial") and row.synced_at is None


async def test_reject_other_sources_and_owners(database):
    service = PlayerSourceService(database)
    client = Client(database, 456)
    for source in ("kamaitachi", "net"):
        with pytest.raises(SourceError):
            await service.sync_native(123, source, client.connect())
    client.get_minimal_profile.assert_not_awaited()


async def test_truncated_daily_does_not_replace_full_history(tmp_path, monkeypatch):
    cog, _ = make_cog(tmp_path)
    monkeypatch.setattr(
        "chuni_penguin.services.dailyupdate.current_time",
        lambda: snapshot().captured_at,
    )
    cog.store.save(123, History(), snapshot())
    assert cog.store.load(123).windows["2026-10-28"].latest == snapshot()
    path = tmp_path / "123.json"
    before = path.read_bytes()
    truncated = snapshot(hour=14)
    truncated.charts.popitem()
    monkeypatch.setattr(
        "chuni_penguin.cogs.chunithm.dailyupdate.fetch_snapshot",
        AsyncMock(return_value=truncated),
    )
    with pytest.raises(SnapshotStorageError):
        await cog._capture(123, context())
    assert path.read_bytes() == before


async def test_full_read_then_empty_or_cancelled_does_not_advance(database):
    from sqlalchemy import select

    from chuni_penguin.database import PersonalBest as StoredBest
    from chuni_penguin.types import (
        Chart,
        ClearLamp,
        ComboLamp,
        Difficulty,
        PersonalBest,
        Song,
    )

    service = PlayerSourceService(database)
    client = Client(database, 123)

    async def bests(*, validate_pages):
        assert validate_pages
        return await client._process_records(
            [
                PersonalBest(
                    song=Song(id=900000001, title="Offline fixture"),
                    chart=Chart(difficulty=Difficulty.master, level="14"),
                    score=1009000,
                    clear_lamp=ClearLamp.clear,
                    combo_lamp=ComboLamp.none,
                )
            ]
        )

    client.get_all_personal_bests = bests
    assert await service.sync_native(123, "net", client.connect()) == (
        client.NAME,
        0,
        1,
    )
    previous = (await service.get(123, "net")).synced_at
    assert previous
    client.get_all_personal_bests = AsyncMock(return_value=[])
    with pytest.raises(PartialScoreSync):
        await service.sync_native(123, "net", client.connect())
    assert (await service.get(123, "net")).synced_at == previous
    entered = asyncio.Event()

    async def interrupted():
        entered.set()
        await asyncio.Event().wait()

    client.get_recent_scores = interrupted
    task = asyncio.create_task(service.sync_native(123, "net", client.connect()))
    await asyncio.wait_for(entered.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not service.native_sync_active(123)
    assert (await service.get(123, "net")).synced_at == previous
    async with database.read_sessionmaker() as session:
        assert await session.scalar(select(StoredBest.score)) == 1009000


async def test_sync_command_uses_owner_net_and_private_reply(database):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from chuni_penguin.cogs.chunithm.score_sync import ScoreSyncCog
    from chuni_penguin.config import Config, use_config

    client = Client(database, 123)
    accounts = SimpleNamespace(
        network=Mock(side_effect=lambda *args, **kwargs: client.connect())
    )
    cog = ScoreSyncCog(
        SimpleNamespace(services=SimpleNamespace(database=database, accounts=accounts))
    )
    ctx = context()
    with use_config(Config.from_mapping({})):
        await cog._sync_impl(ctx)
        ctx.defer.assert_awaited_once_with(ephemeral=True)
        accounts.network.assert_called_once_with(ctx, chunithm_net=True)
        assert "Personal bests 0" in ctx.respond_or_edit.call_args.args[0]
        client.get_minimal_profile.side_effect = AuthenticationError("private")
        await cog._sync_impl(ctx)
        assert ctx.respond_or_edit.call_args.args == ("Run /login again.",)


async def test_stale_chunirec_sync_never_opens_vault(database):
    service = PlayerSourceService(database)
    with pytest.raises(SourceError):
        await service.sync_chunirec(123)
    assert service._vault is None


async def test_cancel_during_cache_commit_drains_before_unlock(
    database, tmp_path, monkeypatch
):
    service = PlayerSourceService(database)
    client = Client(database, 123)
    cog, _ = make_cog(tmp_path)
    cog.accounts.database = database
    committing, release = asyncio.Event(), asyncio.Event()

    async def bests(*, validate_pages):
        return await client._process_records([object()])

    async def commit(*args):
        committing.set()
        await release.wait()
        return []

    client.get_all_personal_bests = bests
    monkeypatch.setattr(
        "chuni_penguin.adapters.chunithm_net.adapter.hydrate_records",
        AsyncMock(return_value=[object()]),
    )
    monkeypatch.setattr(
        "chuni_penguin.adapters.chunithm_net.adapter.process_records", commit
    )
    task = asyncio.create_task(service.sync_native(123, "net", client.connect()))
    try:
        await asyncio.wait_for(committing.wait(), 3)
        task.cancel()
        await asyncio.sleep(0)
        assert service.native_sync_active(123)
        with pytest.raises(SyncBusy):
            await cog._capture(123, context())
        database._net_song_scores = {(123, 9): object()}
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not database._net_song_scores
    assert not service.native_sync_active(123)
    assert (await service.get(123, "net")).synced_at is None
