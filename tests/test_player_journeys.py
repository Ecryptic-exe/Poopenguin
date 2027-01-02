"""Player journeys through registered local commands and real component callbacks."""

import asyncio
from unittest.mock import AsyncMock

import discord
import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from chuni_penguin.context import PenguinContext
from chuni_penguin.database import Chart, Song
from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.types import Chart as ScoreChart
from chuni_penguin.types import ClearLamp, ComboLamp, Difficulty, PersonalBest
from chuni_penguin.types import Song as ScoreSong
from chuni_penguin.ui.panel import session_for
from tests.test_analysis_entrypoints import (
    base as base_fixture,
)
from tests.test_analysis_entrypoints import (
    click,
    current,
    summary,
)
from tests.test_analysis_entrypoints import (
    commands as command_fixture,
)
from tests.test_analysis_entrypoints import (
    select as choose,
)
from tests.test_chart_data_integration import Layers
from tests.test_net_workflow import player as account_fixture
from tests.test_net_workflow import press, query
from tests.test_panels import TestContext, assert_rows

base = base_fixture
commands = command_fixture
player = account_fixture
pytestmark = pytest.mark.asyncio

FIRST = "四次元跳躍機関"
SECOND = "ずんずんサファリ"


async def populate(bot):
    """Use canonical metadata in place of the smaller Alpha/Beta fixture."""
    catalog = await asyncio.to_thread(load_catalog)
    async with bot.database.read_sessionmaker.begin() as db:
        for key in (120, 123, 2254, 2765):
            source, _ = catalog.songs[key, "MAS"]
            await db.merge(
                Song(
                    **{
                        k: v
                        for k, v in source.items()
                        if k not in ("aliases", "charts", "jackets")
                    }
                )
            )
            for row in source["charts"]:
                local_id = await db.scalar(
                    select(Chart.id).where(
                        Chart.song_id == key, Chart.difficulty == row["difficulty"]
                    )
                )
                await db.merge(
                    Chart(
                        id=local_id,
                        song_id=key,
                        **{k: v for k, v in row.items() if k != "sdvxin"},
                    )
                )
    await bot.utils.reload_alias_cache()


@pytest_asyncio.fixture
async def library(commands):
    await populate(commands.bot)
    return commands


async def ask(ctx):
    original = current(ctx)
    edits = len(ctx.message.payloads)
    event = await choose(ctx, "action:correct")
    event.response.send_modal.assert_awaited_once()
    assert current(ctx) is original and not original.is_finished()
    assert len(ctx.message.payloads) == edits
    return event.response.send_modal.await_args.args[0]


async def submit(ctx, modal, text, *, owner=11):
    modal.inputs["query"]._value = text
    event = click(ctx, owner=owner)
    try:
        await modal.on_submit(event)
    finally:
        modal.stop()
    return event


async def retry(ctx, original):
    view = ctx.message.payloads[-1]["view"]
    assert view is not None
    assert_rows(view)
    edit = click(ctx)
    await view.retry.callback(edit)
    modal = edit.response.send_modal.await_args.args[0]
    assert modal.inputs["query"].default == original
    return modal


def candidate(view, title):
    return next(
        (control, option)
        for control in view.children
        if isinstance(control, discord.ui.Select)
        for option in control.options
        if title in option.label
    )


async def pick(ctx, view, title):
    assert_rows(view)
    control, option = candidate(view, title)
    event = click(ctx)
    assert await view.interaction_check(event)
    control._values = [option.value]
    await control.callback(event)
    event.followup.send.assert_not_awaited()
    assert current(ctx).message is ctx.message
    return current(ctx)


@pytest.mark.parametrize("locale", ["zh-TW", "en-US"])
async def test_cancel_blank_and_outdated_form_keep_the_real_song_card(library, locale):
    ctx = await library.invoke("song", FIRST, locale=locale)
    original = current(ctx)
    assert original.songs[0].id == 120
    first = await ask(ctx)
    assert first.inputs["query"].default == FIRST
    first.stop()
    await choose(ctx, "EXP")
    blank = await submit(ctx, await ask(ctx), "   ")
    assert blank.response.send_message.await_args.kwargs["ephemeral"]
    assert current(ctx) is original and current(ctx).state.difficulty == "EXP"
    stale = await ask(ctx)
    await submit(ctx, await ask(ctx), "id:2765")
    assert current(ctx).songs[0].title == SECOND
    assert current(ctx).state.difficulty == "EXP"
    before = len(ctx.message.payloads)
    late = await submit(ctx, stale, "id:120")
    assert late.response.send_message.await_args.kwargs["ephemeral"]
    assert len(ctx.message.payloads) == before
    assert current(ctx).songs[0].id == 2765


