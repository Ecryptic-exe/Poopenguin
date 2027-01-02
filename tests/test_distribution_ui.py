"""Exercise /song distribution interactions without constructing a Discord bot."""

import asyncio
import json
import struct
import threading
import zlib
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import discord
import pytest
import pytest_asyncio
from PIL import Image

from chuni_penguin.adapters.errors import ChartNotFound
from chuni_penguin.database import Chart, Song
from chuni_penguin.services import analysis_lib, analysis_rec
from chuni_penguin.services.analysis_data import AnalysisUnavailable
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from chuni_penguin.ui import analysis_card
from chuni_penguin.ui.entrypoints import song_entry
from chuni_penguin.ui.panel import session_for
from chuni_penguin.ui.song_details import (
    SongDetailsData,
    SongDetailsView,
    SongPageSelect,
)
from tests.test_explicit_song_id import ctx as context_fixture
from tests.test_panels import Message, assert_rows, interaction

ctx = context_fixture
pytestmark = pytest.mark.asyncio
LIB = "Chunilib · n=1,650 · 2026-10-30"
REC = "Chunirec · n=7,569 · 2026-10-04"
MASTER = "rating_2888_MASTER.png"


@pytest.fixture(scope="module")
def songs():
    path = (
        Path(__file__).resolve().parents[1] / "chuni_penguin/database/seeds/songs.json"
    )
    return {
        s["id"]: s
        for s in json.loads(path.read_text(encoding="utf-8"))
        if s["id"] in (3, 50, 2888)
    }


@pytest_asyncio.fixture(autouse=True)
async def public_catalog(ctx, songs):
    async with ctx.bot.begin_db_read.begin() as db:
        for raw in songs.values():
            song = Song(
                **{
                    k: v
                    for k, v in raw.items()
                    if k not in ("aliases", "jackets", "release", "charts")
                },
                charts=[
                    Chart(**{k: v for k, v in c.items() if k != "sdvxin"})
                    for c in raw["charts"]
                ],
            )
            db.add(song)
    await ctx.bot.utils.reload_alias_cache()
    ctx.bot.tsaibee_statistics = TsaibeeStatistics(offline=True)
    yield
    view = session_for(ctx).active_view
    if isinstance(view, SongDetailsView):
        await view.deactivate()
    ctx.net.get_personal_bests_on_song.assert_not_awaited()


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


PNG = (
    b"\x89PNG\r\n\x1a\n"
    + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    + _png_chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    + _png_chunk(b"IEND", b"")
)


def _capture_attachments(message: Message) -> None:
    original_edit = message.edit
    message.attachment_snapshots = []

    async def edit(**kwargs):
        files = kwargs.get("attachments", kwargs.get("files", ()))
        captured = []
        for file in files:
            stream = getattr(file, "fp", None)
            if stream is None:
                continue
            position = stream.tell()
            stream.seek(0)
            captured.append((file.filename, stream.read()))
            stream.seek(position)
        message.attachment_snapshots.append(captured)
        return await original_edit(**kwargs)

    message.edit = edit


async def _public_song(ctx, song_id=2888, *, locale="zh-TW"):
    public = Message(private=False)
    _capture_attachments(public)
    ctx.message = ctx.response = public
    ctx.command = song_entry
    ctx.interaction = interaction(ctx)
    ctx.interaction.locale = locale
    await ctx.command.callback(ctx.interaction, query=f"id:{song_id}")
    ctx.interaction.response.defer.assert_awaited_once_with(
        thinking=True, ephemeral=False
    )
    view = public.payloads[-1]["view"]
    assert isinstance(view, SongDetailsView)
    assert view.songs[view.state.song_index].id == song_id
    assert view.state.tab == "overview"
    return public, view


def _selector(view, key):
    item = next(c for c in view.children if c.custom_id == f"song_details:{key}")
    assert isinstance(item, discord.ui.Select) and not item.disabled
    return item


