"""Exercise an actual local command tree and component transitions, without a bot."""

import asyncio
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
import pytest_asyncio
from sqlalchemy import select

from chuni_penguin.cogs.chunithm.auth import AuthCog
from chuni_penguin.cogs.chunithm.dailyupdate import DailyUpdateCog
from chuni_penguin.cogs.chunithm.search import SearchCog
from chuni_penguin.config import Config
from chuni_penguin.database import Cookie
from chuni_penguin.types import (
    Chart,
    ClearLamp,
    ComboLamp,
    Difficulty,
    PersonalBest,
    Song,
)
from chuni_penguin.ui.entrypoints import configure_entrypoints
from chuni_penguin.ui.panel import session_for
from tests.test_explicit_song_id import ctx as base_context
from tests.test_panels import assert_rows, interaction

base = base_context
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def player(base):
    bot = base.bot
    bot.http = None
    bot._connection = SimpleNamespace(_command_tree=None)
    bot.tree = discord.app_commands.CommandTree(bot)
    bot.services.utils = bot.utils
    bot.settings = Config.from_mapping({})
    bot.can_run = AsyncMock(return_value=True)
    bot._before_invoke = bot._after_invoke = None
    bot.offline = True
    prefixes = {}
    bot.get_command = prefixes.get
    bot.add_command = lambda command: prefixes.update({command.name: command})
    bot.services.accounts.user_locks = defaultdict(asyncio.Lock)
    bot.services.accounts.active_users = {}

    async def write(statement):
        async with bot.database.read_sessionmaker.begin() as db:
            await db.execute(statement)

    async def cookie(uid):
        async with bot.database.read_sessionmaker() as db:
            return await db.get(Cookie, uid)

    bot.database.writer = SimpleNamespace(execute=write)
    bot.database.cookies.get_by_discord_id = cookie
    cogs = [bot.get_cog("V2Players"), AuthCog(bot), SearchCog(bot), DailyUpdateCog(bot)]
    bot.get_cog = {cog.qualified_name: cog for cog in cogs}.get
    for cog in cogs:
        for cmd in cog.get_app_commands():
            bot.tree.add_command(cmd)
        for cmd in cog.get_commands():
            cmd.cog = cog
            bot.add_command(cmd)
            if getattr(cmd, "app_command", None):
                bot.tree.add_command(cmd.app_command, override=True)
    configure_entrypoints(bot)
    base.command = bot.tree.get_command("account")
    await base.command.callback(base.interaction)
    yield base
    active = session_for(base).active_view
    if active is not None:
        active.stop()


def button(ctx, action):
    view = session_for(ctx).active_view
    assert_rows(view)
    return next(
        item for item in view.children if getattr(item, "action", None) == action
    )


async def press(ctx, action, locale="zh-TW"):
    event = interaction(ctx)
    event.locale = locale
    event.response.edit_message = AsyncMock()
    await button(ctx, action).callback(event)
    return event


async def query(ctx, song, locale):
    event = await press(ctx, "input:source_scores", locale)
    modal = event.response.send_modal.await_args.args[0]
    assert not modal.inputs["query"].default
    modal.inputs["query"]._value = song
    submit = interaction(ctx)
    submit.locale = locale
    await modal.on_submit(submit)
    modal.stop()
    return ctx.message.payloads[-1]


