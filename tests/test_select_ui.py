from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
import pytest_asyncio

from chuni_penguin.cogs.chunithm.aliases import AliasesCog
from chuni_penguin.config import Config
from chuni_penguin.database import Chart
from chuni_penguin.ui.entrypoints import chart_entry, score_entry
from chuni_penguin.ui.panel import SongPanelSelect, navigate, session_for, show_song
from chuni_penguin.ui.song_details import SongMoreSelect
from chuni_penguin.ui.song_search import SongSearchView
from tests.test_explicit_song_id import ctx as memory_fixture
from tests.test_panels import Message, assert_rows
from tests.test_panels import interaction as make_interaction
from tests.test_song_variant_discovery import song

memory = memory_fixture


def interaction(ctx):
    click = make_interaction(ctx)
    click.locale = "zh-TW"
    return click


@pytest_asyncio.fixture
async def ctx(memory):
    bot = memory.bot
    sessions = bot.database.read_sessionmaker
    async with sessions.begin() as db:
        item = song(900000001, "Offline fixture", "Fixture")
        item.charts = [
            Chart(difficulty="MAS", level="14", const=14.0, available=True),
            Chart(difficulty="ULT", level="14+", const=14.5, available=True),
        ]
        db.add(item)
    await bot.utils.reload_alias_cache()
    bot.panel_commands = {"chart": chart_entry, "score": score_entry}
    bot.phase1_charts = SimpleNamespace(
        annotations_for=AsyncMock(return_value=[]), semantic_for=Mock(return_value=[])
    )
    yield memory
    active = session_for(memory).active_view
    if active is not None:
        active.stop()


@pytest.mark.asyncio
async def test_reviews_combine_poopenguin_notes_and_anonymous_summary_for_selected_chart(
    ctx, monkeypatch
):
    annotations = AsyncMock(
        return_value=[
            {
                "tags": ["交互"],
                "sss_stars": 3,
                "note": "既有玩家心得",
                "links": [],
                "match_method": "agent_reviewed",
                "sheet": "14+",
                "excel_row": 23,
            }
        ]
    )
    semantic = Mock(
        side_effect=AssertionError("Unrequested semantic UI must stay hidden")
    )
    monkeypatch.setattr(ctx.bot.phase1_charts, "annotations_for", annotations)
    monkeypatch.setattr(ctx.bot.phase1_charts, "semantic_for", semantic)
    public = Message(private=False)
    ctx.message = ctx.response = public
    session_for(ctx).message = public
    view = await show_song(ctx, "Offline fixture", tab="reviews")
    assert session_for(ctx).message is public
    chart = annotations.call_args.args[0]
    assert chart.song_id == view.songs[view.state.song_index].id and chart.id > 0
    fields = {
        f.name: f.value for embed in public.payloads[-1]["embeds"] for f in embed.fields
    }
    assert public.payloads[-1]["embeds"][0].description == "尚無評價"
    assert "既有玩家心得" in fields["社群譜面資料"]
    assert "★★★" in fields["社群譜面資料"]
    assert "交互" in fields["社群譜面資料"]
    assert not any(
        token in fields["社群譜面資料"]
        for token in ("來源", "Poopenguin", "Luna", "14+ 第 23 列")
    )
    semantic.assert_not_called()
    menu = next(c for c in view.children if isinstance(c, SongMoreSelect))
    assert [o.value for o in menu.options] == [
        "tab:overview",
        "tab:view",
        "tab:scores",
        "tab:chart",
        "tab:rating",
        "action:correct",
        "action:close",
    ]
    assert (
        next(o.label for o in menu.options if o.value == "action:correct") == "重新搜尋"
    )
    assert_rows(view)
    await view.deactivate()


@pytest.mark.asyncio
@pytest.mark.parametrize(("tab", "private"), [("overview", False), ("scores", True)])
async def test_requery_can_be_cancelled_before_selecting_another_song(
    ctx, tab, private
):
    from tests.test_chart_identity_routes import seed_chart

    await seed_chart(ctx, None)
    ctx._song_mode = "browse"
    ctx.message = ctx.response = original = Message(private=private)
    query = "四次元跳躍機関"
    card = await show_song(ctx, query, tab=tab)
    before = list(original.payloads)

    async def reopen():
        menu = next(item for item in card.children if isinstance(item, SongMoreSelect))
        menu._values = ["action:correct"]
        click = interaction(ctx)
        await menu.callback(click)
        modal = click.response.send_modal.await_args.args[0]
        assert modal.inputs["query"].default == query
        assert modal.song_tab == tab
        assert session_for(ctx).active_view is card and not card.is_finished()
        return modal

    cancelled = await reopen()
    cancelled.stop()
    assert original.payloads == before
    modal = await reopen()
    modal.inputs["query"]._value = "id:2765"
    await modal.on_submit(interaction(ctx))
    modal.stop()
    current = session_for(ctx).active_view
    assert current.message is original and current.state.tab == tab
    assert current.songs[current.state.song_index].id == 2765
    assert original.flags.ephemeral is private
    assert card.is_finished()
    if private:
        assert [
            call.args[0] for call in ctx.net.get_personal_bests_on_song.await_args_list
        ] == [120, 2765]
    else:
        ctx.net.get_personal_bests_on_song.assert_not_awaited()
    assert_rows(current)
    await current.deactivate()


