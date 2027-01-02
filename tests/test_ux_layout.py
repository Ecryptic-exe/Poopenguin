from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from chuni_penguin.database import Alias, Chart, Song
from chuni_penguin.ui.chart_results import ChartResultsView
from chuni_penguin.ui.panel import (
    PanelRoute,
    navigate,
    session_for,
    show_account,
    show_panel,
    show_song,
)
from chuni_penguin.ui.song_details import SongDetailsView
from tests.test_panels import Message, assert_rows, interaction
from tests.test_panels import ctx as context_fixture

ctx = context_fixture


async def seed_results(ctx):
    async def seed(db):
        for index in range(12):
            db.add(
                Song(
                    id=50001 + index,
                    title=f"Filter fixture {index:02}",
                    artist="Fixture",
                    chunithm_catcode=0,
                    genre="ORIGINAL",
                    version="X-VERSE",
                    available=True,
                    removed=False,
                )
            )
        await db.flush()
        for index in range(12):
            db.add(
                Chart(
                    id=100001 + index,
                    song_id=50001 + index,
                    difficulty="MAS",
                    level="14",
                    const=14.0,
                    maxcombo=100,
                )
            )

    await ctx.bot.database.writer.execute_fn(seed)
    await ctx.bot.utils.aliases.reload()


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["zh-TW", "en-US"])
@pytest.mark.parametrize("old_source", ["net", "chunilib:export", "chunirec:jp"])
async def test_account_uses_only_net_on_cold_and_reopened_panels(
    ctx, locale, old_source
):
    ctx.interaction.locale = locale
    session = session_for(ctx)
    session.route = PanelRoute("account", source=old_source)
    view = await show_account(ctx)
    payload = ctx.response.payloads[-1]
    assert payload["embed"].title == "CHUNITHM-NET"
    assert session.route.source == "net"
    assert_rows(view)
    actions = [c.action for c in view.children if getattr(c, "action", None)]
    assert "account_settings" in actions
    assert len(actions) == len(set(actions))
    components = str(view.to_components()).lower()
    assert "login" in components or "登入" in components or "sign in" in components
    for retired in ("mixed", "chunilib", "chunirec", "kamaitachi", "切換帳號"):
        assert retired not in components
    view.stop()


@pytest.mark.asyncio
async def test_find_to_exact_chart_and_back_keeps_filters_page_and_public_anchor(ctx):
    await seed_results(ctx)
    public = Message(private=False)
    ctx.message = ctx.response = public
    session_for(ctx).message = public
    await show_panel(ctx, "chart")
    await navigate(
        ctx,
        interaction(ctx),
        "find",
        values={"level": "14", "difficulty": "MAS", "version": "X-VERSE"},
    )
    results = session_for(ctx).active_view
    assert isinstance(results, ChartResultsView)
    await results.change_page(interaction(ctx), 1)
    selected = results.page_charts[0]
    await results.select_chart(interaction(ctx), str(selected.id))
    card = session_for(ctx).active_view
    assert isinstance(card, SongDetailsView)
    assert card.songs[card.state.song_index].id == selected.song_id
    assert card.state.difficulty == selected.difficulty and card.state.tab == "chart"
    assert session_for(ctx).message is public
    await navigate(card.ctx, interaction(ctx), "return_results")
    restored = session_for(ctx).active_view
    assert isinstance(restored, ChartResultsView) and restored.page == 1
    assert restored.page_charts[0].id == selected.id
    assert session_for(ctx).parameters["find"] == {
        "level": "14",
        "difficulty": "MAS",
        "version": "X-VERSE",
    }
    assert session_for(ctx).message is public
    assert_rows(restored)
    restored.stop()


@pytest.mark.asyncio
async def test_tag_results_use_canonical_chart_ids_and_preserve_tag_on_return(
    ctx, monkeypatch
):
    async with ctx.bot.begin_db_read() as db:
        chart = await db.scalar(select(Chart))
    monkeypatch.setattr(
        ctx.bot.phase1_charts,
        "tag_matches",
        AsyncMock(return_value=[(1, {"chart_id": chart.id})]),
    )
    await show_panel(ctx, "chart")
    await navigate(ctx, interaction(ctx), "tags", values={"tag": "交互"})
    results = session_for(ctx).active_view
    assert results.charts[0].id == chart.id
    await results.select_chart(interaction(ctx), str(chart.id))
    card = session_for(ctx).active_view
    await navigate(card.ctx, interaction(ctx), "return_results")
    assert session_for(ctx).route.section == "tags"
    assert session_for(ctx).parameters["tags"] == {"tag": "交互"}
    session_for(ctx).active_view.stop()


