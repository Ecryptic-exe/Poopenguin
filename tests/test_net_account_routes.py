"""Exercise the actual account controls without a Discord client or NET."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from chuni_penguin.adapters.errors import AuthenticationError
from chuni_penguin.ui import account_state, panel

pytestmark = pytest.mark.asyncio


def click(ctx):
    return NS(
        user=ctx.author,
        message=ctx.response,
        response=NS(
            is_done=lambda: False,
            defer=AsyncMock(),
            send_modal=AsyncMock(),
            send_message=AsyncMock(),
        ),
        original_response=AsyncMock(return_value=ctx.response),
    )


def button(view, action):
    return next(i for i in view.children if getattr(i, "action", None) == action)


@pytest.fixture
def ctx(monkeypatch):
    net = NS(
        can_sync=True,
        primary_action="run_sync",
        primary_label="Sync",
        linked=True,
        status="OK",
        display_name="NET",
        needs_attention=False,
        notice=None,
        last_sync=None,
    )
    state = NS(source=lambda key: net if key == "net" else None)
    monkeypatch.setattr(
        account_state, "load_account_state", AsyncMock(return_value=state)
    )
    players = NS(matching_rows=AsyncMock(), sync_native=AsyncMock(return_value="Done"))
    bot = NS(
        get_cog=lambda name: players,
        get_command=lambda name: NS(qualified_name=name, name=name, checks=[]),
        services=NS(
            users=NS(fetch_user_config=AsyncMock(return_value=NS(privacy_mode=False))),
            permissions=NS(check=AsyncMock(return_value=True)),
        ),
    )
    message = NS(id=100, flags=NS(ephemeral=True))
    return NS(
        bot=bot,
        author=NS(id=11, display_name="Fixture"),
        response=message,
        command=bot.get_command("account"),
        interaction=NS(locale="zh-TW"),
        respond_or_edit=AsyncMock(return_value=message),
        players=players,
        net=net,
    )


async def query(ctx, view, value):
    interaction = click(ctx)
    await button(view, "input:source_scores").callback(interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert not modal.inputs["query"].default
    modal.inputs["query"]._value = value
    await modal.on_submit(click(ctx))
    return ctx.respond_or_edit.await_args.kwargs


async def test_two_manual_queries_empty_and_return(ctx):
    ctx.players.matching_rows.side_effect = [
        [dict(diff="MAS", score=1000000, title="120")],
        [dict(diff="EXP", score=900000, title="2765")],
        [],
    ]
    view = await panel.show_account(ctx)
    for song in ("120", "2765"):
        reply = await query(ctx, view, song)
        assert reply["ephemeral"] and reply["embeds"][0].title == song
        view = reply["view"]
    reply = await query(ctx, view, "unknown")
    assert "NET" in reply["embed"].description
    button(reply["view"], "input:source_scores")
    await button(reply["view"], "account").callback(click(ctx))
    assert panel.session_for(ctx).route == panel.PanelRoute("account")
    assert [c.args[1:] for c in ctx.players.matching_rows.await_args_list] == [
        ("120", "net"),
        ("2765", "net"),
        ("unknown", "net"),
    ]


async def test_expired_login_and_retired_controls(ctx):
    view = await panel.show_account(ctx)
    ctx.net.can_sync = False
    ctx.net.primary_action = "login"
    reply = await query(ctx, view, "120")
    button(reply["view"], "login")
    ctx.players.matching_rows.assert_not_awaited()
    for action in ("mixed_scores", "link_source", "import", "confirm:unlink"):
        event = click(ctx)
        await panel.navigate(ctx, event, action)
        assert event.response.send_message.await_args.kwargs["ephemeral"]
        event.response.send_modal.assert_not_awaited()


async def test_remote_expiry(ctx):
    ctx.players.matching_rows.side_effect = AuthenticationError("sensitive")
    reply = await query(ctx, await panel.show_account(ctx), "120")
    assert "/login" in reply["embed"].description
    assert "sensitive" not in reply["embed"].description


async def test_daily_is_private_and_keeps_account(ctx, monkeypatch):
    invoke = AsyncMock()
    monkeypatch.setattr(panel, "invoke_existing", invoke)
    view = await panel.show_account(ctx)
    event = click(ctx)
    await button(view, "daily").callback(event)
    event.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
    assert invoke.await_args.args[1] == "dailyupdate"
    assert panel.session_for(ctx).active_view is view and not view.is_finished()
    ctx.players.matching_rows.assert_not_awaited()


async def test_sync_double_click(ctx):
    started, finish = asyncio.Event(), asyncio.Event()

    async def sync(updated, source):
        assert source == "net" and updated._panel_private
        started.set()
        await finish.wait()
        return "Done"

    ctx.players.sync_native.side_effect = sync
    view = await panel.show_account(ctx)
    control = button(view, "run_sync")
    first = asyncio.create_task(control.callback(click(ctx)))
    try:
        await asyncio.wait_for(started.wait(), 2)
        event = click(ctx)
        await control.callback(event)
        assert event.response.send_message.await_args.kwargs["ephemeral"]
    finally:
        finish.set()
        await first
    ctx.players.sync_native.assert_awaited_once()
    assert panel.session_for(ctx).route.section == "account"

    stale = click(ctx)
    await control.callback(stale)
    assert stale.response.send_message.await_args.kwargs["ephemeral"]
    ctx.players.sync_native.assert_awaited_once()


async def test_return_from_success_rejects_old_modal(ctx):
    ctx.players.matching_rows.return_value = [
        dict(diff="MAS", score=999999, title="120")
    ]
    reply = await query(ctx, await panel.show_account(ctx), "120")
    event = click(ctx)
    await button(reply["view"], "input:source_scores").callback(event)
    modal = event.response.send_modal.await_args.args[0]
    await button(reply["view"], "account").callback(click(ctx))
    modal.inputs["query"]._value = "2765"
    stale = click(ctx)
    await modal.on_submit(stale)
    assert stale.response.send_message.await_args.kwargs["ephemeral"]
    ctx.players.matching_rows.assert_awaited_once()
    assert panel.session_for(ctx).route.query == ""


@pytest.mark.parametrize("action", ["b50", "recent"])
async def test_native_records(ctx, action):
    render = AsyncMock()
    ctx.players.best = NS(_best50_inner=render)
    ctx.players.recent_native = NS(_recent_inner=render)
    view = await panel.show_account(ctx)
    await button(view, action).callback(click(ctx))
    assert render.await_args.kwargs == {"kamaitachi": False, "chunithm_net": True}
    assert render.await_args.args[0]._panel_private


async def test_tool_options_still_available(ctx):
    panel.session_for(ctx).move("tools")
    view = panel.PanelView(ctx)
    menu = next(i for i in view.children if isinstance(i, panel.PanelMenu))
    assert [o.value for o in menu.options] == [
        "calculate",
        "const",
        "rating",
        "border",
        "anmitsu",
    ]


async def test_obsolete_namespace_never_dispatches_net(ctx):
    ctx.interaction.namespace = NS(source="chunirec:jp2")
    event = click(ctx)
    await panel.navigate(ctx, event, "run_sync")
    assert event.response.send_message.await_args.kwargs["ephemeral"]
    ctx.players.sync_native.assert_not_awaited()


async def test_daily_command_uses_existing_checks(ctx):
    from discord.ext import commands

    calls = []

    @commands.hybrid_command(name="dailyupdate")
    async def dailyupdate(context, date: str | None = None):
        calls.append((context.author.id, date, context._panel_private))

    ctx.bot.get_command = lambda name: dailyupdate if name == "dailyupdate" else None
    ctx.bot.can_run = AsyncMock(return_value=True)
    ctx.bot._before_invoke = ctx.bot._after_invoke = None
    view = await panel.show_account(ctx)
    await button(view, "daily").callback(click(ctx))
    assert calls == [(11, None, True)]
    assert not view.is_finished()


async def test_other_card_sync_blocks_queries(ctx):
    from chuni_penguin.services.net_sync import sync_slot

    ctx.bot.services.database = NS()
    view = await panel.show_account(ctx)
    with sync_slot(ctx.bot.services.database, ctx.author.id):
        reply = await query(ctx, view, "120")
        assert "同步中" in reply["embed"].description
        ctx.players.matching_rows.assert_not_awaited()
    ctx.players.matching_rows.return_value = []
    await query(ctx, reply["view"], "120")
    ctx.players.matching_rows.assert_awaited_once()


@pytest.mark.parametrize(
    ("failure", "hint"), [(TimeoutError("hidden"), "逾時"), ("maintenance", "維護")]
)
async def test_sync_failure_explains_recovery_without_echoing_provider(
    ctx, failure, hint
):
    from chuni_penguin.adapters.errors import MaintenanceError

    ctx.players.sync_native.side_effect = (
        MaintenanceError() if failure == "maintenance" else failure
    )
    view = await panel.show_account(ctx)
    await button(view, "run_sync").callback(click(ctx))
    reply = ctx.respond_or_edit.await_args.kwargs
    assert (
        hint in reply["embed"].description
        and "hidden" not in reply["embed"].description
    )
    button(reply["view"], "run_sync")
    assert panel.session_for(ctx).route.section == "account"
