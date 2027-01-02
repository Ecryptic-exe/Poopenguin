"""IDs copied from /song_search must select one local song across Discord routes."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from chuni_penguin.application.offline import deny_network
from chuni_penguin.cogs.chunithm.rating_analysis import RatingAnalysisCog
from chuni_penguin.cogs.chunithm.rating_search import RatingSearchCog
from chuni_penguin.cogs.v2_players import PlayersCog
from chuni_penguin.config import Config
from chuni_penguin.context import PenguinContext
from chuni_penguin.database import Alias, Chart, Cookie, PlayerSource
from chuni_penguin.database.base import Base
from chuni_penguin.services.autocomplete import SongAutocompleteService
from chuni_penguin.services.catalog import UtilityServices
from chuni_penguin.services.player_sources import PlayerSourceService
from chuni_penguin.services.song_discovery import SongDiscoveryService
from chuni_penguin.ui.entrypoints import (
    account_entry,
    chart_entry,
    chart_query_complete,
    score_entry,
    song_entry,
)
from chuni_penguin.ui.panel import navigate, session_for
from chuni_penguin.ui.song_search import SongSearchView
from tests.test_panels import TestContext, interaction
from tests.test_song_variant_discovery import song

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def ctx(monkeypatch):
    attempts = []
    monkeypatch.setattr(
        "chuni_penguin.config._default_settings", Config.from_mapping({})
    )
    with deny_network(attempts):
        engine = create_async_engine("sqlite+aiosqlite://")
        sessions = async_sessionmaker(engine)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with sessions.begin() as db:
                db.add(Cookie(discord_id=11, cookie="#LWP-Cookies-2.0 fixture"))
                for key, title in [
                    (2254, "1"),
                    (120, "Alpha"),
                    (2765, "Beta"),
                    (0, "Zero"),
                ]:
                    item = song(key, title, "Test")
                    item.chunirec_id = {120: "987", 2254: "120"}.get(key)
                    item.charts = [
                        Chart(difficulty="MAS", level="14", const=14.0, available=True)
                    ]
                    db.add(item)
                db.add(song(711, "Alpha", "Test", genre="WORLD'S END"))
                for alias in ("one", "id:120", "id:121"):
                    db.add(Alias(alias=alias, song_id=2254, guild_id=33, owner_id=11))

            database = SimpleNamespace(
                read_sessionmaker=sessions,
                mapping_read_sessionmaker=sessions,
                cookies=SimpleNamespace(
                    get_by_discord_id=AsyncMock(
                        return_value=Cookie(
                            discord_id=11, cookie="#LWP-Cookies-2.0 fixture"
                        )
                    )
                ),
            )
            user = SimpleNamespace(synthesis_alt_jacket=None, privacy_mode=True)
            users = SimpleNamespace(
                fetch_user_config=AsyncMock(return_value=user),
                fetch_cookie=AsyncMock(return_value="#LWP-Cookies-2.0 fixture"),
            )
            utils = UtilityServices(database, users)
            await utils.reload_alias_cache()
            net = SimpleNamespace(
                NAME="net", get_personal_bests_on_song=AsyncMock(return_value=[])
            )
            accounts = SimpleNamespace(network=lambda *args, **kwargs: nullcontext(net))
            services = SimpleNamespace(
                database=database,
                users=users,
                accounts=accounts,
                autocomplete=SongAutocompleteService(utils.aliases),
                permissions=SimpleNamespace(check=AsyncMock(return_value=True)),
                available=lambda name: False,
            )
            cogs = {}
            bot = SimpleNamespace(
                database=database,
                services=services,
                utils=utils,
                begin_db_read=sessions,
                tree=SimpleNamespace(get_command=lambda name: None),
                get_command=lambda name: score_entry if name == "score" else None,
                get_cog=cogs.get,
                chunithm_networks=accounts,
                player_sources=PlayerSourceService(database),
            )
            cogs["V2Players"] = PlayersCog(bot)
            context = TestContext(bot)
            context.net = net
            context.user_config = user
            context.interaction.locale = "zh-TW"
            context.find_song = PenguinContext.find_song.__get__(context)
            monkeypatch.setattr(
                PenguinContext, "from_interaction", AsyncMock(return_value=context)
            )
            yield context
        finally:
            await engine.dispose()
    assert not attempts


@pytest.mark.parametrize(
    "entry", [song_entry, chart_entry, score_entry], ids=lambda cmd: cmd.name
)
@pytest.mark.parametrize(
    ("key", "title"), [(120, "Alpha"), (2765, "Beta"), (0, "Zero")]
)
async def test_copy_search_id_to_song_panel(ctx, entry, key, title):
    search = RatingSearchCog(ctx.bot)
    click = interaction(ctx)
    await search.song_search.callback(search, click, title)
    reply = click.response.send_message.await_args
    token = f"id:{key}"
    assert f"`{token}`" in reply.args[0] and reply.kwargs["ephemeral"]
    choices = next(
        c for c in reply.kwargs["view"].children if c.custom_id == "song_lookup:select"
    )
    assert [opt.value for opt in choices.options] == [str(key)]
    reply.kwargs["view"].stop()
    ctx.net.get_personal_bests_on_song.assert_not_awaited()

    await entry.callback(ctx.interaction, token)
    reply = ctx.message.payloads[-1]
    if entry is score_entry:
        ctx.net.get_personal_bests_on_song.assert_awaited_once_with(
            key, validate_page=True
        )
    assert title in reply["embeds"][0].title
    assert [item.id for item in reply["view"].songs] == [key]


@pytest.mark.parametrize(
    "query", ["id:121", "id:1bad", "id:", "id:9223372036854775808"]
)
async def test_bad_or_missing_id_never_guesses_a_song(ctx, query):
    ctx.message.flags.ephemeral = False
    ctx.bot.panel_commands = {"chart": chart_entry}
    await chart_entry.callback(ctx.interaction, query)
    original = ctx.message
    reply = original.payloads[-1]
    assert "找不到" in reply["content"]
    assert (
        not reply.get("embeds")
        and not reply.get("attachments")
        and not reply.get("files")
    )
    chooser = reply["view"]
    assert isinstance(chooser, SongSearchView) and not chooser.result.candidates
    assert chooser.retry in chooser.children
    click = interaction(ctx)
    await chooser.retry.callback(click)
    form = click.response.send_modal.await_args.args[0]
    assert form.song_tab == "view"
    assert form.inputs["query"].default == query
    form.inputs["query"]._value = "id:120"
    await form.on_submit(interaction(ctx))
    form.stop()
    result = session_for(ctx).active_view
    assert result.message is original and result.state.tab == "view"
    assert result.songs[result.state.song_index].id == 120
    assert chooser.is_finished() and not original.flags.ephemeral
    ctx.net.get_personal_bests_on_song.assert_not_awaited()
    await result.deactivate()


async def test_title_alias_and_worlds_end_remain_distinct(ctx):
    service = SongDiscoveryService(ctx.bot.database, ctx.bot.utils.aliases)
    for query, expected in [
        ("1", 2254),
        ("one", 2254),
        ("id:120", 120),
        ("id:711", 711),
    ]:
        result = await service.search(query, guild_id=33)
        assert [c.song.id for c in result.candidates] == [expected]
    by_title = await service.search("Alpha")
    assert {s.id for s in by_title.candidates[0].songs} == {120, 711}


async def test_id_autocomplete_cannot_replace_input_with_an_alias(ctx):
    click = interaction(ctx)
    click.guild_id = 33
    rating = RatingAnalysisCog(ctx.bot)
    assert [c.value for c in await chart_query_complete(click, "one")] == ["1"]
    search = RatingSearchCog(ctx.bot)
    for token, expected in [
        ("id:120", ["id:120"]),
        (" ＩＤ ： ０１２０ ", ["id:120"]),  # noqa: RUF001
        ("id:121", []),
        ("id:bad", []),
    ]:
        assert not await chart_query_complete(click, token)
        choices = await rating.complete_song(click, token)
        assert [c.value for c in choices] == expected
        request = interaction(ctx)
        request.guild_id = 33
        request.locale = "en-US"
        await search.song_search.callback(search, request, token)
        reply = request.response.send_message.await_args
        assert reply.kwargs["ephemeral"]
        text = reply.args[0]
        controls = reply.kwargs["view"]
        ids = [
            o.value
            for item in controls.children
            if item.custom_id == "song_lookup:select"
            for o in item.options
        ]
        assert ids == [candidate.removeprefix("id:") for candidate in expected]
        controls.stop()
        if expected:
            assert text.splitlines() == ["**Alpha** · MASTER · `id:120`"]
        else:
            assert text == "No matches."
            failed = interaction(ctx)
            failed.locale = "en-US"
            await rating.rating_chart.callback(rating, failed, token)
            failed.response.defer.assert_awaited_once_with(thinking=True)
            assert (
                failed.edit_original_response.await_args.kwargs["content"]
                == "No matches."
            )
            assert failed.edit_original_response.await_args.kwargs.get("view") is None


async def test_rating_id_uses_selected_chart_and_keeps_difficulty_hint(ctx):
    from tests.test_chart_identity_routes import seed_chart

    await seed_chart(ctx, "01105")
    cog = RatingAnalysisCog(ctx.bot)
    await cog.rating_chart.callback(cog, ctx.interaction, "id:120", "MASTER")
    message = ctx.message.payloads[-1]
    embed = message["embeds"][0]
    assert embed.title == "四次元跳躍機関 · MASTER"
    assert embed.image.url == "attachment://rating_120_MASTER.png"
    assert message["view"].songs[0].id == 120
    await message["view"].deactivate()

    click = interaction(ctx)
    await cog.rating_chart.callback(cog, click, "id:120", "ULTIMA")
    assert "MASTER" in click.edit_original_response.await_args.kwargs["content"]


async def test_account_ignores_imported_and_unmapped_provider_ids(ctx):
    rows = [
        {
            "song_id": 120,
            "id": "987",
            "title": "Alpha",
            "diff": "MAS",
            "score": 1007000,
        },
        {"song_id": 2254, "id": "120", "title": "1", "diff": "MAS", "score": 1008000},
        {
            "song_id": None,
            "id": "121",
            "title": "id:121",
            "diff": "MAS",
            "score": 1009000,
        },
    ]
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        db.add(
            PlayerSource(
                discord_id=ctx.author.id,
                source="chunirec:jp2",
                payload=json.dumps({"records": rows}),
            )
        )
    await account_entry.callback(ctx.interaction)
    menu = ctx.message.payloads[-1]["view"].to_components()
    assert "mixed_scores" not in str(menu)
    assert "chunirec:jp2" not in str(menu)
    await navigate(ctx, interaction(ctx), "source_scores", values={"query": "id:120"})
    ctx.net.get_personal_bests_on_song.assert_awaited_once_with(120, validate_page=True)
    panel = ctx.message.payloads[-1]
    delivered = panel.get("embeds") or [panel["embed"]]
    assert not any(
        str(score) in str([e.to_dict() for e in delivered])
        for score in ("1,007,000", "1,008,000", "1,009,000")
    )
    async with ctx.bot.database.read_sessionmaker() as db:
        stored = await db.get(PlayerSource, (ctx.author.id, "chunirec:jp2"))
        assert json.loads(stored.payload)["records"] == rows


async def test_account_net_requests_only_the_selected_id(ctx):
    await account_entry.callback(ctx.interaction)
    await navigate(ctx, interaction(ctx), "source_scores", values={"query": "id:120"})
    ctx.net.get_personal_bests_on_song.assert_awaited_once_with(120, validate_page=True)
    await navigate(ctx, interaction(ctx), "source_scores", values={"query": "id:121"})
    assert not await ctx.bot.get_cog("V2Players").matching_rows(ctx, "id:1x", "net")
    ctx.net.get_personal_bests_on_song.assert_awaited_once()


@pytest.mark.parametrize(
    ("query", "default"), [("id:121", "id:121"), ("id:" + "1" * 120, None)]
)
async def test_retry_missing_id_fits_query_input(ctx, query, default):
    ctx.interaction.namespace = SimpleNamespace(query=query)
    await song_entry.callback(ctx.interaction, query)
    click = interaction(ctx)
    await ctx.message.payloads[-1]["view"].retry.callback(click)
    field = click.response.send_modal.call_args.args[0].inputs["query"]
    assert field.default == default
