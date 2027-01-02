"""Account All 30 uses the Japanese chart catalog and the owner's NET scores."""

from contextlib import asynccontextmanager, closing
from decimal import Decimal
from io import BytesIO
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from chuni_penguin.config import Config, use_config
from chuni_penguin.database import Cookie
from chuni_penguin.providers.chunilib_snapshot import ChunilibSnapshotProvider
from chuni_penguin.services.catalog_b30 import (
    CATALOG_DIR,
    LATEST_JP_VERSION,
    rank_catalog_scores,
)
from chuni_penguin.types import (
    Chart,
    ClearLamp,
    ComboLamp,
    Difficulty,
    PersonalBest,
    Song,
)
from chuni_penguin.ui.panel import (
    PanelMenu,
    PanelRoute,
    navigate,
    session_for,
    show_account,
)
from tests.test_panels import Message, assert_rows, interaction
from tests.test_panels import ctx as context_fixture

ctx = context_fixture


def score(song_id, title, points=1_007_500):
    return PersonalBest(
        song=Song(id=song_id, title=title, jacket_url=""),
        chart=Chart(difficulty=Difficulty.master, level="10", internal_level=10),
        score=points,
        clear_lamp=ClearLamp.clear,
        combo_lamp=ComboLamp.none,
        rating=Decimal("12.00"),
    )


def records_menu(view):
    return next(item for item in view.children if isinstance(item, PanelMenu))


@pytest.mark.asyncio
async def test_all30_ranks_the_whole_catalog_before_limiting_to_thirty():
    provider = ChunilibSnapshotProvider(
        CATALOG_DIR / LATEST_JP_VERSION, LATEST_JP_VERSION
    )
    await provider.start()
    catalog = await provider.read_catalog()
    assert catalog.provenance.scope.region == "japan"
    songs = [
        song
        for song in catalog.songs
        if any(c.ref.difficulty == "MAS" and c.constant for c in song.charts)
    ]
    # The strongest result arrives after the first 30, and appears twice.
    plays = [score(int(s.ref.id), s.title, 800_000) for s in songs[:30]]
    last = max(
        songs[30:],
        key=lambda s: next(c.constant for c in s.charts if c.ref.difficulty == "MAS"),
    )
    winner = score(int(last.ref.id), last.title, 1_010_000)
    ranked = rank_catalog_scores([*plays, winner, winner], catalog)
    assert len(ranked) == len({row.song.id for row in ranked}) == 30
    assert ranked[0].song == winner.song
    assert all(a.rating >= b.rating for a, b in pairwise(ranked))


@pytest.mark.asyncio
async def test_all30_combines_new_and_old_charts_from_default_account(ctx, monkeypatch):
    await ctx.bot.database.writer.merge(
        Cookie(discord_id=ctx.author.id, cookie="#LWP-Cookies-2.0 fixture")
    )
    ctx.bot_permissions = SimpleNamespace(attach_files=True)
    records = [
        score(3, "B.B.K.K.B.K.K."),
        score(3115, "Ex-Otogibanashi (Anime ver.)"),
        score(3, "B.B.K.K.B.K.K.", 990_000),
        score(6, "Unrelated song"),
    ]
    net = SimpleNamespace(
        get_profile=AsyncMock(return_value=SimpleNamespace(username="Fixture")),
        get_all_personal_bests=AsyncMock(return_value=records),
    )

    @asynccontextmanager
    async def network(owner, *, chunithm_net):
        assert owner.author.id == ctx.author.id and chunithm_net
        yield net

    best = ctx.bot.get_cog("V2Players").best
    monkeypatch.setattr(best.accounts, "network", network)
    jackets = AsyncMock()
    monkeypatch.setattr(best.jacket_cache, "ensure", jackets)
    images = []
    edit = ctx.message.edit

    async def capture(**kwargs):
        for file in kwargs.get("files", []):
            # Discord closes the File wrapper to restore the stream's close method.
            with closing(file), Image.open(BytesIO(file.fp.read())) as image:
                images.append((file.filename, image.format, image.size))
        return await edit(**kwargs)

    ctx.message.edit = capture
    with use_config(Config.from_mapping({"fun": {"language": "english"}})):
        account = await show_account(ctx)
        assert_rows(account)
        best_buttons = [
            item
            for item in account.children
            if getattr(item, "action", None) in ("b50", "all30")
        ]
        assert [button.label for button in best_buttons] == ["Best 50", "All 30"]
        fields = ctx.message.payloads[-1]["embed"].fields
        assert any(f.name == "All 30" and "Japan" in f.value for f in fields)
        await best_buttons[1].callback(interaction(ctx))
        result = ctx.message.payloads[-1]
        assert result["embed"].title == "All 30"
        assert "Mate+" in result["embed"].description
        assert "2/30" in result["embed"].description
        assert len(images) == 1
        filename, fmt, (width, height) = images[0]
        assert "all30" in filename and fmt == "PNG" and width == 1872 and height > 1000
        net.get_all_personal_bests.assert_awaited_once_with(validate_pages=True)
        ranked = jackets.await_args.args[0]
        assert [(pb.song.id, pb.rating) for pb in ranked] == [
            (3115, Decimal("14.70")),
            (3, Decimal("14.50")),
        ]
        assert records[0].chart.internal_level == 10
        view = result["view"]
        assert_rows(view)
        assert [option.value for option in records_menu(view).options] == [
            "b50",
            "recent",
            "source_scores",
            "daily",
        ]
        actions = [b.action for b in view.children if hasattr(b, "action")]
        assert actions.count("refresh") == 1
        await navigate(view.ctx, interaction(ctx), "account")
        assert session_for(ctx).route.section == "account"
        assert session_for(ctx).message is ctx.message