def _button(view, key):
    item = next(c for c in view.children if c.custom_id == f"song_details:{key}")
    assert isinstance(item, discord.ui.Button) and not item.disabled
    return item


async def _choose(view, key, value):
    menu = _selector(view, key)
    assert value in {opt.value for opt in menu.options}
    menu._values = [value]
    await menu.callback(interaction(view.ctx))
    assert_rows(view)


async def _click(view, key):
    await _button(view, key).callback(interaction(view.ctx))
    assert_rows(view)


def _embed(message):
    (embed,) = message.payloads[-1]["embeds"]
    return embed


def _source_fields(message):
    return [
        field
        for field in _embed(message).fields
        if field.name not in ("資料說明", "Notes")
    ]


def _text(message):
    return str(_embed(message).to_dict())


def _assert_valid_png(filename: str, content: bytes, expected=MASTER) -> None:
    assert filename == expected
    with Image.open(BytesIO(content)) as image:
        assert image.format == "PNG"
        image.verify()


def _image(message, expected=MASTER):
    payload = message.payloads[-1]
    assert _embed(message).image.url == f"attachment://{expected}"
    assert [f.filename for f in payload["attachments"]] == [expected]
    ((filename, content),) = message.attachment_snapshots[-1]
    _assert_valid_png(filename, content, expected)
    return content


def _no_image(message):
    assert not _embed(message).image.url
    assert message.payloads[-1]["attachments"] == []
    assert message.attachment_snapshots[-1] == []


def _no_plot_toggle(view):
    assert not {
        "song_details:tab:rating",
        "song_details:tab:rating_model",
    }.intersection(c.custom_id for c in view.children)


def _source(view, mode):
    options = _selector(view, "analysis_source").options
    assert {o.value for o in options} == {"mixed", "lib", "rec"}
    assert [o.value for o in options if o.default] == [mode]
    assert view.state.analysis_source == mode
    assert session_for(view.ctx).route.source == "net"
    assert "song_details:network" not in str(view.to_components())


async def test_distribution_select_renders_canonical_chart_png_on_same_public_message(
    ctx, monkeypatch
):
    lib = AsyncMock(wraps=analysis_lib.load_lib)
    rec = Mock(wraps=analysis_rec.load_rec)
    monkeypatch.setattr(analysis_lib, "load_lib", lib)
    monkeypatch.setattr(analysis_rec, "load_rec", rec)
    public, view = await _public_song(ctx)
    assert not lib.called and not rec.called
    menu = _selector(view, "more")
    assert not any(o.value == "tab:rating_model" for o in menu.options)
    assert sum(o.value == "tab:rating" for o in menu.options) == 1
    await _choose(view, "more", "tab:rating")

    lib.assert_awaited_once()
    rec.assert_called_once()
    assert lib.await_args is not None and rec.call_args is not None
    for chart in [lib.await_args.args[1], rec.call_args.args[0]]:
        assert isinstance(chart, Chart) and chart.id > 0
        assert (chart.song_id, chart.difficulty, chart.song.title) == (
            2888,
            "MAS",
            "hyperreality",
        )
    assert view.state.tab == "rating"
    assert session_for(ctx).message is view.message is public
    _source(view, "mixed")
    embed = _embed(public)
    assert embed.title == "hyperreality · MASTER" and embed.url is None
    assert [f.name for f in _source_fields(public)] == [LIB, REC]
    assert "15.2" in _text(public) and "未確認" in _text(public)
    assert "1,003,626" in embed.fields[0].value
    assert "未提供" in embed.fields[1].value
    assert "9,219" not in _text(public)
    assert "個人差" in _text(public) and "吃分" in _text(public)
    assert any(
        o.value == "tab:rating" and o.default for o in _selector(view, "more").options
    )
    with Image.open(BytesIO(_image(public))) as image:
        assert image.width == 1120


