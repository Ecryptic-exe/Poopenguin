"""Lose the NET login between the read and status write without contacting NET."""

import asyncio
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from chuni_penguin.database import Cookie, PersonalBest, PlayerSource
from chuni_penguin.services.native_scores import AccountChanged
from chuni_penguin.services.net_session import record_net_login
from chuni_penguin.services.player_sources import PlayerSourceService
from chuni_penguin.types import Chart, ClearLamp, ComboLamp, Difficulty, Song
from chuni_penguin.types import PersonalBest as NetBest
from tests.test_net_profile import account as profile_account
from tests.test_net_profile import env as profile_env
from tests.test_net_sync import Client
from tests.test_phase1 import database as fixture_database

database = fixture_database
account = profile_account
env = profile_env


@pytest.mark.asyncio
@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("replacement", ["same", "different"])
async def test_replaced_sync_never_updates_profile_timestamp_or_scores(
    database, staged, replacement
):
    owner = 11
    before = "2026-11-01T09:11:22+08:00"
    jar = "#LWP-Cookies-2.0 old"
    await database.writer.add(Cookie(discord_id=owner, cookie=jar))
    await database.writer.add(
        PlayerSource(discord_id=owner, source="net", status="failed", synced_at=before)
    )
    record_net_login(database, owner, jar, None)
    service = PlayerSourceService(database)
    client = Client(database, owner)
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def bests(*, validate_pages):
        assert validate_pages
        results = [object()]
        if staged:
            results = await client._process_records(
                [
                    NetBest(
                        song=Song(id=900000001, title="Offline fixture"),
                        chart=Chart(difficulty=Difficulty.master),
                        score=978123,
                        clear_lamp=ClearLamp.clear,
                        combo_lamp=ComboLamp.none,
                    )
                ]
            )
        entered.set()
        await proceed.wait()
        return results

    client.get_all_personal_bests = bests
    task = asyncio.create_task(service.sync_native(owner, "net", nullcontext(client)))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        new = jar if replacement == "same" else jar + "-new"
        await database.writer.merge(Cookie(discord_id=owner, cookie=new))
        record_net_login(database, owner, new, None)
    finally:
        proceed.set()
        (outcome,) = await asyncio.gather(task, return_exceptions=True)

    row = await service.get(owner, "net")
    async with database.read_sessionmaker() as db:
        value = await db.scalar(select(PersonalBest.score))
    assert (row.status, row.synced_at, value) == ("failed", before, None), (
        row.status,
        row.synced_at,
        value,
    )
    assert isinstance(outcome, AccountChanged), outcome


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "locale, expected", [("zh-TW", "確認帳號"), ("en-US", "Check /account")]
)
async def test_sync_surfaces_replacement_in_both_player_paths(
    database, locale, expected
):
    from types import SimpleNamespace

    from chuni_penguin.cogs.chunithm.score_sync import ScoreSyncCog
    from chuni_penguin.cogs.v2_players import PlayersCog
    from chuni_penguin.services.player_sources import SourceError

    services = SimpleNamespace(
        database=database,
        accounts=SimpleNamespace(network=lambda *a, **kw: nullcontext(None)),
    )
    bot = SimpleNamespace(services=services)
    ctx = SimpleNamespace(
        author=SimpleNamespace(id=11),
        interaction=SimpleNamespace(locale=locale),
        defer=AsyncMock(),
        respond_or_edit=AsyncMock(),
    )
    sync = ScoreSyncCog(bot)
    sync.sources.sync_native = AsyncMock(side_effect=AccountChanged)
    await sync._sync_impl(ctx)
    ctx.defer.assert_awaited_once_with(ephemeral=True)
    text = ctx.respond_or_edit.await_args.args[0]
    assert expected in text and "/account" in text and "/login" not in text
    player = PlayersCog.__new__(PlayersCog)
    player.bot = bot
    player.sources = sync.sources
    with pytest.raises(SourceError) as caught:
        await player.sync_native(ctx, "net")
    assert str(caught.value) == text


@pytest.mark.asyncio
@pytest.mark.parametrize("expired", [False, True])
async def test_changed_account_does_not_inherit_daily_report_or_expiry(
    tmp_path, monkeypatch, expired
):
    from chuni_penguin.adapters.errors import AuthenticationError
    from tests.test_dailyupdate import context, make_cog, snapshot

    cog, cookies = make_cog(tmp_path)
    ctx = context()
    user = ctx.author.id
    cookies[user] = "#LWP-Cookies-2.0 first"

    async def replace(*args):
        cookies[user] = "#LWP-Cookies-2.0 second"
        record_net_login(cog.accounts.database, user, cookies[user], None)
        if expired:
            message = "Old account expired"
            raise AuthenticationError(message)
        return snapshot()

    monkeypatch.setattr(
        "chuni_penguin.cogs.chunithm.dailyupdate.fetch_snapshot", replace
    )
    await cog.dailyupdate.callback(cog, ctx)
    assert not (tmp_path / f"{user}.json").exists()
    assert not cog.store.session_expired(user, cookies[user])
    assert "/account" in ctx.respond_or_edit.await_args.args[0]


