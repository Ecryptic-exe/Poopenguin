"""Exercise the NET invalidation window on both sides of final validation."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from chuni_penguin.adapters import utils
from chuni_penguin.adapters.chunithm_net import adapter
from chuni_penguin.database import Cookie, Song
from chuni_penguin.services.native_scores import AccountChanged
from chuni_penguin.services.net_scores import invalidate_net_database, song_scores
from chuni_penguin.services.net_session import clear_net_session, record_net_login
from chuni_penguin.services.net_sync import sync_slot
from chuni_penguin.ui.panel import session_for
from tests import test_net_workflow as workflow
from tests.test_net_song_card import best
from tests.test_panels import interaction

base = workflow.base
player = workflow.player


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["sync", "logout", "relogin"])
@pytest.mark.parametrize("pause", ["response", "before_upsert"])
async def test_late_owner_result_cannot_publish_or_write(player, monkeypatch, change, pause):
    database = player.bot.database
    other = SimpleNamespace(bot=player.bot, author=SimpleNamespace(id=22))
    async with database.read_sessionmaker.begin() as db:
        db.add(Cookie(discord_id=22, cookie="#LWP-Cookies-2.0 other"))
        song = await db.get(Song, 120)
        db.expunge(song)

    lookup = player.net.get_personal_bests_on_song
    lookup.return_value = [best(120, "MAS", 975000)]
    independent = await song_scores(other, song)
    lookup.return_value = [best(120, "MAS", 981111), best(120, "EXP", 982222)]
    first = await workflow.query(player, "id:120", "en-US")
    assert "981,111" in first["embeds"][0].description
    old_page = session_for(player).active_view

    # Force a fresh request while keeping the old two-page card open.
    invalidate_net_database(database, 11)
    entered, release = asyncio.Event(), asyncio.Event()

    async def gate(stage):
        if pause == stage:
            entered.set()
            await release.wait()

    class PendingAdapter(adapter.ChunithmNetAdapter):
        def __init__(self):
            self.database = database
            self.discord_id = 11

        @property
        def lwp_cookie_jar(self):
            return "#LWP-Cookies-2.0 fixture"

        async def get_personal_bests_on_song(self, song_id, *, validate_page):
            assert song_id == 120 and validate_page
            await gate("response")
            return await self._process_records([best(120, "MAS", 993333)])

    async def staged(db, records):
        return list(records)

    async def before_upsert(db, records):
        # Real process_records awaits catalog hydration before issuing the write.
        await gate("before_upsert")
        return list(records)

    monkeypatch.setattr(adapter, "hydrate_records", staged)
    monkeypatch.setattr(utils, "hydrate_records", before_upsert)
    writes = AsyncMock(return_value=[])
    database.personal_bests = SimpleNamespace(upsert_personal_bests=writes)
    database.songs = SimpleNamespace(set_available=AsyncMock())
    database.charts = SimpleNamespace(set_available=AsyncMock())
    accounts = player.bot.chunithm_networks
    normal = accounts.network
    monkeypatch.setattr(accounts, "network", lambda *a, **kw: nullcontext(PendingAdapter()))
    pending = asyncio.create_task(song_scores(player, song))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        monkeypatch.setattr(accounts, "network", normal)
        if change == "sync":
            with sync_slot(database, 11):
                pass
        else:
            # Simulate a completed account change, not the login command or its lock.
            cookie = "" if change == "logout" else "#LWP-Cookies-2.0 replacement"
            async with database.read_sessionmaker.begin() as db:
                saved = await db.get(Cookie, 11)
                saved.cookie = cookie
            if change == "logout":
                clear_net_session(database, 11)
            else:
                record_net_login(database, 11, cookie, None)
            invalidate_net_database(database, 11)

        lookup.return_value = [best(120, "MAS", 964444)]
        if change != "logout":
            replacement = await song_scores(player, song)
            assert replacement.records[0].score == 964444
    finally:
        release.set()
        outcome = (await asyncio.gather(pending, return_exceptions=True))[0]

    assert isinstance(outcome, AccountChanged), outcome
    click = interaction(player)
    await old_page.to_next_page.callback(click)
    payload = click.response.edit_message.await_args.kwargs
    assert payload["embeds"] == [] and payload["content"]
    assert await song_scores(other, song) is independent
    if change == "logout":
        with pytest.raises(AccountChanged):
            await song_scores(player, song)
    else:
        assert await song_scores(player, song) is replacement
        fresh = await workflow.query(player, "id:120", "en-US")
        assert "964,444" in fresh["embeds"][0].description
    assert lookup.await_count == (2 if change == "logout" else 3)
    assert not writes.await_count, [
        (call.args[0], [record.score for record in call.args[2]])
        for call in writes.await_args_list
    ]
