import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from discord.ext import commands

from chuni_penguin.config import Config, use_config
from chuni_penguin.database import Alias, Chart, Song
from chuni_penguin.services.song_details import (
    SongDetailsData,
    SongLeaderboard,
    SongScores,
)
from chuni_penguin.services.tsaibee_statistics import (
    ChartStatistics,
    SongStatistics,
    StatisticsSource,
)
from chuni_penguin.types import (
    Chart as ScoreChart,
)
from chuni_penguin.types import (
    ClearLamp,
    ComboLamp,
    Difficulty,
    Judgements,
    Leaderboard,
    LeaderboardEntry,
    NotePercentage,
    PersonalBest,
)
from chuni_penguin.types import (
    Song as ScoreSong,
)
from chuni_penguin.ui.song_details import (
    SongDetailsState,
    SongDetailsView,
    SongMoreSelect,
)
from tests.test_explicit_song_id import ctx as context_fixture
from tests.upstream.test_chart_view import seed_record

panel_ctx = context_fixture


@pytest.fixture(autouse=True)
def chinese_ui():
    with use_config(Config.from_mapping({"fun": {"language": "chinese"}})):
        yield


def make_song(song_id=1, *, difficulties=("BAS", "EXP", "MAS", "ULT")):
    song = Song(
        id=song_id,
        title=f"Song {song_id}",
        artist="Artist",
        genre="ORIGINAL",
        version="X-VERSE",
        available=True,
        removed=False,
        aliases=[],
        bpm=180,
        duration=123000,
        jacket="test.jpg",
    )
    charts = [
        Chart(
            song=song,
            song_id=song_id,
            difficulty=difficulty,
            level="14+",
            const=14.7,
            maxcombo=1000,
            tap=500,
            hold=0,
            slide=200,
            air=250,
            flick=50,
            charter="Designer",
            sdvxin_chart_view=None,
        )
        for difficulty in difficulties
    ]
    return song, charts


def make_context():
    return SimpleNamespace(
        author=SimpleNamespace(id=123),
        bot=SimpleNamespace(is_owner=AsyncMock(return_value=True), offline=True),
    )


def make_view(*songs_and_charts, **kwargs):
    ctx = make_context()
    data = SongDetailsData(ctx)
    for song, charts in songs_and_charts:
        data._cache[("charts", song.id)] = tuple(charts)
    view = SongDetailsView(
        ctx, [pair[0] for pair in songs_and_charts], data=data, **kwargs
    )
    view.message = SimpleNamespace(edit=AsyncMock())
    return view, data


def interaction(user_id=123):
    return SimpleNamespace(
        user=SimpleNamespace(id=user_id),
        response=SimpleNamespace(
            defer=AsyncMock(), is_done=lambda: True, send_message=AsyncMock()
        ),
    )


def assert_limits(kwargs):
    assert sum(len(embed) for embed in kwargs["embeds"]) <= 6000
    for embed in kwargs["embeds"]:
        assert len(embed.title or "") <= 256
        assert len(embed.description or "") <= 4096
        assert len(embed.footer.text or "") <= 2048
        assert len(embed.fields) <= 25
        for field in embed.fields:
            assert len(field.name) <= 256
            assert len(field.value) <= 1024


@pytest.mark.asyncio
async def test_review_groups_and_pagination_leave_room_for_close_and_share_canonical_chart():
    from chuni_penguin.ui.chart_reviews import ReviewEntrySelect
    from chuni_penguin.ui.song_details import SongDetailsPage, SongPageSelect

    song, charts = make_song()
    charts[2].id = 444
    view, _ = make_view((song, charts), initial_tab="reviews")
    summary = {
        "groups": {
            "rating_bucket": [{"label": "16–16.49", "count": 1}],
            "primary_level": [],
            "experience_bucket": [],
        }
    }
    page = SongDetailsPage(
        view.state,
        charts,
        [[discord.Embed(title="Page 1")], [discord.Embed(title="Page 2")]],
        review_summary=summary,
    )
    view._controls(page)
    review = next(c for c in view.children if isinstance(c, ReviewEntrySelect))
    assert review.chart.id == 444
    assert [o.value for o in review.options] == ["write", "overall", "rating_bucket"]
    assert any(isinstance(c, SongPageSelect) for c in view.children)
    menu = next(c for c in view.children if isinstance(c, SongMoreSelect))
    assert sum(o.value == "action:close" for o in menu.options) == 1
    assert not any(isinstance(c, discord.ui.Button) for c in view.children)
    rows = view.to_components()
    assert len(rows) == 4
    assert all(
        sum(1 if c["type"] == 2 else 5 for c in row["components"]) <= 5 for row in rows
    )
    view.transition = AsyncMock()
    review._values = ["rating_bucket"]
    changed = interaction()
    await review.callback(changed)
    view.transition.assert_awaited_once_with(
        changed, review_group="rating_bucket", page=0
    )


