"""NET account transitions with a real in-memory writer and synthetic adapters."""

import asyncio
from collections import defaultdict
from contextlib import nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from chuni_penguin.application.offline import deny_network
from chuni_penguin.config import Config

if TYPE_CHECKING:
    from chuni_penguin.bot import ChuniBot

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def account(monkeypatch):
    monkeypatch.setattr(
        "chuni_penguin.config._default_settings", Config.from_mapping({})
    )
    attempts = []
    with deny_network(attempts):
        from chuni_penguin.cogs.chunithm import auth
        from chuni_penguin.database import Cookie
        from chuni_penguin.services import net_scores
        from chuni_penguin.services.database import CookieQueries, WriterQueue
        from chuni_penguin.web import routes

        engine = create_async_engine("sqlite+aiosqlite://")
        async with engine.begin() as connection:
            await connection.run_sync(
                Cookie.metadata.tables[Cookie.__tablename__].create
            )
        writer = WriterQueue(engine)
        writer.start()
        try:
            db = SimpleNamespace(
                writer=writer, cookies=CookieQueries(writer, async_sessionmaker(engine))
            )
            await writer.add(
                Cookie(discord_id=11, cookie="previous", is_supporter=True)
            )
            client = SimpleNamespace(
                get_minimal_profile=AsyncMock(),
                lwp_cookie_jar="replacement",
                logout=AsyncMock(),
            )
            networks = SimpleNamespace(
                user_locks=defaultdict(asyncio.Lock),
                active_users={},
                chunithm_net_limiter=None,
                _network_unlocked=lambda *a, **kw: nullcontext(client),
            )
            bot = SimpleNamespace(
                services=SimpleNamespace(accounts=networks, database=db),
                database=db,
                utils=None,
                chunithm_networks=networks,
                dispatch=Mock(),
            )
            ctx = SimpleNamespace(
                bot=bot,
                author=SimpleNamespace(id=11, name="Fixture"),
                message=SimpleNamespace(id=7),
                channel=SimpleNamespace(id=2),
                command=None,
                interaction=None,
                guild=None,
                invoked_with="account",
                invoked_parents=[],
                typing=nullcontext,
                reply=AsyncMock(),
                respond_or_edit=AsyncMock(),
            )
            stale_cards = {11, 22}

            def invalidate(database, user_id):
                assert database is db and networks.user_locks[user_id].locked()
                stale_cards.remove(user_id)

            original_invalidate = net_scores.invalidate_net_database
            monkeypatch.setattr(net_scores, "invalidate_net_database", invalidate)
            monkeypatch.setattr(
                auth, "ChunithmNetAdapter", lambda *a, **kw: nullcontext(client)
            )
            monkeypatch.setattr(auth, "is_valid_clal", lambda _: True)
            monkeypatch.setattr(routes, "is_valid_clal", lambda _: True)
            monkeypatch.setattr("chuni_penguin.logging.logger", AsyncMock())
            monkeypatch.setattr(auth, "logger", AsyncMock())
            yield SimpleNamespace(
                cog=auth.AuthCog(cast("ChuniBot", bot)),
                ctx=ctx,
                auth=auth,
                routes=routes,
                db=db,
                networks=networks,
                client=client,
                stale=stale_cards,
                original_invalidate=original_invalidate,
            )
        finally:
            await writer.stop()
    assert not attempts


async def test_web_login_waits_for_verification_before_invalidating(
    account, monkeypatch
):
    from chuni_penguin.ui import panel

    ctx, cog = account.ctx, account.cog
    finish = AsyncMock()
    monkeypatch.setattr(panel, "finish_login", finish)
    monkeypatch.setattr(
        account.auth,
        "LoginFlowView",
        Mock(return_value=SimpleNamespace(start=AsyncMock())),
    )

    async def submit(event, **kwargs):
        request = SimpleNamespace(
            config_dict={"bot": ctx.bot, "goatcounter": None},
            headers={"Content-Type": "application/json"},
            json=AsyncMock(
                return_value={
                    "otp": event.removeprefix("chunithm_login_"),
                    "clal": "synthetic",
                }
            ),
        )
        response = await account.routes.login(request)
        assert response.status == 200
        ctx.bot.dispatch.assert_called_once_with(event, "synthetic")
        assert (await account.db.cookies.get_by_discord_id(11)).cookie == "previous"
        assert account.stale == {11, 22}
        return ctx.bot.dispatch.call_args.args[1]

    ctx.bot.wait_for = submit
    await cog.login.callback(cog, ctx)
    finish.assert_awaited_once()
    saved = await account.db.cookies.get_by_discord_id(11)
    assert saved.cookie == "replacement" and saved.is_supporter
    assert account.stale == {22}