async def test_numeric_title_and_real_id_are_distinct_after_correction(library):
    ctx = await library.invoke("song", "1")
    assert current(ctx).songs[0].id == 2254
    await submit(ctx, await ask(ctx), "id:123")
    assert current(ctx).songs[0].title == "橙の幻想郷音頭"
    await submit(ctx, await ask(ctx), "id:99999999")
    assert not ctx.message.uploads[-1]
    await submit(ctx, await retry(ctx, "id:99999999"), FIRST)
    assert current(ctx).songs[0].id == 120


async def test_retry_and_ambiguous_selection_keep_analysis_choice(library):
    ctx = await library.invoke("rating_chart", "id:2888", source="rec", detailed=True)
    await choose(ctx, "EXP")
    await submit(ctx, await ask(ctx), "id:99999999")
    await submit(ctx, await retry(ctx, "id:99999999"), "id:2765")
    assert current(ctx).songs[0].id == 2765
    assert current(ctx).state.analysis_source == "rec"
    assert summary(ctx).title == f"{SECOND} · EXPERT"
    await submit(ctx, await ask(ctx), "same search")
    options = ctx.message.payloads[-1]["view"]
    card = await pick(ctx, options, "B.B.K.K.B.K.K.")
    assert card.songs[0].id == 3 and card.state.difficulty == "EXP"
    assert card.state.analysis_source == "rec" and card.state.tab == "rating_model"
    assert "Chunilib" not in str(summary(ctx).to_dict())
    assert not ctx.message.uploads[-1]
    await choose(ctx, "lib")
    assert "820" in summary(ctx).fields[0].name
    assert session_for(ctx).route.source == "net"


async def test_chart_recovery_then_another_song_does_not_resend_the_old_image(library):
    layers = Layers()
    async with httpx.AsyncClient(transport=httpx.MockTransport(layers)) as client:
        library.bot.caching_http_client = client
        ctx = await library.invoke("chart", "id:99999999", locale="en-US")
        assert not layers.paths and not ctx.message.uploads[-1]
        await submit(ctx, await retry(ctx, "id:99999999"), "id:120")
        assert current(ctx).songs[0].title == FIRST
        assert current(ctx).state.tab == "view"
        assert "/chunithm/01/obj/data01105mst.webp" in layers.paths
        event = click(ctx)
        card = current(ctx)
        assert card.correct_song in card.children
        await card.correct_song.callback(event)
        modal = event.response.send_modal.await_args.args[0]
        assert not modal.inputs["query"].default
        await submit(ctx, modal, "id:2765")
        assert current(ctx).songs[0].title == SECOND
        assert "/chunithm/10/obj/data10071mst.webp" in layers.paths
        assert len(layers.paths) == 6


def best(key, difficulty, score):
    return PersonalBest(
        song=ScoreSong(id=key, title={120: FIRST, 2765: SECOND}[key]),
        chart=ScoreChart(difficulty=difficulty),
        score=score,
        clear_lamp=ClearLamp.clear,
        combo_lamp=ComboLamp.none,
    )


async def test_single_weak_match_waits_for_the_owner_before_net_lookup(
    player, monkeypatch
):
    await populate(player.bot)
    ctx = TestContext(player.bot)
    monkeypatch.setattr(ctx, "user_config", player.user_config, raising=False)
    ctx.command = player.bot.tree.get_command("score")
    ctx.interaction = click(ctx, locale="zh-TW")
    monkeypatch.setattr(PenguinContext, "from_interaction", AsyncMock(return_value=ctx))
    player.net.get_personal_bests_on_song.return_value = [
        best(120, Difficulty.master, 1001120)
    ]
    await ctx.command.callback(ctx.interaction, "四次元跳zz")
    ctx.interaction.response.defer.assert_awaited_once_with(
        thinking=True, ephemeral=True
    )
    player.net.get_personal_bests_on_song.assert_not_awaited()
    options = ctx.message.payloads[-1]["view"]
    control, _ = candidate(options, FIRST)
    assert len(control.options) == 1
    assert not await options.interaction_check(click(ctx, owner=22))
    player.net.get_personal_bests_on_song.assert_not_awaited()
    card = await pick(ctx, options, FIRST)
    assert card.state.tab == "scores" and ctx.message.flags.ephemeral
    assert "1,001,120" in ctx.message.payloads[-1]["embeds"][0].description
    player.net.get_personal_bests_on_song.assert_awaited_once_with(
        120, validate_page=True
    )
    await card.deactivate()


