"""Requery through owner-bound controls on the existing in-memory command fixtures."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from chuni_penguin.services.song_details import SongScores
from chuni_penguin.ui.entrypoints import score_entry
from chuni_penguin.ui.panel import PanelModal, session_for
from chuni_penguin.ui.song_details import SongDetailsData
from tests.test_analysis_entrypoints import base as base_fixture
from tests.test_analysis_entrypoints import click, current, select, summary
from tests.test_analysis_entrypoints import commands as commands_fixture
from tests.test_net_song_card import best, mock_scores
from tests.test_panels import assert_rows, interaction

base = base_fixture
commands = commands_fixture
pytestmark = pytest.mark.asyncio


async def requery(ctx):
    before = len(ctx.message.payloads)
    card = current(ctx)
    event = await select(ctx, "action:correct")
    event.response.send_modal.assert_awaited_once()
    form = event.response.send_modal.await_args.args[0]
    assert isinstance(form, PanelModal)
    assert len(ctx.message.payloads) == before
    assert current(ctx) is card and not card.is_finished()
    return form


async def submit(ctx, form, query, *, owner=11):
    event = click(ctx, owner=owner)
    form.inputs["query"]._value = query
    try:
        await form.on_submit(event)
    finally:
        form.stop()
    return event


@pytest.mark.parametrize(
    ("locale", "title"),
    [("zh-TW", "重新搜尋歌曲"), ("en-US", "Search for a song again")],
)
async def test_cancel_keeps_card_and_original_input(commands, locale, title):
    ctx = await commands.invoke("song", "id:2888", locale=locale)
    card = current(ctx)
    form = await requery(ctx)
    assert form.title == title
    assert form.inputs["query"].default == "id:2888"
    form.stop()
    await select(ctx, "EXP")
    assert current(ctx) is card and card.state.difficulty == "EXP"
    await select(ctx, "tab:chart")
    await submit(ctx, await requery(ctx), "id:3")
    changed = current(ctx)
    assert changed.songs[changed.state.song_index].id == 3
    assert changed.state.tab == "chart" and changed.state.difficulty == "EXP"
    assert card.is_finished()


async def test_stale_blank_and_foreign_forms_never_replace_the_song(commands):
    ctx = await commands.invoke("song", "id:2888")
    first = current(ctx)
    for query, owner in (("  ", 11), ("id:3", 12)):
        refused = await submit(ctx, await requery(ctx), query, owner=owner)
        assert refused.response.send_message.await_args.kwargs["ephemeral"]
        assert current(ctx) is first
    stale = await requery(ctx)
    await submit(ctx, await requery(ctx), "id:3")
    replacement = current(ctx)
    assert replacement.songs[replacement.state.song_index].id == 3
    before = len(ctx.message.payloads)
    refused = await submit(ctx, stale, "id:2888")
    assert refused.response.send_message.await_args.kwargs["ephemeral"]
    assert current(ctx) is replacement and len(ctx.message.payloads) == before
    expired = await requery(ctx)
    await replacement.on_timeout()
    before = len(ctx.message.payloads)
    refused = await submit(ctx, expired, "id:2888")
    assert refused.response.send_message.await_args.kwargs["ephemeral"]
    assert len(ctx.message.payloads) == before


async def test_requery_round_trip_keeps_rec_and_full_chart(commands):
    ctx = await commands.invoke("rating_chart", "id:2888", source="rec", detailed=True)
    for old, new in ((2888, 3), (3, 2888)):
        form = await requery(ctx)
        assert form.inputs["query"].default == f"id:{old}"
        await submit(ctx, form, f"id:{new}")
        view = current(ctx)
        assert view.songs[view.state.song_index].id == new
        assert view.state.analysis_source == "rec"
        assert view.state.tab == "rating_model"
        assert "Chunilib" not in str(summary(ctx).to_dict())
        assert session_for(ctx).route.source == "net"
    assert "7,569" in str(summary(ctx).to_dict())


async def test_chart_shortcut_is_blank_then_song_menu_keeps_mirror(
    commands, monkeypatch
):
    image = AsyncMock(return_value=b"synthetic chart")
    monkeypatch.setattr(SongDetailsData, "chart_image", image)
    ctx = await commands.invoke("chart", "id:2888", locale="en-US")
    card = current(ctx)
    assert card.correct_song in card.children and card.open_song in card.children
    assert card.correct_song.label == "Another song"
    event = click(ctx)
    await card.correct_song.callback(event)
    form = event.response.send_modal.await_args.args[0]
    assert form.inputs["query"].default is None
    await submit(ctx, form, "id:3")
    card = current(ctx)
    assert card.songs[card.state.song_index].id == 3
    assert card.state.tab == "view" and card.mirror_button in card.children
    await card.mirror_button.callback(click(ctx))
    assert current(ctx).state.mirror
    await card.open_song.callback(click(ctx))
    await select(ctx, "EXP")
    assert current(ctx).state.mirror
    await submit(ctx, await requery(ctx), "id:2888")
    result = current(ctx)
    assert result.songs[result.state.song_index].id == 2888
    assert result.state.difficulty == "EXP" and result.state.mirror
    assert result.state.tab == "view" and image.await_args.kwargs["mirror"]


async def test_direct_score_blank_shortcut_stays_private(base, monkeypatch):
    lookup = mock_scores(monkeypatch, best(120, "MAS", 999123))
    await score_entry.callback(base.interaction, "id:120")
    base.interaction.response.defer.assert_awaited_once_with(
        thinking=True, ephemeral=True
    )
    card = base.response.payloads[-1]["view"]
    assert_rows(card)
    assert card.correct_song in card.children and card.correct_song.label == "查下一首"
    event = interaction(base)
    await card.correct_song.callback(event)
    modal = event.response.send_modal.await_args.args[0]
    assert modal.inputs["query"].default is None
    modal.inputs["query"]._value = "id:2765"
    lookup.return_value = SongScores("chunithm_net", (best(2765, "MAS", 1000123),))
    try:
        await modal.on_submit(interaction(base))
    finally:
        modal.stop()
    next_card = base.response.payloads[-1]["view"]
    assert_rows(next_card)
    assert next_card.message.flags.ephemeral and card.is_finished()
    assert [call.args[0].id for call in lookup.await_args_list] == [120, 2765]
    assert "1,000,123" in base.response.payloads[-1]["embeds"][0].description
    await next_card.deactivate()


async def test_typed_case_and_spaces_survive_candidate_selection(commands):
    ctx = await commands.invoke("song", "HyPeRrEaLiTy")
    form = await requery(ctx)
    assert form.inputs["query"].default == "HyPeRrEaLiTy"
    await submit(ctx, form, "SaMe   SeArCh")
    chooser = ctx.message.payloads[-1]["view"]
    index = next(
        i
        for i, candidate in enumerate(chooser.result.candidates)
        if candidate.song.id == 3
    )
    await chooser.open_candidate(click(ctx), index)
    assert current(ctx).songs[0].id == 3
    form = await requery(ctx)
    assert form.inputs["query"].default == "SaMe   SeArCh"
    form.stop()


async def test_permission_denial_never_fetches_replacement_and_allows_return(
    commands, monkeypatch
):
    from chuni_penguin.services.song_discovery import SongDiscoveryService

    ctx = await commands.invoke("song", "id:2888")
    form = await requery(ctx)
    lookup = AsyncMock()
    monkeypatch.setattr(SongDiscoveryService, "search", lookup)
    ctx.bot.services.permissions.check.return_value = False
    await submit(ctx, form, "id:3")
    lookup.assert_not_awaited()
    ctx.bot.services.permissions.check.return_value = True
    panel = ctx.message.payloads[-1]["view"]
    if panel is not form.origin:
        control = next(
            item
            for item in panel.children
            if "song_return"
            in [option.value for option in getattr(item, "options", ())]
        )
        control._values = ["song_return"]
        await control.callback(click(ctx))
    assert current(ctx).songs[0].id == 2888
    again = await requery(ctx)
    assert again.inputs["query"].default == "id:2888"
    again.stop()


async def test_late_chart_cannot_replace_submitted_song(commands, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(self, chart, *, mirror=False):
        if chart.song_id == 2888:
            started.set()
            await release.wait()
        return b"synthetic"

    monkeypatch.setattr(SongDetailsData, "chart_image", delayed)
    ctx = await commands.invoke("song", "id:2888")
    pending = asyncio.create_task(select(ctx, "tab:view"))
    try:
        await asyncio.wait_for(started.wait(), 5)
        await submit(ctx, await requery(ctx), "id:3")
        assert current(ctx).songs[0].id == 3
        count = len(ctx.message.payloads)
    finally:
        release.set()
        await pending
    assert len(ctx.message.payloads) == count
    assert current(ctx).state.tab == "view"


async def test_retry_after_no_match_keeps_exp_and_source(commands):
    ctx = await commands.invoke("rating_chart", "id:2888", source="rec", detailed=True)
    await select(ctx, "EXP")
    await submit(ctx, await requery(ctx), "id:12345678")
    chooser = ctx.message.payloads[-1]["view"]
    retry = click(ctx)
    await chooser.retry.callback(retry)
    form = retry.response.send_modal.await_args.args[0]
    assert form.inputs["query"].default == "id:12345678"
    await submit(ctx, form, "id:3")
    card = current(ctx)
    assert card.songs[0].id == 3
    assert card.state.difficulty == "EXP"
    assert card.state.tab == "rating_model" and card.state.analysis_source == "rec"
