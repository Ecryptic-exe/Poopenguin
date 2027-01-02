"""Private /account result navigation with synthetic NET responses."""

import pytest

from chuni_penguin.services.net_scores import invalidate_net_database
from chuni_penguin.types import (
    Chart,
    ClearLamp,
    ComboLamp,
    Difficulty,
    PersonalBest,
    Song,
)
from chuni_penguin.ui.panel import session_for
from tests import test_net_workflow as workflow
from tests.test_net_workflow import query
from tests.test_panels import interaction

base = workflow.base
player = workflow.player

pytestmark = pytest.mark.asyncio


async def scores(key, *, validate_page):
    assert validate_page
    return [
        PersonalBest(
            song=Song(id=key, title={120: "Alpha", 2765: "Beta"}[key]),
            chart=Chart(difficulty=diff),
            score=1000000 + key + offset,
            clear_lamp=ClearLamp.clear,
            combo_lamp=ComboLamp.none,
        )
        for offset, diff in enumerate((Difficulty.master, Difficulty.expert))
    ]


async def test_sync_invalidates_old_page(player):
    player.net.get_personal_bests_on_song.side_effect = scores
    reply = await query(player, "id:120", "en-US")
    assert "1,000,120" in reply["embeds"][0].description
    view = session_for(player).active_view
    invalidate_net_database(player.bot.database, 11)
    click = interaction(player)
    await view.to_next_page.callback(click)
    payload = click.response.edit_message.await_args.kwargs
    assert payload["embeds"] == []
    player.net.get_personal_bests_on_song.assert_awaited_once()


@pytest.mark.parametrize("change", ["logout", "account", "timeout", "replaced"])
async def test_old_result_cannot_be_reused(player, change, monkeypatch):
    from chuni_penguin.services import net_scores

    player.net.get_personal_bests_on_song.side_effect = scores
    await query(player, "id:120", "en-US")
    view = session_for(player).active_view
    database = player.bot.database
    if change == "timeout":
        monkeypatch.setattr(net_scores, "monotonic", lambda: float("inf"))
    elif change == "replaced":
        invalidate_net_database(database, 11)
        await player.bot.get_cog("V2Players").source_rows(player, "net", song_id=120)
    else:
        saved = await database.cookies.get_by_discord_id(11)
        saved.cookie = "" if change == "logout" else "#LWP-Cookies-2.0 another"
        async with database.read_sessionmaker.begin() as db:
            await db.merge(saved)
    click = interaction(player)
    await view.to_next_page.callback(click)
    payload = click.response.edit_message.await_args.kwargs
    assert payload["embeds"] == [] and payload["content"]
    assert {"account", "input:source_scores"} <= {
        getattr(item, "action", None) for item in view.children
    }
    assert player.net.get_personal_bests_on_song.await_count == (
        2 if change == "replaced" else 1
    )


async def test_only_original_private_card_and_owner_can_page(player):
    from tests.test_net_workflow import press

    player.net.get_personal_bests_on_song.side_effect = scores
    await query(player, "id:120", "en-US")
    view = session_for(player).active_view
    for click in (interaction(player, user_id=22), interaction(player, private=False)):
        await view.to_next_page.callback(click)
        click.response.edit_message.assert_not_awaited()
    invalidate_net_database(player.bot.database, 22)
    click = interaction(player)
    await view.to_next_page.callback(click)
    assert (
        "1,000,121"
        in click.response.edit_message.await_args.kwargs["embeds"][0].description
    )
    player.net.get_personal_bests_on_song.assert_awaited_once()
    reply = await query(player, "id:2765", "en-US")
    assert "1,002,765" in reply["embeds"][0].description
    late = interaction(player)
    await view.show_page(late, 0)
    late.response.edit_message.assert_not_awaited()
    await press(player, "account")
    assert session_for(player).route.section == "account"


async def test_missing_id_and_unplayed_song_are_distinct(player):
    missing = await query(player, "id:121", "en-US")
    assert "Song not found" in missing["embed"].description
    player.net.get_personal_bests_on_song.assert_not_awaited()
    empty = await query(player, "id:120", "en-US")
    assert "No NET score" in empty["embed"].description
    player.net.get_personal_bests_on_song.assert_awaited_once()


async def test_public_parent_is_unchanged_on_private_lookup_and_expiry(player):
    from chuni_penguin.ui.panel import navigate
    from tests.test_panels import Message

    player.net.get_personal_bests_on_song.side_effect = scores
    parent = player.message
    parent.flags.ephemeral = False
    original = list(parent.payloads)
    private = Message()
    private.id = 202
    submit = interaction(player)
    submit.original_response.return_value = private
    await navigate(player, submit, "source_scores", values={"query": "id:120"})
    submit.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
    view = private.payloads[-1]["view"]
    invalidate_net_database(player.bot.database, 11)
    click = interaction(player)
    click.message = private
    click.original_response.return_value = private
    await view.to_next_page.callback(click)
    assert click.response.edit_message.await_args.kwargs["embeds"] == []
    assert (
        parent.payloads == original
        and session_for(player).active_view is original[-1]["view"]
    )
    view.stop()


async def test_same_song_two_owners_and_invalidation_during_read(player, monkeypatch):
    from types import SimpleNamespace

    from chuni_penguin.database import Cookie
    from chuni_penguin.database import Song as LocalSong
    from chuni_penguin.services.net_scores import song_scores

    database = player.bot.database
    player.net.get_personal_bests_on_song.side_effect = scores
    await query(player, "id:120", "en-US")
    view = session_for(player).active_view
    other = SimpleNamespace(bot=player.bot, author=SimpleNamespace(id=22))
    async with database.read_sessionmaker.begin() as db:
        db.add(Cookie(discord_id=22, cookie="#LWP-Cookies-2.0 other"))
        song = await db.get(LocalSong, 120)
        db.expunge(song)
    result = await song_scores(other, song)
    original = database.cookies.get_by_discord_id

    async def invalidate_during_read(uid):
        saved = await original(uid)
        if uid == 11:
            invalidate_net_database(database, uid)
        return saved

    monkeypatch.setattr(database.cookies, "get_by_discord_id", invalidate_during_read)
    click = interaction(player)
    await view.to_next_page.callback(click)
    assert click.response.edit_message.await_args.kwargs["embeds"] == []
    assert await song_scores(other, song) is result
    assert player.net.get_personal_bests_on_song.await_count == 2


async def test_jump_after_title_lookup_does_not_repeat_search(player):
    from unittest.mock import AsyncMock

    player.net.get_personal_bests_on_song.side_effect = scores
    player.find_song = AsyncMock(wraps=player.find_song)
    await query(player, "Alpha", "en-US")
    view = session_for(player).active_view
    click = interaction(player)
    await view.jump_to_page.callback(click)
    modal = click.response.send_modal.await_args.args[0]
    modal.page.component._value = "2"
    invalidate_net_database(player.bot.database, 11)
    submit = interaction(player)
    await modal.on_submit(submit)
    modal.stop()
    assert player.message.payloads[-1]["embeds"] == []
    player.find_song.assert_awaited_once()
    player.net.get_personal_bests_on_song.assert_awaited_once()