async def test_logout_in_second_account_panel_invalidates_old_score_page(
    player, monkeypatch
):
    await populate(player.bot)

    async def scores(key, *, validate_page):
        assert validate_page
        return [
            best(key, Difficulty.master, 1000000 + key),
            best(key, Difficulty.expert, 990000 + key),
        ]

    player.net.get_personal_bests_on_song.side_effect = scores
    original = await query(player, "id:120", "zh-TW")
    assert "1,000,120" in original["embeds"][0].description
    old = original["view"]
    assert old.to_next_page in old.children and not old.to_next_page.disabled
    other = TestContext(player.bot)
    other.message.id += 1
    other.interaction.locale = "zh-TW"
    other.command = player.bot.tree.get_command("account")
    monkeypatch.setattr(other, "user_config", player.user_config, raising=False)
    monkeypatch.setattr(
        PenguinContext, "from_interaction", AsyncMock(return_value=other)
    )
    await other.command.callback(other.interaction)
    newer = await query(other, "id:2765", "zh-TW")
    assert "1,002,765" in newer["embeds"][0].description
    await press(other, "account")
    await press(other, "account_settings")
    await press(other, "confirm:logout")
    await press(other, "logout")
    before = len(player.message.payloads)
    event = click(player, locale="zh-TW")
    if await old.interaction_check(event):
        await old.to_next_page.callback(event)
    assert len(player.message.payloads) > before
    payload = player.message.payloads[-1]
    text = " ".join(str(entry.to_dict()) for entry in payload.get("embeds", ()))
    assert all(value not in text for value in ("990,120", "1,000,120", "1,002,765"))
    assert [
        call.args[0] for call in player.net.get_personal_bests_on_song.await_args_list
    ] == [120, 2765]
    assert other.message.flags.ephemeral and player.message.flags.ephemeral
    session_for(other).active_view.stop()


async def test_excluded_only_title_has_no_suggestion_and_fresh_query_still_works(
    library,
):
    from chuni_penguin.services.song_discovery import SongDiscoveryService

    service = SongDiscoveryService(library.bot.database, library.bot.utils.aliases)
    result = await service.search(FIRST, ignore_exact=True, excluded_song_ids=(120,))
    assert not result.candidates and not result.needs_choice
    ctx = await library.invoke("song", FIRST)
    await choose(ctx, "EXP")
    await submit(ctx, await ask(ctx), FIRST)
    assert current(ctx).state.difficulty == "EXP"
    assert current(ctx).songs[0].id == 120


@pytest.mark.parametrize("locale", ["zh-TW", "en-US"])
async def test_search_list_opens_an_exact_local_song_without_sending_a_second_message(
    library, base, monkeypatch, locale
):
    ctx = TestContext(library.bot)
    monkeypatch.setattr(ctx, "user_config", base.user_config, raising=False)
    ctx.command = library.tree.get_command("song_search")
    event = ctx.interaction = click(ctx, locale=locale)
    event.command = ctx.command

    async def send(content=None, **payload):
        return await ctx.message.edit(content=content, **payload)

    event.response.send_message = AsyncMock(side_effect=send)
    event.followup.send = AsyncMock(side_effect=send)
    await ctx.command.callback(ctx.command.binding, event, "id:120")
    initial = event.response.defer.await_args or event.response.send_message.await_args
    assert initial.kwargs["ephemeral"]
    payload = ctx.message.payloads[-1]
    assert "id:120" in payload["content"] and FIRST in payload["content"]
    assert "id:2765" not in payload["content"]
    view = payload.get("view")
    assert view is not None
    before = len(ctx.message.payloads)
    intruder = click(ctx, owner=22)
    assert not await view.interaction_check(intruder)
    assert intruder.response.send_message.await_args.kwargs["ephemeral"]
    assert len(ctx.message.payloads) == before
    opened = await pick(ctx, view, FIRST)
    try:
        assert opened.songs[0].id == 120 and opened.state.tab == "overview"
        await choose(ctx, "tab:rating")
        await choose(ctx, "lib")
        assert summary(ctx).title == f"{FIRST} · MASTER"
        assert "984" in summary(ctx).fields[0].name
        assert ctx.message.flags.ephemeral and not ctx.new_private_messages
        assert (
            event.response.send_message.await_count + event.followup.send.await_count
            <= 1
        )
    finally:
        await opened.deactivate()