@pytest.mark.asyncio
async def test_search_starts_with_six_song_tabs_and_no_remote_requests():
    view, data = make_view(make_song())
    data.scores = AsyncMock()
    data.leaderboard = AsyncMock()
    data.chart_image = AsyncMock()
    kwargs = await view._before_start()
    assert [c.custom_id for c in view.children] == [
        "song_details:more",
        "song_details:difficulty",
    ]
    menu = next(child for child in view.children if isinstance(child, SongMoreSelect))
    assert [o.value for o in menu.options if o.value.startswith("tab:")] == [
        "tab:overview",
        "tab:view",
        "tab:scores",
        "tab:chart",
        "tab:borders",
        "tab:rating",
    ]
    assert view.state.difficulty == "MAS"
    assert "Artist" in kwargs["embeds"][0].description
    assert_limits(kwargs)
    data.scores.assert_not_awaited()
    data.leaderboard.assert_not_awaited()
    data.chart_image.assert_not_awaited()


@pytest.mark.asyncio
async def test_detailed_flag_opens_chart_and_preserves_zero_note_counts():
    view, _ = make_view(make_song(), detailed=True)
    kwargs = await view._before_start()
    assert view.state.tab == "chart"
    assert "HOLD 0" in kwargs["embeds"][0].description
    assert "Designer" in kwargs["embeds"][0].description
    assert_limits(kwargs)


@pytest.mark.asyncio
async def test_song_switch_recovers_unavailable_tab_and_falls_back_to_existing_difficulty():
    selected = seed_record(120, "MAS")
    first = (selected.song, [selected])
    view, data = make_view(first, make_song(2, difficulties=("BAS",)))
    data.chart_image = AsyncMock(return_value=b"chart image")
    await view.transition(interaction(), tab="view")
    data.chart_image.assert_awaited_once()
    await view.transition(interaction(), song_index=1, page=0)
    assert view.state == SongDetailsState(
        song_index=1, tab="overview", difficulty="BAS", network="chunithm_net"
    )
    assert view.message.edit.call_args.kwargs["embeds"][0].title == "Song 2"
    assert any(
        field.name == "分頁切換"
        for field in view.message.edit.call_args.kwargs["embeds"][0].fields
    )


