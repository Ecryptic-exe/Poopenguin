import asyncio
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, create_autospec

import discord
import httpx
import pytest
from discord.ext.commands import Context

from chuni_penguin.adapters.base import NetworkAdapter
from chuni_penguin.adapters.chunithm_net import ChunithmNetAdapter
from chuni_penguin.adapters.errors import NetworkError
from chuni_penguin.database import PlayerSource
from chuni_penguin.services.native_scores import PartialScoreSync
from chuni_penguin.services.player_sources import PlayerSourceService, SourceError
from chuni_penguin.types import (
    Chart,
    ClearLamp,
    ComboLamp,
    Difficulty,
    Profile,
    RecentScore,
    Song,
)
from chuni_penguin.ui.account_state import partial_sync_notice
from chuni_penguin.ui.b30n20 import B30N20View
from chuni_penguin.ui.imported_b50 import imported_b50_pages
from chuni_penguin.ui.panel import PanelMenu, PanelRoute, session_for
from chuni_penguin.ui.recent import RecentRecordsView
from chuni_penguin.utils.formatting import card_jacket_url
from tests.test_panels import assert_rows
from tests.test_panels import ctx as ctx_fixture
from tests.test_panels import interaction as panel_interaction
from tests.test_phase1 import database as database_fixture

database = database_fixture
ctx = ctx_fixture


def play(index, *, track=None, rating=None):
    return RecentScore(
        song=Song(id=index + 1, title=f"Title {index} " + "*長" * 2500, jacket_url=""),
        chart=Chart(difficulty=Difficulty.master, level="14", internal_level=14),
        score=1_000_000 + index,
        track_no=track,
        rating=rating,
        combo_lamp=ComboLamp.none,
        clear_lamp=ClearLamp.clear,
    )


def interaction():
    click = create_autospec(discord.Interaction, instance=True)
    click.response = SimpleNamespace(is_done=lambda: False, defer=AsyncMock())
    return click


def context():
    ctx = create_autospec(Context, instance=True)
    ctx.guild = None
    return ctx


def recent_view(scores):
    manager = create_autospec(AbstractAsyncContextManager, instance=True)
    client = create_autospec(NetworkAdapter, instance=True)
    client.NAME, client.SUPPORTS_DETAILED_RECENT_SCORE = "NET fixture", True
    view = RecentRecordsView(
        context(), 1, scores, client, manager, Profile(username="*P*")
    )
    return view, client, manager


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 1, 50])
async def test_recent_shortcut_is_private_and_keeps_the_full_list(count):
    view, _, manager = recent_view([play(i) for i in range(count)])
    view.ctx.respond_or_edit = AsyncMock()
    await view.send_summary()
    payload = view.ctx.respond_or_edit.await_args.kwargs
    assert payload["ephemeral"] and not payload.get("view")
    manager.__aexit__.assert_awaited_once()
    assert view.is_finished()
    if not count:
        assert payload["embed"].description
    else:
        assert len(payload["embeds"]) == min(3, count)
        assert "1,000,000" in payload["embeds"][0].description
    if count > 3:
        report = payload["files"][0]
        lines = report.fp.read().decode().splitlines()
        assert len(lines) == count and "1,000,049" in lines[-1]
        report.close()


@pytest.mark.asyncio
async def test_empty_recent_closes_account_and_has_no_invalid_select():
    view, _, manager = recent_view([])
    payload = await view._before_start()
    embed = payload.get("embed")
    assert embed is not None and embed.description
    assert "NET fixture" not in embed.description
    assert embed.description == r"\*P\* · No recent plays."
    assert view.dropdown not in view.children
    await view.close_network()
    manager.__aexit__.assert_awaited_once()
    view.stop()


@pytest.mark.asyncio
async def test_old_detail_cannot_replace_next_credit_or_repeat_fetch(monkeypatch):
    records = [play(i, track=track) for i, track in enumerate((2, 1, 3, 2, 1))]
    view, client, manager = recent_view(records)
    entered, release = asyncio.Event(), asyncio.Event()

    async def fetch(record):
        entered.set()
        await release.wait()
        return record

    client.get_detailed_recent_score = AsyncMock(side_effect=fetch)
    edit = AsyncMock()
    monkeypatch.setattr(view, "edit_message", edit)
    assert len(view.dropdown.options[0].label) == 100
    assert view.dropdown.options[0].description == "MASTER · 1,000,000"
    view.dropdown._values = ["0"]
    click = asyncio.create_task(view.dropdown.callback(interaction()))
    await asyncio.wait_for(entered.wait(), timeout=5)
    await view.dropdown.callback(interaction())
    await view.show_page(interaction(), 1)
    release.set()
    await click
    client.get_detailed_recent_score.assert_awaited_once_with(records[0])
    assert view.current_page == 1
    assert edit.await_args is not None
    output = edit.await_args.kwargs
    assert (
        len(output["embeds"]) == 3
        and "NET fixture" not in output["content"]
        and r"\*P\*" in output["content"]
    )
    assert sum(map(len, output["embeds"])) <= 6000
    assert [o.value for o in view.dropdown.options] == ["2", "3", "4"]
    view.dropdown._values = ["3"]
    await view.dropdown.callback(interaction())
    assert view.back_to_plays in view.children and not view.back_to_plays.disabled
    await view.back_to_plays.callback(interaction())
    assert view.current_page == 1 and view.back_to_plays not in view.children
    await view.close_network()
    manager.__aexit__.assert_awaited_once()
    view.stop()