@pytest.mark.parametrize("locale", ["en-US", "zh-TW"])
async def test_open_net_account_lookup_next_and_return(player, locale):
    tree = player.bot.tree
    for key in ("sync", "logout", "token"):
        assert tree.get_command(key) is None
    for key in ("dailyupdate", "score", "b50", "recent", "login", "compare"):
        assert tree.get_command(key) is not None
    player.interaction.response.defer.assert_awaited_once_with(
        ephemeral=True, thinking=True
    )

    async def scores(key, *, validate_page):
        assert validate_page
        return [
            PersonalBest(
                song=Song(id=key, title={120: "Alpha", 2765: "Beta"}[key]),
                chart=Chart(difficulty=Difficulty.master),
                score=1000000 + key,
                clear_lamp=ClearLamp.clear,
                combo_lamp=ComboLamp.none,
            )
        ]

    player.net.get_personal_bests_on_song.side_effect = scores
    for token, score in (("id:120", "1,000,120"), ("id:2765", "1,002,765")):
        reply = await query(player, token, locale)
        assert score in reply["embeds"][0].description
        again = button(player, "input:source_scores")
        assert again.label == ("查下一首" if locale == "zh-TW" else "Another song")
    await press(player, "account", locale)
    session = session_for(player)
    assert session.route.section == "account" and session.route.query == ""
    assert player.message.flags.ephemeral
    assert player.net.get_personal_bests_on_song.await_count == 2


@pytest.mark.parametrize("busy", [True, False])
async def test_logout_cannot_overwrite_a_rejected_request(player, busy):
    if busy:
        player.bot.services.accounts.active_users[11] = 1
    await press(player, "account_settings")
    event = await press(player, "confirm:logout")
    assert (
        event.response.edit_message.await_args.kwargs["view"]
        is session_for(player).active_view
    )
    await press(player, "logout")
    async with player.bot.database.read_sessionmaker() as db:
        value = await db.scalar(select(Cookie.cookie).where(Cookie.discord_id == 11))
    assert bool(value) == busy
    payload = player.message.payloads[-1]
    text = str(payload.get("content")) + str(
        [e.to_dict() for e in payload.get("embeds", [])]
    )
    if payload.get("embed"):
        text += str(payload["embed"].to_dict())
    if busy:
        assert "已登出" not in text and "先關閉" in text
    else:
        assert button(player, "login")
    player.net.get_personal_bests_on_song.assert_not_awaited()


async def test_remote_expiry_blocks_old_cards_and_records_until_login(
    player, monkeypatch
):
    from contextlib import nullcontext

    from chuni_penguin.adapters.chunithm_net import ChuniNetError
    from chuni_penguin.adapters.errors import AuthenticationError, MaintenanceError
    from chuni_penguin.database import Song as LocalSong
    from chuni_penguin.services.accounts import AccountService
    from chuni_penguin.services.net_scores import song_scores
    from chuni_penguin.services.net_session import record_net_login
    from chuni_penguin.ui.account_state import load_account_state

    bot = player.bot
    accounts = AccountService(
        bot.database, bot.services.users, bot.settings, lambda: None, offline=True
    )
    bot.services.accounts = bot.chunithm_networks = accounts
    monkeypatch.setattr(accounts, "chunithm_net", lambda *_: nullcontext(player.net))
    async with bot.begin_db_read() as db:
        song = await db.get(LocalSong, 120)
    player.net.get_personal_bests_on_song.side_effect = [
        MaintenanceError(),
        ChuniNetError(ChuniNetError.INVALID_SESSION, "fixture"),
        [],
    ]
    with pytest.raises(MaintenanceError):
        await song_scores(player, song)
    assert (await load_account_state(player)).source("net").can_sync
    with pytest.raises(AuthenticationError):
        await song_scores(player, song)
    state = (await load_account_state(player)).source("net")
    assert not state.can_sync and state.primary_action == "login"
    with pytest.raises(AuthenticationError):
        await song_scores(player, song)
    assert player.net.get_personal_bests_on_song.await_count == 2
    for name in ("b50", "recent"):
        cmd = bot.tree.get_command(name)
        event = interaction(player)
        await cmd.callback(cmd.binding, event)
        assert "/login" in event.followup.send.await_args.kwargs["content"]
        assert event.followup.send.await_args.kwargs["ephemeral"]
    saved = await bot.database.cookies.get_by_discord_id(11)
    record_net_login(bot.database, 11, saved.cookie, None)
    assert (await load_account_state(player)).source("net").can_sync
    assert (await song_scores(player, song)).records == ()
    assert player.net.get_personal_bests_on_song.await_count == 3
