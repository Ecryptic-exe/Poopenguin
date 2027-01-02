"""Exercise Discord's real song controls with offline chart and card boundaries."""

import asyncio
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from chuni_penguin.services.analysis_data import (
    AnalysisResult,
    ChartSample,
    Model,
    Sample,
    SourceAnalysis,
)
from chuni_penguin.ui import song_details as ui
from chuni_penguin.ui.panel import session_for

pytestmark = pytest.mark.asyncio


class Message:
    id = 42

    def __init__(self, *, private=False):
        self.flags = SimpleNamespace(ephemeral=private)
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)
        return self


def event(ctx, *, deferred=False, original=None):
    message = original or ctx.response
    response = SimpleNamespace(
        is_done=lambda: deferred,
        send_message=AsyncMock(),
        edit_message=message.edit,
    )

    async def defer(**kwargs):
        nonlocal deferred
        assert not deferred
        deferred = True

    response.defer = AsyncMock(side_effect=defer)
    return SimpleNamespace(
        user=ctx.author,
        response=response,
        message=ctx.response,
        original_response=AsyncMock(return_value=message),
        edit_original_response=AsyncMock(side_effect=message.edit),
        locale="en-US",
    )


def result(chart, mode, *, partial=False):
    providers = ("lib", "rec") if mode == "mixed" else (mode,)
    parts = tuple(
        SourceAnalysis(
            ChartSample(
                provider,
                chart.song_id,
                chart.difficulty,
                "42",
                "2026-10-04",
                Sample(200),
                (Sample(120, 1000000, (0, 1, 2, 3, 4, 100), cls=170),),
            ),
            Model(),
        )
        for provider in providers
    )
    return AnalysisResult(
        chart.song_id, chart.difficulty, mode, parts[:1] if partial else parts
    )


@pytest.fixture
def make_view(monkeypatch, request):
    async def analyze(bot, chart, *, mode="mixed", on_partial=None):
        return result(chart, mode)

    async def build(
        data, chart, *, language, detailed=False, section="summary", pending=False
    ):
        title = (
            f"{chart.difficulty} {data.mode} {section} {detailed} {pending} {language}"
        )
        pages = [[discord.Embed(title=title)]]
        if section == "groups":
            pages.append([discord.Embed(title="Second group page")])
        return SimpleNamespace(
            pages=pages,
            image=b"fixture" if data.parts and section == "summary" else None,
            filename="rating_42_MASTER.png",
            sections=("summary", "rates", "groups", "estimates")
            if data.parts
            else ("summary",),
        )

    monkeypatch.setattr(ui, "analyze_chart", analyze)
    module = ModuleType("chuni_penguin.ui.analysis_card")
    module.build_analysis_card = build
    if getattr(request, "param", None) != "real_card":
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(
        ui.SongDetailsView, "_info_embed", lambda *_: discord.Embed(title="Overview")
    )

    def create(*, source="mixed", difficulty="EXP", single=False, tab="rating"):
        song = SimpleNamespace(
            id=42,
            title="Synthetic",
            available=True,
            removed=False,
            version="Test",
            artist="Fixture",
            genre="Original",
        )
        charts = [
            SimpleNamespace(
                song=song,
                song_id=42,
                difficulty=key,
                maxcombo=1234,
                const=14.5,
                level="14+",
                version=None,
                sdvxin_chart_view=None,
            )
            for key in (["MAS"] if single else ["EXP", "MAS"])
        ]
        message = Message()
        ctx = SimpleNamespace(
            author=SimpleNamespace(id=11),
            bot=SimpleNamespace(),
            command=SimpleNamespace(qualified_name="rating_chart"),
            response=message,
            _song_mode="browse",
            respond_or_edit=AsyncMock(side_effect=message.edit),
        )
        ctx.interaction = event(ctx, deferred=True)
        data = SimpleNamespace(
            charts=AsyncMock(return_value=charts),
            cached_charts=lambda _: charts,
            scores=AsyncMock(),
            close=AsyncMock(),
        )
        view = ui.SongDetailsView(
            ctx,
            [song],
            initial_tab=tab,
            difficulty=difficulty,
            analysis_source=source,
            data=data,
        )
        view.search_query = "id:42"
        return view

    return create


def control(view, key):
    return next(
        item for item in view.children if item.custom_id == "song_details:" + key
    )


async def select(view, key, value):
    menu = control(view, key)
    assert value in {option.value for option in menu.options}
    menu._values = [value]
    await menu.callback(event(view.ctx))


def last_title(view):
    return view.message.edits[-1]["embeds"][0].title


def check_rows(view):
    assert 1 <= len(view.to_components()) <= 5
    assert all(len(row["components"]) <= 5 for row in view.to_components())


