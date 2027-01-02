"""Real NET detail parsing, with only synthetic HTML and no client session."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from selectolax.lexbor import LexborHTMLParser

from chuni_penguin.adapters.chunithm_net.parser import parse_music_record
from chuni_penguin.adapters.errors import NetworkError
from chuni_penguin.database import Song
from chuni_penguin.services.net_scores import song_scores
from chuni_penguin.types import Difficulty


def page(title, master):
    return LexborHTMLParser(
        f'<div class="play_musicdata_title">{title}</div>'
        '<div class="music_box bg_expert">'
        '<div class="musicdata_score_num"><span class="text_b">987,654</span></div>'
        "</div>"
        f'<div class="music_box bg_master">{master}</div>'
    )


def test_missing_master_score_field_does_not_invent_a_failed_play():
    plays = parse_music_record(page("Title", "<span>NO PLAY</span>"), 120)
    assert [(p.chart.difficulty, p.score) for p in plays] == [
        (Difficulty.expert, 987654)
    ]


def test_explicit_zero_score_is_still_a_record():
    body = '<div class="musicdata_score_num"><span class="text_b">0</span></div>'
    plays = parse_music_record(page("Title", body), 120)
    assert [(p.chart.difficulty, p.score) for p in plays] == [
        (Difficulty.expert, 987654),
        (Difficulty.master, 0),
    ]


@pytest.mark.asyncio
async def test_decoded_wrong_title_does_not_get_cached_as_requested_id():
    from chuni_penguin.adapters.chunithm_net import ChunithmNetAdapter

    # parse_music_record receives the request ID, so an ID-only comparison can
    # approve an unrelated document returned with a successful HTTP status.
    requested = Song(id=120, title="FLOWER", available=True)
    read = AsyncMock(
        side_effect=[
            parse_music_record(page("Flower", ""), 120),
            parse_music_record(page("ＦＬＯＷＥＲ", ""), 120),
        ]
    )
    net = SimpleNamespace(
        NAME=ChunithmNetAdapter.NAME, discord_id=11, get_personal_bests_on_song=read
    )
    cookies = SimpleNamespace(
        get_by_discord_id=AsyncMock(
            return_value=SimpleNamespace(cookie="#LWP-Cookies-2.0 fixture")
        )
    )
    bot = SimpleNamespace(
        services=SimpleNamespace(database=SimpleNamespace(cookies=cookies)),
        chunithm_networks=SimpleNamespace(network=lambda *a, **kw: nullcontext(net)),
    )
    ctx = SimpleNamespace(bot=bot, author=SimpleNamespace(id=11))
    with pytest.raises(NetworkError):
        await song_scores(ctx, requested)
    ok = await song_scores(ctx, requested)
    assert len(ok.records) == 1 and ok.records[0].score == 987654
    assert (await song_scores(ctx, requested)) is ok
    assert read.await_count == 2
