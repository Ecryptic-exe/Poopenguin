"""Invalidate an owner lookup after enqueue, before its SQLite transaction begins."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from chuni_penguin.adapters.chunithm_net import ChunithmNetAdapter
from chuni_penguin.database import Cookie, PersonalBest, Song
from chuni_penguin.services.database import WriterQueue
from chuni_penguin.services.native_scores import AccountChanged
from chuni_penguin.services.net_scores import (
    cached_song_result,
    invalidate_net_database,
    song_scores,
)
from chuni_penguin.types import Chart, ClearLamp, ComboLamp, Difficulty
from chuni_penguin.types import PersonalBest as NetBest
from chuni_penguin.types import Song as NetSong
from tests.test_phase1 import database as database_fixture

database = database_fixture


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change", ["current", "invalidated", "owner_replaced", "while_writing"]
)
async def test_net_score_waiting_in_writer_queue(database, monkeypatch, change):
    from sqlalchemy import update
    from sqlalchemy.ext.asyncio import AsyncSession

    invalidate = change != "current"
    owner, sid = 11, 900000001
    old, new = 981111, 993333
    cookie = "#LWP-Cookies-2.0 fixture"
    await database.writer.add(Cookie(discord_id=owner, cookie=cookie))
    await database.writer.add(
        PersonalBest(
            discord_id=owner,
            network=ChunithmNetAdapter.NAME,
            song_id=sid,
            difficulty="MAS",
            score=old,
        )
    )
    async with database.read_sessionmaker() as db:
        song = await db.get(Song, sid)

    class OfflineNet(ChunithmNetAdapter):
        def __init__(self):
            self.database = database
            self.discord_id = owner

        @property
        def lwp_cookie_jar(self):
            return cookie

        async def get_personal_bests_on_song(self, song_id, *, validate_page):
            assert song_id == sid and validate_page
            record = NetBest(
                song=NetSong(id=sid, title=song.title),
                chart=Chart(difficulty=Difficulty.master),
                score=new,
                clear_lamp=ClearLamp.clear,
                combo_lamp=ComboLamp.none,
            )
            return await self._process_records([record])

    def network(ctx, uid, *, kamaitachi, chunithm_net):
        assert uid == ctx.author.id == owner and chunithm_net and not kamaitachi
        return nullcontext(OfflineNet())

    bot = SimpleNamespace(
        services=SimpleNamespace(database=database),
        chunithm_networks=SimpleNamespace(network=network),
    )
    ctx = SimpleNamespace(bot=bot, author=SimpleNamespace(id=owner))
    entered, queued, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def hold_writer(session):
        entered.set()
        await release.wait()
        if change == "owner_replaced":
            # A different login reached the DB before the old score batch,
            # while the cache invalidation callback has not run yet.
            await session.execute(
                update(Cookie)
                .where(Cookie.discord_id == owner)
                .values(cookie=cookie + " replaced")
            )

    execute = AsyncSession.execute

    async def observe_sql(session, statement, *args, **kwargs):
        result = await execute(session, statement, *args, **kwargs)
        if change == "while_writing" and getattr(statement, "is_insert", False):
            invalidate_net_database(database, owner)
        return result

    monkeypatch.setattr(AsyncSession, "execute", observe_sql)

    enqueue = WriterQueue.execute_fn

    def observe(writer, fn, *, transaction=True):
        future = enqueue(writer, fn, transaction=transaction)
        if writer is database.writer and transaction:
            queued.set()
        return future

    blocker = database.writer.execute_fn(hold_writer)
    pending = None
    try:
        async with asyncio.timeout(5):
            await entered.wait()
            # execute_fn returns its future only after putting the real write on the queue.
            with monkeypatch.context() as patch:
                patch.setattr(WriterQueue, "execute_fn", observe)
                pending = asyncio.create_task(song_scores(ctx, song))
                await queued.wait()
                assert not pending.done() and not blocker.done()
                if change == "invalidated":
                    invalidate_net_database(database, owner)
    finally:
        release.set()
        async with asyncio.timeout(5):
            await blocker
            if pending is not None:
                (outcome,) = await asyncio.gather(pending, return_exceptions=True)

    key = (owner, ChunithmNetAdapter.NAME, sid, "MAS")
    async with database.read_sessionmaker() as db:
        stored = await db.get(PersonalBest, key)
        assert stored.score == (old if invalidate else new), (change, stored.score)
    cached = cached_song_result(database, owner, sid)
    if invalidate:
        assert isinstance(outcome, AccountChanged), outcome
        assert cached is None
    else:
        assert outcome.records[0].score == new
        assert cached is outcome