@pytest.mark.asyncio
async def test_classic_frames_restore_page_controls_and_preserve_unknowns(monkeypatch):
    view = B30N20View(
        context(), [play(i, rating=Decimal("10")) for i in range(8)], [play(9)]
    )
    edit = AsyncMock()
    monkeypatch.setattr(view, "edit_message", edit)
    assert view.jump_to_page not in view.children
    await view.show_page(interaction(), 0, frame=view.best30)
    assert view.jump_to_page in view.children and view.jump_to_page.label == "1/3"
    await view.show_page(interaction(), 2)
    assert (
        edit.await_args is not None and "Best 30" in edit.await_args.kwargs["content"]
    )
    assert (
        view.best30.average == Decimal("2.6666")
        and view.new20.average is None
        and view.rating is None
    )
    await view.show_page(interaction(), 0, frame=view.new20)
    assert view.jump_to_page not in view.children and view.show_new20.disabled
    empty = B30N20View(context(), [play(0, rating=Decimal("10"))], [])
    assert empty.source is empty.best30 and empty.rating == Decimal("0.20")
    empty.stop()
    view.stop()


def test_imported_b50_same_rating_order_snapshot_and_zero():
    ranked = [
        {
            "title": f"{i:02d} **title** @everyone",
            "score": 1_000_000,
            "diff": "MAS",
            "source_const": 14.5,
        }
        for i in range(51)
    ]
    ranked.insert(
        0, {"title": "No verified constant", "score": 1_010_000, "diff": "ULT"}
    )
    pages = imported_b50_pages(
        "english", {"records": ranked, "rating": 0}, "chunirec:jp", "2026-01-01"
    )
    assert len(pages) == 10
    assert all(
        "Rating 0" in (p.description or "")
        and "chunirec:jp" not in (p.footer.text or "")
        and "2026-01-01" in (p.footer.text or "")
        and len(p) <= 6000
        for p in pages
    )
    direct = imported_b50_pages(
        "chinese",
        {"records": ranked[1:2], "rating": 0},
        "chunirec:jp",
        None,
        direct=True,
    )
    assert direct[0].footer.text is None
    assert direct[0].description.startswith("Rating 0")
    assert "1. 00" in (pages[0].description or "") and r"\*\*title\*\*" in (
        pages[0].description or ""
    )
    assert "50. 49" in (pages[-1].description or "") and "Page 10/10" in (
        pages[-1].footer.text or ""
    )
    assert all(
        "No verified" not in (p.description or "")
        and "@everyone" not in (p.description or "")
        for p in pages
    )
    assert (
        imported_b50_pages("english", {"records": ranked[:1]}, "chunirec:jp", None)
        == []
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_detail", [True, False])
async def test_native_partial_sync_reports_completed_work_and_preserves_last_success(
    database, tmp_path, fail_detail
):
    service = PlayerSourceService(database, vault_path=tmp_path / "key")
    await database.writer.add(
        PlayerSource(
            discord_id=11, source="net", status="synced", synced_at="previous success"
        )
    )
    entered, release = asyncio.Event(), asyncio.Event()

    async def detail(record):
        if record == 2 and fail_detail:
            msg = "secret-url"
            raise OSError(msg)

    async def recent():
        entered.set()
        await release.wait()
        return [1, 2, 3]

    class Adapter(ChunithmNetAdapter):
        pass

    client = object.__new__(Adapter)
    client.discord_id = 11
    client.get_recent_scores = recent
    client.get_minimal_profile = AsyncMock()
    client.get_detailed_recent_score = detail
    client.get_all_personal_bests = AsyncMock(side_effect=OSError("secret-url"))

    @asynccontextmanager
    async def connection():
        yield client

    task = asyncio.create_task(service.sync_native(11, "net", connection()))
    await asyncio.wait_for(entered.wait(), timeout=5)
    with pytest.raises(SourceError, match="already in progress"):
        await service.sync_native(11, "net", connection())
    release.set()
    with pytest.raises(PartialScoreSync) as err:
        await task
    full = partial_sync_notice("english", err.value)
    assert "Sync incomplete" in full and "Previous data kept" in full
    assert ("1/3" if fail_detail else "3 recent plays") in full
    chinese = partial_sync_notice("chinese", err.value)
    assert "同步未完成" in chinese and "保留" in chinese
    assert ("1/3" if fail_detail else "3 筆") in chinese
    assert "已同步" not in chinese
    assert client.NAME not in full
    assert "secret-url" not in full
    assert client.get_all_personal_bests.await_count == (0 if fail_detail else 1)
    stored = await service.get(11, "net")
    assert (
        stored.status == "partial; recent scores read"
        and stored.synced_at == "previous success"
    )
    assert not service.native_sync_active(11)


@pytest.mark.asyncio
async def test_recent_http_error_cannot_be_shown_as_empty_history():
    adapter = ChunithmNetAdapter.__new__(ChunithmNetAdapter)
    async with httpx.AsyncClient(
        base_url="https://fixture.invalid",
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(503, text="unavailable")
        ),
    ) as client:
        adapter._client = client
        with pytest.raises(httpx.HTTPStatusError) as caught:
            await adapter.get_recent_scores()
    assert caught.value.response.status_code == 503


