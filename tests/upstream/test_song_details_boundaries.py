import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import discord
import pytest

from chuni_penguin.config import Config, use_config
from chuni_penguin.ui._embed_pages import embed_pages
from chuni_penguin.ui.panel import session_for, show_song
from chuni_penguin.ui.song_details import (
    SongDetailsView,
    SongDifficultySelect,
    SongPageSelect,
)
from tests.test_panels import Message, assert_rows, interaction
from tests.test_panels import ctx as panel_context_fixture
from tests.upstream.test_song_details import make_song, make_view

ctx = panel_context_fixture


def test_removed_song_uses_only_a_publishable_jacket_url():
    from chuni_penguin.utils import get_jacket_url

    song, _ = make_song()
    song.available, song.removed = False, True
    with use_config(Config.from_mapping({})):
        assert get_jacket_url(song) is None
        song.jacket = "https://example.com/archived-jacket.jpg"
        assert get_jacket_url(song) == song.jacket


def test_reader_paginates_long_fields_without_mutating_or_repeating_them():
    card = discord.Embed(title="Chart", description="d" * 3900)
    for i in range(31):
        card.add_field(name=f"Note {i}", value=str(i) + ":" + "x" * 1150)
    original = card.to_dict()
    pages = [row[0] for row in embed_pages(card)]
    assert len(pages) > 2
    assert card.to_dict() == original
    assert "".join(page.description or "" for page in pages) == card.description
    for page in pages:
        assert len(page.fields) <= 25 and len(page) + 256 + 385 <= 6000
        assert all(len(f.value or "") <= 1024 for f in page.fields)
    for i in range(31):
        parts = [
            (f.value or "")
            for page in pages
            for f in page.fields
            if f.name == f"Note {i}"
        ]
        assert "".join(parts) == card.fields[i].value


@pytest.mark.asyncio
async def test_switch_to_missing_view_keeps_tab_clears_attachment_and_clamps_page():
    from tests.upstream.test_chart_view import seed_record
    from tests.upstream.test_song_details import interaction as click

    selected = seed_record(120, "MAS")
    song = selected.song
    missing = type(selected)(song_id=song.id, song=song, difficulty="ULT", level="15")
    charts = [selected, missing]
    with use_config(Config.from_mapping({"fun": {"language": "chinese"}})):
        view, data = make_view((song, charts))
        data.chart_image = AsyncMock(return_value=b"fixture")
        await view.transition(cast(discord.Interaction, click()), tab="view")
        assert view.message.edit.await_args.kwargs["attachments"]
        await view.transition(
            cast(discord.Interaction, click()), difficulty="ULT", page=7
        )
        assert view.message is not None and isinstance(view.message.edit, AsyncMock)
        payload = view.message.edit.call_args.kwargs
        assert view.state.tab == "view" and view.state.page == 0
        chooser = next(
            item for item in view.children if isinstance(item, SongDifficultySelect)
        )
        assert "ULTIMA" in next(opt.label for opt in chooser.options if opt.default)
        assert not payload["embeds"][0].author.name
        assert "暫無視譜" in payload["embeds"][0].description
        assert payload["attachments"] == [] and not payload["embeds"][0].image.url
        await view.deactivate()


@pytest.mark.asyncio
async def test_large_variant_family_keeps_all_charts_reachable():
    from tests.upstream.test_song_details import interaction as click

    variants = [make_song(i, difficulties=("WE",)) for i in range(1, 30)]
    charts = [pair[1][0] for pair in variants]
    view, _ = make_view(*variants, variant_charts=charts)
    await view._before_start()
    for i in range(len(variants)):
        assert view.state.song_index == i and view.state.difficulty == "WE"
        assert view.songs[view.state.song_index].id == i + 1
        assert not any(isinstance(item, SongDifficultySelect) for item in view.children)
        menu = next(
            item for item in view.children if item.custom_id == "song_details:more"
        )
        assert "tab:rating" not in {option.value for option in menu.options}
        assert_rows(view)
        pager = next(item for item in view.children if isinstance(item, SongPageSelect))
        assert len(pager.options) <= 25
        if i < len(variants) - 1:
            assert "next_song" in {opt.value for opt in pager.options}
            pager._values = ["next_song"]
            await pager.callback(cast(discord.Interaction, click()))
    assert {opt.value for opt in pager.options} == {"previous_song"}
    pager._values = ["previous_song"]
    await pager.callback(cast(discord.Interaction, click()))
    assert view.state.song_index == 27 and view.state.difficulty == "WE"
    await view.deactivate()