@pytest.mark.parametrize("action", ["login", "logout", "remote_expired"])
async def test_only_the_changed_account_loses_old_cards(account, action):
    cog = account.cog
    if action == "login":
        await cog.login.callback(cog, account.ctx, "synthetic")
    else:
        if action == "remote_expired":
            account.client.logout.side_effect = account.auth.AuthenticationError()
        await cog.logout.callback(
            cog, account.ctx, invalidate=action == "remote_expired"
        )
    saved = await account.db.cookies.get_by_discord_id(11)
    assert saved.cookie == ("replacement" if action == "login" else "")
    assert saved.is_supporter
    assert account.stale == {22}


async def test_rejected_login_and_busy_logout_keep_current_account(account):
    from discord.ext import commands

    cog, ctx = account.cog, account.ctx
    account.client.get_minimal_profile.side_effect = account.auth.AuthenticationError()
    with pytest.raises(commands.CommandError):
        await cog.login.callback(cog, ctx, "synthetic")
    account.networks.active_users[11] = 1
    await cog.logout.callback(cog, ctx)
    ctx.reply.assert_awaited_once()
    assert (await account.db.cookies.get_by_discord_id(11)).cookie == "previous"
    assert account.stale == {11, 22}


async def test_failed_write_leaves_current_cards_usable(account, monkeypatch):
    failed = AsyncMock(side_effect=RuntimeError("fixture rollback"))
    monkeypatch.setattr(account.db, "writer", SimpleNamespace(execute=failed))
    with pytest.raises(RuntimeError, match="fixture rollback"):
        await account.cog.logout.callback(account.cog, account.ctx)
    assert (await account.db.cookies.get_by_discord_id(11)).cookie == "previous"
    assert account.stale == {11, 22}


@pytest.mark.parametrize("login", [True, False])
async def test_cancelled_account_write_finishes_before_unlock(
    account, monkeypatch, login
):
    started, release = asyncio.Event(), asyncio.Event()
    writer, cog, ctx = account.db.writer, account.cog, account.ctx
    execute = writer.execute

    def pause(statement):
        async def delayed(session):
            started.set()
            await release.wait()
            return await session.execute(statement)

        return writer.execute_fn(delayed)

    monkeypatch.setattr(account.db, "writer", SimpleNamespace(execute=pause))
    command = (
        cog.login.callback(cog, ctx, "synthetic")
        if login
        else cog.logout.callback(cog, ctx)
    )
    pending = asyncio.create_task(command)
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        for _ in range(2):
            pending.cancel()
            await asyncio.sleep(0)
        held = account.networks.user_locks[11].locked()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await execute(select(1))
    saved = await account.db.cookies.get_by_discord_id(11)
    assert saved.cookie == ("replacement" if login else "")
    assert held and not account.networks.user_locks[11].locked()
    assert account.stale == {22}


async def test_same_login_data_still_invalidates_warm_card_and_late_reader(
    account, monkeypatch
):
    from chuni_penguin.database import Song
    from chuni_penguin.services import net_scores
    from chuni_penguin.services.song_details import SongDetailsData

    monkeypatch.setattr(
        net_scores, "invalidate_net_database", account.original_invalidate
    )
    cog, ctx, client = account.cog, account.ctx, account.client
    ready, release = asyncio.Event(), asyncio.Event()
    block_next = False

    cookies = account.db.cookies

    async def read_cookie(uid):
        row = await cookies.get_by_discord_id(uid)
        if block_next:
            ready.set()
            await release.wait()
        return row

    account.db.cookies = SimpleNamespace(get_by_discord_id=read_cookie)
    account.networks.network = lambda *args, **kwargs: nullcontext(client)
    song = Song(id=120, available=True)
    client.NAME = "CHUNITHM International"
    client.lwp_cookie_jar = "#LWP-Cookies-2.0\nsynthetic"
    client.get_personal_bests_on_song = AsyncMock(
        side_effect=[
            [SimpleNamespace(song=song, score=980000)],
            [SimpleNamespace(song=song, score=999000)],
        ]
    )
    card = SongDetailsData(ctx)
    try:
        await cog.login.callback(cog, ctx, "synthetic")
        assert (await card.scores(song)).records[0].score == 980000
        assert (await card.scores(song)).records[0].score == 980000
        client.get_personal_bests_on_song.assert_awaited_once()
        block_next = True
        late = asyncio.create_task(card.scores(song))
        try:
            await asyncio.wait_for(ready.wait(), timeout=2)
            await cog.login.callback(cog, ctx, "synthetic")
        finally:
            block_next = False
            release.set()
        with pytest.raises(account.auth.AuthenticationError):
            await late
        assert (await card.scores(song)).records[0].score == 999000
        await cog.logout.callback(cog, ctx)
        with pytest.raises(account.auth.AuthenticationError):
            await card.scores(song)
        assert client.get_personal_bests_on_song.await_count == 2
    finally:
        await card.close()