@pytest.mark.asyncio
async def test_recent_detail_keeps_account_navigation_and_private_message(ctx):
    session_for(ctx).route = PanelRoute("recent", source="net")
    scores = [play(i) for i in range(4)]
    manager = create_autospec(AbstractAsyncContextManager, instance=True)
    client = create_autospec(NetworkAdapter, instance=True)
    client.NAME = "Fixture network"
    client.SUPPORTS_DETAILED_RECENT_SCORE = False
    view = RecentRecordsView(
        ctx, 11, scores, client, manager, Profile(username="Owner")
    )
    await view.start(ephemeral=True)
    view.dropdown._values = ["1"]
    click = cast(discord.Interaction, panel_interaction(ctx))
    assert await view.interaction_check(click)
    await view.dropdown.callback(click)
    assert view.message is ctx.message and ctx.message.flags.ephemeral
    assert view.back_to_plays in view.children and not view.back_to_plays.disabled
    assert not any(
        option.value in {"kamaitachi", "chunilib:export", "chunirec:jp2", "mixed"}
        for control in view.children
        for option in getattr(control, "options", ())
    )
    assert any(isinstance(control, PanelMenu) for control in view.children)
    assert_rows(view)
    await view.back_to_plays.callback(panel_interaction(ctx))
    assert view.message is ctx.message and ctx.message.flags.ephemeral
    assert len(ctx.message.payloads[-1]["embeds"]) == 3
    assert view.dropdown in view.children and view.back_to_plays not in view.children
    assert any(isinstance(control, PanelMenu) for control in view.children)
    assert_rows(view)
    manager.__aexit__.assert_awaited_once()
    view.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("empty_history", [True, False])
async def test_recent_page_must_confirm_empty_history_before_sync(
    database, tmp_path, empty_history
):
    service = PlayerSourceService(database, vault_path=tmp_path / "key")
    await database.writer.add(
        PlayerSource(
            discord_id=11, source="net", status="synced", synced_at="previous success"
        )
    )
    html = "<html>maintenance</html>"
    if empty_history:
        html = "<div>プレイ履歴はありません。</div>"

    class Adapter(ChunithmNetAdapter):
        def __init__(self, client):
            self._client = client
            self.database = database
            self.discord_id = 11
            self.get_minimal_profile = AsyncMock()
            self.get_all_personal_bests = AsyncMock(return_value=[1])

    @asynccontextmanager
    async def connection():
        async with httpx.AsyncClient(
            base_url="https://fixture.invalid",
            transport=httpx.MockTransport(lambda _: httpx.Response(200, text=html)),
        ) as client:
            yield Adapter(client)

    if empty_history:
        _, recent, _ = await service.sync_native(11, "net", connection())
        assert recent == 0
    else:
        with pytest.raises(NetworkError):
            await service.sync_native(11, "net", connection())
        stored = await service.get(11, "net")
        assert stored.status == "failed"
        assert stored.synced_at == "previous success"


@pytest.mark.parametrize(
    ("song_id", "alternate", "available", "expected"),
    [
        (45, "none", True, "original"),
        (2698, "none", False, None),
        (2698, "default", True, "original"),
        (2698, "alt", False, "original"),
        (2698, "alt", True, "https://fixture.invalid/assets/jackets/2698_alt.webp"),
    ],
)
def test_card_jacket_selection(song_id, alternate, available, expected, monkeypatch):
    web = SimpleNamespace(
        serve_assets=True, is_accessible=available, base_url="https://fixture.invalid"
    )
    monkeypatch.setattr("chuni_penguin.config.config", SimpleNamespace(web=web))
    assert card_jacket_url(song_id, "original", alternate) == expected


@pytest.mark.asyncio
async def test_delayed_navigation_cannot_overwrite_newer_page(monkeypatch):
    view = B30N20View(context(), [play(i) for i in range(9)], [])
    edit = AsyncMock()
    monkeypatch.setattr(view, "edit_message", edit)
    entered, release = asyncio.Event(), asyncio.Event()

    async def wait_for_ack():
        entered.set()
        await release.wait()

    first = interaction()
    first.response.defer = wait_for_ack
    pending = asyncio.create_task(view.show_page(first, 1))
    await asyncio.wait_for(entered.wait(), timeout=5)
    await view.show_page(interaction(), 2)
    release.set()
    await pending
    assert view.current_page == 2
    edit.assert_awaited_once()
    view.stop()
