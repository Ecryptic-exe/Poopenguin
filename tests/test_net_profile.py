"""Verify the transient profile through actual account, login and sync callbacks."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from chuni_penguin.adapters.chunithm_net import ChunithmNetAdapter
from chuni_penguin.adapters.errors import AuthenticationError, MaintenanceError
from chuni_penguin.database import Cookie, PlayerSource
from chuni_penguin.services import net_scores
from chuni_penguin.services.native_scores import AccountChanged, PartialScoreSync
from chuni_penguin.services.player_sources import PlayerSourceService
from chuni_penguin.types import Profile, RatingSystem, RatingType
from chuni_penguin.ui.account_state import (
    account_embed,
    load_account_state,
    partial_sync_notice,
)
from tests.test_net_auth import account as auth_fixture

account = auth_fixture
pytestmark = pytest.mark.asyncio
JAR = "#LWP-Cookies-2.0\nsynthetic"
PREVIOUS = "2026-10-15T01:00:00+08:00"


def profile(name, rating):
    return Profile(
        username=name,
        rating_systems=[
            RatingSystem(type=RatingType.naive, value=17.99),
            RatingSystem(type=RatingType.in_game, value=rating),
        ],
    )


class Client(ChunithmNetAdapter):
    def __init__(self):
        self.discord_id = 11
        self.get_minimal_profile = AsyncMock(return_value=profile("Synced", 15.68))
        self.get_recent_scores = AsyncMock(return_value=[])
        self.get_all_personal_bests = AsyncMock(return_value=[object()])


@pytest_asyncio.fixture
async def env(account, monkeypatch):
    async def prepare(db):
        connection = await db.connection()
        await connection.run_sync(
            PlayerSource.metadata.tables[PlayerSource.__tablename__].create
        )
        return connection.engine

    db, ctx = account.db, account.ctx
    engine = await db.writer.execute_fn(prepare)
    db.read_sessionmaker = ctx.bot.begin_db_read = async_sessionmaker(engine)
    monkeypatch.setattr(
        net_scores, "invalidate_net_database", account.original_invalidate
    )
    account.client.lwp_cookie_jar = JAR
    account.client.get_minimal_profile.return_value = profile("PlayerA", 14.35)
    ctx.interaction = SimpleNamespace(user=ctx.author, locale="zh-TW")
    ctx.response = SimpleNamespace(flags=SimpleNamespace(ephemeral=True))
    ctx._panel_private = True
    await db.writer.add(
        PlayerSource(discord_id=11, source="net", synced_at=PREVIOUS, status="synced")
    )
    account.service = PlayerSourceService(db)
    account.net = Client()
    return account


async def state(env):
    source = (await load_account_state(env.ctx)).source("net")
    assert source is not None
    return source


def render(env, source):
    return str(account_embed(env.ctx, source).to_dict())


async def sign_in(env):
    await env.cog.login.callback(env.cog, env.ctx, "synthetic")


async def sync(env):
    return await env.service.sync_native(11, "net", nullcontext(env.net))


async def test_profile_is_private_current_and_never_stored_in_source_rows(env):
    await sign_in(env)
    source = await state(env)
    text = render(env, source)
    assert "PlayerA" in text and "14.35" in text and "17.99" not in text
    env.ctx.response.flags.ephemeral = False
    assert "PlayerA" not in render(env, source)
    env.ctx.response.flags.ephemeral = True
    env.ctx.interaction.user = SimpleNamespace(id=22)
    assert "PlayerA" not in render(env, source)
    env.ctx.interaction.user = env.ctx.author
    await sync(env)
    after = await state(env)
    assert "Synced" in render(env, after) and "15.68" in render(env, after)
    assert "PlayerA" not in render(env, source)
    saved = await env.service.get(11, "net")
    assert (
        saved.payload is None and saved.credential is None and saved.status == "synced"
    )
    assert "synthetic" not in repr(after) and "Synced" not in repr(after)
    env.client.get_minimal_profile.assert_awaited_once()
    env.net.get_minimal_profile.assert_awaited_once()


@pytest.mark.parametrize("payload", ["", "\n", "\n\t  "])
async def test_empty_header_does_not_enable_scores(env, payload):
    await env.db.writer.execute(
        update(Cookie).values(cookie="#LWP-Cookies-2.0" + payload)
    )
    source = await state(env)
    assert source.linked and not source.can_sync and not source.can_token
    assert source.primary_action == "login" and "重新登入" in (source.notice or "")


async def test_expired_session_preserves_last_success_and_login_replaces_it(env):
    await sign_in(env)
    env.net.get_recent_scores.side_effect = AuthenticationError("do not echo")
    with pytest.raises(AuthenticationError):
        await sync(env)
    source = await state(env)
    assert (
        source.primary_action == "login"
        and not source.can_sync
        and not source.can_token
    )
    assert "重新登入" in render(env, source)
    assert "PlayerA" not in render(env, source) and "do not echo" not in render(
        env, source
    )
    row = await env.service.get(11, "net")
    assert row.status == "failed" and row.synced_at == PREVIOUS == source.last_sync
    env.client.get_minimal_profile.return_value = profile("PlayerB", 13.1)
    await sign_in(env)
    current = await state(env)
    assert current.can_sync and not current.needs_attention
    assert "PlayerB" in render(env, current) and "13.10" in render(env, current)
    assert "PlayerA" not in render(env, current)
    env.ctx.interaction = None
    await env.cog.logout.callback(env.cog, env.ctx)
    env.ctx.interaction = SimpleNamespace(user=env.ctx.author, locale="zh-TW")
    assert "PlayerB" not in render(env, current)
    assert not (await state(env)).can_sync


async def test_maintenance_is_not_expiry_and_fresh_profile_is_not_guessed(env):
    await sign_in(env)
    env.net.get_recent_scores.side_effect = MaintenanceError()
    with pytest.raises(MaintenanceError):
        await sync(env)
    source = await state(env)
    assert source.can_sync and source.needs_attention and source.last_sync == PREVIOUS
    assert "Synced" not in render(env, source)
    env.client.get_minimal_profile.return_value = Profile(
        username="", rating_systems=[]
    )
    await sign_in(env)
    text = render(env, await state(env))
    assert "PlayerA" not in text and "Rating" not in text and "Fixture" not in text


async def test_replaced_cookie_and_late_sync_cannot_reuse_a_previous_profile(env):
    await sign_in(env)
    await env.db.writer.execute(update(Cookie).values(cookie=JAR + "-new"))
    assert "PlayerA" not in render(env, await state(env))
    ready, release = asyncio.Event(), asyncio.Event()

    async def bests(**kwargs):
        ready.set()
        await release.wait()
        return [object()]

    env.net.get_all_personal_bests.side_effect = bests
    task = asyncio.create_task(sync(env))
    try:
        await asyncio.wait_for(ready.wait(), timeout=2)
        env.client.get_minimal_profile.return_value = profile("PlayerB", 12.6)
        await sign_in(env)
    finally:
        release.set()
    with pytest.raises(AccountChanged):
        await task
    assert (await env.service.get(11, "net")).synced_at == PREVIOUS
    text = render(env, await state(env))
    assert "PlayerB" in text and "Synced" not in text and "PlayerA" not in text


async def test_partial_reads_do_not_claim_success(env):
    await sign_in(env)
    env.net.get_all_personal_bests.side_effect = TimeoutError
    with pytest.raises(PartialScoreSync) as caught:
        await sync(env)
    for error in [caught.value, PartialScoreSync("NET", 3, 1)]:
        chinese = partial_sync_notice("chinese", error)
        english = partial_sync_notice("english", error)
        assert "已讀取" in chinese and "同步未完成" in chinese and "保留" in chinese
        assert "Sync incomplete" in english and "synced" not in english
    assert (await state(env)).last_sync == PREVIOUS


async def test_limits_expire_at_three_hours_and_old_panels_do_not_reveal_names(
    env, monkeypatch
):
    from chuni_penguin.services import net_session

    now = 0
    monkeypatch.setattr(net_session, "monotonic", lambda: now)
    await sign_in(env)
    previous = await state(env)
    now = 10799
    assert "PlayerA" in render(env, previous)
    now = 10800
    assert "PlayerA" not in render(env, previous)
    assert "Rating" not in render(env, await state(env))
    assert (await state(env)).can_sync
    env.client.get_minimal_profile.assert_awaited_once()
    env.net.get_minimal_profile.assert_not_awaited()


async def test_private_new_response_only_and_owner_checked_at_render(env):
    await sign_in(env)
    source = await state(env)
    env.ctx.response = None
    assert "PlayerA" in render(env, source)
    env.ctx._panel_private = False
    assert "PlayerA" not in render(env, source)
    env.ctx._panel_private = True
    env.ctx.panel_session = SimpleNamespace(
        owner_id=11, message=SimpleNamespace(flags=SimpleNamespace(ephemeral=False))
    )
    assert "PlayerA" not in render(env, source)
    env.ctx.panel_session.owner_id = 22
    env.ctx.panel_session.message.flags.ephemeral = True
    assert "PlayerA" not in render(env, source)


async def test_replaced_login_cannot_repaint_old_account_state(env):
    await sign_in(env)
    previous = await state(env)
    await env.db.writer.execute(update(Cookie).values(cookie=JAR + "-other"))
    assert "PlayerA" not in render(env, await state(env))
    assert "PlayerA" not in render(env, previous)


async def test_expired_late_page_requires_relogin_and_does_not_advance_sync(env):
    from chuni_penguin.services.net_session import active_net_identity

    await sign_in(env)
    env.net.get_all_personal_bests.side_effect = AuthenticationError("private reason")
    with pytest.raises(AuthenticationError):
        await sync(env)
    source = await state(env)
    saved = await env.service.get(11, "net")
    assert not source.can_sync and source.primary_action == "login"
    assert saved.status == "failed" and saved.synced_at == PREVIOUS
    assert active_net_identity(env.db, 11, JAR) is None
    assert active_net_identity(env.db, 22, JAR) is not None
    assert active_net_identity(env.db, 11, JAR + "-other") is not None
    await sign_in(env)
    assert active_net_identity(env.db, 11, JAR) is not None


async def test_rejected_login_and_account_deletion_forget_display_data(env):
    from chuni_penguin.services.net_session import (
        active_net_identity,
        clear_net_session,
        reject_net_session,
    )

    await sign_in(env)
    previous = await state(env)
    reject_net_session(env.db, 11, JAR)
    assert not (await state(env)).can_sync
    assert "PlayerA" not in render(env, previous)
    assert active_net_identity(env.db, 11, "#LWP-Cookies-2.0\n  ") is None
    await sign_in(env)
    fresh = await state(env)
    clear_net_session(env.db, 11)
    assert "PlayerA" not in render(env, fresh)
    assert "Rating" not in render(env, await state(env))


async def test_missing_in_game_rating_and_wrong_owner_never_get_substitutes(env):
    env.client.get_minimal_profile.return_value = profile("NameOnly", float("nan"))
    await sign_in(env)
    output = render(env, await state(env))
    assert "NameOnly" in output and "Rating" not in output and "17.99" not in output
    env.client.discord_id = 22
    env.client.get_minimal_profile.return_value = profile("WrongPlayer", 16.98)
    await sign_in(env)
    output = render(env, await state(env))
    assert (
        "WrongPlayer" not in output
        and "NameOnly" not in output
        and "Rating" not in output
    )


async def test_account_entry_displays_only_the_signed_in_player_without_another_read(
    env, monkeypatch
):
    from chuni_penguin.context import PenguinContext
    from chuni_penguin.ui.entrypoints import account_entry

    await sign_in(env)
    env.ctx.response = None
    env.ctx.interaction.response = SimpleNamespace(defer=AsyncMock())
    env.ctx.interaction.locale = "en-US"
    monkeypatch.setattr(
        PenguinContext, "from_interaction", AsyncMock(return_value=env.ctx)
    )
    callback = cast(Callable[..., Awaitable[None]], account_entry.callback)
    await callback(env.ctx.interaction)
    env.ctx.interaction.response.defer.assert_awaited_once_with(
        ephemeral=True, thinking=True
    )
    reply = env.ctx.respond_or_edit.await_args.kwargs
    assert reply["ephemeral"]
    values = {field.name: field.value for field in reply["embed"].fields}
    assert values["Player"] == "PlayerA" and values["Rating"] == "14.35"
    env.client.get_minimal_profile.assert_awaited_once()
    env.net.get_minimal_profile.assert_not_awaited()


async def test_session_with_no_profile_can_be_filled_by_successful_sync(env):
    await env.db.writer.execute(update(Cookie).values(cookie=JAR))
    assert "Rating" not in render(env, await state(env))
    env.net.get_minimal_profile.return_value = profile("Fresh", 0)
    await sync(env)
    values = {f.name: f.value for f in account_embed(env.ctx, await state(env)).fields}
    assert values["玩家名稱"] == "Fresh" and values["Rating"] == "0.00"
    env.net.get_minimal_profile.assert_awaited_once()
