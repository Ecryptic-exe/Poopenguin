"""Menu/help navigation uses the clicked message and retires old readers."""

import asyncio
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from discord.ext import commands

from chuni_penguin.config import Config, use_config
from chuni_penguin.context import PenguinContext
from chuni_penguin.ui._base import PenguinView
from chuni_penguin.ui.dismiss import ensure_close
from chuni_penguin.ui.help_manual import HelpManualView, show_help_manual
from chuni_penguin.ui.navigation import (
    HELP_ID,
    main_menu_embed,
    menu_categories,
    open_navigation,
    show_main_menu,
)
from chuni_penguin.ui.panel import session_for, show_panel
from tests.test_panels import Message, assert_rows, interaction
from tests.test_panels import ctx as context_fixture

ctx = context_fixture
MENU_ID = "penguin:navigation:menu"


def control(view, custom_id):
    return next(item for item in view.children if item.custom_id == custom_id)


@pytest.mark.asyncio
async def test_menu_text_shortcut_and_help_stay_on_one_message(ctx):
    command = ctx.bot.get_command("menu")
    assert isinstance(command, commands.Command)
    assert ctx.bot.tree.get_command("menu") is None
    ctx.interaction = None
    ctx.defer = AsyncMock()
    await command.callback(ctx)
    main = session_for(ctx).active_view
    assert "Poop Penguin" in ctx.message.payloads[-1]["embed"].title
    ctx.defer.assert_awaited_once()
    click = interaction(ctx)
    await control(main, HELP_ID).callback(click)
    manual = session_for(ctx).active_view
    assert main.is_finished() and main._panel_inactive
    assert isinstance(manual, HelpManualView)
    assert session_for(ctx).message.id == 101
    assert not any(item.custom_id == MENU_ID for item in manual.children)
    assert ctx.new_private_messages == []
    click.response.defer.assert_awaited_once_with(thinking=False, ephemeral=True)
    click.followup.send.assert_not_awaited()
    click.response.send_message.assert_not_awaited()
    assert_rows(manual)
    assert ctx.message.payloads[-1]["embed"].footer.text == "!help song"
    manual.stop()


@pytest.mark.asyncio
async def test_text_help_finds_the_slash_only_song_command(ctx):
    ctx.interaction = None
    command = ctx.bot.help_command.copy()
    command.context = ctx
    assert ctx.bot.get_command("song") is None
    await command.command_callback(ctx, command="song")
    page = ctx.message.payloads[-1]
    assert page["embed"].title == "/song [query]"
    assert not page.get("view")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name", ["ask", "pick", "rng", "rcg", "b50", "recent", "compare", "dailyupdate"]
)
async def test_quick_results_keep_the_body_without_injecting_controls(ctx, name):
    from chuni_penguin.ui.panel import prepare_response

    ctx.command = ctx.bot.tree.get_command(name)
    assert ctx.command is not None
    body = (
        {} if name in {"ask", "pick", "rng"} else {"embed": discord.Embed(title=name)}
    )
    content, result = prepare_response(ctx, "result", body)
    assert content == "result"
    assert result.get("view") is None
    if name in {"ask", "pick", "rng"}:
        assert "embed" not in result
    else:
        assert result["embed"].title == name


@pytest.mark.asyncio
async def test_completed_login_cannot_clear_account_controls_later(ctx):
    from chuni_penguin.ui.login import LoginFlowView
    from chuni_penguin.ui.panel import PanelMenu, finish_login

    ctx.command = ctx.bot.get_command("login")
    session = session_for(ctx)
    prompt = LoginFlowView(ctx, "123456")
    message = await prompt.start(ephemeral=True)
    assert session.active_view is prompt
    assert not any(isinstance(child, PanelMenu) for child in prompt.children)
    await finish_login(ctx, message, discord.Embed(title="Finished"))
    assert prompt.is_finished() and session.route.section == "account"
    assert session.active_view is not prompt
    before = len(message.payloads)
    await prompt.on_timeout()
    assert len(message.payloads) == before
    session.active_view.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("marked", ["ctx", "view"])
