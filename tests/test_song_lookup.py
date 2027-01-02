"""Exercise /song_search against a synthetic in-memory PP catalog."""

from unittest.mock import Mock

import discord
import pytest

from chuni_penguin.cogs.chunithm.rating_search import RatingSearchCog
from chuni_penguin.database import Alias, Chart
from tests.test_explicit_song_id import ctx as offline_context
from tests.test_panels import interaction
from tests.test_song_variant_discovery import song

ctx = offline_context
pytestmark = pytest.mark.asyncio


def click(ctx, *, owner=11, guild=33):
    event = interaction(ctx, user_id=owner)
    event.locale = "en-US"
    event.guild_id = guild
    return event


async def lookup(ctx, query, *, guild=33):
    cog = RatingSearchCog(ctx.bot)
    event = click(ctx, guild=guild)
    event.command = cog.song_search
    await cog.song_search.callback(cog, event, query)
    event.response.send_message.assert_awaited_once()
    reply = event.response.send_message.await_args
    assert reply.kwargs["ephemeral"]
    allowed = reply.kwargs["allowed_mentions"]
    assert allowed.to_dict() == discord.AllowedMentions.none().to_dict()
    return reply.args[0], reply.kwargs["view"]


def control(view, action):
    return next(c for c in view.children if c.custom_id == f"song_lookup:{action}")


def choices(view):
    options = control(view, "select").options
    assert 1 <= len(options) <= 5
    for option in options:
        assert 1 <= len(option.label) <= 100 and len(option.description or "") <= 100
    return [option.value for option in options]


async def add_songs(ctx, rows):
    async with ctx.bot.begin_db_read.begin() as db:
        for key, title in rows:
            item = song(key, title, f"Artist {key}")
            item.charts = [
                Chart(difficulty=diff, level="12", const=12.0, available=True)
                for diff in ("BAS", "ADV", "EXP", "MAS", "ULT")
            ]
            db.add(item)
    await ctx.bot.utils.reload_alias_cache()


async def test_local_id_wins_over_external_service_and_id_shaped_alias(ctx):
    ctx.bot.services.available = lambda key: key == "rating_search"
    ctx.bot.services.rating_search = Mock()
    text, view = await lookup(ctx, "id:120")
    assert text == "**Alpha** · MASTER · `id:120`"
    assert choices(view) == ["120"]
    view.stop()


@pytest.mark.parametrize("query", ["id:121", "id:bad", "id:9223372036854775808"])
async def test_unknown_id_does_not_fall_back_and_can_be_corrected(ctx, query):
    text, view = await lookup(ctx, query)
    assert text == "No matches."
    assert not any(isinstance(item, discord.ui.Select) for item in view.children)
    event = click(ctx)
    await control(view, "retry").callback(event)
    modal = event.response.send_modal.await_args.args[0]
    assert modal.query.default == query
    modal.stop()
    view.stop()


async def test_public_and_guild_aliases_never_cross_guilds(ctx):
    async with ctx.bot.begin_db_read.begin() as db:
        db.add(Alias(alias="shared tune", song_id=120, guild_id=0, owner_id=11))
        db.add(Alias(alias="雪夜曲", song_id=2765, guild_id=33, owner_id=11))
    await ctx.bot.utils.reload_alias_cache()
    for query, guild, expected in [("shared tune", 44, "120"), ("雪夜曲", 33, "2765")]:
        _, view = await lookup(ctx, query, guild=guild)
        assert choices(view)[0] == expected
        view.stop()
    text, view = await lookup(ctx, "雪夜曲", guild=44)
    assert "id:2765" not in text
    view.stop()


async def test_weak_match_requires_choice_and_old_or_foreign_clicks_fail(ctx):
    await add_songs(ctx, [(335, "27050")])
    text, view = await lookup(ctx, "2705")
    assert "`id:335`" in text and "335" in choices(view)
    assert not ctx.message.payloads
    foreign = click(ctx, owner=12)
    assert not await view.interaction_check(foreign)
    assert foreign.response.send_message.await_args.kwargs["ephemeral"]
    assert await view.interaction_check(click(ctx))
    await view.on_timeout()
    assert not await view.interaction_check(click(ctx))
    ctx.net.get_personal_bests_on_song.assert_not_awaited()
    view.stop()


async def test_page_two_opens_selected_duplicate_and_returns_without_scores(ctx):
    ids = {str(key) for key in range(400, 412)}
    title = "雙生曲 @everyone <@123456789012345678> " + "x" * 180
    await add_songs(ctx, [(int(key), title) for key in sorted(ids)])
    text, view = await lookup(ctx, "雙生曲")
    assert len(text) <= 2000
    assert "BASIC, ADVANCED, EXPERT, MASTER, ULTIMA" not in text
    first = choices(view)
    next_page = click(ctx)
    await control(view, "next").callback(next_page)
    changed = next_page.response.edit_message.await_args.kwargs
    page = changed["view"]
    second = choices(page)
    assert set(first).isdisjoint(second)
    assert all(f"`id:{key}`" in changed["content"] for key in second)
    assert len(changed["content"]) <= 2000
    event = click(ctx)
    assert await page.interaction_check(event)
    select = control(page, "select")
    select._values = [second[-1]]
    await select.callback(event)
    opened = ctx.message.payloads[-1]["view"]
    assert [item.id for item in opened.songs] == [int(second[-1])]
    assert opened.state.tab == "overview"
    back = click(ctx)
    assert await opened.interaction_check(back)
    await control(opened, "back").callback(back)
    restored = ctx.message.payloads[-1]["view"]
    assert choices(restored) == second
    seen = set(first + second)
    while not ids <= seen:
        event = click(ctx)
        await control(restored, "next").callback(event)
        restored = event.response.edit_message.await_args.kwargs["view"]
        current = set(choices(restored))
        assert current.isdisjoint(seen) and current <= ids
        seen.update(current)
    ctx.net.get_personal_bests_on_song.assert_not_awaited()
    restored.stop()
