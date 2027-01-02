import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS

import pytest

from chuni_penguin.adapters.chunithm_net import ChunithmNetAdapter
from chuni_penguin.adapters.errors import AuthenticationError, NetworkError
from chuni_penguin.database import Song
from chuni_penguin.services.song_details import MissingScoreSnapshot, SongDetailsData

pytestmark = pytest.mark.asyncio
SONG = Song(id=11, available=True)


class Account:
    def __init__(self):
        self.cookies = {1: "#LWP-Cookies-2.0 fixture1", 2: "#LWP-Cookies-2.0 fixture2"}
        self.calls = []
        self.bot = NS(
            services=NS(database=NS(cookies=NS(get_by_discord_id=self.cookie))),
            chunithm_networks=NS(network=self.network),
        )
        self.gate = asyncio.Event()
        self.gate.set()
        self.entered = asyncio.Event()
        self.wrong = False
        self.diffs = ("EXP", "MAS")

    async def cookie(self, uid):
        return NS(cookie=self.cookies[uid]) if uid in self.cookies else None

    def ctx(self, uid=1):
        return NS(bot=self.bot, author=NS(id=uid))

    @asynccontextmanager
    async def network(self, ctx, uid, **flags):
        assert ctx.author.id == uid

        async def fetch(sid, **options):
            self.calls.append((uid, sid, flags, options))
            score = len(self.calls)
            self.entered.set()
            await self.gate.wait()
            return [
                NS(song=NS(id=sid + self.wrong), chart=NS(difficulty=d), score=score)
                for d in self.diffs
            ]

        yield NS(NAME=ChunithmNetAdapter.NAME, discord_id=uid, get_personal_bests_on_song=fetch)


async def test_logout_on_old_card():
    account = Account()
    card = SongDetailsData(account.ctx())
    await card.scores(SONG, "chunithm_net")
    del account.cookies[1]
    with pytest.raises(AuthenticationError):
        await card.scores(SONG, "chunithm_net")
    assert len(account.calls) == 1


async def test_boundary_owners_and_difficulties(monkeypatch):
    from chuni_penguin.services import net_scores

    now = 0
    monkeypatch.setattr(net_scores, "monotonic", lambda: now)
    a = Account()
    card = SongDetailsData(a.ctx())
    first = await card.scores(SONG)
    assert [r.chart.difficulty for r in first.records] == ["EXP", "MAS"]
    assert first.saved_at is not None
    assert (await net_scores.song_scores(a.ctx(2), SONG)).records[0].score == 2
    now = 10799
    assert (await SongDetailsData(a.ctx()).scores(SONG)).records[0].score == 1
    now = 10800
    assert (await card.scores(SONG)).records[0].score == 3
    assert a.calls == [
        (uid, 11, {"kamaitachi": False, "chunithm_net": True}, {"validate_page": True})
        for uid in (1, 2, 1)
    ]


async def test_wrong_song_retries_then_valid_empty_page():
    a = Account()
    card = SongDetailsData(a.ctx())
    a.wrong = True
    with pytest.raises(NetworkError):
        await card.scores(SONG)
    a.wrong = False
    a.diffs = ()
    assert (await card.scores(SONG)).records == ()
    assert (await card.scores(SONG)).records == ()
    assert len(a.calls) == 2


async def test_relogin_and_sync_on_same_card():
    from chuni_penguin.services.net_scores import (
        invalidate_net_database,
        invalidate_net_scores,
    )

    a = Account()
    card = SongDetailsData(a.ctx())
    assert (await card.scores(SONG)).records[0].score == 1
    a.cookies[1] = "#LWP-Cookies-2.0 replacement"
    assert (await card.scores(SONG)).records[0].score == 2
    invalidate_net_database(a.bot.services.database, 1)
    assert (await card.scores(SONG)).records[0].score == 3
    invalidate_net_scores(a.bot, 1)
    a.diffs = ("EXP",)
    assert [r.chart.difficulty for r in (await card.scores(SONG)).records] == ["EXP"]
    assert len(a.calls) == 4


async def test_late_response_after_sync():
    from chuni_penguin.services.net_scores import invalidate_net_database

    a = Account()
    card = SongDetailsData(a.ctx())
    old = a.gate
    old.clear()
    pending = asyncio.create_task(card.scores(SONG))
    await asyncio.wait_for(a.entered.wait(), 1)
    invalidate_net_database(a.bot.services.database, 1)
    a.gate = asyncio.Event()
    a.gate.set()
    assert (await card.scores(SONG)).records[0].score == 2
    old.set()
    with pytest.raises(AuthenticationError):
        await pending
    assert (await card.scores(SONG)).records[0].score == 2
    assert len(a.calls) == 2


async def test_one_card_closed_does_not_cancel_other_owner_waiter():
    from chuni_penguin.services.net_scores import song_scores

    a = Account()
    a.gate.clear()
    card = SongDetailsData(a.ctx())
    pending = asyncio.create_task(card.scores(SONG))
    await asyncio.wait_for(a.entered.wait(), 1)
    other = asyncio.create_task(song_scores(a.ctx(), SONG))
    await asyncio.sleep(0)
    await card.close()
    with pytest.raises(asyncio.CancelledError):
        await pending
    a.gate.set()
    assert (await other).records[0].score == 1
    assert len(a.calls) == 1


async def test_non_net_never_sends():
    a = Account()
    for network in ("mixed", "default", "kamaitachi", "chunilib:export", "chunirec:jp"):
        with pytest.raises(MissingScoreSnapshot):
            await SongDetailsData(a.ctx()).scores(SONG, network)
    assert not a.calls


async def test_cookie_changed_while_reading_and_last_waiter_cancelled():
    a = Account()
    card = SongDetailsData(a.ctx())
    for cancel in (False, True):
        a.gate.clear()
        a.entered.clear()
        request = asyncio.create_task(card.scores(SONG))
        await asyncio.wait_for(a.entered.wait(), 1)
        if cancel:
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
        else:
            a.cookies[1] = "#LWP-Cookies-2.0 relogin"
            a.gate.set()
            with pytest.raises(AuthenticationError):
                await request
    a.gate.set()
    assert (await card.scores(SONG)).records[0].score == 3


@pytest.mark.parametrize("cookie", ["", "#LWP-Cookies-2.0", "unlinked"])
async def test_no_session_cannot_read_or_send(cookie):
    a = Account()
    a.cookies[1] = cookie
    with pytest.raises(AuthenticationError):
        await SongDetailsData(a.ctx()).scores(SONG)
    assert not a.calls