@pytest.mark.asyncio
async def test_daily_owner_lock_covers_only_final_publication(tmp_path, monkeypatch):
    from collections import defaultdict

    from tests.test_dailyupdate import context, make_cog, snapshot

    cog, _ = make_cog(tmp_path)
    ctx = context()
    locks = cog.accounts.user_locks = defaultdict(asyncio.Lock)
    lock = locks[ctx.author.id]
    save = cog.store.save
    held = []

    async def fetch(*args):
        assert not lock.locked()
        return snapshot()

    def record(*args):
        held.append((lock.locked(), locks[22].locked()))
        return save(*args)

    monkeypatch.setattr("chuni_penguin.cogs.chunithm.dailyupdate.fetch_snapshot", fetch)
    monkeypatch.setattr(cog.store, "save", record)
    await cog._capture(ctx.author.id, ctx)
    assert held == [(True, False)]
    assert not lock.locked()


# A completed explicit login may refer to a different NET card even if its
# display name, returned cookie text or set of played charts looks similar.
@pytest.fixture
def daily_login(env, tmp_path, monkeypatch):
    from chuni_penguin.cogs.chunithm.dailyupdate import DailyUpdateCog
    from chuni_penguin.services.dailyupdate import SnapshotStore
    from tests.test_dailyupdate import NOW

    env.networks.database = env.db
    cog = DailyUpdateCog(env.ctx.bot)
    cog.store = SnapshotStore(tmp_path)
    env.ctx.bot.get_cog = {"DailyUpdate": cog}.get
    monkeypatch.setattr("chuni_penguin.services.dailyupdate.current_time", lambda: NOW)
    return cog


@pytest.mark.asyncio
@pytest.mark.parametrize("restart", [False, True])
async def test_verified_login_lifts_old_expiry_with_identical_cookie(
    daily_login, env, monkeypatch, restart
):
    from chuni_penguin.services.net_session import clear_net_session
    from tests.test_dailyupdate import snapshot
    from tests.test_net_profile import JAR, sign_in

    daily_login.store.mark_session_expired(11, JAR)
    await sign_in(env)
    if restart:
        clear_net_session(env.db, 11)
    fetch = AsyncMock(return_value=snapshot())
    monkeypatch.setattr("chuni_penguin.cogs.chunithm.dailyupdate.fetch_snapshot", fetch)
    saved, is_new = await daily_login._capture(11, env.ctx)
    assert is_new and saved.baseline == snapshot()
    fetch.assert_awaited_once()
    assert not daily_login.store.session_expired(11, JAR)


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["fewer", "same", "after_sync", "after_restart"])
async def test_new_login_separates_same_day_even_for_same_display_name(
    daily_login, env, monkeypatch, variant, tmp_path
):
    import msgspec

    from chuni_penguin.services.dailyupdate import History
    from chuni_penguin.services.net_session import clear_net_session
    from tests.test_dailyupdate import snapshot
    from tests.test_net_profile import sign_in, sync

    old = snapshot()
    prior = daily_login.store.save(11, History(), old)
    await sign_in(env)
    if variant == "after_sync":
        await sync(env)
    if variant == "after_restart":
        clear_net_session(env.db, 11)
    first = snapshot(hour=12, score=955555)
    later = snapshot(hour=14, score=966666)
    if variant == "fewer":
        first = msgspec.structs.replace(first, charts={"1:MAS": first.charts["1:MAS"]})
        later = msgspec.structs.replace(later, charts={"1:MAS": later.charts["1:MAS"]})
    fetch = AsyncMock(side_effect=[first, later])
    monkeypatch.setattr("chuni_penguin.cogs.chunithm.dailyupdate.fetch_snapshot", fetch)
    start, is_new = await daily_login._capture(11, env.ctx)
    assert is_new and start.baseline == first and start.latest == first
    next_pair, is_new = await daily_login._capture(11, env.ctx)
    assert not is_new and next_pair.baseline == first and next_pair.latest == later
    history = daily_login.store.load(11)
    assert history.previous_logins == [prior]
    assert history.schema_version == 3
    expired = daily_login.store.load(11, now=later.captured_at + timedelta(days=31))
    assert not expired.previous_logins and not expired.windows
    assert history.windows["2026-10-28"] == next_pair
    assert b"#LWP-Cookies" not in (tmp_path / "11.json").read_bytes()
