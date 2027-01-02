"""Check NET account controls with synthetic rows in memory."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from chuni_penguin.database import Cookie, PlayerSource
from chuni_penguin.ui.account_state import account_embed, load_account_state
from chuni_penguin.ui.panel import PanelButton, PanelView, session_for

pytestmark = pytest.mark.asyncio
LAST_SUCCESS = "2026-10-15T01:00:00+08:00"
SCORE_ACTIONS = {"run_sync", "b50", "recent", "input:source_scores", "daily"}


@pytest_asyncio.fixture
async def ctx():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            for model in (Cookie, PlayerSource):
                await conn.run_sync(model.__table__.create)
        sessions = async_sessionmaker(engine)
        async with sessions.begin() as db:
            for key in ("chunilib:export", "chunirec:jp2"):
                db.add(
                    PlayerSource(
                        discord_id=11,
                        source=key,
                        payload="old-import",
                        status="synced",
                        synced_at="2027-01-01T00:00:00+00:00",
                    )
                )
            db.add(Cookie(discord_id=12, cookie="#LWP-Cookies-2.0\nother"))
        yield SimpleNamespace(
            bot=SimpleNamespace(begin_db_read=sessions),
            author=SimpleNamespace(id=11),
            command=SimpleNamespace(qualified_name="account"),
            interaction=SimpleNamespace(locale="zh-TW"),
            user_config=SimpleNamespace(privacy_mode=False),
            respond_or_edit=AsyncMock(),
        )
    finally:
        await engine.dispose()


def buttons(view):
    return {
        item.action: item
        for item in view.children
        if isinstance(item, PanelButton) and not item.disabled
    }


@pytest.mark.parametrize("cookie", [None, "malformed"])
async def test_old_imports_or_invalid_login_do_not_unlock_scores(ctx, cookie):
    if cookie is not None:
        async with ctx.bot.begin_db_read.begin() as db:
            db.add(Cookie(discord_id=11, cookie=cookie))
    state = ctx._account_state = await load_account_state(ctx)
    assert [source.key for source in state.sources] == ["net"]
    net = state.source("net")
    assert not net.can_sync and net.last_sync is None
    view = PanelView(ctx)
    actions = buttons(view)
    assert "login" in actions
    assert SCORE_ACTIONS.isdisjoint(actions)
    rendered = str(view.to_components()) + str(account_embed(ctx, net).to_dict())
    for retired in ("chunirec", "chunilib", "kamaitachi", "mixed_scores", "old-import"):
        assert retired not in rendered.lower()


@pytest.mark.parametrize(
    ("status", "notice"), [("failed", "失敗"), ("partial; recent scores read", "部分")]
)
async def test_incomplete_sync_keeps_last_success_and_manual_actions(ctx, status, notice):
    async with ctx.bot.begin_db_read.begin() as db:
        db.add(Cookie(discord_id=11, cookie="#LWP-Cookies-2.0\nsynthetic"))
        db.add(
            PlayerSource(
                discord_id=11, source="net", status=status, synced_at=LAST_SUCCESS
            )
        )
    ctx._account_state = await load_account_state(ctx)
    net = ctx._account_state.source("net")
    assert net.can_sync and net.needs_attention
    assert net.last_sync == LAST_SUCCESS
    embed = account_embed(ctx, net)
    assert notice in embed.description
    assert any(
        "最後成功" in field.name and "1791997200" in field.value
        for field in embed.fields
    )
    assert "synthetic" not in str(embed.to_dict())
    view = PanelView(ctx)
    actions = buttons(view)
    assert SCORE_ACTIONS | {"account_settings"} <= actions.keys()
    assert "login" not in actions
    assert not any(isinstance(item, discord.ui.Select) for item in view.children)


async def test_settings_require_explicit_delete_confirmation(ctx):
    ctx._account_state = await load_account_state(ctx)
    session_for(ctx).move("account_settings")
    actions = buttons(PanelView(ctx))
    assert "privacy" in actions
    assert "delete_account" not in actions
    interaction = SimpleNamespace(
        user=ctx.author,
        locale="zh-TW",
        message=SimpleNamespace(flags=SimpleNamespace(ephemeral=True)),
        response=SimpleNamespace(edit_message=AsyncMock()),
    )
    await actions["confirm:delete_account"].callback(interaction)
    interaction.response.edit_message.assert_awaited_once()
    reply = interaction.response.edit_message.await_args.kwargs
    assert "刪除" in reply["embeds"][0].description
    confirmation = buttons(reply["view"])
    assert confirmation["delete_account"].style == discord.ButtonStyle.danger
    assert "account" in confirmation