async def test_standalone_song_keeps_only_song_and_private_response(ctx, marked):
    from chuni_penguin.ui.panel import attach_navigation, prepare_response

    ctx.command = ctx.bot.tree.get_command("score")
    ctx._panel_private = True
    view = PenguinView(ctx)
    view.add_item(discord.ui.Button(label="Song"))
    if marked == "ctx":
        ctx._standalone_ui = True
    else:
        view._standalone_ui = True
    attach_navigation(ctx, view)
    _, payload = prepare_response(
        ctx, None, {"embed": discord.Embed(title="Song"), "view": view}
    )
    assert payload["ephemeral"]
    assert [item.label for item in view.children] == ["Song"]
    assert not await view.interaction_check(interaction(ctx, user_id=22))
    view.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language", "tts_section", "auto_note"),
    [
        ("chinese", "多語朗讀", "預設啟用自動辨識"),
        ("english", "Multilingual TTS", "starts with automatic detection"),
    ],
)
async def test_voice_help_explains_playlist_and_tts_controls(
    ctx, monkeypatch, language, tts_section, auto_note
):
    monkeypatch.setattr(
        "chuni_penguin.ui.help_manual.get_manual_language", lambda _ctx: language
    )
    ctx.clean_prefix = "?"
    voice = ctx.bot.get_cog("MediaVoice")
    view = await show_help_manual(ctx, voice.get_commands())
    try:
        index = ctx.message.payloads[-1]["embed"]
        assert tts_section in index.description
        for command in voice.get_commands():
            assert f"`?{command.name}`" in index.description
        assert not re.search(r"\d+\s*/\s*\d+", index.footer.text or "")
        assert [item.custom_id for item in view.children] == ["penguin:dismiss"]

        manual = ctx.bot.help_command.copy()
        manual.context = ctx
        for name in ("play", "add"):
            await manual.command_callback(ctx, command=name)
            page = ctx.message.payloads[-1]["embed"]
            fields = "\n".join(field.value for field in page.fields)
            assert "200" in fields and f"`/{name} <" in fields
        await manual.command_callback(ctx, command="ttslang")
        page = ctx.message.payloads[-1]["embed"]
        lang = "\n".join(field.value for field in page.fields)
        assert auto_note in lang and "`?ttslang auto`" in lang
        assert all(f"`{code}`" in lang for code in ("zh-tw", "zh-hk", "en", "ja", "ko"))
    finally:
        view.stop()


@pytest.mark.asyncio
async def test_help_index_shows_slash_only_commands_and_respects_filtering(ctx):
    ctx.clean_prefix = "/"
    view = await show_help_manual(ctx, [])
    try:
        index = ctx.message.payloads[-1]["embed"]
        assert "`/song`" in index.description and "`/score`" in index.description
        assert (
            "`/song_search`" in index.description
            and "`/rating_chart`" in index.description
        )
        assert (
            "`/menu`" not in index.description and "`/tools`" not in index.description
        )
        assert "`/play`" not in index.description
        assert index.footer.text == "/help song"
        assert [item.custom_id for item in view.children] == ["penguin:dismiss"]
    finally:
        view.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "section", ["account", "account_settings", "chart", "tools", "fun", "border"]
)
async def test_category_panels_have_no_fixed_global_back_button(ctx, section):
    view = await show_panel(ctx, section)
    assert not any(item.custom_id == MENU_ID for item in view.children)
    assert session_for(ctx).route.section == section
    assert ctx.new_private_messages == []
    assert_rows(view)
    view.stop()


@pytest.mark.asyncio
async def test_close_injection_is_idempotent_and_preserves_controls(ctx):
    view = PenguinView(ctx)
    for row in range(4):
        view.add_item(
            discord.ui.Select(options=[discord.SelectOption(label="Existing")], row=row)
        )
    for _ in range(3):
        ensure_close(view, ctx.author.id, ctx=ctx)
    assert not any(item.custom_id == MENU_ID for item in view.children)
    assert len(view.children) == 5
    assert_rows(view)
    view.stop()


@pytest.mark.asyncio
async def test_expiration_removes_controls_and_keeps_the_message(ctx):
    ctx.message.flags.ephemeral = False
    view = await show_main_menu(ctx)
    await view.on_timeout()
    payload = ctx.message.payloads[-1]
    assert payload == {"view": None}
    assert view.is_finished()
    changed = interaction(ctx)
    await control(view, HELP_ID).callback(changed)
    changed.response.send_message.assert_awaited_once()
    assert changed.response.send_message.call_args.kwargs["ephemeral"]
    changed.response.defer.assert_not_awaited()


@pytest.mark.asyncio
async def test_other_user_cannot_open_menu_or_help(ctx):
    main = await show_main_menu(ctx)
    before = len(ctx.message.payloads)
    outsider = interaction(ctx, user_id=22)
    await control(main, HELP_ID).callback(outsider)
    outsider.response.send_message.assert_awaited_once()
    assert outsider.response.send_message.call_args.kwargs["ephemeral"]
    assert len(ctx.message.payloads) == before
    assert not main.is_finished()


@pytest.mark.asyncio
async def test_stopped_old_view_cannot_replace_new_manual(ctx):
    old = await show_main_menu(ctx)
    button = control(old, HELP_ID)
    await button.callback(interaction(ctx))
    current = session_for(ctx).active_view
    before = len(ctx.message.payloads)
    stale = interaction(ctx)
    await button.callback(stale)
    stale.response.send_message.assert_awaited_once()
    assert session_for(ctx).active_view is current
    assert len(ctx.message.payloads) == before


