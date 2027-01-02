"""Cross-check the player's selected local edition against a fresh /song command."""

from types import SimpleNamespace

import pytest
from sqlalchemy import update

from chuni_penguin.context import PenguinContext
from chuni_penguin.database import Alias, Chart, Song
from chuni_penguin.ui.entrypoints import song_entry
from chuni_penguin.ui.song_search import SongSearchView
from tests.test_explicit_song_id import ctx as memory_context
from tests.test_panels import TestContext
from tests.test_song_lookup import click, control, lookup
from tests.test_song_variant_discovery import song

ctx = memory_context
pytestmark = pytest.mark.asyncio


async def collisions(ctx):
    # The fixture already has a guild alias id:120 and a Rec ID 120 on song 2254.
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        await db.execute(
            update(Song)
            .where(Song.id == 2765)
            .values(title="Alpha", artist="Old Artist", removed=True, available=False)
        )
        other = song(1, "Different", "Foreign Artist")
        other.chunirec_id = "2765"
        other.charts = [Chart(difficulty="MAS", level="12", available=True)]
        db.add(other)
        db.add(Alias(alias="id:2765", song_id=1, guild_id=33, owner_id=11))
    await ctx.bot.utils.reload_alias_cache()


async def fresh_song(ctx, query):
    fresh = TestContext(ctx.bot)
    fresh.guild = SimpleNamespace(id=33)
    fresh.command = song_entry
    fresh.user_config = ctx.user_config
    event = fresh.interaction
    event.locale = "en-US"
    event.guild_id = 33
    event.namespace = SimpleNamespace(query=query)
    PenguinContext.from_interaction.return_value = fresh
    await song_entry.callback(event, query)
    return fresh.message.payloads[-1]


def visible_edition(payload, key, title, artist):
    view = payload["view"]
    assert [item.id for item in view.songs] == [key]
    embed = payload["embeds"][0]
    assert embed.title == title
    assert artist in embed.description


@pytest.mark.parametrize(
    ("query", "key", "artist"),
    [("Alpha", 120, "Test"), ("Alpha", 2765, "Old Artist"), ("1", 2254, "Test")],
)
async def test_menu_selection_and_copied_id_open_the_same_edition(
    ctx, query, key, artist
):
    await collisions(ctx)
    text, menu = await lookup(ctx, query)
    selector = control(menu, "select")
    expected = {"120", "2765"} if query == "Alpha" else {"2254"}
    assert {o.value for o in selector.options} == expected
    option = next(o for o in selector.options if o.value == str(key))
    token = option.description.split(" · ")[0]
    assert token == f"id:{key}" and f"`{token}`" in text
    if query == "Alpha":
        assert artist in option.description
    selector._values = [option.value]
    await selector.callback(click(ctx))
    original = ctx.message.payloads[-1]
    visible_edition(original, key, query, artist)
    await original["view"].deactivate()

    copied = await fresh_song(ctx, token)
    visible_edition(copied, key, query, artist)
    await copied["view"].deactivate()
    if query == "1":
        numeric = await fresh_song(ctx, query)
        visible_edition(numeric, 2254, "1", "Test")
        await numeric["view"].deactivate()
    ctx.net.get_personal_bests_on_song.assert_not_awaited()


async def test_missing_local_id_with_live_alias_and_foreign_number_never_opens(ctx):
    await collisions(ctx)
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        await db.execute(update(Song).where(Song.id == 0).values(chunirec_id="121"))
    text, menu = await lookup(ctx, "id:121")
    assert text == "No matches."
    assert menu.choose not in menu.children
    menu.stop()
    reply = await fresh_song(ctx, "id:121")
    view = reply["view"]
    assert isinstance(view, SongSearchView) and not view.result.candidates
    assert view.retry in view.children and not reply.get("embeds")
    ctx.net.get_personal_bests_on_song.assert_not_awaited()
    view.stop()