@pytest.mark.asyncio
async def test_same_song_worlds_end_is_a_human_named_difficulty_choice_not_another_song(
    monkeypatch,
):
    normal, normal_charts = make_song(1, difficulties=("BAS", "MAS"))
    special, special_charts = make_song(8001, difficulties=("WE",))
    special.title, special.artist = normal.title, normal.artist
    special.genre, special.removed, special.available = "WORLD'S END", True, False
    special_charts[0].level = "狂☆☆☆☆"
    special_charts[0].id = 9001
    view, _ = make_view(
        (normal, normal_charts),
        (special, special_charts),
        variant_charts=(*normal_charts, *special_charts),
        initial_tab="chart",
    )
    await view._before_start()
    chooser = next(
        item
        for item in view.children
        if isinstance(item, discord.ui.Select)
        and item.custom_id == "song_details:difficulty"
    )
    assert chooser.placeholder == "選擇難度／特殊譜面"
    assert not view._info_embed(normal, normal_charts).fields
    assert chooser.options[-1].label == "WORLD'S END 狂☆☆☆☆ · X-VERSE · 已下架"
    assert "8001" not in chooser.options[-1].label
    assert chooser.options[0].label.startswith("BASIC 14+ · 14.7 · X-VERSE")
    assert [option.value for option in chooser.options] == ["0:BAS", "0:MAS", "1:WE"]
    assert (
        view.previous_song not in view.children and view.next_song not in view.children
    )
    chooser._values = ["1:WE"]
    await chooser.callback(interaction())
    assert (
        view.songs[view.state.song_index].id == 8001 and view.state.difficulty == "WE"
    )
    current = next(i for i in view.children if i.custom_id == "song_details:difficulty")
    assert [o.value for o in current.options if o.default] == ["1:WE"]
    assert "已下架" in current.options[-1].label
    assert not view.message.edit.call_args.kwargs["embeds"][-1].footer.text
    from chuni_penguin.services.chart_reviews import ChartReviewService

    view.ctx.bot.database = object()
    monkeypatch.setattr(
        ChartReviewService,
        "public_summary",
        AsyncMock(return_value={"available": False, "minimum": 1}),
    )
    await view.transition(interaction(), tab="reviews")
    review_button = next(
        item
        for item in view.children
        if getattr(item, "placeholder", "") == "撰寫／管理評價"
    )
    assert review_button.chart.id == 9001 and review_button.chart.song_id == 8001
    chooser = next(
        item
        for item in view.children
        if getattr(item, "custom_id", "") == "song_details:difficulty"
    )
    chooser._values = ["0:MAS"]
    await chooser.callback(interaction())
    assert view.songs[view.state.song_index].id == 1 and view.state.difficulty == "MAS"
    current = next(i for i in view.children if i.custom_id == "song_details:difficulty")
    assert [o.value for o in current.options if o.default] == ["0:MAS"]
    assert len(view.to_components()) <= 5
    assert_limits(view.message.edit.call_args.kwargs)
    await view.deactivate()


@pytest.mark.asyncio
@pytest.mark.parametrize("unknown", ["const", "maxcombo"])
async def test_unknown_chart_values_do_not_produce_fabricated_analysis(unknown):
    song, charts = make_song(difficulties=("MAS",))
    setattr(charts[0], unknown, None)
    view, _ = make_view((song, charts))
    await view.transition(
        interaction(), tab="rating_table" if unknown == "const" else "borders"
    )
    embed = view.message.edit.call_args.kwargs["embeds"][0]
    assert "未知" in " ".join(str(field.value) for field in embed.fields)
    if unknown == "const":
        assert not any(field.name == "目標分數 → 單曲 Rating" for field in embed.fields)
    else:
        assert not any(field.name == "Score Deduction" for field in embed.fields)
    assert_limits(view.message.edit.call_args.kwargs)


@pytest.mark.asyncio
async def test_worlds_end_is_browsable_without_a_rating_value():
    view, _ = make_view(make_song(difficulties=("WE",)))
    await view.transition(interaction(), tab="rating_table")
    embed = view.message.edit.call_args.kwargs["embeds"][0]
    assert view.state.difficulty == "WE"
    assert any("不計入 Rating" in str(field.value) for field in embed.fields)
    assert not any(field.name == "目標分數 → 單曲 Rating" for field in embed.fields)


@pytest.mark.asyncio
async def test_missing_chart_data_does_not_fetch_remote_data():
    view, data = make_view(make_song(difficulties=()))
    data.scores = AsyncMock()
    await view.transition(interaction(), tab="scores")
    assert "沒有譜面資料" in view.message.edit.call_args.kwargs["embeds"][0].description
    data.scores.assert_not_awaited()