async def _rating_17(public, view):
    while True:
        _no_image(public)
        _no_plot_toggle(view)
        embed = _embed(public)
        assert embed.url is None and embed.footer.text
        for field in embed.fields:
            if field.name == "Rating 17.0":
                assert view.state.page > 0
                return field.value
        selector = next(c for c in view.children if isinstance(c, SongPageSelect))
        assert any(o.value == "next_page" for o in selector.options)
        old_page = view.state.page
        selector._values = ["next_page"]
        await selector.callback(interaction(view.ctx))
        assert view.state.page == old_page + 1
        assert_rows(view)


async def test_counts_and_graph_share_one_card_then_cohorts_drop_the_image(ctx):
    public, view = await _public_song(ctx)
    await _choose(view, "more", "tab:rating")
    focused = _image(public)
    assert _button(view, "tab:rating_model").label == "完整圖"
    await _click(view, "tab:rating_model")
    assert _button(view, "tab:rating").label == "聚焦圖"
    assert view.state.tab == "rating_model" and _image(public) != focused
    await _click(view, "tab:rating")
    assert view.state.tab == "rating" and _image(public) == focused

    await _click(view, "section:rates")
    assert _image(public) != focused
    lib, rec = _source_fields(public)
    assert (lib.name, rec.name) == (LIB, REC)
    assert "(59)" in lib.value and "(233)" in lib.value
    assert "(533)" in rec.value and "(1,774)" in rec.value
    await _click(view, "section:groups")
    cohort = await _rating_17(public, view)
    assert "n=129" in cohort and "1,007,173" in cohort and "47.29%" in cohort
    assert "n=568" in cohort and "1,006,484" in cohort and "35.39%" in cohort
    await _click(view, "section:estimates")
    estimates = await _rating_17(public, view)
    assert "P50 1,007,416" in estimates and "P50 1,006,879" in estimates
    assert "平衡參考" in estimates and "P50 1,007,093" in estimates
    await _click(view, "section:estimates")
    assert view.state.analysis_section == "summary" and view.state.page == 0
    assert _image(public) == focused
    assert session_for(ctx).message is view.message is public


async def test_distribution_difficulty_change_loads_second_chart_without_bundle(
    ctx, monkeypatch
):
    public, view = await _public_song(ctx, 3)
    await _choose(view, "more", "tab:rating")
    await _choose(view, "analysis_source", "lib")
    assert "1,267" in _text(public)
    _image(public, "rating_3_MASTER.png")
    rec = Mock(side_effect=AssertionError("Lib selection attempted Rec"))
    monkeypatch.setattr(analysis_rec, "load_rec", rec)
    await _choose(view, "difficulty", "ULT")
    rec.assert_not_called()
    assert view.state.difficulty == "ULT" and view.state.tab == "rating"
    _source(view, "lib")
    assert _embed(public).title == "B.B.K.K.B.K.K. · ULTIMA"
    assert "1,074" in _text(public) and "1,267" not in _text(public)
    assert "Chunirec" not in _text(public)
    _image(public, "rating_3_ULTIMA.png")
    assert session_for(ctx).message is public


async def test_switching_from_distribution_to_overview_clears_image_attachment(ctx):
    public, view = await _public_song(ctx)
    await _choose(view, "more", "tab:rating")
    _image(public)
    await _click(view, "tab:overview")
    assert view.state.tab == "overview" and session_for(ctx).message is public
    _no_image(public)
    assert "song_details:analysis_source" not in str(view.to_components())


