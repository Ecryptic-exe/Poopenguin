"""NET score card behavior on the real song UI with an in-memory catalog."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from discord.ext import commands

from chuni_penguin.adapters.errors import AuthenticationError, MaintenanceError
from chuni_penguin.database import Chart
from chuni_penguin.services.song_details import SongScores
from chuni_penguin.types import Chart as ScoreChart
from chuni_penguin.types import ClearLamp, ComboLamp, Difficulty, PersonalBest
from chuni_penguin.types import Song as ScoreSong
from chuni_penguin.ui.entrypoints import score_entry, song_entry
from chuni_penguin.ui.panel import restore_song_panel, session_for
from chuni_penguin.ui.song_details import (
    SongDetailsData,
    SongDifficultySelect,
    SongMoreSelect,
)
from tests.test_explicit_song_id import ctx as context_fixture
from tests.test_panels import Message, assert_rows, interaction

ctx = context_fixture
pytestmark = pytest.mark.asyncio


def best(song_id, difficulty, score):
    return PersonalBest(
        song=ScoreSong(id=song_id, title="Alpha"),
        chart=ScoreChart(difficulty=Difficulty(difficulty)),
        score=score,
        clear_lamp=ClearLamp.clear,
        combo_lamp=ComboLamp.none,
    )


def mock_scores(monkeypatch, *records):
    lookup = AsyncMock(return_value=SongScores("chunithm_net", records))
    monkeypatch.setattr(SongDetailsData, "scores", lookup)
    return lookup


async def add_expert(ctx):
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        db.add(Chart(song_id=120, difficulty="EXP", level="11", available=True))


@pytest.mark.parametrize("guild", [None, SimpleNamespace(id=33)])
async def test_public_song_scores_always_open_a_private_card(ctx, monkeypatch, guild):
    ctx.guild = guild
    ctx.user_config.privacy_mode = False
    public = ctx.response = ctx.message = Message(private=False)
    lookup = mock_scores(monkeypatch, best(120, "MAS", 987654))
    await song_entry.callback(ctx.interaction, "id:120")
    card = public.payloads[-1]["view"]
    before = list(public.payloads)
    assert not await card.interaction_check(interaction(ctx, user_id=12))
    lookup.assert_not_awaited()
    menu = next(c for c in card.children if isinstance(c, SongMoreSelect))
    menu._values = ["tab:scores"]
    click = interaction(ctx)
    click.locale = "zh-TW"
    private = Message()
    private.id = 202
    click.original_response.return_value = private
    click.edit_original_response = AsyncMock(side_effect=private.edit)
    await menu.callback(click)
    click.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
    assert public.payloads == before and card.state.tab == "overview"
    child = private.payloads[-1]["view"]
    assert child.message is private and child.ctx.panel_session is not ctx.panel_session
    assert "987,654" in private.payloads[-1]["embeds"][0].description
    assert "song_details:network" not in str(child.to_components())
    lookup.assert_awaited_once_with(child.songs[0], "chunithm_net")
    assert_rows(child)
    await child.deactivate()
    await card.deactivate()


async def test_direct_score_shows_played_difficulty_and_reopens_exact_song(
    ctx, monkeypatch
):
    await add_expert(ctx)
    lookup = mock_scores(
        monkeypatch, best(120, "EXP", 999876), best(2765, "MAS", 987654)
    )
    await score_entry.callback(ctx.interaction, "id:120")
    message = ctx.response
    card = message.payloads[-1]["view"]
    text = message.payloads[-1]["embeds"][0].description
    assert "MASTER" in text and "EXPERT" in text
    assert "987,654" not in text and "999,876" not in text
    assert card.correct_song in card.children
    assert card.correct_song.label == "查下一首"
    selector = next(c for c in card.children if isinstance(c, SongDifficultySelect))
    selector._values = ["EXP"]
    await selector.callback(interaction(ctx))
    assert "999,876" in message.payloads[-1]["embeds"][0].description
    assert card.correct_song in card.children
    assert card.correct_song.label == "查下一首"
    assert session_for(ctx).route.query == "id:120"
    assert session_for(ctx).route.difficulty == "EXP"
    assert "song_details:network" not in str(card.to_components())
    assert_rows(card)
    await card.open_song.callback(interaction(ctx))
    assert card.state.tab == "overview" and card.state.difficulty == "EXP"
    assert lookup.await_count == 2
    restored = await restore_song_panel(ctx)
    assert restored.songs[restored.state.song_index].id == 120
    assert restored.state.difficulty == "EXP"
    assert session_for(ctx).route.query == "id:120"
    assert lookup.await_count == 2
    await restored.deactivate()


@pytest.mark.parametrize(
    "old_source", ["mixed", "chunilib:export", "chunirec:jp2", "kamaitachi"]
)
async def test_stale_score_source_never_queries_net(ctx, monkeypatch, old_source):
    lookup = mock_scores(monkeypatch)
    await song_entry.callback(ctx.interaction, "id:120")
    card = ctx.response.payloads[-1]["view"]
    click = interaction(ctx)
    await card.transition(click, tab="scores", network=old_source)
    lookup.assert_not_awaited()
    assert click.response.send_message.await_args.kwargs["ephemeral"]
    await card.deactivate()


@pytest.mark.parametrize(
    ("error", "notice"),
    [
        (AuthenticationError("private"), "/account"),
        (commands.CommandError("private"), "/account"),
        (MaintenanceError(), "維護"),
        (TimeoutError("private"), "重試"),
    ],
)
async def test_failure_can_retry_same_chart_and_never_reuses_a_score(
    ctx, monkeypatch, error, notice
):
    lookup = mock_scores(monkeypatch)
    lookup.side_effect = [
        SongScores("chunithm_net", (best(120, "MAS", 987654),)),
        error,
        SongScores("chunithm_net", (best(120, "MAS", 1000100),)),
    ]
    await score_entry.callback(ctx.interaction, "id:120")
    card = ctx.response.payloads[-1]["view"]
    assert "987,654" in ctx.response.payloads[-1]["embeds"][0].description
    await card.open_song.callback(interaction(ctx))
    await card.transition(interaction(ctx), tab="scores")
    text = ctx.response.payloads[-1]["embeds"][0].description
    assert notice in text and "private" not in text and "987,654" not in text
    assert card.retry_page in card.children
    await card.retry_page.callback(interaction(ctx))
    assert "1,000,100" in ctx.response.payloads[-1]["embeds"][0].description
    assert {args.args[0].id for args in lookup.await_args_list} == {120}
    assert card.state.difficulty == "MAS"
    await card.deactivate()


async def test_missing_score_song_can_be_corrected_in_place(ctx, monkeypatch):
    lookup = mock_scores(monkeypatch, best(2765, "MAS", 998899))
    await score_entry.callback(ctx.interaction, "id:121")
    missed = ctx.response.payloads[-1]["view"]
    lookup.assert_not_awaited()
    assert missed.retry in missed.children
    click = interaction(ctx)
    await missed.retry.callback(click)
    modal = click.response.send_modal.await_args.args[0]
    assert modal.inputs["query"].default == "id:121"
    modal.inputs["query"]._value = "id:2765"
    await modal.on_submit(interaction(ctx))
    card = ctx.message.payloads[-1]["view"]
    assert card.state.tab == "scores" and card.songs[card.state.song_index].id == 2765
    assert "998,899" in ctx.message.payloads[-1]["embeds"][0].description
    lookup.assert_awaited_once_with(card.songs[0], "chunithm_net")
    await card.deactivate()
    modal.stop()


async def test_card_rechecks_net_after_sync_and_logout(ctx):
    from chuni_penguin.services.net_scores import invalidate_net_scores

    await add_expert(ctx)
    net = ctx.net.get_personal_bests_on_song
    net.return_value = [best(120, "MAS", 987654), best(120, "EXP", 981234)]
    await score_entry.callback(ctx.interaction, "id:120")
    card = ctx.response.payloads[-1]["view"]
    assert "987,654" in ctx.response.payloads[-1]["embeds"][0].description
    await card.transition(interaction(ctx), difficulty="EXP")
    assert "981,234" in ctx.response.payloads[-1]["embeds"][0].description
    net.assert_awaited_once_with(120, validate_page=True)

    net.return_value = [best(120, "MAS", 1000100)]
    invalidate_net_scores(ctx.bot, ctx.author.id)
    await card.transition(interaction(ctx), difficulty="MAS")
    text = ctx.response.payloads[-1]["embeds"][0].description
    assert "1,000,100" in text and "987,654" not in text

    ctx.bot.services.database.cookies.get_by_discord_id.return_value = None
    invalidate_net_scores(ctx.bot, ctx.author.id)
    await card.transition(interaction(ctx), difficulty="EXP")
    text = ctx.response.payloads[-1]["embeds"][0].description
    assert "/account" in text and "981,234" not in text and "1,000,100" not in text
    assert net.await_count == 2
    await card.deactivate()


async def test_public_anchor_cannot_become_a_score_by_setting_a_private_flag(
    ctx, monkeypatch
):
    from chuni_penguin.ui.panel import show_song

    ctx.guild = SimpleNamespace(id=33)
    ctx.user_config.privacy_mode = False
    ctx._panel_private = True
    ctx.response = ctx.message = Message(private=False)
    lookup = mock_scores(monkeypatch, best(120, "MAS", 987654))
    card = await show_song(ctx, "id:120", tab="scores")
    lookup.assert_not_awaited()
    assert card.state.tab == "overview"
    assert "/score" in ctx.message.payloads[-1]["content"]
    assert "987,654" not in str(ctx.message.payloads)
    await card.deactivate()


async def test_empty_card_offers_new_query_without_replaying_first_song(
    ctx, monkeypatch
):
    lookup = mock_scores(monkeypatch)
    await score_entry.callback(ctx.interaction, "id:120")
    card = ctx.response.payloads[-1]["view"]
    assert card.correct_song in card.children
    click = interaction(ctx)
    await card.correct_song.callback(click)
    modal = click.response.send_modal.await_args.args[0]
    assert modal.inputs["query"].default is None
    assert session_for(ctx).route.query == "id:120"
    lookup.return_value = SongScores("chunithm_net", (best(2765, "MAS", 1000123),))
    modal.inputs["query"]._value = "id:2765"
    await modal.on_submit(interaction(ctx))
    reply = ctx.response.payloads[-1]
    assert "1,000,123" in reply["embeds"][0].description
    assert [args.args[0].id for args in lookup.await_args_list] == [120, 2765]
    assert session_for(ctx).route.query == "id:2765"
    assert card.is_finished()
    await reply["view"].deactivate()
    modal.stop()


async def test_earlier_score_form_cannot_replace_the_new_song(ctx, monkeypatch):
    lookup = mock_scores(monkeypatch)
    await score_entry.callback(ctx.interaction, "id:120")
    first = ctx.response.payloads[-1]["view"]
    forms = []
    for _ in range(2):
        click = interaction(ctx)
        await first.correct_song.callback(click)
        forms.append(click.response.send_modal.await_args.args[0])
    old, current = forms
    current.inputs["query"]._value = "id:2765"
    await current.on_submit(interaction(ctx))
    before = list(ctx.response.payloads)
    old.inputs["query"]._value = "id:120"
    stale = interaction(ctx)
    await old.on_submit(stale)
    assert [args.args[0].id for args in lookup.await_args_list] == [120, 2765]
    assert stale.response.send_message.await_args.kwargs["ephemeral"]
    assert ctx.response.payloads == before
    await ctx.response.payloads[-1]["view"].deactivate()
    for modal in forms:
        modal.stop()


async def test_blank_next_song_does_not_replay_the_previous_lookup(ctx, monkeypatch):
    lookup = mock_scores(monkeypatch, best(120, "MAS", 999876))
    await score_entry.callback(ctx.interaction, "id:120")
    card = ctx.response.payloads[-1]["view"]
    click = interaction(ctx)
    await card.correct_song.callback(click)
    modal = click.response.send_modal.await_args.args[0]
    assert modal.inputs["query"].default is None
    assert session_for(ctx).route.query == "id:120"
    modal.inputs["query"]._value = "   "
    submit = interaction(ctx)
    await modal.on_submit(submit)
    lookup.assert_awaited_once()
    assert submit.response.send_message.await_args.kwargs["ephemeral"]
    assert session_for(ctx).active_view is card
    await card.deactivate()
    modal.stop()


async def test_score_for_a_missing_catalog_difficulty_is_not_an_empty_song(
    ctx, monkeypatch
):
    mock_scores(monkeypatch, best(120, "EXP", 999876))
    await score_entry.callback(ctx.interaction, "id:120")
    reply = ctx.response.payloads[-1]
    assert "EXPERT" in reply["embeds"][0].description
    assert "999,876" not in reply["embeds"][0].description
    await reply["view"].deactivate()


async def test_logout_during_a_difficulty_change_cannot_publish_old_scores(ctx):
    from chuni_penguin.services.net_scores import invalidate_net_scores

    await add_expert(ctx)
    net = ctx.net.get_personal_bests_on_song
    net.return_value = [best(120, "MAS", 987654)]
    await score_entry.callback(ctx.interaction, "id:120")
    card = ctx.response.payloads[-1]["view"]
    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed(*args, **kwargs):
        started.set()
        await release.wait()
        return [best(120, "EXP", 999876)]

    invalidate_net_scores(ctx.bot, ctx.author.id)
    net.side_effect = delayed
    pending = asyncio.create_task(card.transition(interaction(ctx), difficulty="EXP"))
    try:
        await asyncio.wait_for(started.wait(), 5)
        ctx.bot.services.database.cookies.get_by_discord_id.return_value = None
        invalidate_net_scores(ctx.bot, ctx.author.id)
    finally:
        release.set()
        await pending
    text = ctx.response.payloads[-1]["embeds"][0].description
    assert "/account" in text and "999,876" not in text and "987,654" not in text
    await card.deactivate()