@pytest.mark.asyncio
async def test_all30_requires_net_and_never_uses_an_imported_source(ctx, monkeypatch):
    best = ctx.bot.get_cog("V2Players").best
    request = AsyncMock()
    monkeypatch.setattr(best, "_catalog_b30", request)
    account = await show_account(ctx)
    actions = {getattr(item, "action", None) for item in account.children}
    assert "login" in actions and {"b50", "all30"}.isdisjoint(actions)
    await navigate(ctx, interaction(ctx), "all30")
    assert session_for(ctx).route.section == "account"
    assert "NET 尚未登入" in ctx.message.payloads[-1]["embed"].description
    # Even an active NET login must not make a retired source card usable.
    await ctx.bot.database.writer.merge(
        Cookie(discord_id=ctx.author.id, cookie="#LWP-Cookies-2.0 fixture")
    )
    for source in ("chunirec:jp2", "chunirec:jp", "chunilib:export", "kamaitachi"):
        session_for(ctx).route = PanelRoute("account", source=source)
        # A fresh /account discards retired sources. Exercise a stale card first.
        options = {option.value for option in PanelMenu(ctx).options}
        assert "all30" not in options and "b50" in options
        stale = interaction(ctx)
        await navigate(ctx, stale, "all30")
        assert stale.response.send_message.await_args.kwargs["ephemeral"]
        assert session_for(ctx).route.source == source
        account = await show_account(ctx)
        assert session_for(ctx).route.source == "net"
        assert {"b50", "all30"} <= {
            getattr(item, "action", None) for item in account.children
        }
    request.assert_not_awaited()


@pytest.mark.asyncio
async def test_all30_respects_privacy_and_keeps_best50_separate(ctx, monkeypatch):
    await ctx.bot.database.writer.merge(
        Cookie(discord_id=ctx.author.id, cookie="#LWP-Cookies-2.0 fixture")
    )
    settings = await ctx.bot.services.users.fetch_user_config(ctx.author.id)
    settings.privacy_mode = True
    await ctx.bot.services.users.save_user_config(settings, is_new=True)
    best = ctx.bot.get_cog("V2Players").best
    old = AsyncMock()
    monkeypatch.setattr(best, "_best50_inner", old)
    public = ctx.message
    public.flags.ephemeral = False
    await show_account(ctx)
    private = Message()

    async def result(context, *args, **kwargs):
        await context.respond_or_edit("Fixture All 30")

    request = AsyncMock(side_effect=result)
    monkeypatch.setattr(best, "_catalog_b30", request)
    await navigate(ctx, interaction(ctx, user_id=22), "all30")
    request.assert_not_awaited()
    click = interaction(ctx)
    click.original_response.return_value = private
    await navigate(ctx, click, "all30")
    click.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
    assert request.await_count == 1
    assert len(public.payloads) == 1 and session_for(ctx).route.section == "account"
    assert private.payloads[-1]["embed"].title == "All 30"
    child = private.payloads[-1]["view"].ctx
    again = interaction(ctx)
    again.original_response.return_value = private
    await navigate(child, again, "refresh")
    assert request.await_count == 2
    assert all(call.kwargs == {"all30": True} for call in request.await_args_list)
    assert all(call.args[0]._panel_private for call in request.await_args_list)
    old.assert_not_awaited()
    await navigate(child, interaction(ctx), "b50")
    old.assert_awaited_once()
    assert old.await_args.kwargs == {"kamaitachi": False, "chunithm_net": True}
    assert request.await_count == 2