@pytest.mark.parametrize("failure", ["missing", "error", "empty", "timeout"])
async def test_unavailable_distribution_keeps_menu_and_retry_restores_chart(
    ctx, monkeypatch, failure
):
    public, view = await _public_song(ctx)
    await _choose(view, "more", "tab:rating")
    _image(public)
    secret = "private-source-error-details"
    errors = {
        "missing": AnalysisUnavailable("missing"),
        "error": RuntimeError(secret),
        "timeout": TimeoutError(secret),
    }
    with monkeypatch.context() as patch:
        rec = Mock(side_effect=errors.get(failure), return_value=None)
        lib = AsyncMock(side_effect=AssertionError("Unexpected fallback to Lib"))
        patch.setattr(analysis_rec, "load_rec", rec)
        patch.setattr(analysis_lib, "load_lib", lib)
        await _choose(view, "analysis_source", "rec")
        rec.assert_called_once()
        lib.assert_not_awaited()
    _source(view, "rec")
    _no_image(public)
    _no_plot_toggle(view)
    assert view.state.tab == "rating" and view.retry_page in view.children
    assert secret not in _text(public) and "Chunilib" not in _text(public)
    assert "Chunirec" in _embed(public).description
    if failure == "timeout":
        assert "逾時" in _embed(public).description
    await view.retry_page.callback(interaction(ctx))
    assert [f.name for f in _source_fields(public)] == [REC]
    _source(view, "rec")
    _image(public)
    assert_rows(view)


@pytest.mark.parametrize("failure", ["error", "empty", "none"])
async def test_plot_error_keeps_counts_without_toggle(ctx, monkeypatch, failure):
    public, view = await _public_song(ctx)
    await _choose(view, "more", "tab:rating")
    _image(public)
    renderer = Mock(
        side_effect=OSError("sensitive") if failure == "error" else None,
        return_value=b"" if failure == "empty" else None,
    )
    monkeypatch.setattr(analysis_card, "render_analysis", renderer)
    await _choose(view, "analysis_source", "lib")
    assert [f.name for f in _source_fields(public)] == [LIB]
    assert renderer.called
    assert "1,003,626" in _text(public) and "sensitive" not in _text(public)
    _no_image(public)
    _no_plot_toggle(view)
    await _click(view, "section:groups")
    assert _embed(public).fields
    _no_image(public)


async def test_cold_counts_error_keeps_english_plot_and_summary(ctx, monkeypatch):
    public, view = await _public_song(ctx, locale="en-US")
    with monkeypatch.context() as patch:
        patch.setattr(analysis_lib, "load_lib", AsyncMock(side_effect=TimeoutError))
        await _choose(view, "more", "tab:rating")
    text = _text(public)
    assert "Player spread" in text and "Rating advantage" in text
    assert "Timed out" in text and "個人差" not in text
    assert [f.name for f in _source_fields(public)] == [REC]
    assert _button(view, "tab:rating_model").label == "Full chart"
    assert view.retry_page in view.children
    assert_rows(view)
    _image(public)
    await _choose(view, "analysis_source", "mixed")
    assert [f.name for f in _source_fields(public)] == [LIB, REC]
    assert "Timed out" not in _text(public)
    _image(public)


@pytest.mark.parametrize(
    "field,value",
    [("song_id", 3), ("native_id", "2888"), ("difficulty", "EXP"), ("provider", "lib")],
)
async def test_wrong_rec_binding_cannot_replace_the_valid_lib_result(
    ctx, monkeypatch, field, value
):
    original = analysis_rec.load_rec

    def wrong(*args):
        return replace(original(*args), **{field: value})

    monkeypatch.setattr(analysis_rec, "load_rec", wrong)
    public, view = await _public_song(ctx)
    await _choose(view, "more", "tab:rating")
    assert [f.name for f in _source_fields(public)] == [LIB]
    assert "譜面對應不符" in _text(public) and "7,569" not in _text(public)
    _image(public)
    await _choose(view, "analysis_source", "rec")
    _no_image(public)
    assert not _embed(public).fields and "1,650" not in _text(public)


async def test_no_sources_still_allows_switching_and_return(ctx):
    public, view = await _public_song(ctx, 50)
    await _choose(view, "more", "tab:rating")
    for mode in ("mixed", "lib", "rec"):
        if mode != "mixed":
            await _choose(view, "analysis_source", mode)
        _source(view, mode)
        _no_plot_toggle(view)
        _no_image(public)
        assert not _embed(public).fields
        assert "song_details:section:" not in str(view.to_components())
    await _click(view, "tab:overview")
    assert view.state.tab == "overview" and view.songs[view.state.song_index].id == 50