async def test_deferred_entry_switches_modes_sections_and_pages(make_view):
    view = make_view()
    await view.start_analysis(view.ctx.interaction)
    view.ctx.interaction.response.defer.assert_not_awaited()
    assert (
        view.message is view.ctx.response and session_for(view.ctx).active_view is view
    )
    assert last_title(view) == "EXP mixed summary False False english"
    assert {o.value for o in control(view, "analysis_source").options} == {
        "mixed",
        "lib",
        "rec",
    }
    for source in ("lib", "rec"):
        await select(view, "analysis_source", source)
        assert last_title(view) == f"EXP {source} summary False False english"
    await control(view, "tab:rating_model").callback(event(view.ctx))
    await select(view, "difficulty", "MAS")
    assert last_title(view) == "MAS rec summary True False english"
    await control(view, "tab:rating").callback(event(view.ctx))
    await control(view, "section:groups").callback(event(view.ctx))
    check_rows(view)
    assert not view.message.edits[-1]["attachments"]
    menu = next(c for c in view.children if isinstance(c, ui.SongPageSelect))
    menu._values = ["next_page"]
    await menu.callback(event(view.ctx))
    assert last_title(view) == "Second group page"
    await control(view, "section:groups").callback(event(view.ctx))
    assert last_title(view) == "MAS rec summary False False english"
    await control(view, "tab:overview").callback(event(view.ctx))
    assert last_title(view) == "Overview"
    assert session_for(view.ctx).route.source == "net"
    view.data.scores.assert_not_awaited()


async def test_song_menu_one_chart_and_failed_request_can_retry(make_view, monkeypatch):
    view = make_view(single=True, difficulty="MAS", tab="overview")
    view.message = view.ctx.response
    await view.transition(event(view.ctx))
    chart = view.data.charts.return_value[0]
    analyze = AsyncMock(
        side_effect=[
            AnalysisResult(
                42, "MAS", "mixed", unavailable={"lib": "missing", "rec": "timeout"}
            ),
            result(chart, "mixed"),
        ]
    )
    monkeypatch.setattr(ui, "analyze_chart", analyze)
    await select(view, "more", "tab:rating")
    check_rows(view)
    assert not view.message.edits[-1]["attachments"]
    assert control(view, "analysis_source") and control(view, "tab:overview")
    assert not any(isinstance(c, ui.SongDifficultySelect) for c in view.children)
    await select(view, "analysis_source", "mixed")
    assert analyze.await_count == 2 and view.message.edits[-1]["attachments"]
    check_rows(view)


@pytest.mark.parametrize("action", ["source", "back", "timeout", "deactivate"])
async def test_partial_is_interactive_and_late_completion_is_discarded(
    make_view, monkeypatch, action
):
    view = make_view()
    published, release = asyncio.Event(), asyncio.Event()

    async def slow(bot, chart, *, mode, on_partial=None):
        if mode == "mixed":
            await on_partial(result(chart, mode, partial=True))
            published.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                # A renderer may finish even after its caller has moved on.
                await release.wait()
        return result(chart, mode)

    monkeypatch.setattr(ui, "analyze_chart", slow)
    task = asyncio.create_task(view.start_analysis(view.ctx.interaction))
    try:
        await asyncio.wait_for(published.wait(), timeout=3)
        assert last_title(view) == "EXP mixed summary False True english"
        if action == "source":
            await select(view, "analysis_source", "rec")
            assert last_title(view) == "EXP rec summary False False english"
        elif action == "back":
            await control(view, "tab:overview").callback(event(view.ctx))
            assert last_title(view) == "Overview"
        elif action == "timeout":
            await view.on_timeout()
            assert view.message.edits[-1]["view"] is None
        else:
            await view.deactivate()
        count = len(view.message.edits)
    finally:
        release.set()
        (outcome,) = await asyncio.gather(task, return_exceptions=True)
    if isinstance(outcome, Exception):
        raise outcome
    assert len(view.message.edits) == count


async def test_analysis_source_cannot_become_score_network(make_view, monkeypatch):
    view = make_view(source="rec")
    await view.start_analysis(view.ctx.interaction)
    before = len(view.message.edits)
    private = Message(private=True)
    private.id = 43
    click = event(view.ctx, original=private)
    ctx = view.ctx
    ctx.respond_or_edit = AsyncMock(side_effect=private.edit)
    scores = AsyncMock(return_value=SimpleNamespace(records=[], saved_at=None))
    monkeypatch.setattr(ui.SongDetailsData, "charts", view.data.charts)
    monkeypatch.setattr(ui.SongDetailsData, "scores", scores)
    menu = control(view, "more")
    menu._values = ["tab:scores"]
    await menu.callback(click)
    click.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
    scores.assert_awaited_once_with(view.songs[0], "chunithm_net")
    assert len(view.message.edits) == before
    assert private.edits[-1]["ephemeral"]
    assert view.state.analysis_source == "rec"


async def test_completed_request_cannot_regress_to_a_preview(make_view, monkeypatch):
    view = make_view()
    callbacks = []

    async def analyze(bot, chart, *, mode, on_partial):
        callbacks.append(on_partial)
        return result(chart, mode)

    monkeypatch.setattr(ui, "analyze_chart", analyze)
    await view.start_analysis(view.ctx.interaction)
    await callbacks[0](result(view.data.charts.return_value[0], "mixed", partial=True))
    assert len(view.message.edits) == 1
    assert last_title(view) == "EXP mixed summary False False english"