@pytest.mark.asyncio
async def test_score_is_filtered_by_song_and_selected_difficulty():
    view, data = make_view(make_song())

    def record(song_id, difficulty):
        return PersonalBest(
            song=ScoreSong(id=song_id, title="Song"),
            chart=ScoreChart(
                difficulty=Difficulty(difficulty), level="14+", internal_level=14.7
            ),
            score=1007500,
            clear_lamp=ClearLamp.clear,
            combo_lamp=ComboLamp.all_justice,
            rating=Decimal("16.70"),
            play_count=10,
            ajc_count=0,
        )

    data.scores = AsyncMock(
        return_value=SongScores(
            "Test network", [record(1, "MAS"), record(1, "EXP"), record(999, "MAS")]
        )
    )
    rendered = await view.render(SongDetailsState(tab="scores"))
    assert len(rendered.pages) == 1
    assert rendered.pages[0][0].description is not None
    assert rendered.pages[0][0].description.endswith("\n123")
    assert "Test network" not in rendered.pages[0][0].description
    assert "**1,007,500** · SSS · ALL JUSTICE" in rendered.pages[0][0].description
    assert rendered.pages[0][0].title == "Song 1"
    assert "16.70" in rendered.pages[0][0].footer.text
    await view.transition(interaction(), tab="scores", difficulty="ULT")
    assert "暫無成績" in view.message.edit.call_args.kwargs["embeds"][0].description


@pytest.mark.asyncio
async def test_failed_page_can_be_retried_and_does_not_expose_errors():
    view, data = make_view(make_song())
    data.scores = AsyncMock(
        side_effect=[commands.CommandError("SECRET-EXAMPLE"), SongScores("Test", ())]
    )
    await view.transition(interaction(), tab="scores")
    first = view.message.edit.call_args.kwargs
    assert "SECRET-EXAMPLE" not in str(first["embeds"][0].to_dict())
    assert "/account" in first["embeds"][0].description
    await view.transition(interaction(), tab="overview")
    await view.transition(interaction(), tab="scores")
    assert "暫無成績" in view.message.edit.call_args.kwargs["embeds"][0].description
    assert data.scores.await_count == 2


@pytest.mark.asyncio
async def test_slow_old_request_cannot_overwrite_a_later_tab():
    view, data = make_view(make_song())
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_scores(*_):
        entered.set()
        await release.wait()
        return SongScores("Test", ())

    data.scores = slow_scores
    old = asyncio.create_task(view.transition(interaction(), tab="scores"))
    await asyncio.wait_for(entered.wait(), 3)
    await view.transition(interaction(), tab="chart")
    release.set()
    await old
    assert view.state.tab == "chart"
    assert view.message.edit.await_count == 1
    assert "Designer" in view.message.edit.call_args.kwargs["embeds"][0].description


@pytest.mark.asyncio
@pytest.mark.parametrize("slow_statistics", [False, True])
@pytest.mark.parametrize("older_tab", ["chart", "scores"])
async def test_slow_acknowledgment_does_not_reorder_clicks(slow_statistics, older_tab):
    selected = seed_record(2888, "MAS")
    view, data = make_view(
        (selected.song, [selected]),
        analysis_source="mixed" if slow_statistics else "lib",
    )
    data.scores = AsyncMock(return_value=SongScores("Test", ()))
    first = interaction()
    entered, release = asyncio.Event(), asyncio.Event()
    progress_shown = asyncio.Event()

    async def statistics(song_id, difficulty):
        if slow_statistics:
            # The Rec preview must be visible before the Lib result arrives.
            await asyncio.wait_for(progress_shown.wait(), timeout=10)
        row = SongStatistics(120, 987654, (1, 2, 3, 4, 5, 6), aj=2, fc=3)
        return ChartStatistics(
            row,
            StatisticsSource({(difficulty, song_id): row}, "2026-10-30", saved=True),
        )

    view.ctx.bot.tsaibee_statistics = SimpleNamespace(chart=statistics, offline=True)
    view.message.edit.side_effect = lambda **kwargs: progress_shown.set()

    async def delayed_defer():
        entered.set()
        await release.wait()

    # This is a fresh component, unlike the already deferred command fixture.
    first.response.is_done = lambda: release.is_set()
    first.response.defer.side_effect = delayed_defer
    newer = interaction()
    older = asyncio.create_task(view.transition(first, tab=older_tab))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        await view.transition(newer, tab="rating")
    finally:
        release.set()
        await older

    first.response.defer.assert_awaited_once_with()
    newer.response.defer.assert_not_awaited()
    assert view.state.tab == "rating"
    edits = [call.kwargs["embeds"][0] for call in view.message.edit.await_args_list]
    assert len(edits) == (2 if slow_statistics else 1)
    if slow_statistics:
        assert "Chunirec" in edits[0].fields[0].name
        assert "Chunilib · 讀取中" in edits[0].fields[-1].value
    assert "Chunilib" in edits[-1].fields[0].name
    assert "987,654" in edits[-1].fields[0].value
    data.scores.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["switch", "timeout"])
