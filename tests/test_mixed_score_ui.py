"""Retired score sources must never supply a NET song card."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from chuni_penguin.context import PenguinContext
from chuni_penguin.database import PlayerSource, Song
from chuni_penguin.services.player_sources import PlayerSourceService
from chuni_penguin.ui.entrypoints import score_entry
from chuni_penguin.ui.song_details import SongDetailsView
from tests.test_mixed_scores import catalog as catalog_fixture
from tests.test_mixed_scores import ctx_for
from tests.test_panels import Message, assert_rows, interaction
from tests.test_phase1 import database as database_fixture

catalog = catalog_fixture
database = database_fixture
TITLE = "Garakuta Doll Play"
RETIRED = ("mixed", "chunilib:export", "chunirec:jp", "chunirec:jp2")


def score_interaction(ctx, user_id=11):
    click = interaction(ctx, user_id=user_id)
    click.locale = "en-US"
    return click


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("network", "logged_in", "notice"),
    [
        ("chunithm_net", False, "/account"),
        ("chunithm_net", True, "No score yet"),
        ("mixed", False, "/score"),
        ("chunilib:export", False, "/score"),
        ("chunirec:jp2", False, "/score"),
    ],
)
async def test_song_card_never_presents_imports_as_net(catalog, network, logged_in, notice):
    ctx = ctx_for(catalog)
    ctx.bot.services = SimpleNamespace(database=catalog)
    ctx.response = ctx.message = Message()
    ctx.interaction = score_interaction(ctx)
    async with catalog.read_sessionmaker() as session:
        song = await session.get(Song, 226)
    for source, native_id, score in [
        ("chunilib:export", "226", 1009000),
        ("chunirec:jp2", song.chunirec_id, 1007000),
    ]:
        record = {"title": TITLE, "id": native_id, "diff": "MAS", "score": score}
        await catalog.writer.add(
            PlayerSource(
                discord_id=ctx.author.id,
                source=source,
                payload=json.dumps({"records": [record]}),
            )
        )

    service = PlayerSourceService(catalog)
    before, _ = await service.records(11, "mixed")
    assert before["records"][0]["score_pair"] == (1009000, 1007000)

    if logged_in:
        cookie = SimpleNamespace(cookie="#LWP-Cookies-2.0\nfixture")
        ctx.bot.services.database = SimpleNamespace(
            cookies=SimpleNamespace(get_by_discord_id=AsyncMock(return_value=cookie))
        )

        @asynccontextmanager
        async def empty_net(_ctx, uid, **options):
            assert uid == 11 and options == {"kamaitachi": False, "chunithm_net": True}
            yield SimpleNamespace(
                NAME="chunithm_net", get_personal_bests_on_song=AsyncMock(return_value=[])
            )

        ctx.bot.chunithm_networks = SimpleNamespace(network=empty_net)

    view = SongDetailsView(ctx, [song], initial_tab="scores", network=network)
    try:
        await view.start_from(ctx.message)
        assert not await view.interaction_check(score_interaction(ctx, user_id=12))
        result = ctx.message.payloads[-1]
        assert notice in result["embeds"][0].description
        body = str([e.to_dict() for e in result["embeds"]]).replace(",", "")
        assert "1009000" not in body and "1007000" not in body
        assert "song_details:network" not in str(view.to_components())
        assert_rows(view)
        after, _ = await service.records(11, "mixed")
        assert after == before
    finally:
        await view.deactivate()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", RETIRED)
@pytest.mark.parametrize("query", [None, TITLE])
async def test_score_rejects_retired_choices_before_search(source, query):
    assert score_entry.get_parameter("source") is None
    ctx = SimpleNamespace(bot=SimpleNamespace(), message=Message())
    click = score_interaction(ctx)
    click.namespace = SimpleNamespace(source=source)
    await score_entry.callback(click, query)
    click.response.send_message.assert_awaited_once()
    assert click.response.send_message.await_args.kwargs["ephemeral"] is True
    assert "CHUNITHM-NET" in click.response.send_message.await_args.args[0]
    click.response.send_modal.assert_not_awaited()
    click.response.defer.assert_not_awaited()


@pytest.mark.asyncio
async def test_already_open_mixed_modal_cannot_start_a_new_lookup(monkeypatch):
    ctx = SimpleNamespace(bot=SimpleNamespace(), message=Message())
    origin = score_interaction(ctx)
    await score_entry.callback(origin)
    modal = origin.response.send_modal.await_args.args[0]
    modal.source = "mixed"
    origin.namespace = SimpleNamespace(source="mixed")
    modal.query._value = TITLE
    submitted = score_interaction(ctx)
    forbidden = AsyncMock(
        side_effect=AssertionError("Expired score modal started a lookup")
    )
    monkeypatch.setattr(PenguinContext, "from_interaction", forbidden)
    try:
        await modal.on_submit(submitted)
        submitted.response.send_message.assert_awaited_once()
        assert submitted.response.send_message.await_args.kwargs["ephemeral"] is True
        submitted.response.defer.assert_not_awaited()
    finally:
        modal.stop()
