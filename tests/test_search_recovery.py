"""Search recovery through the actual slash callbacks and an in-memory catalog."""

import pytest

from chuni_penguin.database import Chart
from chuni_penguin.services.catalog import CachedAlias
from chuni_penguin.services.song_discovery import SongDiscoveryService
from chuni_penguin.ui.entrypoints import chart_entry, score_entry
from chuni_penguin.ui.panel import PanelRoute, session_for
from chuni_penguin.ui.song_details import SongDetailsState, SongDetailsView
from chuni_penguin.ui.song_search import (
    SongCandidateSelect,
    SongSearchView,
    discover_song,
    song_query_modal,
)
from tests.test_explicit_song_id import ctx as memory_context
from tests.test_panels import interaction
from tests.test_song_variant_discovery import song

ctx = memory_context
pytestmark = pytest.mark.asyncio


def service(ctx):
    return SongDiscoveryService(ctx.bot.database, ctx.bot.utils.aliases)


async def test_exclude_only_match_and_all_worlds_end_variants(ctx):
    title = "四次元跳躍機関"
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        db.add(song(501, title, "koutaq"))
    await ctx.bot.utils.reload_alias_cache()
    search = service(ctx)
    result = await search.search(title, ignore_exact=True, exclude_song_id=501)
    assert not result.candidates and not result.needs_choice
    family = await search.search("Alpha")
    assert {s.id for s in family.candidates[0].songs} == {120, 711}
    result = await search.search("Alpha", excluded_song_ids=(120, 711))
    assert not result.candidates and not result.needs_choice


async def test_dead_alias_never_lends_its_identity_to_a_live_title(ctx):
    ctx.bot.utils.alias_cache[33].append(CachedAlias(99, "失效別名", "Beta", 99999, 33))
    search = service(ctx)
    vanished = await search.search("失效別名", guild_id=33)
    assert not vanished.candidates and not vanished.exact_alias
    ignored = await search.search("one", guild_id=33, ignore_exact=True)
    assert not ignored.exact_alias
    assert all(c.method != "alias" or c.score < 100 for c in ignored.candidates)


@pytest.mark.parametrize(
    ("query", "expected"), [("id:120", 120), ("id:2765", 2765), ("1", 2254)]
)
async def test_local_identity_and_numeric_title_survive_correction(
    ctx, query, expected
):
    result = await service(ctx).search(query, guild_id=33)
    assert [candidate.song.id for candidate in result.candidates] == [expected]
    assert not result.needs_choice
    excluded = await service(ctx).search(query, exclude_song_id=expected)
    assert not excluded.candidates


async def test_tied_editions_keep_artist_version_and_id_visible(ctx):
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        for sid, artist, version in (
            (600, "Artist A", "SUN"),
            (601, "Artist B", "NEW"),
        ):
            item = song(sid, "Twin", artist)
            item.version = version
            item.charts = [Chart(difficulty="MAS", level="12", available=True)]
            db.add(item)
    await ctx.bot.utils.reload_alias_cache()
    await chart_entry.callback(ctx.interaction, "Twin")
    chooser = ctx.message.payloads[-1]["view"]
    assert isinstance(chooser, SongSearchView)
    menu = next(c for c in chooser.children if isinstance(c, SongCandidateSelect))
    texts = [f"{o.label} {o.description}" for o in menu.options]
    assert len(texts) == 2
    for sid, artist, version in ((600, "Artist A", "SUN"), (601, "Artist B", "NEW")):
        assert any(all(x in t for x in (str(sid), artist, version)) for t in texts)
    chooser.stop()


@pytest.mark.parametrize(
    ("entry", "tab", "private"),
    [(chart_entry, "view", False), (score_entry, "scores", True)],
    ids=["chart", "score"],
)
async def test_empty_direct_search_retries_in_english_on_original_tab(
    ctx, entry, tab, private
):
    ctx.interaction.locale = "en-US"
    await entry.callback(ctx.interaction, "ID:99999")
    assert (
        ctx.interaction.response.defer.await_args.kwargs.get("ephemeral", False)
        is private
    )
    payload = ctx.message.payloads[-1]
    chooser = payload["view"]
    assert isinstance(chooser, SongSearchView)
    assert not payload.get("embeds") and not payload.get("attachments")
    assert chooser.retry in chooser.children
    assert chooser.retry.label.isascii()
    click = interaction(ctx)
    click.locale = "en-US"
    assert await chooser.interaction_check(click)
    await chooser.retry.callback(click)
    modal = click.response.send_modal.await_args.args[0]
    assert modal.song_tab == tab and modal.title.isascii()
    assert modal.inputs["query"].default == "ID:99999"
    assert not song_query_modal(ctx, tab, None).inputs["query"].default
    ctx.net.get_personal_bests_on_song.assert_not_awaited()
    chooser.stop()


async def test_weak_single_score_match_requires_owner_confirmation(ctx):
    await score_entry.callback(ctx.interaction, "Alphx")
    chooser = ctx.message.payloads[-1]["view"]
    assert isinstance(chooser, SongSearchView)
    assert len(chooser.result.candidates) == 1
    assert chooser.result.candidates[0].song.id == 120
    stranger = interaction(ctx, user_id=12)
    assert not await chooser.interaction_check(stranger)
    ctx.net.get_personal_bests_on_song.assert_not_awaited()
    click = interaction(ctx)
    assert await chooser.interaction_check(click)
    await chooser.open_candidate(click, 0)
    ctx.net.get_personal_bests_on_song.assert_awaited_once_with(120, validate_page=True)
    assert not await chooser.interaction_check(interaction(ctx))
    ctx.net.get_personal_bests_on_song.assert_awaited_once()
    await session_for(ctx).active_view.deactivate()


async def test_retry_after_replacement_cannot_change_current_card(ctx):
    await chart_entry.callback(ctx.interaction, "id:99999")
    old = ctx.message.payloads[-1]["view"]
    modal = song_query_modal(ctx, "view", "id:99999")
    await discover_song(ctx, "id:99998", tab="view")
    current = session_for(ctx).active_view
    assert current is not old
    assert not await old.interaction_check(interaction(ctx))
    modal.inputs["query"]._value = "id:120"
    event = interaction(ctx)
    await modal.on_submit(event)
    assert event.response.send_message.await_args.kwargs["ephemeral"]
    assert session_for(ctx).active_view is current
    current.stop()


async def test_analysis_choice_keeps_difficulty_and_provider_off_account_route(
    ctx, monkeypatch
):
    ctx._song_mode = "browse"
    session = session_for(ctx)
    session.route = PanelRoute("chart", difficulty="EXP")
    session.song_card = {
        "state": SongDetailsState(
            tab="rating_model", difficulty="EXP", analysis_source="rec"
        )
    }
    opened = []

    async def capture(view):
        opened.append(view.state)
        view.stop()

    monkeypatch.setattr(SongDetailsView, "start", capture)
    await discover_song(ctx, "Alphx", tab="rating_model")
    chooser = session.active_view
    assert isinstance(chooser, SongSearchView) and not opened
    await chooser.open_candidate(interaction(ctx), 0)
    [state] = opened
    assert (state.tab, state.difficulty, state.analysis_source) == (
        "rating_model",
        "EXP",
        "rec",
    )
    assert session.route.source == "net"
    ctx.net.get_personal_bests_on_song.assert_not_awaited()