async def test_superseded_private_reply_never_fetches_scores(
    panel_ctx, monkeypatch, action
):
    from chuni_penguin.ui.entrypoints import song_entry
    from tests.test_panels import Message
    from tests.test_panels import interaction as click

    ctx = panel_ctx
    ctx.guild = SimpleNamespace(id=33)
    public = ctx.response = ctx.message = Message(private=False)
    await song_entry.callback(ctx.interaction, "id:120")
    view = public.payloads[-1]["view"]
    lookup = AsyncMock(return_value=SongScores("NET", ()))
    monkeypatch.setattr(SongDetailsData, "scores", lookup)
    private = Message()
    private.id = 202
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed_response():
        entered.set()
        await release.wait()
        return private

    first = click(ctx)
    first.original_response.side_effect = delayed_response
    first.edit_original_response.side_effect = private.edit
    older = asyncio.create_task(view.transition(first, tab="scores"))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        if action == "switch":
            await view.transition(click(ctx), tab="chart")
            assert view.state.tab == "chart"
        else:
            await view.on_timeout()
            assert public.payloads[-1]["view"] is None
        before = list(public.payloads)
    finally:
        release.set()
        await older

    first.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
    lookup.assert_not_awaited()
    assert public.payloads == before
    assert len(private.payloads) == 1 and "/score" in private.payloads[0]["content"]
    await view.deactivate()


@pytest.mark.asyncio
async def test_chart_attachment_is_removed_when_switching_back_to_text():
    selected = seed_record(120, "MAS")
    view, data = make_view((selected.song, [selected]))
    data.chart_image = AsyncMock(return_value=b"image bytes")
    await view.transition(interaction(), tab="view")
    image_kwargs = view.message.edit.call_args.kwargs
    assert image_kwargs["attachments"][0].filename == "chart.jpg"
    assert image_kwargs["embeds"][0].image.url == "attachment://chart.jpg"
    await view.transition(interaction(), tab="view", mirror=True)
    assert data.chart_image.call_args.kwargs["mirror"] is True
    await view.transition(interaction(), tab="chart")
    assert view.message.edit.call_args.kwargs["attachments"] == []
    assert not view.message.edit.call_args.kwargs["embeds"][0].image.url


@pytest.mark.asyncio
async def test_long_leaderboard_and_aliases_fit_discord_and_keep_all_entries():
    song, charts = make_song()
    song.aliases = [
        Alias(alias=f"alias-{i}-" + "a" * 200, guild_id=0) for i in range(60)
    ]
    view, data = make_view((song, charts))
    overview = await view.render(SongDetailsState())
    assert len(overview.pages) > 1
    assert "alias-59-" in "".join(page[0].description for page in overview.pages)
    entries = [
        LeaderboardEntry(
            position=i,
            player_name=f"Player {i}",
            score=1010000 - i,
            judgements=None,
            combo_lamp=None,
            clear_lamp=None,
            ajc_count=None,
            achieved_at=None,
        )
        for i in range(1, 24)
    ]
    data.leaderboard = AsyncMock(
        return_value=SongLeaderboard(
            "Test", Leaderboard(updated_at=datetime.now(UTC), ranking=entries)
        )
    )
    rendered = await view.render(SongDetailsState(tab="leaderboard"))
    assert len(rendered.pages) == 3
    assert "Player 23" in rendered.pages[-1][0].description
    assert all(not e.author.name for page in rendered.pages for e in page)
    for result in (overview, rendered):
        for index in range(len(result.pages)):
            result.state = replace_state = SongDetailsState(
                tab=result.state.tab, page=index
            )
            kwargs = view._kwargs(result, editing=True)
            assert view.state.page == replace_state.page
            assert_limits(kwargs)
    await view.transition(interaction(), tab="leaderboard", page=99)
    assert view.state.page == 2