async def test_one_snapshot_serves_sections_and_focus_until_reselected(
    make_view, monkeypatch
):
    view = make_view()
    chart = view.data.charts.return_value[0]
    fetch = AsyncMock(return_value=result(chart, "mixed"))
    monkeypatch.setattr(ui, "analyze_chart", fetch)
    await view.start_analysis(view.ctx.interaction)
    for key in (
        "tab:rating_model",
        "section:rates",
        "section:groups",
        "section:estimates",
    ):
        await control(view, key).callback(event(view.ctx))
        check_rows(view)
        if key.startswith("section:"):
            assert not any(
                getattr(c, "custom_id", None)
                in ("song_details:tab:rating_model", "song_details:tab:rating")
                for c in view.children
            )
    fetch.assert_awaited_once()
    await select(view, "analysis_source", "mixed")
    assert fetch.await_count == 2
    assert (
        view.state.tab == "rating_model" and view.state.analysis_section == "estimates"
    )


async def test_slow_first_song_cannot_rebind_second_song(make_view, monkeypatch):
    view = make_view(source="lib", tab="rating_model")
    second = SimpleNamespace(**{**vars(view.songs[0]), "id": 43, "title": "Second"})
    view.songs = (*view.songs, second)
    original = view.data.charts.return_value

    async def charts(song):
        return [
            SimpleNamespace(**{**vars(c), "song": song, "song_id": song.id})
            for c in original
        ]

    started, release = asyncio.Event(), asyncio.Event()

    async def analyze(bot, chart, *, mode, on_partial):
        assert mode == "lib" and on_partial is None
        if chart.song_id == 42:
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()
        return result(chart, mode)

    view.data.charts.side_effect = charts
    monkeypatch.setattr(ui, "analyze_chart", analyze)
    view.message = view.ctx.response
    first = asyncio.create_task(view.transition(event(view.ctx)))
    try:
        await asyncio.wait_for(started.wait(), 3)
        await view.transition(event(view.ctx), song_index=1, difficulty="MAS")
    finally:
        release.set()
        await first
    assert len(view.message.edits) == 1
    assert last_title(view) == "MAS lib summary True False english"
    assert session_for(view.ctx).song_card["state"].song_index == 1
    assert session_for(view.ctx).route.query == "Second"


@pytest.mark.parametrize("make_view", ["real_card"], indirect=True)
async def test_real_card_survives_missing_plot(make_view, monkeypatch):
    from chuni_penguin.ui import analysis_card

    def unavailable(*args, **kwargs):
        raise OSError

    monkeypatch.setattr(analysis_card, "render_analysis", unavailable)
    view = make_view(single=True, difficulty="MAS")
    await view.start_analysis(view.ctx.interaction)
    assert last_title(view) == "Synthetic · MASTER"
    assert not view.message.edits[-1]["attachments"]
    await select(view, "analysis_source", "rec")
    await control(view, "section:groups").callback(event(view.ctx))
    assert view.state.analysis_section == "groups"
    await control(view, "tab:overview").callback(event(view.ctx))
    assert last_title(view) == "Overview"


@pytest.mark.parametrize("make_view", ["real_card"], indirect=True)
@pytest.mark.parametrize(
    ("song_id", "notes"), [(2966, ("缺人數", "不提供推估")), (2880, ("14.3", "14.4"))]
)
async def test_expert_notes_and_return_on_public_snapshots(
    make_view, monkeypatch, song_id, notes
):
    from chuni_penguin.services.chart_analysis import analyze_chart
    from chuni_penguin.services.chart_identity import load_catalog
    from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics

    chart_catalog = await asyncio.to_thread(load_catalog)
    raw, _ = chart_catalog.songs[song_id, "MAS"]
    song = SimpleNamespace(**raw)
    charts = [
        SimpleNamespace(song=song, song_id=song_id, **chart)
        for chart in raw["charts"]
        if chart["difficulty"] in ("EXP", "MAS")
    ]
    view = make_view(source="rec", difficulty="MAS")
    view.ctx.interaction.locale = "zh-TW"
    view.ctx.bot.tsaibee_statistics = TsaibeeStatistics(offline=True)
    view.songs = (song,)
    view.data.charts.return_value = charts
    monkeypatch.setattr(ui, "analyze_chart", analyze_chart)
    await view.start_analysis(view.ctx.interaction)
    await select(view, "difficulty", "EXP")
    embed = view.message.edits[-1]["embeds"][0]
    assert embed.title == song.title + " · EXPERT"
    text = str(embed.to_dict())
    assert all(note in text for note in notes)
    assert "Chunilib" not in text
    await control(view, "tab:overview").callback(event(view.ctx))
    assert view.state.tab == "overview" and view.state.difficulty == "EXP"