@pytest.mark.asyncio
async def test_alias_modal_uses_selected_song_then_returns_same_tab_source(ctx):
    ctx.guild = SimpleNamespace(id=33)
    view = await show_song(ctx, "Offline fixture", tab="chart")
    await view.transition(interaction(ctx), network="chunithm_net")
    selected_id = view.songs[view.state.song_index].id
    await navigate(view.ctx, interaction(ctx), "alias")
    aliases = session_for(ctx).active_view
    changed = interaction(ctx)
    await navigate(aliases.ctx, changed, "alias_add")
    modal = changed.response.send_modal.call_args.args[0]
    assert set(modal.inputs) == {"added_alias"}
    modal.inputs["added_alias"]._value = "context shortcut"
    await modal.on_submit(interaction(ctx))
    async with ctx.bot.begin_db_read() as db:
        alias = await db.scalar(select(Alias).where(Alias.alias == "context shortcut"))
        assert alias.song_id == selected_id and alias.guild_id == 33
    await navigate(session_for(ctx).active_view.ctx, interaction(ctx), "song_return")
    card = session_for(ctx).active_view
    assert card.state.tab == "chart" and card.state.network == "chunithm_net"
    assert card.songs[card.state.song_index].id == selected_id
    await card.deactivate()


@pytest.mark.asyncio
async def test_failure_retry_preserves_operation_and_can_recover(ctx, monkeypatch):
    from chuni_penguin.services.player_sources import SourceError
    from tests.test_panels import link_net_fixture

    await link_net_fixture(ctx)
    await show_account(ctx)
    sync = AsyncMock(side_effect=[SourceError("來源暫時無法連線"), "同步完成"])
    monkeypatch.setattr(ctx.bot.get_cog("V2Players"), "sync_native", sync)
    await navigate(ctx, interaction(ctx), "run_sync")
    assert "來源暫時無法連線" in ctx.message.payloads[-1]["embed"].description
    retry = next(
        item
        for item in session_for(ctx).active_view.children
        if getattr(item, "action", None) == "run_sync"
    )
    await retry.callback(interaction(ctx))
    assert sync.await_count == 2
    assert "同步完成" in ctx.message.payloads[-1]["embed"].description
    assert session_for(ctx).retry_action is None
    session_for(ctx).active_view.stop()


@pytest.mark.asyncio
async def test_stale_private_link_cannot_start_a_new_credential_dialog(ctx):
    session = session_for(ctx)
    session.route = PanelRoute("account", source="chunirec:jp2")
    await show_account(ctx)
    changed = interaction(ctx)
    await navigate(ctx, changed, "link_source")
    changed.response.send_modal.assert_not_called()
    assert session.route.source == "net"
    assert "chunirec" not in str(ctx.response.payloads[-1]).lower()
    session.active_view.stop()


@pytest.mark.asyncio
async def test_song_compare_reads_selected_canonical_record_and_returns_without_search(
    ctx, monkeypatch
):
    view = await show_song(ctx, "Offline fixture", tab="chart")
    song_id = view.songs[view.state.song_index].id
    difficulty = view.state.difficulty
    players = ctx.bot.get_cog("V2Players")
    rows = [
        {
            "id": str(song_id),
            "song_id": song_id,
            "title": "Offline fixture",
            "diff": difficulty,
            "score": 1000000,
        },
        {
            "id": "9999",
            "song_id": 9999,
            "title": "Unrelated",
            "diff": difficulty,
            "score": 999999,
        },
    ]
    exact = AsyncMock(return_value=rows)
    fuzzy = AsyncMock(side_effect=AssertionError("Must not rerun fuzzy search"))
    monkeypatch.setattr(players, "source_rows", exact)
    monkeypatch.setattr(players, "matching_rows", fuzzy)
    await navigate(
        view.ctx,
        interaction(ctx),
        "compare",
        values={"user_id": "11", "query": "Offline fixture"},
    )
    assert exact.await_count == 2 and all(
        call.kwargs["song_id"] == song_id for call in exact.call_args_list
    )
    assert "Unrelated" not in str(ctx.message.payloads[-1])
    await navigate(session_for(ctx).active_view.ctx, interaction(ctx), "song_return")
    restored = session_for(ctx).active_view
    assert (
        restored.state == view.state
        and restored.songs[restored.state.song_index].id == song_id
    )
    await restored.deactivate()
