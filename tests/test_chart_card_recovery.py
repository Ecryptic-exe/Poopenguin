"""Offline recovery through the real song menu, with synthetic chart layers."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import httpx
import pytest
from discord.ext import commands
from PIL import Image

from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.ui import song_details as ui

pytestmark = pytest.mark.asyncio
VIEWER = "https://sdvx.in/chunithm/_/viewer.php?id=10071&diff=exp"


def event(ctx):
    response = SimpleNamespace(is_done=lambda: False, send_message=AsyncMock())

    async def defer():
        response.is_done = lambda: True

    response.defer = defer
    return SimpleNamespace(
        response=response, message=ctx.response, user=ctx.author, locale="en-US"
    )


@pytest.fixture
def make_view(monkeypatch):
    def locate(chart, *, mirror=False):
        if chart.difficulty == "MAS":
            raise NotImplementedError
        url = VIEWER + ("&mrr=1" if mirror else "")
        return SimpleNamespace(viewer=None if chart.difficulty == "WE" else url)

    monkeypatch.setattr(ui, "locate_chart", locate)

    def create(*, direct=False, mirror=False, special=False):
        song = SimpleNamespace(
            id=2765,
            title="Fixture",
            artist="Test",
            version="Test",
            available=True,
            removed=False,
            jacket="https://example.invalid/jacket.jpg",
            wikiwiki_title=None,
            genre="WORLD'S END" if special else "Original",
        )
        charts = [
            SimpleNamespace(
                song=song,
                song_id=song.id,
                difficulty=key,
                level="14",
                const=14.0,
                maxcombo=123,
                version=None,
                tap=123,
                hold=0,
                slide=0,
                air=0,
                flick=0,
                charter="Fixture",
                sdvxin_chart_view=SimpleNamespace(
                    difficulty=key,
                    id="01052" if special else "10071",
                    end_index="2" if special else "",
                ),
            )
            for key in (["WE"] if special else ["EXP", "MAS"])
        ]
        data = SimpleNamespace(
            charts=AsyncMock(return_value=charts),
            cached_charts=lambda _: charts,
            chart_image=AsyncMock(return_value=b"fixture"),
            scores=AsyncMock(),
            close=AsyncMock(),
        )
        message = SimpleNamespace(
            id=51, flags=SimpleNamespace(ephemeral=False), edit=AsyncMock()
        )
        ctx = SimpleNamespace(
            author=SimpleNamespace(id=11),
            bot=SimpleNamespace(),
            response=message,
            command=SimpleNamespace(qualified_name="chart" if direct else "song"),
            _song_mode="direct" if direct else "browse",
            respond_or_edit=AsyncMock(),
        )
        ctx.interaction = event(ctx)
        view = ui.SongDetailsView(
            ctx,
            [song],
            data=data,
            initial_tab="view",
            difficulty=charts[0].difficulty,
            mirror=mirror,
        )
        view.message = message
        return view

    return create


def payload(view):
    return view.message.edit.await_args.kwargs


def embed(view):
    return payload(view)["embeds"][0]


def menu(view, kind=ui.SongMoreSelect):
    return next(item for item in view.children if isinstance(item, kind))


async def choose(view, value, kind=ui.SongMoreSelect):
    select = menu(view, kind)
    assert value in {o.value for o in select.options}
    select._values = [value]
    await select.callback(event(view.ctx))


async def test_mirror_links_and_conflicting_difficulty_clear_all_old_artifacts(
    make_view,
):
    view = make_view()
    await view.transition(event(view.ctx))
    assert embed(view).url == VIEWER
    await choose(view, "action:mirror")
    assert embed(view).url == VIEWER + "&mrr=1"
    assert "MIRROR" in embed(view).footer.text
    assert payload(view)["attachments"][0].filename == "chart.jpg"
    await choose(view, "MAS", ui.SongDifficultySelect)
    assert not payload(view)["attachments"]
    assert not embed(view).url and not embed(view).image.url
    assert "MIRROR" not in (embed(view).footer.text or "")
    options = {o.value for o in menu(view).options}
    assert "action:mirror" not in options
    assert {"tab:chart", "tab:scores", "tab:rating"} <= options
    assert view.data.chart_image.await_count == 2
    await choose(view, "tab:chart")
    assert "TAP" in embed(view).description
    await choose(view, "EXP", ui.SongDifficultySelect)
    await choose(view, "tab:view")
    assert payload(view)["attachments"] and embed(view).url.startswith(VIEWER)
    view.data.scores.assert_not_awaited()


async def test_song_jump_keeps_mirror_and_difficulty(make_view):
    view = make_view(direct=True, mirror=True)
    await view.transition(event(view.ctx))
    assert view.open_song in view.children
    assert view.mirror_button in view.children
    await view.open_song.callback(event(view.ctx))
    assert view.state.difficulty == "EXP" and view.state.mirror
    assert embed(view).url == VIEWER + "&mrr=1"
    await choose(view, "action:mirror")
    assert embed(view).url == VIEWER
    assert "MIRROR" not in (embed(view).footer.text or "")


@pytest.mark.parametrize("recover", ["retry", "normal"])
async def test_mirror_failure_can_retry_or_restore_normal(make_view, recover):
    view = make_view()
    view.data.chart_image.side_effect = [b"normal", commands.CommandError(), b"ok"]
    await view.transition(event(view.ctx))
    await choose(view, "action:mirror")
    assert not payload(view)["attachments"]
    assert view.retry_page in view.children
    if recover == "retry":
        await view.retry_page.callback(event(view.ctx))
        assert embed(view).url == VIEWER + "&mrr=1"
    else:
        await choose(view, "action:mirror")
        assert embed(view).url == VIEWER
    assert payload(view)["attachments"]
    assert view.data.chart_image.await_args.kwargs["mirror"] == (recover == "retry")


async def test_upstream_failure_can_retry_the_same_chart(make_view):
    view = make_view()
    view.data.chart_image.side_effect = [TimeoutError(), b"normal"]
    await view.transition(event(view.ctx))
    assert not payload(view)["attachments"] and view.retry_page in view.children
    await view.retry_page.callback(event(view.ctx))
    assert embed(view).url == VIEWER and payload(view)["attachments"]
    assert view.data.chart_image.await_count == 2


async def test_legacy_worlds_end_has_image_but_no_fabricated_viewer(
    make_view, monkeypatch
):
    view = make_view(special=True)
    await view.transition(event(view.ctx))
    assert not embed(view).url and embed(view).image.url == "attachment://chart.jpg"
    assert payload(view)["attachments"] and embed(view).title == "Fixture"
    assert "no external viewer" in embed(view).description
    monkeypatch.setattr(view, "_info_embed", lambda *_: discord.Embed(title="Fixture"))
    await view.transition(event(view.ctx), tab="links")
    assert embed(view).description
    assert "(None)" not in embed(view).description
    assert "viewer.php" not in embed(view).description


async def test_late_expert_cannot_replace_new_master_notice(make_view):
    view = make_view()
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(chart, *, mirror):
        assert chart.difficulty == "EXP"
        started.set()
        await release.wait()
        return b"late"

    view.data.chart_image.side_effect = slow
    task = asyncio.create_task(view.transition(event(view.ctx)))
    try:
        await asyncio.wait_for(started.wait(), 3)
        await view.transition(event(view.ctx), difficulty="MAS")
        assert not payload(view)["attachments"]
        edits = view.message.edit.await_count
    finally:
        release.set()
        await task
    assert view.message.edit.await_count == edits
    assert view.state.difficulty == "MAS" and not embed(view).url


async def test_real_locator_and_image_service_retry_html_without_losing_song():
    catalog = await asyncio.to_thread(load_catalog)
    raw, row = catalog.songs[2765, "EXP"]
    song = SimpleNamespace(**raw)
    chart = SimpleNamespace(
        song=song,
        song_id=2765,
        sdvxin_chart_view=SimpleNamespace(**row["sdvxin"], difficulty="EXP"),
        **row,
    )
    message = SimpleNamespace(
        id=52, flags=SimpleNamespace(ephemeral=False), edit=AsyncMock()
    )
    ctx = SimpleNamespace(
        author=SimpleNamespace(id=11),
        response=message,
        _song_mode="direct",
        command=SimpleNamespace(qualified_name="chart"),
    )
    ctx.interaction = event(ctx)
    paths = []
    mirror = "/chunithm/10/obj/mrr10071exp.webp"
    data = BytesIO()
    with Image.new("RGBA", (8, 8), "red") as layer:
        layer.save(data, format="WEBP", lossless=True)

    def respond(request):
        paths.append(request.url.path)
        if request.url.path == mirror and paths.count(mirror) == 1:
            return httpx.Response(
                200, text="<html>missing</html>", headers={"Content-Type": "text/html"}
            )
        return httpx.Response(
            200, content=data.getvalue(), headers={"Content-Type": "image/webp"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        ctx.bot = SimpleNamespace(caching_http_client=client)
        view = ui.SongDetailsView(ctx, [song], initial_tab="view", difficulty="EXP")
        view.data.charts = AsyncMock(return_value=[chart])
        view.message = message
        await view.transition(event(ctx))
        assert embed(view).url == VIEWER
        assert "/chunithm/10/obj/data10071exp.webp" in paths
        assert view.mirror_button in view.children
        await view.mirror_button.callback(event(ctx))
        assert not payload(view)["attachments"] and not embed(view).url
        assert view.retry_page in view.children
        await view.retry_page.callback(event(ctx))
        assert paths.count(mirror) == 2
        assert embed(view).url == VIEWER + "&mrr=1"
        assert payload(view)["attachments"][0].filename == "chart.jpg"
        await view.open_song.callback(event(ctx))
        assert view.state.mirror and view.state.difficulty == "EXP"
        assert embed(view).url == VIEWER + "&mrr=1"
        await view.deactivate()


async def test_links_follow_mirror_and_reject_invalid_binding(make_view, monkeypatch):
    view = make_view(mirror=True)
    monkeypatch.setattr(view, "_info_embed", lambda *_: discord.Embed(title="Fixture"))
    await view.transition(event(view.ctx), tab="links")
    assert VIEWER + "&mrr=1" in embed(view).description
    await choose(view, "MAS", ui.SongDifficultySelect)
    assert "viewer.php" not in embed(view).description
    view.data.chart_image.assert_not_awaited()