@pytest.mark.asyncio
async def test_candidate_recovery_can_retry_and_retains_score_entry(ctx):
    from chuni_penguin.services.song_discovery import DiscoveryResult, SongCandidate

    card = await show_song(ctx, "Offline fixture")
    song = card.songs[0]
    await card.deactivate()
    result = DiscoveryResult(
        "fi", (SongCandidate(song, 90, "fuzzy"),), needs_choice=True, exact_alias=False
    )
    view = SongSearchView(ctx, result, tab="scores")
    assert [c.label for c in view.children if isinstance(c, discord.ui.Button)] == [
        "重新輸入"
    ]
    changed = interaction(ctx)
    await view.retry.callback(changed)
    modal = changed.response.send_modal.call_args.args[0]
    assert modal.action == "score"
    assert_rows(view)
    modal.stop()
    view.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("tab", ["overview", "view", "scores", "chart"])
async def test_retry_after_miss_opens_original_song_tab_on_the_same_message(ctx, tab):
    ctx._song_mode = "browse"
    original = ctx.message
    await show_song(ctx, "zzzzzzzz", tab=tab)
    retry = session_for(ctx).active_view
    assert isinstance(retry, SongSearchView)
    event = interaction(ctx)
    await retry.retry.callback(event)
    modal = event.response.send_modal.call_args.args[0]
    assert modal.inputs["query"].default == "zzzzzzzz"
    modal.inputs["query"]._value = "Offline fixture"
    await modal.on_submit(interaction(ctx))

    card = session_for(ctx).active_view
    assert card.message is original
    assert card.state.tab == tab
    assert card.songs[0].title == "Offline fixture"
    assert_rows(card)
    modal.stop()
    await card.deactivate()


@pytest.mark.asyncio
async def test_alias_remove_returns_to_same_song_context_without_extra_buttons(ctx):
    from sqlalchemy import select

    from chuni_penguin.database import Alias

    bot = ctx.bot
    bot.settings = Config.from_mapping({})
    bot.services.utils = bot.utils
    bot.owner_id = ctx.author.id
    bot.is_owner = bot.can_run = AsyncMock(return_value=True)
    bot._before_invoke = bot._after_invoke = None
    aliases = AliasesCog(bot)
    routes = {}
    for command in aliases.walk_commands():
        command.cog = aliases
        routes[command.qualified_name] = command
    bot.get_command = routes.get

    async def write(action):
        async with bot.database.read_sessionmaker.begin() as db:
            return await action(db)

    async def delete(alias):
        async with bot.database.read_sessionmaker.begin() as db:
            await db.delete(alias)

    bot.database.writer = SimpleNamespace(execute_fn=write, delete=delete)
    ctx.guild = SimpleNamespace(id=33)
    public = Message(private=False)
    ctx.message = ctx.response = public
    session_for(ctx).message = public
    card = await show_song(ctx, "Offline fixture")
    await navigate(card.ctx, interaction(ctx), "alias")
    await navigate(
        session_for(ctx).active_view.ctx,
        interaction(ctx),
        "alias_add",
        values={"added_alias": "remove shortcut"},
    )
    async with bot.begin_db_read() as db:
        assert (
            await db.scalar(
                select(Alias.song_id).where(Alias.alias == "remove shortcut")
            )
            == card.songs[0].id
        )
    await navigate(
        session_for(ctx).active_view.ctx,
        interaction(ctx),
        "alias_remove",
        values={"removed_alias": "remove shortcut"},
    )
    view = session_for(ctx).active_view
    assert session_for(ctx).route.section == "alias"
    assert session_for(ctx).message is public
    assert [c.label for c in view.children if isinstance(c, discord.ui.Button)] == [
        "關閉"
    ]
    menu = next(c for c in view.children if isinstance(c, SongPanelSelect))
    assert {o.value for o in menu.options} == {
        "alias_add",
        "alias_remove",
        "alias_reload",
        "song_return",
    }
    async with ctx.bot.begin_db_read() as db:
        assert (
            await db.scalar(select(Alias).where(Alias.alias == "remove shortcut"))
            is None
        )
    assert_rows(view)
    await navigate(view.ctx, interaction(ctx), "song_return")
    assert session_for(ctx).active_view.songs[0].id == card.songs[0].id
    await session_for(ctx).active_view.deactivate()