@pytest.mark.asyncio
async def test_no_chunirec_link_is_added():
    song, charts = make_song()
    song.chunirec_id = "not-used"
    view, _ = make_view((song, charts))
    await view.transition(interaction(), tab="links")
    text = str(view.message.edit.call_args.kwargs["embeds"][0].to_dict())
    assert "wikiwiki" in text
    assert "youtube" in text
    assert "chunirec" not in text


@pytest.mark.asyncio
async def test_menu_ids_stay_stable_after_a_page_update():
    view, _ = make_view(make_song())
    await view._before_start()
    original = [child.custom_id for child in view.children]
    assert original == ["song_details:more", "song_details:difficulty"]
    await view.transition(interaction(), tab="chart")
    assert original == [child.custom_id for child in view.children]


@pytest.mark.asyncio
async def test_search_command_starts_the_unified_view(monkeypatch):
    from chuni_penguin.cogs.chunithm import search

    song, charts = make_song()
    ctx = make_context()
    ctx.guild = None
    ctx.user_config = SimpleNamespace(synthesis_alt_jacket="default")
    ctx.find_songs = AsyncMock(return_value=SimpleNamespace(songs=[song]))
    message = SimpleNamespace(edit=AsyncMock())
    ctx.respond_or_edit = AsyncMock(return_value=message)

    @asynccontextmanager
    async def typing():
        yield

    ctx.typing = typing
    ctx.bot.utils = SimpleNamespace()
    ctx.bot.services = SimpleNamespace(autocomplete=None)
    ctx.bot.get_cog = lambda _: None
    data = SongDetailsData(ctx)
    data._cache[("charts", song.id)] = tuple(charts)
    created = []

    def build(context, items, **kwargs):
        view = SongDetailsView(context, items, data=data, **kwargs)
        created.append(view)
        return view

    from chuni_penguin.ui import song_details

    monkeypatch.setattr(song_details, "SongDetailsView", build)
    await search.SearchCog(ctx.bot)._info_inner(ctx, query="song", detailed=True)
    ctx.find_songs.assert_awaited_once_with("song", load_global_aliases=True)
    assert ctx.respond_or_edit.await_count == 1
    assert ctx.respond_or_edit.call_args.kwargs["view"] is created[0]
    assert created[0].message is message
    assert "Designer" in ctx.respond_or_edit.call_args.kwargs["embeds"][0].description


@pytest.mark.asyncio
async def test_database_failure_is_contained_and_a_later_retry_can_work():
    view, data = make_view(make_song())
    charts = data.cached_charts(view.songs[0])
    data._cache.clear()
    data.charts = AsyncMock(side_effect=[RuntimeError("SECRET-EXAMPLE"), charts])
    first = await view._before_start()
    assert "SECRET-EXAMPLE" not in str(first["embeds"][0].to_dict())
    await view.transition(interaction(), tab="chart")
    assert "Designer" in view.message.edit.call_args.kwargs["embeds"][0].description


@pytest.mark.asyncio
async def test_other_users_including_owner_cannot_load_requesters_scores():
    view, _ = make_view(make_song())
    other = interaction(999)
    assert not await view.interaction_check(other)
    other.response.send_message.assert_awaited_once()
    view.ctx.bot.is_owner.assert_not_awaited()
    assert await view.interaction_check(interaction())