@pytest.mark.asyncio
async def test_private_overlay_return_edits_overlay_and_keeps_public_parent(ctx):
    public = await show_main_menu(ctx)
    ctx.message.flags.ephemeral = False
    overlay = PenguinView(ctx)
    ensure_close(overlay, ctx.author.id, ctx=ctx)
    private_message = Message()
    private_message.id = 202
    changed = interaction(ctx)
    changed.message = private_message
    changed.original_response.return_value = private_message
    changed.edit_original_response.side_effect = private_message.edit
    original_respond = ctx.respond_or_edit

    async def reply(content=None, **kwargs):
        # Mimic the real context's webhook edit for the new private session.
        await private_message.edit(content=content, **kwargs)
        return private_message

    # Only the copied context will use this responder.
    ctx.respond_or_edit = reply
    try:
        await open_navigation(ctx, changed, "help", origin=overlay)
    finally:
        ctx.respond_or_edit = original_respond
    assert not public.is_finished()
    assert session_for(ctx).active_view is public
    assert session_for(ctx).message.id == 101
    assert private_message.payloads[-1]["view"].message.id == 202
    assert overlay.is_finished()
    private_message.payloads[-1]["view"].stop()


@pytest.mark.asyncio
async def test_return_acknowledges_before_cancelling_login_and_stops_reader(ctx):
    view = await show_panel(ctx, "tools")
    changed = interaction(ctx)
    cleaned = asyncio.Event()

    async def wait_login():
        try:
            await asyncio.Event().wait()
        finally:
            assert changed.response.is_done()
            cleaned.set()

    pending = asyncio.create_task(wait_login())
    await asyncio.sleep(0)
    session_for(ctx).pending_login = pending
    await open_navigation(ctx, changed, "help", origin=view)
    assert cleaned.is_set() and pending.cancelled()
    assert view.is_finished() and not session_for(ctx).busy


@pytest.mark.asyncio
@pytest.mark.parametrize("already_done", [False, True])
async def test_real_context_navigation_edits_interaction_response_once(
    ctx, already_done
):
    changed = interaction(ctx)
    changed.response.is_done = lambda: already_done
    original_send = ctx.send = AsyncMock()
    ctx._panel_edit = True
    ctx.interaction = changed
    view = PenguinView(ctx)
    await PenguinContext.respond_or_edit(
        ctx, embed=discord.Embed(title="Menu"), view=view
    )
    if already_done:
        changed.edit_original_response.assert_awaited_once()
        changed.response.edit_message.assert_not_awaited()
    else:
        changed.response.edit_message.assert_awaited_once()
        changed.edit_original_response.assert_not_awaited()
    original_send.assert_not_awaited()
    changed.followup.send.assert_not_awaited()
    view.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["english", "chinese"])
async def test_menu_text_and_controls_use_one_language(ctx, language):
    with use_config(Config.from_mapping({"fun": {"language": language}})):
        view = await show_main_menu(ctx)
        embed = ctx.message.payloads[-1]["embed"]
        text = str(embed.to_dict()) + str(view.to_components())
        if language == "english":
            assert not re.search(r"[\u3400-\u9fff]", text)
            assert "Help" in text and "Song and chart search" in text
        else:
            assert "主選單" in text and "說明" in text
        assert not embed.footer.text
        assert len(embed.description) < 4096
        assert_rows(view)


@pytest.mark.asyncio
async def test_menu_uses_bot_avatar_and_lists_only_loaded_commands(ctx, monkeypatch):
    avatar = SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png")
    monkeypatch.setattr(
        ctx.bot._connection, "user", SimpleNamespace(display_avatar=avatar)
    )
    assert main_menu_embed(ctx).thumbnail.url == avatar.url
    import chuni_penguin.ui.entrypoints as entrypoints

    monkeypatch.setattr(
        entrypoints,
        "panel_command",
        lambda bot, name: object() if name == "border" else None,
    )
    categories = menu_categories(ctx)
    assert len(categories) == 1
    assert categories[0][0] == "tools"
    assert "容錯計算" in categories[0][3]


@pytest.mark.asyncio
async def test_plain_view_helper_enforces_owner_and_runs_original_timeout(ctx):
    ctx.message.flags.ephemeral = False
    view = discord.ui.View()
    view.add_item(discord.ui.UserSelect())
    cleanup = AsyncMock()
    view.on_timeout = cleanup
    view.message = ctx.message
    ensure_close(view, ctx.author.id, ctx=ctx)
    outsider = interaction(ctx, user_id=22)
    assert not await view.interaction_check(outsider)
    outsider.response.send_message.assert_awaited_once()
    await view.on_timeout()
    cleanup.assert_awaited_once()
    assert view.is_finished() and ctx.message.payloads[-1] == {"view": None}


@pytest.mark.asyncio
@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_return_releases_an_untracked_reader_even_when_cleanup_fails(
    ctx, cleanup_fails
):
    view = PenguinView(ctx)
    ensure_close(view, ctx.author.id, ctx=ctx)
    view.close_network = AsyncMock(
        side_effect=RuntimeError("synthetic cleanup error") if cleanup_fails else None
    )
    view.deactivate = AsyncMock()
    session_for(ctx).active_view = None
    await open_navigation(ctx, interaction(ctx), "help", origin=view)
    view.close_network.assert_awaited_once()
    view.deactivate.assert_awaited_once()
    assert view.is_finished() and isinstance(
        session_for(ctx).active_view, HelpManualView
    )
    assert session_for(ctx).active_view is not view
