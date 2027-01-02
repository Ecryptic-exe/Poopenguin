"""Run the upstream All 30 scenarios with in-memory NET data and no Discord client."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete

from chuni_penguin.config import Config, use_config
from chuni_penguin.database import Cookie
from chuni_penguin.renderers import b50
from chuni_penguin.services.net_sync import sync_slot
from chuni_penguin.ui.entrypoints import account_entry
from chuni_penguin.ui.panel import session_for, show_account
from tests import test_account_all30 as scenarios
from tests.test_explicit_song_id import ctx as base_context
from tests.test_net_account_routes import button
from tests.test_panels import assert_rows, interaction

base = base_context
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def account(base, monkeypatch, tmp_path):
    bot = base.bot
    sessions = bot.database.read_sessionmaker

    async def merge(row):
        async with sessions.begin() as db:
            return await db.merge(row)

    # The song lookup fixture starts signed in. Each upstream case owns its login.
    async with sessions.begin() as db:
        await db.execute(delete(Cookie).where(Cookie.discord_id == base.author.id))
    bot.database.writer = SimpleNamespace(merge=merge)
    bot.services.users.save_user_config = AsyncMock()
    commands = {cmd.name: cmd for cmd in bot.get_cog("V2Players").get_app_commands()}
    commands["account"] = account_entry
    bot.tree.get_command = commands.get
    base.command = account_entry
    base.interaction.locale = None
    monkeypatch.setattr(b50, "CACHE_DIR", tmp_path)
    yield base
    view = session_for(base).active_view
    if view is not None:
        view.stop()


@pytest.mark.parametrize(
    "scenario",
    [
        scenarios.test_all30_combines_new_and_old_charts_from_default_account,
        scenarios.test_all30_requires_net_and_never_uses_an_imported_source,
        scenarios.test_all30_respects_privacy_and_keeps_best50_separate,
    ],
)
async def test_all30_with_offline_account(account, monkeypatch, scenario):
    with use_config(Config.from_mapping({"fun": {"language": "chinese"}})):
        await scenario(account, monkeypatch)


async def test_all30_refresh_rechecks_permissions_and_rejects_retired_cards(
    account, monkeypatch
):
    await account.bot.database.writer.merge(
        Cookie(discord_id=account.author.id, cookie="#LWP-Cookies-2.0 fixture")
    )

    async def render(ctx, *, all30):
        assert all30 and ctx._panel_private and ctx.command.name == "b50"
        await ctx.respond_or_edit("Fixture All 30")

    request = AsyncMock(side_effect=render)
    monkeypatch.setattr(account.bot.get_cog("V2Players").best, "_catalog_b30", request)
    view = await show_account(account)
    with sync_slot(account.bot.database, account.author.id):
        await button(view, "all30").callback(interaction(account))
        request.assert_not_awaited()

    session = session_for(account)
    await button(session.active_view, "all30").callback(interaction(account))
    assert_rows(session.active_view)
    request.assert_awaited_once()
    refresh = button(session.active_view, "refresh")
    await refresh.callback(interaction(account))
    assert request.await_count == 2

    stale = interaction(account)
    await refresh.callback(stale)
    assert stale.response.send_message.await_args.kwargs["ephemeral"]
    assert request.await_count == 2

    permission = account.bot.services.permissions.check
    permission.reset_mock()
    permission.return_value = False
    await button(session.active_view, "refresh").callback(interaction(account))
    permission.assert_awaited_once()
    assert request.await_count == 2