@pytest.mark.asyncio
async def test_timeout_removes_controls_and_prevents_further_loads():
    view, data = make_view(make_song())
    await view._before_start()
    data.close = AsyncMock()
    await view.on_timeout()
    assert not view.children
    assert view.message.edit.call_args.kwargs["view"] is None
    assert "MASTER" in view.message.edit.call_args.kwargs["content"]
    assert view.is_finished()
    data.close.assert_awaited_once()
    last = interaction()
    last.response.is_done = lambda: False
    await view.transition(last, tab="scores")
    last.response.defer.assert_not_awaited()
    assert last.response.send_message.call_args.kwargs["ephemeral"]
    deferred = interaction()
    await view.transition(deferred, tab="scores")
    deferred.response.defer.assert_not_awaited()
    deferred.response.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_direct_chart_opens_exact_worlds_end_without_search_and_can_mirror():
    charts, other = [seed_record(8022, "WE")], [seed_record(8020, "WE")]
    song, second = charts[0].song, other[0].song
    assert song.title == second.title and song.id != second.id
    view, data = make_view(
        (song, charts),
        (second, other),
        variant_charts=(*charts, *other),
        initial_tab="view",
        difficulty="WE",
    )
    view.ctx._song_mode = "direct"
    view.state = SongDetailsState(tab="view", song_index=1, difficulty="WE")
    data.chart_image = AsyncMock(return_value=b"view")
    direct = await view._before_start()
    assert view.open_song in view.children and view.mirror_button in view.children
    assert direct["embeds"][0].url.endswith("?id=026&diff=we")
    assert not direct["embeds"][0].description
    assert direct["files"][0].filename == "chart.jpg"
    assert data.chart_image.await_args.args[0].song_id == second.id
    await view.open_song.callback(interaction())
    assert view.state.song_index == 1 and view.state.tab == "view"
    picker = next(c for c in view.children if c.custom_id == "song_details:difficulty")
    assert len({o.label for o in picker.options}) == 2
    assert [o.value for o in picker.options if o.default] == ["1:WE"]
    menu = next(c for c in view.children if isinstance(c, SongMoreSelect))
    assert "action:mirror" in {o.value for o in menu.options}
    menu._values = ["action:mirror"]
    await menu.callback(interaction())
    assert data.chart_image.await_args.kwargs["mirror"]
    assert data.chart_image.await_args.args[0].song_id == second.id
    assert view.message.edit.await_args.kwargs["embeds"][0].url.endswith(
        "id=026&diff=we&mrr=1"
    )
    await view.deactivate()


@pytest.mark.asyncio
async def test_direct_score_enters_single_chart_overview_and_never_reloads_score():
    view, data = make_view(make_song(difficulties=("ULT",)), initial_tab="scores")
    view.ctx._song_mode = "direct"
    record = PersonalBest(
        song=ScoreSong(id=1, title="Song 1"),
        chart=ScoreChart(
            difficulty=Difficulty("ULT"),
            level="14+",
            internal_level=14.7,
            max_combo=1200,
        ),
        score=1007500,
        clear_lamp=ClearLamp.clear,
        combo_lamp=ComboLamp.full_combo,
        rating=Decimal("16.70"),
        overpower=Decimal("84.00"),
        max_combo=1200,
        play_count=20,
        judgements=Judgements(justice_critical=1200, justice=0, attack=0, miss=0),
        note_percentage=NotePercentage(
            tap=100, hold=100, slide=100, air=100, flick=100
        ),
    )
    data.scores = AsyncMock(return_value=SongScores("NET", [record]))
    direct = await view._before_start()
    assert {c.label for c in view.children} == {"Song", "查下一首"}
    assert "1,007,500" in direct["embeds"][0].description
    card = direct["embeds"][0]
    assert "16.70" in card.footer.text and "OP: 84.00" in card.footer.text
    assert "SSS · FULL COMBO ▸ x1200/1200" in card.description
    assert not card.fields
    await view.open_song.callback(interaction())
    assert (view.state.tab, view.state.difficulty) == ("overview", "ULT")
    assert [c.custom_id for c in view.children] == ["song_details:more"]
    assert "ULTIMA" in view.message.edit.call_args.kwargs["embeds"][0].author.name
    data.scores.assert_awaited_once()
    await view.transition(interaction(), tab="scores")
    detail = view.message.edit.call_args.kwargs["embeds"][0]
    assert {"判定明細", "音符達成率"} <= {field.name for field in detail.fields}
    await view.deactivate()