@pytest.mark.parametrize(
    ("slow", "next_action"),
    [
        ("rec", "stay"),
        ("rec", "overview"),
        ("rec", "view"),
        ("rec", "EXP"),
        ("rec", "lib"),
        ("rec", "expire"),
        ("lib", "stay"),
        ("lib", "overview"),
        ("lib", "rec"),
    ],
)
async def test_slow_source_shows_partial_card_without_overwriting_newer_action(
    ctx, monkeypatch, slow, next_action
):
    public, view = await _public_song(ctx)
    posted_first = asyncio.Event()
    release_lib = asyncio.Event()
    release_rec = threading.Event()
    read_lib, read_rec = analysis_lib.load_lib, analysis_rec.load_rec

    async def delayed_lib(service, chart, identity):
        if chart.difficulty == "MAS":
            await release_lib.wait()
        return await read_lib(service, chart, identity)

    def delayed_rec(chart, identity):
        if chart.difficulty == "MAS" and not release_rec.wait(15):
            raise TimeoutError
        return read_rec(chart, identity)

    if slow == "lib":
        monkeypatch.setattr(analysis_lib, "load_lib", delayed_lib)
    else:
        monkeypatch.setattr(analysis_rec, "load_rec", delayed_rec)
    # Hold only the requested source. Use a tiny PNG to make timing independent
    # of fonts and chart rasterization. Other cases check the real plot bytes.
    monkeypatch.setattr(analysis_card, "render_analysis", lambda *args, **kwargs: PNG)
    monkeypatch.setattr(
        SongDetailsData, "chart_image", AsyncMock(side_effect=ChartNotFound)
    )
    original_edit = public.edit

    async def edit(**kwargs):
        posted = await original_edit(**kwargs)
        if kwargs.get("embeds") and "讀取中" in _text(public):
            posted_first.set()
        return posted

    public.edit = edit
    loading = asyncio.create_task(_choose(view, "more", "tab:rating"))
    try:
        await asyncio.wait_for(posted_first.wait(), 7)
        assert not loading.done()
        fast = LIB if slow == "rec" else REC
        assert [f.name for f in _source_fields(public)] == [fast]
        waiting = "Chunirec" if slow == "rec" else "Chunilib"
        assert f"{waiting} · 讀取中" in _text(public)
        assert _image(public) == PNG
        _source(view, "mixed")
        if next_action in ("overview", "view"):
            await _choose(view, "more", f"tab:{next_action}")
        elif next_action == "EXP":
            await _choose(view, "difficulty", "EXP")
        elif next_action in ("lib", "rec"):
            await _choose(view, "analysis_source", next_action)
        elif next_action == "expire":
            await view.on_timeout()
        posted = len(public.payloads)
    finally:
        release_lib.set()
        release_rec.set()
        await asyncio.wait_for(loading, 7)

    if next_action == "stay":
        assert [f.name for f in _source_fields(public)] == [LIB, REC]
        assert "讀取中" not in _text(public)
        assert len(public.payloads) > posted
        _image(public)
        return
    assert len(public.payloads) == posted
    if next_action == "expire":
        assert public.payloads[-1]["view"] is None and view.is_finished()
        late = interaction(ctx)
        assert not await view.interaction_check(late)
        assert late.response.send_message.await_args.kwargs["ephemeral"]
    elif next_action == "EXP":
        assert view.state.difficulty == "EXP"
        assert _embed(public).title == "hyperreality · EXPERT"
        assert "n=606" in _text(public) and "n=1,900" in _text(public)
        assert "n=1,650" not in _text(public)
        _image(public, "rating_2888_EXPERT.png")
    elif next_action in ("lib", "rec"):
        _source(view, next_action)
        assert [f.name for f in _source_fields(public)] == [fast]
        assert "讀取中" not in _text(public)
        _image(public)
    else:
        assert view.state.tab == next_action
        _no_image(public)
