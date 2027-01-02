"""Player-facing commands use NET explicitly and keep personal replies private."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord.ext import commands
from discord.ext.commands.view import StringView

from chuni_penguin.adapters.errors import NetworkError
from chuni_penguin.cogs.chunithm.score_queries import ScoreQueriesCog
from chuni_penguin.cogs.v2_players import PlayersCog
from chuni_penguin.config import Config
from chuni_penguin.database import Cookie, SongJacket
from chuni_penguin.services.accounts import AccountService
from chuni_penguin.services.player_sources import SourceError
from chuni_penguin.types import Difficulty
from chuni_penguin.ui import entrypoints, panel
from tests.test_explicit_song_id import ctx as context_fixture
from tests.test_panels import interaction

ctx = context_fixture


def test_player_commands_expose_no_import_or_source_selector():
    for command in (
        entrypoints.score_entry,
        entrypoints.compare_entry,
        PlayersCog.recent,
        PlayersCog.b50,
        PlayersCog.sync,
        ScoreQueriesCog.compare_slash,
        ScoreQueriesCog.scores_slash,
    ):
        assert not {"source", "export", "kamaitachi"} & {
            p.name for p in command.parameters
        }
    assert {cmd.name for cmd in PlayersCog.account.commands} == {"status", "delete"}
    for command in (ScoreQueriesCog.compare, ScoreQueriesCog.scores):
        assert "kamaitachi" not in command.clean_params


@pytest.mark.asyncio
@pytest.mark.parametrize("modal", [False, True])
async def test_sharing_permission_never_makes_my_score_public(ctx, monkeypatch, modal):
    ctx.user_config.privacy_mode = False
    show = AsyncMock()
    monkeypatch.setattr(panel, "show_song", show)
    click = ctx.interaction
    if modal:
        await entrypoints.score_entry.callback(click)
        form = click.response.send_modal.call_args.args[0]
        form.query._value = "id:120"
        click = interaction(ctx)
        await form.on_submit(click)
    else:
        await entrypoints.score_entry.callback(click, "id:120")
    click.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    assert ctx._panel_private
    show.assert_awaited_once_with(ctx, "id:120", tab="scores")


@pytest.mark.asyncio
async def test_stale_import_request_does_not_query_net_or_the_old_source(
    ctx, monkeypatch
):
    players = ctx.bot.get_cog("V2Players")
    old = AsyncMock(return_value=({"records": []}, None))
    monkeypatch.setattr(players.sources, "records", old, raising=False)
    with pytest.raises(SourceError):
        await players.matching_rows(ctx, "id:120", "mixed")
    with pytest.raises(SourceError):
        await players.source_rows(ctx, "chunirec:jp2")
    with pytest.raises(SourceError):
        await players.sync_native(ctx, "kamaitachi")
    old.assert_not_awaited()
    ctx.net.get_personal_bests_on_song.assert_not_awaited()


@pytest.mark.asyncio
async def test_stale_slash_options_do_not_turn_into_net_requests(ctx, monkeypatch):
    show = AsyncMock()
    monkeypatch.setattr(panel, "show_song", show)
    click = ctx.interaction
    click.namespace = SimpleNamespace(source="mixed")
    await entrypoints.score_entry.callback(click, "id:120")
    show.assert_not_awaited()
    assert click.response.send_message.call_args.kwargs["ephemeral"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["b50", "recent"])
async def test_net_records_require_login_and_dispatch_privately(ctx, name):
    players = ctx.bot.get_cog("V2Players")
    render = AsyncMock()
    if name == "b50":
        players.best._best50_inner = render
    else:
        players.recent_native._recent_inner = render
    command = getattr(players, name)
    await command.callback(players, ctx.interaction)
    ctx.interaction.response.defer.assert_awaited_once_with(
        ephemeral=True, thinking=True
    )
    render.assert_awaited_once_with(ctx, chunithm_net=True)
    assert ctx._panel_private

    ctx.bot.database.cookies.get_by_discord_id.return_value = None
    click = interaction(ctx)
    await command.callback(players, click)
    assert "/login" in click.followup.send.call_args.kwargs["content"]
    assert click.followup.send.call_args.kwargs["ephemeral"]
    render.assert_awaited_once()


@pytest.mark.asyncio
async def test_account_and_score_share_one_owner_lookup(ctx):
    players = ctx.bot.get_cog("V2Players")
    await entrypoints.score_entry.callback(ctx.interaction, "id:120")
    assert not await players.matching_rows(ctx, "id:120", "net")
    assert not await players.source_rows(ctx, "net", song_id=120)
    assert not await players.matching_rows(ctx, "id:121", "net")
    ctx.net.get_personal_bests_on_song.assert_awaited_once_with(120, validate_page=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("share", [False, True])
async def test_compare_respects_explicit_target_sharing(ctx, share, monkeypatch):
    target = SimpleNamespace(id=22, display_name="Target")
    jacket = "https://fixture.invalid/chart.jpg"
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        db.add(SongJacket(song_id=120, jacket_url=jacket))
        db.add(Cookie(discord_id=target.id, cookie="#LWP-Cookies-2.0 fixture-22"))
    ctx.resolve_message_reference = AsyncMock(
        return_value=SimpleNamespace(
            id=101,
            embeds=[discord.Embed().set_thumbnail(url=jacket)],
            components=[],
            message_snapshots=[],
        )
    )
    ctx.bot.settings = Config.from_mapping({})
    ctx.bot.services.utils = ctx.bot.utils
    users = ctx.bot.services.users
    users.fetch_user_config.return_value = SimpleNamespace(privacy_mode=not share)
    accounts = AccountService(
        ctx.bot.database, users, ctx.bot.settings, lambda: None, offline=True
    )
    ctx.bot.services.accounts = accounts
    connect = Mock(return_value=nullcontext(ctx.net))
    monkeypatch.setattr(accounts, "chunithm_net", connect)

    players = ctx.bot.get_cog("V2Players")
    with pytest.raises(SourceError):
        await players.source_rows(ctx, "net", target)
    if share:
        await entrypoints.compare_entry.callback(ctx.interaction, target)
        connect.assert_called_once_with(target.id, "#LWP-Cookies-2.0 fixture-22")
        ctx.net.get_personal_bests_on_song.assert_awaited_once_with(
            120, validate_page=True
        )
        assert "Target" in ctx.message.payloads[-1]["content"]
        assert not await players.source_rows(ctx, "net", target, song_id=120)
        assert connect.call_count == 2
    else:
        with pytest.raises(SourceError):
            await players.source_rows(ctx, "net", target, song_id=120)
        with pytest.raises(commands.CommandError):
            await entrypoints.compare_entry.callback(ctx.interaction, target)
        connect.assert_not_called()
    ctx.interaction.response.defer.assert_awaited_once_with(
        ephemeral=True, thinking=True
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name, option",
    [
        ("score", "source"),
        ("b50", "source"),
        ("recent", "source"),
        ("sync", "export"),
        ("compare", "kamaitachi"),
    ],
)
async def test_old_discord_payload_never_triggers_a_new_request(ctx, name, option):
    click = ctx.interaction
    click.data = {
        "options": [{"name": option, "value": "mixed" if option == "source" else True}]
    }
    players = ctx.bot.get_cog("V2Players")
    command = getattr(players, name)
    await command.callback(players, click)
    assert click.response.send_message.call_args.kwargs["ephemeral"]
    click.response.defer.assert_not_awaited()
    ctx.net.get_personal_bests_on_song.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", ["-k", "--kamaitachi"])
async def test_compare_text_flag_is_rejected_before_dispatch(ctx, flag):
    ctx.view = StringView(flag)
    with pytest.raises(commands.UserInputError):
        await ScoreQueriesCog.compare._parse_arguments(ctx)
    ctx.net.get_personal_bests_on_song.assert_not_awaited()


@pytest.mark.asyncio
async def test_public_prefix_score_redirects_even_when_sharing(ctx):
    ctx.guild = SimpleNamespace(id=33)
    ctx.interaction = None
    ctx.invoked_with = "score"
    ctx.user_config.privacy_mode = False
    players = ctx.bot.get_cog("V2Players")
    await players.scores_prefix.callback(players, ctx, query="id:120")
    assert "/score" in ctx.message.payloads[-1]["content"]
    ctx.net.get_personal_bests_on_song.assert_not_awaited()


@pytest.mark.asyncio
async def test_matching_rows_reject_wrong_record_then_recover_on_same_song(ctx):
    players = ctx.bot.get_cog("V2Players")

    def record(key, difficulty):
        return SimpleNamespace(
            song=SimpleNamespace(id=key, title="Alpha"),
            chart=SimpleNamespace(difficulty=Difficulty(difficulty)),
            score=1007000,
        )

    ctx.net.get_personal_bests_on_song.side_effect = [
        [record(2254, "MAS")],
        [record(120, "EXP"), record(120, "MAS")],
    ]
    with pytest.raises(NetworkError):
        await players.matching_rows(ctx, "id:120", "net")
    result = await players.matching_rows(ctx, "id:120", "net", difficulty="MAS")
    assert [(r["song_id"], r["diff"], r["score"]) for r in result] == [
        (120, "MAS", 1007000)
    ]


@pytest.mark.asyncio
async def test_deletion_requires_confirmation_and_invalidates_only_own_lookup(ctx):
    players = ctx.bot.get_cog("V2Players")
    database = ctx.bot.database
    ctx.bot.services.accounts.active_users = {}

    async def write(action):
        async with database.read_sessionmaker.begin() as db:
            await action(db)

    database.writer = SimpleNamespace(execute_fn=write)

    async def cookie(uid):
        async with database.read_sessionmaker() as db:
            return await db.get(Cookie, uid)

    database.cookies.get_by_discord_id = cookie
    async with database.read_sessionmaker.begin() as db:
        db.add(Cookie(discord_id=22, cookie="#LWP-Cookies-2.0 fixture-22"))

    other = SimpleNamespace(bot=ctx.bot, author=SimpleNamespace(id=22))
    await players.matching_rows(other, "id:120", "net")
    await players.matching_rows(ctx, "id:120", "net")
    await players.delete_account.callback(players, ctx.interaction)
    async with database.read_sessionmaker() as db:
        assert await db.get(Cookie, 11) is not None
    await players.delete_account.callback(players, interaction(ctx), confirm=True)
    async with database.read_sessionmaker() as db:
        assert await db.get(Cookie, 11) is None
        assert await db.get(Cookie, 22) is not None
    async with database.read_sessionmaker.begin() as db:
        db.add(Cookie(discord_id=11, cookie="#LWP-Cookies-2.0 fixture"))
    await players.matching_rows(other, "id:120", "net")
    assert ctx.net.get_personal_bests_on_song.await_count == 2
    await players.matching_rows(ctx, "id:120", "net")
    assert ctx.net.get_personal_bests_on_song.await_count == 3
