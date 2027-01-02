"""A song search belongs to the card state that opened it, not just its message."""

import asyncio

import pytest

from chuni_penguin.database import Chart
from chuni_penguin.ui.entrypoints import score_entry
from chuni_penguin.ui.panel import session_for
from chuni_penguin.ui.song_search import song_query_modal
from tests.test_analysis_entrypoints import click, current, select
from tests.test_analysis_entrypoints import commands as registered_commands
from tests.test_explicit_song_id import ctx as memory_context

base = memory_context
commands = registered_commands
pytestmark = pytest.mark.asyncio


async def _score_form(ctx):
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        db.add(Chart(song_id=120, difficulty="EXP", level="11", available=True))
    ctx.command = score_entry
    await ctx.command.callback(ctx.interaction, "id:120")
    view = current(ctx)
    event = click(ctx)
    assert await view.interaction_check(event)
    await view.correct_song.callback(event)
    modal = event.response.send_modal.await_args.args[0]
    modal.inputs["query"]._value = "id:2765"
    return view, modal


def _assert_unchanged(ctx, view, posted, submitted):
    assert len(ctx.message.payloads) == posted
    assert current(ctx) is view and session_for(ctx).active_view is view
    assert not view.is_finished()
    notice = (
        submitted.response.send_message.await_args or submitted.followup.send.await_args
    )
    assert notice and notice.kwargs["ephemeral"]


@pytest.mark.parametrize("change", ["open_song", "difficulty", "round_trip"])
async def test_old_score_form_cannot_replay_after_an_in_place_action(base, change):
    card, modal = await _score_form(base)
    try:
        if change == "open_song":
            await card.open_song.callback(click(base))
            assert card.state.tab == "overview"
        else:
            await select(base, "EXP")
            assert card.state.difficulty == "EXP"
            if change == "round_trip":
                await select(base, "MAS")
                assert card.state.difficulty == "MAS"
        assert current(base) is card
        posted = len(base.message.payloads)
        late = click(base)
        await modal.on_submit(late)
        assert [
            call.args[0] for call in base.net.get_personal_bests_on_song.await_args_list
        ] == [120]
        _assert_unchanged(base, card, posted, late)
    finally:
        modal.stop()
        await session_for(base).active_view.deactivate()


async def test_new_score_form_without_an_intervening_action_still_works(base):
    first, modal = await _score_form(base)
    try:
        await modal.on_submit(click(base))
        assert [
            call.args[0] for call in base.net.get_personal_bests_on_song.await_args_list
        ] == [120, 2765]
        assert current(base).songs[0].id == 2765
        assert first.is_finished() and base.message.flags.ephemeral
    finally:
        modal.stop()
        await session_for(base).active_view.deactivate()


async def test_score_submission_waiting_for_ack_cannot_retire_a_newer_selection(base):
    card, modal = await _score_form(base)
    late = click(base)
    started, release = asyncio.Event(), asyncio.Event()
    original = late.response.defer.side_effect

    async def delayed_ack(**kwargs):
        started.set()
        await release.wait()
        await original(**kwargs)

    late.response.defer.side_effect = delayed_ack
    pending = asyncio.create_task(modal.on_submit(late))
    try:
        try:
            await asyncio.wait_for(started.wait(), 5)
            await card.open_song.callback(click(base))
            assert current(base) is card and card.state.tab == "overview"
            posted = len(base.message.payloads)
        finally:
            release.set()
            await asyncio.wait_for(pending, 5)
        assert [
            call.args[0] for call in base.net.get_personal_bests_on_song.await_args_list
        ] == [120]
        _assert_unchanged(base, card, posted, late)
    finally:
        modal.stop()
        await session_for(base).active_view.deactivate()


async def test_analysis_source_change_expires_search_on_the_same_public_card(commands):
    ctx = await commands.invoke("rating_chart", "id:2888", source="mixed")
    card = current(ctx)
    modal = song_query_modal(card.ctx, card.state.tab, "id:2888")
    try:
        await select(ctx, "rec")
        assert current(ctx) is card and card.state.analysis_source == "rec"
        assert "7,569" in str(ctx.message.payloads[-1]["embeds"][0].to_dict())
        posted = len(ctx.message.payloads)
        modal.inputs["query"]._value = "id:3"
        late = click(ctx)
        await modal.on_submit(late)
        _assert_unchanged(ctx, card, posted, late)
        assert card.songs[card.state.song_index].id == 2888
    finally:
        modal.stop()


async def test_standalone_song_search_does_not_steal_or_expire_another_card(commands):
    first = await commands.invoke("song", None)
    form = first.interaction.response.send_modal.await_args.args[0]
    try:
        other = await commands.invoke("song", "id:2888")
        await select(other, "EXP")
        card = current(other)
        posted = len(other.message.payloads)
        form.query._value = "id:3"
        await form.on_submit(click(first))
        opened = session_for(first).active_view
        assert opened.songs[opened.state.song_index].id == 3
        assert opened.message is not other.message
        assert current(other) is card and card.state.difficulty == "EXP"
        assert len(other.message.payloads) == posted and not card.is_finished()
    finally:
        form.stop()


@pytest.mark.parametrize("step", ["settings", "permissions"])
async def test_search_cannot_win_after_a_slow_account_or_permission_check(
    base, step, monkeypatch
):
    card, form = await _score_form(base)
    waiting = asyncio.Event()
    finish = asyncio.Event()
    submitted = click(base)
    if step == "settings":
        owner, name = base.bot.services.users, "fetch_user_config"
    else:
        owner, name = base.bot.services.permissions, "check"
    previous = getattr(owner, name)

    async def delay(*args, **kwargs):
        waiting.set()
        await finish.wait()
        return await previous(*args, **kwargs)

    monkeypatch.setattr(owner, name, delay)
    requested = asyncio.create_task(form.on_submit(submitted))
    try:
        try:
            await asyncio.wait_for(waiting.wait(), 3)
            await card.open_song.callback(click(base))
            assert card.state.tab == "overview"
            posted = len(base.message.payloads)
            route = session_for(base).route
        finally:
            finish.set()
            await asyncio.wait_for(requested, 5)
        _assert_unchanged(base, card, posted, submitted)
        assert session_for(base).route == route
        assert [
            c.args[0] for c in base.net.get_personal_bests_on_song.await_args_list
        ] == [120]
    finally:
        form.stop()
        await session_for(base).active_view.deactivate()