@pytest.mark.asyncio
async def test_public_song_uses_latest_share_preference_on_score_click(
    ctx, monkeypatch
):
    public, private = Message(private=False), Message(private=True)
    private.id = 202
    ctx.guild = SimpleNamespace(id=33)
    ctx.response = ctx.message = public
    monkeypatch.setattr(session_for(ctx), "message", public)
    card = await show_song(ctx, "Offline fixture")
    assert isinstance(card, SongDetailsView)
    before = list(public.payloads)
    changed = interaction(ctx)
    changed.original_response = AsyncMock(return_value=private)
    changed.edit_original_response = AsyncMock(side_effect=private.edit)
    assert not ctx.user_config.privacy_mode
    from chuni_penguin.database import UserConfig

    await ctx.bot.database.writer.merge(
        UserConfig(
            discord_id=ctx.author.id, privacy_mode=True, synthesis_alt_jacket="default"
        )
    )
    from chuni_penguin.services.song_details import SongDetailsData, SongScores
    from chuni_penguin.types import (
        Chart,
        ClearLamp,
        ComboLamp,
        Difficulty,
        PersonalBest,
        Song,
    )

    personal = PersonalBest(
        song=Song(id=card.songs[0].id, title="Offline fixture"),
        chart=Chart(difficulty=Difficulty(card.state.difficulty)),
        score=987654,
        clear_lamp=ClearLamp.clear,
        combo_lamp=ComboLamp.none,
    )
    entered, release = asyncio.Event(), asyncio.Event()

    async def load(*args):
        entered.set()
        await release.wait()
        return SongScores("Test source", [personal])

    fetch = AsyncMock(side_effect=load)
    monkeypatch.setattr(SongDetailsData, "scores", fetch)
    selection = asyncio.create_task(
        card.transition(cast(discord.Interaction, changed), tab="scores", page=0)
    )
    await asyncio.wait_for(entered.wait(), timeout=5)
    try:
        duplicate = interaction(ctx)
        await card.transition(
            cast(discord.Interaction, duplicate), tab="scores", page=0
        )
        duplicate.response.send_message.assert_awaited_once()
        assert duplicate.response.send_message.call_args.kwargs["ephemeral"]
    finally:
        release.set()
        await selection
    fetch.assert_awaited_once()
    changed.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
    assert card.state.tab == "overview" and session_for(ctx).active_view is card
    assert public.payloads == before
    child = private.payloads[-1]["view"]
    assert (
        child.state.tab == "scores" and child.state.difficulty == card.state.difficulty
    )
    assert "987,654" in private.payloads[-1]["embeds"][0].description
    assert child.ctx.panel_session is not ctx.panel_session
    assert child.message is private
    await child.deactivate()
    await card.deactivate()


@pytest.mark.asyncio
async def test_stale_card_never_displays_or_relabels_an_imported_snapshot(ctx):
    import json

    from chuni_penguin.database import PersonalBest as DBPersonalBest
    from chuni_penguin.database import PlayerSource

    canonical = (await ctx.find_songs("Offline fixture")).songs[0]
    source = "chunirec:jp2"
    await ctx.bot.database.writer.add(
        PlayerSource(
            discord_id=ctx.author.id,
            source=source,
            synced_at="2026-09-01T00:00:00+00:00",
            payload=json.dumps(
                {
                    "unmapped": 1,
                    "records": [
                        {"song_id": canonical.id, "diff": "MAS", "score": 975000},
                        {
                            "song_id": None,
                            "id": str(canonical.id),
                            "diff": "MAS",
                            "score": 1010000,
                            "is_clear": True,
                        },
                    ],
                }
            ),
        )
    )
    await ctx.bot.database.writer.add(
        DBPersonalBest(
            discord_id=ctx.author.id,
            network=source,
            song_id=canonical.id,
            difficulty="MAS",
            score=975000,
            clear_lamp=0,
            combo_lamp=0,
        )
    )
    card = await show_song(ctx, canonical.title)
    assert isinstance(card, SongDetailsView)
    request = AsyncMock()
    original = ctx.bot.services.accounts.network
    try:
        ctx.bot.services.accounts.network = request
        await card.transition(interaction(ctx), tab="scores", network=source)
        request.assert_not_called()
        last = ctx.message.payloads[-1]
        body = str([embed.to_dict() for embed in last.get("embeds", ())])
        assert "975,000" not in body and "1,010,000" not in body
        assert "song_details:network" not in str(card.to_components())
        async with ctx.bot.begin_db_read() as db:
            row = await db.get(PlayerSource, (ctx.author.id, source))
            assert json.loads(row.payload)["unmapped"] == 1
    finally:
        ctx.bot.services.accounts.network = original
        await card.deactivate()