@pytest.mark.asyncio
async def test_expiry_preserves_only_last_displayed_selection_during_slow_load():
    song, charts = make_song()
    charts[-1].version = "SUN PLUS"
    view, data = make_view((song, charts))
    await view._before_start()
    await view.transition(interaction(), difficulty="ULT")
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        started.set()
        await release.wait()
        return SongScores("NET", ())

    data.scores = delayed
    pending = asyncio.create_task(
        view.transition(interaction(), tab="scores", difficulty="MAS")
    )
    await asyncio.wait_for(started.wait(), 3)
    await view.on_timeout()
    release.set()
    await pending
    edit = view.message.edit.call_args.kwargs
    assert edit["view"] is None and "attachments" not in edit
    assert "ULTIMA" in edit["content"] and "SUN PLUS" in edit["content"]
    assert "MASTER" not in edit["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entry", "tier"),
    [("compare", "MAS"), ("context", "MAS"), ("context", None), ("context", "ULT")],
)
async def test_compare_result_has_no_controls_and_prefers_the_requested_chart(
    panel_ctx, monkeypatch, entry, tier
):
    from chuni_penguin.constants import JACKET_BASE
    from chuni_penguin.context import PenguinContext

    ctx = panel_ctx
    ctx.bot.user = SimpleNamespace(id=987)
    ctx.bot.cached_messages = []
    image = f"{JACKET_BASE}/fixture.jpg"
    target = seed_record(3, tier or "MAS")
    song = target.song
    song.jacket = image
    if tier:
        view, data = make_view((song, [target]), initial_tab="view", difficulty=tier)
        view.ctx._song_mode = "direct"
        data.chart_image = AsyncMock(return_value=b"fixture")
        result = await view._before_start()
        source = result["embeds"][0]
        result["files"][0].close()
        await view.deactivate()
    else:
        source = discord.Embed().set_thumbnail(url=image)
    message = SimpleNamespace(
        id=18,
        author=ctx.bot.user,
        channel=ctx.channel,
        embeds=[source],
        components=[],
        message_snapshots=[],
    )
    jacket = SimpleNamespace(song=song, jacket_url=image)
    records = [
        PersonalBest(
            song=ScoreSong(id=song.id, title=song.title, jacket_url=image),
            chart=ScoreChart(difficulty=Difficulty(diff), level="14+"),
            score=score,
            clear_lamp=ClearLamp.clear,
            combo_lamp=ComboLamp.full_combo,
        )
        for diff, score in [("EXP", 990000), ("MAS", 1007500)]
    ]

    @asynccontextmanager
    async def network(*args, **kwargs):
        yield SimpleNamespace(
            NAME="NET",
            get_personal_bests_on_song=AsyncMock(return_value=records),
            get_minimal_profile=AsyncMock(
                return_value=SimpleNamespace(username="Reader")
            ),
        )

    from chuni_penguin.ui.entrypoints import configure_entrypoints

    bot = ctx.bot
    bot._connection = SimpleNamespace(_command_tree=None)
    bot.http = None
    bot.tree = discord.app_commands.CommandTree(bot)
    bot.settings = Config.from_mapping({})
    bot.services.utils = bot.utils
    bot.add_command = lambda command: None
    configure_entrypoints(bot)
    native = bot.panel_score_queries
    monkeypatch.setattr(bot.chunithm_networks, "network", network)
    monkeypatch.setattr(
        native.score_queries, "jackets_for_images", AsyncMock(return_value=[jacket])
    )
    monkeypatch.setattr(PenguinContext, "from_interaction", AsyncMock(return_value=ctx))

    async def history(*, limit):
        yield message

    ctx.channel.history = history
    ctx.resolve_message_reference = AsyncMock(return_value=None)
    if entry == "compare":
        ctx.command = ctx.bot.tree.get_command("compare")
        await ctx.command.callback(ctx.interaction)
    else:
        ctx.command = ctx.bot.tree.get_command(
            "View your score", type=discord.AppCommandType.message
        )
        await ctx.command.callback(ctx.interaction, message)
    result = ctx.message.payloads[-1]
    assert result.get("view") is None
    assert result["content"] == ctx.author.display_name
    card = result["embed"]
    assert card.thumbnail.url == image
    assert "1,007,500" in str(card.to_dict())
    if tier:
        assert card.color.value == Difficulty(tier).color()
    if tier == "MAS":
        assert "990,000" not in str(card.to_dict())
    else:
        assert "990,000" in str(card.to_dict())
    if tier == "ULT":
        assert "ULTIMA 尚無成績" in card.description
        assert [field.name for field in card.fields] == ["EXPERT", "MASTER"]
