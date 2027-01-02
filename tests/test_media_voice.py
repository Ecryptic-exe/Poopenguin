import asyncio
from collections import defaultdict
from struct import pack, unpack_from
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import aiohttp
import discord
import pytest
from discord.ext import commands
from discord.ui.view import ViewStore

from chuni_penguin.cogs import media_voice
from chuni_penguin.cogs.media_voice import audio, youtube
from chuni_penguin.cogs.media_voice import session as playback
from chuni_penguin.cogs.media_voice.audio import FRAME_BYTES, PCMInput, VoiceMix
from chuni_penguin.cogs.media_voice.session import (
    PlaybackMode,
    QueueEntry,
    VoiceSession,
)
from chuni_penguin.cogs.media_voice.views import (
    ControlView,
    SearchResults,
    TrackForm,
    queue_embed,
)
from chuni_penguin.cogs.media_voice.youtube import (
    Playlist,
    PlaylistLink,
    Stream,
    Track,
    parse_youtube_link,
)
from chuni_penguin.cogs.poopenguin import config as preferences


@pytest.fixture
def languages(monkeypatch):
    settings = {"language": {"42": "chinese", "43": "english"}}
    monkeypatch.setattr(preferences, "load_settings", lambda: settings)
    return settings["language"]


def channel_for(guild_id):
    return SimpleNamespace(guild=SimpleNamespace(id=guild_id), id=123, mention="<#123>")


@pytest.mark.asyncio
async def test_mode_button_and_command_follow_guild_language(languages):
    cog = Mock()
    changed = Mock()
    session = VoiceSession(Mock(), channel_for(42), "ffmpeg", changed)
    other = VoiceSession(Mock(), channel_for(43), "ffmpeg", Mock())
    panel = ControlView(cog, session)
    interaction = SimpleNamespace(response=SimpleNamespace(defer=AsyncMock()))
    assert "順序播放" not in panel.render().footer.text
    assert panel.mode.label == "順序播放"
    for mode, label in (
        (PlaybackMode.ONE, "單曲重複"),
        (PlaybackMode.SHUFFLE, "隨機播放"),
        (PlaybackMode.OFF, "順序播放"),
    ):
        await panel.mode.callback(interaction)
        assert session.mode is mode
        assert label not in panel.render().footer.text
        assert panel.mode.label == queue_embed(session).footer.text == label
        assert other.mode is PlaybackMode.OFF
    assert changed.call_count == interaction.response.defer.await_count == 3
    cog.component_member.assert_called_with(interaction, "playmode")
    cog.require_session.assert_called_with(
        cog.component_member.return_value, expected=session
    )
    languages["42"] = "english"
    cog.require_session.return_value = session
    ctx = SimpleNamespace(author=Mock(), send=AsyncMock())
    await media_voice.MediaVoice.playmode.callback(cog, ctx)
    ctx.send.assert_awaited_once_with("Playback mode is now Repeat one.")
    assert panel.render().description == "Nothing is playing."
    assert panel.mode.label == "Repeat one"
    assert queue_embed(session).title == "Queue · 0"
    with pytest.raises(commands.CommandError, match="No track to skip"):
        session.skip()
    target = media_voice.PlaybackTarget(session.channel, session)
    assert TrackForm(cog, target, "search").title == "Search YouTube"
    track = Track("abcdefghijk", "原曲 {title}", 10, "channel")
    results = SearchResults(cog, target, [track], 19, "play")
    assert results.select.placeholder == "Choose a video to play"
    assert results.select.options[0].label == track.title

    # The shared controls stay in the server language when a listener checks progress.
    listener = SimpleNamespace(
        locale=discord.Locale.taiwan_chinese,
        response=SimpleNamespace(send_message=AsyncMock()),
    )
    await panel.queue.callback(listener)
    sent = listener.response.send_message.await_args.kwargs
    assert sent["ephemeral"] and sent["embed"].title == "播放清單 · 0"
    await panel.now.callback(listener)
    now = listener.response.send_message.await_args
    assert now.kwargs["ephemeral"] and now.args[0] == "目前沒有播放中的歌曲。"
    assert panel.render().description == "Nothing is playing."

    panel.message = SimpleNamespace(edit=AsyncMock())
    panel.stop()
    await panel.on_timeout()
    await panel._refresh_task
    expired = panel.message.edit.await_args.kwargs
    assert expired["view"] is None
    assert expired["embed"].description == "Nothing is playing."


@pytest.mark.asyncio
async def test_repeat_only_on_success_and_manual_skip_advances(monkeypatch, languages):
    session = VoiceSession(Mock(), channel_for(42), "ffmpeg", Mock())
    first, second = (QueueEntry(Track(name, name, 10, ""), None) for name in "ab")
    stream = Stream(first.track, "https://example.test/audio", "", direct=False)
    repeating = asyncio.Event()

    async def play_track(track, source):
        if track is second.track:
            raise OSError
        if source is stream:
            repeating.set()
            await asyncio.Event().wait()
        return stream

    play = AsyncMock(side_effect=play_track)
    monkeypatch.setattr(session, "_stream_music", play)
    try:
        session.cycle_mode()
        session.add(first)
        session.add(second)
        await asyncio.wait_for(repeating.wait(), 1)
        assert session.current is first
        assert list(session.queue) == [second]
        assert not session.history
        session.skip()
        assert session.current is second
        assert list(session.history) == [first]
        await session._music_task
        assert session.current is None
        assert play.await_count == 3
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_shuffle_draws_once_and_off_preserves_remaining_order(
    monkeypatch, languages
):
    session = VoiceSession(Mock(), channel_for(42), "ffmpeg", Mock())
    monkeypatch.setattr(session, "_play", lambda *_: asyncio.Event().wait())
    monkeypatch.setattr(playback.random, "randrange", lambda count: count - 1)
    entries = [QueueEntry(Track(name, name, 10, ""), None) for name in "abcb"]
    try:
        for entry in entries:
            session.add(entry)
        session.cycle_mode()
        session.cycle_mode()
        assert session.current is entries[0]
        session.skip()
        assert session.current is entries[3]
        session.cycle_mode()
        session.skip()
        assert session.current is entries[1]
        session.skip()
        assert session.current is entries[2]
        session.skip()
        assert session.current is None
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_shuffle_buttons_go_back_in_history_and_draw_from_pending(
    monkeypatch, languages
):
    session = VoiceSession(Mock(), channel_for(42), "ffmpeg", Mock())
    monkeypatch.setattr(session, "_play", lambda *_: asyncio.Event().wait())
    draw = Mock(side_effect=[2, 1, 1])
    monkeypatch.setattr(playback.random, "randrange", draw)
    entries = [QueueEntry(Track(name, name, 120, ""), None) for name in "abcd"]
    panel = ControlView(Mock(), session)
    interaction = SimpleNamespace(response=SimpleNamespace(defer=AsyncMock()))
    try:
        session.cycle_mode()
        session.cycle_mode()
        session.add_many(entries)
        assert session.current is entries[2]
        await panel.skip.callback(interaction)
        assert session.current is entries[1]
        await panel.previous.callback(interaction)
        assert session.current is entries[2]
        assert draw.call_count == 2
        await panel.skip.callback(interaction)
        assert session.current is entries[3]
        assert list(session.queue) == [entries[0]]
        assert [call.args for call in draw.call_args_list] == [(4,), (3,), (2,)]
    finally:
        panel.stop()
        await session.close()


@pytest.mark.asyncio
async def test_music_and_speech_mix_and_only_music_pauses():
    mix = VoiceMix()
    mix.music = music = PCMInput()
    mix.speech = speech = PCMInput()
    music_frame = pack("<h", 4000) * (FRAME_BYTES // 2)
    speech_frame = pack("<h", 8000) * (FRAME_BYTES // 2)
    await music.put(music_frame)
    await music.put(music_frame)
    await speech.put(speech_frame)
    await speech.put(speech_frame)

    assert unpack_from("<h", mix.read())[0] == 6600
    assert music.frames_played == speech.frames_played == 1
    mix.music_paused = True
    assert unpack_from("<h", mix.read())[0] == 5200
    assert music.frames_played == 1
    assert speech.frames_played == 2
    mix.music_paused = False
    assert unpack_from("<h", mix.read())[0] == 1400
    assert music.frames_played == 2


@pytest.mark.asyncio
async def test_prebuffer_refills_without_repeating_or_delaying_speech():
    ready = Mock()
    music = PCMInput(capacity=4, prebuffer=3, on_ready=ready)
    mix = VoiceMix()
    mix.music = music
    mix.speech = speech = PCMInput()
    frame = pack("<h", 4000) * (FRAME_BYTES // 2)
    await music.put(frame)
    await speech.put(frame)
    ready.assert_not_called()
    assert unpack_from("<h", mix.read())[0] == 2600
    assert music.frames_played == 0
    await music.put(frame)
    await music.put(frame)
    ready.assert_called_once_with(music)
    for _ in range(3):
        assert unpack_from("<h", mix.read())[0] == 1400
    assert mix.read() == bytes(FRAME_BYTES)
    await music.put(frame)
    assert mix.read() == bytes(FRAME_BYTES)
    drain = asyncio.create_task(music.drain())
    await asyncio.sleep(0)
    assert unpack_from("<h", mix.read())[0] == 1400
    assert mix.read() == bytes(FRAME_BYTES)
    await asyncio.wait_for(drain, 1)
    assert music.frames_played == music.frames_written == 4
    ready.assert_called_once()


@pytest.mark.asyncio
async def test_underrun_reports_once_and_waits_for_larger_refill():
    underrun = Mock()
    pcm = PCMInput(capacity=6, prebuffer=2, refill=4, on_underrun=underrun)
    await pcm.put(b"a")
    assert pcm.read() is None
    await pcm.put(b"b")
    assert [pcm.read(), pcm.read()] == [b"a", b"b"]
    assert pcm.read() is None
    for frame in (b"c", b"d", b"e"):
        await pcm.put(frame)
        assert pcm.read() is None
    await asyncio.sleep(0)
    underrun.assert_called_once_with(2)
    await pcm.put(b"f")
    assert [pcm.read() for _ in range(4)] == [b"c", b"d", b"e", b"f"]
    assert pcm.read() is None
    await pcm.put(b"g")
    drain = asyncio.create_task(pcm.drain())
    await asyncio.sleep(0)
    assert pcm.read() == b"g"
    assert pcm.read() is None
    await asyncio.wait_for(drain, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, TimeoutError, OSError])
async def test_resume_after_truncation_preserves_queued_audio(monkeypatch, failure):
    track = Track("abcdefghijk", "long", 10, "channel")
    first = Stream(track, "https://example.test/old", "", direct=False)
    second = Stream(track, "https://example.test/new", "", direct=False)
    resolve = AsyncMock(return_value=second)
    monkeypatch.setattr(playback, "resolve_stream", resolve)
    voice = Mock()
    session = VoiceSession(voice, Mock(), "ffmpeg", Mock())
    buffered = asyncio.Event()

    async def decode(pcm, ffmpeg, url, *, input_options, read_timeout):
        assert read_timeout == 10
        if url == first.url:
            for index in range(251):
                await pcm.put(pack("<H", index))
            assert pcm.frames_played == 0
            if failure:
                raise failure
            return
        assert url == second.url
        assert input_options[-2:] == ("-ss", "5.020")
        for index in range(251, 500):
            await pcm.put(pack("<H", index))
        buffered.set()

    monkeypatch.setattr(playback, "decode_pcm", decode)
    entry = playback.QueueEntry(track, None)
    try:
        session.add(entry, first)
        await asyncio.wait_for(buffered.wait(), 4)
        resolve.assert_awaited_once_with(track.video_id)
        voice.play.assert_called_once()
        pcm = session.mix.music
        assert [pcm.read() for _ in range(500)] == [pack("<H", i) for i in range(500)]
        assert pcm.read() is None
        await asyncio.wait_for(session._music_task, 1)
        assert list(session.history) == [entry]
        assert session.current is None
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_long_recording_survives_stall_at_minute_17(monkeypatch):
    # Accelerated 20 ms ticks. Hold the decoder for 40 seconds of playback
    # while a replacement URL is resolved. Never send audio to Discord.
    track = Track("abcdefghijk", "long", 1200, "channel")
    first = Stream(track, "https://example.test/old", "", direct=False)
    second = Stream(track, "https://example.test/new", "", direct=False)
    session = VoiceSession(Mock(), channel_for(42), "ffmpeg", Mock())
    interrupted = asyncio.Event()
    refresh = asyncio.Event()
    stop = 17 * 60 * 50
    total = track.duration * 50

    async def resolve(video_id):
        interrupted.set()
        await refresh.wait()
        return second

    async def decode(pcm, ffmpeg, url, *, input_options, **kwargs):
        if url == first.url:
            for i in range(stop):
                await pcm.put(pack("<I", i))
            raise TimeoutError
        assert input_options[-2:] == ("-ss", "1020.000")
        for i in range(stop, total):
            await pcm.put(pack("<I", i))

    monkeypatch.setattr(playback, "resolve_stream", resolve)
    monkeypatch.setattr(playback, "decode_pcm", decode)
    tick = asyncio.sleep
    monkeypatch.setattr(playback.asyncio, "sleep", AsyncMock())
    try:
        session.add(QueueEntry(track, None), first)
        await tick(0)
        pcm = session.mix.music
        expected = 0
        while not interrupted.is_set():
            for _ in range(50):
                assert pcm.read() == pack("<I", expected)
                expected += 1
            await tick(0)
            await tick(0)
        for _ in range(40 * 50):
            assert pcm.read() == pack("<I", expected)
            expected += 1
        refresh.set()
        while expected < total:
            await tick(0)
            await tick(0)
            for _ in range(min(50, total - expected)):
                assert pcm.read() == pack("<I", expected)
                expected += 1
        assert pcm.read() is None
        await asyncio.wait_for(session._music_task, 1)
        session.voice.play.assert_called_once()
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_skip_cancels_pending_recovery(monkeypatch):
    track = Track("abcdefghijk", "long", 6000, "channel")
    resolve = AsyncMock()
    monkeypatch.setattr(playback, "resolve_stream", resolve)
    session = VoiceSession(Mock(), Mock(), "ffmpeg", Mock())
    failed = asyncio.Event()

    async def fail(*args, **kwargs):
        failed.set()
        raise TimeoutError

    monkeypatch.setattr(playback, "decode_pcm", fail)
    session.add(
        playback.QueueEntry(track, None),
        Stream(track, "https://example.test", "", direct=False),
    )
    await asyncio.wait_for(failed.wait(), 1)
    session.skip()
    await session.close()
    resolve.assert_not_awaited()
    assert not session._tasks


@pytest.mark.asyncio
async def test_range_options_are_only_for_supported_direct_recordings(monkeypatch):
    track = Track("abcdefghijk", "long", 8800, "channel")
    stream = Stream(track, "https://example.test/music", "")
    help_result = SimpleNamespace(stdout=b"-request_size <int64>")
    probe = Mock(return_value=help_result)
    monkeypatch.setattr(youtube.subprocess, "run", probe)
    try:
        options = await stream.playback_options("ffmpeg-modern", 227760)
        assert options[options.index("-request_size") + 1] == "1048576"
        assert options[-2:] == ("-ss", "4555.200")
        assert "-reconnect" in options and "-reconnect_at_eof" not in options
        help_result.stdout = b""
        older = await stream.playback_options("ffmpeg-old", 0)
        assert "-request_size" not in older and "-ss" not in older
        live = Stream(track, stream.url, "", live=True)
        assert await live.playback_options("ffmpeg-modern", 500) == live.input_options
    finally:
        youtube._range_options.cache_clear()


@pytest.mark.asyncio
async def test_repeated_stream_failures_are_bounded(monkeypatch):
    track = Track("abcdefghijk", "bad", 120, "channel")
    stream = Stream(track, "https://example.test/bad", "", direct=False)
    fail = AsyncMock(side_effect=OSError)
    resolve = AsyncMock(return_value=stream)
    monkeypatch.setattr(playback, "decode_pcm", fail)
    monkeypatch.setattr(playback, "resolve_stream", resolve)
    monkeypatch.setattr(playback.asyncio, "sleep", AsyncMock())
    session = VoiceSession(Mock(), Mock(), "ffmpeg", Mock())
    notify = AsyncMock()
    session.add(playback.QueueEntry(track, notify), stream)
    await session._music_task
    assert session.current is None and not session.history
    assert fail.await_count == 4 and resolve.await_count == 3
    notify.send.assert_awaited_once()
    await session.close()


@pytest.mark.asyncio
async def test_slash_commands_prefix_aliases_and_control_rows(monkeypatch, languages):
    async with commands.Bot("!", intents=discord.Intents.none()) as bot:
        bot.services = SimpleNamespace(radios=SimpleNamespace(states={}), games=None)
        await bot.load_extension("chuni_penguin.cogs.voice")
        await bot.load_extension("chuni_penguin.cogs.media_voice")
        cog = bot.get_cog("MediaVoice")
        names = {
            "join": "j",
            "play": "p",
            "control": "ctl",
            "tts": "readchat",
            "ttslang": "ttsvoice",
            "stop": "st",
            "leave": "dc",
            "fuckoff": "fo",
            "previous": "prev",
            "pause": "pp",
            "next": "mnext",
            "playmode": "pmode",
            "queue": "q",
            "nowplaying": "np",
            "add": "addsong",
            "search": "ytsearch",
        }
        for name, alias in names.items():
            assert bot.tree.get_command(name).binding is cog
            assert bot.get_command(alias) is bot.get_command(name)
        assert bot.tree.get_command("radiostop").binding is bot.get_cog("Voice")
        assert bot.get_command("loop") is bot.get_command("playmode")

        session = VoiceSession(Mock(), channel_for(42), "ffmpeg", Mock())
        monkeypatch.setattr(cog, "require_session", Mock(return_value=session))
        send = AsyncMock()
        monkeypatch.setattr(commands.Context, "send", send)
        await cog.control.callback(cog, SimpleNamespace(author=Mock()))
        panel = send.await_args.kwargs["view"]
        rows = defaultdict(list)
        for button in panel.children:
            rows[button.row].append(str(button.emoji))
        assert dict(rows) == {
            0: ["⏮️", "⏸️", "⏭️", "✖️"],
            1: ["📋", "🎵", "\N{HEAVY PLUS SIGN}", "🔍", "➡️"],
        }
        assert [b.label for b in panel.children if b.label] == [
            "暫停",
            "退出通話",
            "順序播放",
        ]
        choices = bot.tree.get_command("ttslang").get_parameter("language").choices
        assert [c.value for c in choices] == list(audio.TTS_VOICES)
        assert all(" / " not in c.name for c in choices)
        japanese = next(c for c in choices if c.value == "ja")
        assert japanese.name == "Japanese"
        assert japanese.name_localizations[discord.Locale.taiwan_chinese] == "日文"


@pytest.mark.asyncio
async def test_discord_message_update_after_editing_controls(languages):
    session = VoiceSession(Mock(), channel_for(42), "ffmpeg", Mock())
    panel = ControlView(Mock(), session)
    store = ViewStore(Mock())
    store.add_view(panel, 123)

    async def edit(**kwargs):
        # Feed the edited buttons back through discord.py's MESSAGE_UPDATE path.
        store.update_from_message(123, kwargs["view"].to_components())

    panel.message = SimpleNamespace(edit=AsyncMock(side_effect=edit))
    try:
        session.mix.music_paused = True
        panel.refresh()
        await panel._refresh_task
        assert panel.pause.label == "播放"
        session.mix.music_paused = False
        panel.refresh()
        await panel._refresh_task
        assert panel.pause.label == "暫停"
        assert panel.message.edit.await_count == 2
    finally:
        panel.stop()


@pytest.mark.parametrize(
    "link",
    [
        "<https://youtu.be/abcdefghijk?t=42>",
        "https://music.youtube.com/watch?v=abcdefghijk",
        "www.youtube.com/shorts/abcdefghijk?si=123",
        "https://www.youtube.com/live/abcdefghijk",
    ],
)
def test_youtube_links_resolve_to_one_video(link):
    assert parse_youtube_link(link) == "abcdefghijk"


def test_search_terms_and_non_youtube_urls_are_distinguished():
    assert parse_youtube_link("台灣鋼琴演奏") is None
    with pytest.raises(commands.CommandError, match="YouTube"):
        parse_youtube_link("https://youtu.be.example.org/abcdefghijk")
    with pytest.raises(commands.CommandError, match="YouTube"):
        parse_youtube_link("https://www.youtube.com/playlist?list=%2Finvalid")


@pytest.mark.parametrize(
    "link",
    [
        "<https://www.youtube.com/playlist?list=PL123&si=share>",
        "music.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/watch?v=abcdefghijk&list=PL123&index=17",
        "https://youtu.be/abcdefghijk?list=PL123",
    ],
)
def test_playlists_are_parsed_from_youtube_share_links(link):
    assert parse_youtube_link(link) == PlaylistLink("PL123")


@pytest.mark.asyncio
async def test_playlist_extraction_reads_only_first_200_entries(monkeypatch, languages):
    ydl = MagicMock()
    downloader = ydl.return_value.__enter__.return_value

    def extract(_url, *, download):
        assert not download
        options = ydl.call_args.args[0]
        assert options["playlist_items"] == "1:200"
        assert options["extract_flat"] and not options["noplaylist"]
        return {
            "title": "Big playlist",
            "playlist_count": 3000,
            "entries": [
                {"id": f"{index:011}", "title": f"Song {index}"} for index in range(200)
            ],
        }

    downloader.extract_info.side_effect = extract
    monkeypatch.setattr(youtube, "YoutubeDL", ydl)
    playlist = await youtube.load_playlist(
        PlaylistLink("PL123"), limit=200, guild_id=42
    )
    assert playlist.title == "Big playlist"
    assert [song.title for song in playlist.tracks] == [f"Song {i}" for i in range(200)]
    assert playlist.limited and playlist.skipped == 0
    downloader.extract_info.assert_called_once_with(
        "https://www.youtube.com/playlist?list=PL123", download=False
    )


@pytest.mark.asyncio
async def test_playlist_keeps_order_and_duplicates_and_skips_unavailable(
    monkeypatch, languages
):
    good = {"id": "abcdefghijk", "title": "Song"}
    lookup = AsyncMock(
        return_value={
            "title": "Short playlist",
            "entries": [
                good,
                None,
                {"id": "zzzzzzzzzzz", "availability": "private"},
                {"id": "ABCDEFGHIJK", "title": "[Deleted video]"},
                good,
            ],
        }
    )
    monkeypatch.setattr(youtube, "_lookup", lookup)
    playlist = await youtube.load_playlist(
        PlaylistLink("PL123"), limit=100, guild_id=42
    )
    assert [track.video_id for track in playlist.tracks] == ["abcdefghijk"] * 2
    assert playlist.skipped == 3 and not playlist.limited
    lookup.return_value["entries"] = [None]
    with pytest.raises(commands.CommandError, match="沒有可加入"):
        await youtube.load_playlist(PlaylistLink("PL123"), limit=100, guild_id=42)


@pytest.mark.asyncio
async def test_play_and_add_button_respect_playlist_and_queue_limits(
    monkeypatch, languages
):
    guild = SimpleNamespace(id=42, me=object(), voice_client=None)
    channel = Mock(spec=discord.VoiceChannel, id=9, guild=guild)
    channel.permissions_for.return_value = discord.Permissions(
        view_channel=True, connect=True, speak=True
    )
    channel.connect = AsyncMock(
        return_value=Mock(spec=discord.VoiceClient, channel=channel)
    )
    member = Mock(
        spec=discord.Member, guild=guild, id=19, voice=SimpleNamespace(channel=channel)
    )
    cog = media_voice.MediaVoice(Mock())
    tracks = [Track(f"{index:011}", f"Song {index}", 120, "") for index in range(200)]
    read = AsyncMock(
        return_value=Playlist("Big playlist", tracks, skipped=0, limited=True)
    )
    monkeypatch.setattr(media_voice, "load_playlist", read)
    monkeypatch.setattr(media_voice.shutil, "which", lambda _: "ffmpeg")
    monkeypatch.setattr(cog, "_check_permission", Mock())
    monkeypatch.setattr(VoiceSession, "_play", lambda *_: asyncio.Event().wait())
    ctx = SimpleNamespace(
        author=member, channel=channel, guild=guild, defer=AsyncMock(), send=AsyncMock()
    )
    query = "https://www.youtube.com/playlist?list=PL123"
    try:
        await cog.play.callback(cog, ctx, query=query)
        message = ctx.send.await_args.args[0]
        assert "加入 200 首" in message and "超出的歌曲無法加入" in message
        read.assert_awaited_once_with(PlaylistLink("PL123"), limit=200, guild_id=42)
        session = cog.sessions[42]
        assert session.current.track is tracks[0]
        assert [entry.track for entry in session.queue] == tracks[1:]
        panel = ControlView(cog, session)
        interaction = SimpleNamespace(
            user=member,
            guild_id=guild.id,
            channel_id=channel.id,
            channel=channel,
            response=SimpleNamespace(send_modal=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        await panel.add.callback(interaction)
        modal = interaction.response.send_modal.await_args.args[0]
        assert isinstance(modal, TrackForm)
        modal.query._value = query
        await modal.on_submit(interaction)
        message = interaction.followup.send.await_args.args[0]
        assert "加入 1 首" in message and "199 首因超過上限而無法加入" in message
        assert interaction.followup.send.await_args.kwargs["ephemeral"]
        assert len(session.queue) == 200
        assert session.queue[-1].track is tracks[0]
        assert len(queue_embed(session).description) <= 4096

        with pytest.raises(commands.CommandError, match=r"200 首上限.*無法再加入"):
            await cog.add.callback(cog, ctx, link=query)
        assert len(session.queue) == 200
        channel.connect.assert_awaited_once()
    finally:
        await cog.cog_unload()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("guild_id", "match"), [(42, "無法解析"), (43, "couldn't resolve")]
)
async def test_join_reports_dns_error_without_stale_session(
    monkeypatch, languages, guild_id, match
):
    guild = SimpleNamespace(id=guild_id, me=object(), voice_client=None)
    channel = Mock(spec=discord.VoiceChannel, id=9, guild=guild)
    channel.permissions_for.return_value = discord.Permissions(
        view_channel=True, connect=True, speak=True
    )
    channel.connect = AsyncMock(
        side_effect=aiohttp.ClientConnectorDNSError(Mock(), OSError(11001, "DNS"))
    )
    member = Mock(
        spec=discord.Member, guild=guild, voice=SimpleNamespace(channel=channel)
    )
    cog = media_voice.MediaVoice(Mock())
    monkeypatch.setattr(media_voice.shutil, "which", lambda _: "ffmpeg")
    with pytest.raises(commands.CommandError, match=match):
        await cog._join_locked(member, cog.playback_target(member))
    channel.connect.assert_awaited_once()
    assert not cog.sessions and not cog._watchers


@pytest.mark.asyncio
async def test_play_autoconnects_queues_and_clears_on_leave(monkeypatch, languages):
    guild = SimpleNamespace(id=42, me=object(), voice_client=None)
    channel = Mock(spec=discord.VoiceChannel, id=9, guild=guild)
    channel.permissions_for.return_value = discord.Permissions(
        view_channel=True, connect=True, speak=True
    )
    voice = Mock(spec=discord.VoiceClient, channel=channel)
    channel.connect = AsyncMock(return_value=voice)
    member = Mock(
        spec=discord.Member, guild=guild, id=19, voice=SimpleNamespace(channel=channel)
    )
    cog = media_voice.MediaVoice(Mock())
    first = Track("abcdefghijk", "第一首", 30, "頻道")
    second = Track("ABCDEFGHIJK", "第二首", 60, "頻道")
    resolve = AsyncMock(
        side_effect=[
            Stream(first, "https://example.test/1", ""),
            Stream(second, "https://example.test/2", ""),
        ]
    )
    monkeypatch.setattr(media_voice, "resolve_stream", resolve)
    monkeypatch.setattr(media_voice.shutil, "which", lambda _: "ffmpeg")
    monkeypatch.setattr(VoiceSession, "_play", lambda *_: asyncio.Event().wait())

    target = cog.playback_target(member)
    assert "開始播放" in await cog.add_video(member, None, target, first.video_id)
    assert "已加入播放清單" in await cog.add_video(
        member, None, target, second.video_id
    )
    session = cog.sessions[guild.id]
    assert session.current.track == first
    assert [entry.track for entry in session.queue] == [second]
    channel.connect.assert_awaited_once()

    session.skip()
    assert session.current.track == second
    session.previous()
    assert session.current.track == first
    assert [entry.track for entry in session.queue] == [second]

    await cog.leave_session(member)
    voice.disconnect.assert_awaited_once_with(force=True)
    assert session.closed and not session.queue and not session._tasks
    assert guild.id not in cog.sessions
    assert guild.id not in cog._watchers


@pytest.mark.asyncio
async def test_two_search_picks_queue_before_youtube_is_ready(monkeypatch, languages):
    guild = SimpleNamespace(id=42)
    channel = Mock(spec=discord.VoiceChannel, id=9, guild=guild)
    voice = Mock(spec=discord.VoiceClient, channel=channel)
    voice.is_connected.return_value = True
    guild.voice_client = voice
    member = Mock(
        spec=discord.Member, guild=guild, id=19, voice=SimpleNamespace(channel=channel)
    )
    cog = media_voice.MediaVoice(Mock())
    monkeypatch.setattr(cog, "component_member", Mock(return_value=member))
    session = VoiceSession(voice, channel, "ffmpeg", Mock())
    cog.sessions[guild.id] = session
    first = Track("abcdefghijk", "first", 600, "channel")
    second = Track("ABCDEFGHIJK", "second", 120, "channel")
    lookup = AsyncMock(side_effect=AssertionError("premature audio lookup"))
    monkeypatch.setattr(media_voice, "resolve_stream", lookup)
    requested = []

    async def resolve(video_id):
        requested.append(video_id)
        await asyncio.Event().wait()

    monkeypatch.setattr(playback, "resolve_stream", resolve)
    target = cog.playback_target(member)
    try:
        for track in (first, second):
            results = SearchResults(cog, target, [track], 19, "play")
            results.select._values = ["0"]
            interaction = SimpleNamespace(
                response=SimpleNamespace(defer=AsyncMock()),
                edit_original_response=AsyncMock(),
                channel=channel,
            )
            await results.select.callback(interaction)
            assert (
                track.title
                in interaction.edit_original_response.await_args.kwargs["content"]
            )
            assert results.is_finished()
        await asyncio.sleep(0)
        assert requested == [first.video_id]
        assert session.current.track == first
        assert [entry.track for entry in session.queue] == [second]
        queue = queue_embed(session)
        assert first.title in queue.description and second.title in queue.description
        session.skip()
        await asyncio.sleep(0)
        assert requested == [first.video_id, second.video_id]
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_disconnected_output_preserves_music_and_queue(monkeypatch, languages):
    voice = Mock(spec=discord.VoiceClient)
    channel = channel_for(42)
    channel.guild.voice_client = voice
    cog = media_voice.MediaVoice(Mock())
    cog.bot.user.id = 123
    session = VoiceSession(voice, channel, "ffmpeg", Mock())
    cog.sessions[42] = session
    monkeypatch.setattr(session, "_play", lambda *_: asyncio.Event().wait())
    first, second = (QueueEntry(Track(name, name, 100, ""), None) for name in "ab")
    try:
        session.add(first)
        session.add(second)
        pcm = session.mix.music = PCMInput()
        pcm.frames_played = 850
        voice.is_connected.return_value = False
        session._output_finished(OSError("lost connection"))
        assert session.current is first and list(session.queue) == [second]
        await cog.on_voice_state_update(
            SimpleNamespace(id=123, guild=channel.guild),
            SimpleNamespace(channel=channel),
            SimpleNamespace(channel=None),
        )
        assert not session.closed and session.elapsed == 17
        assert session.mix.music is pcm
        assert "重新連線" in queue_embed(session).description
        voice.play.assert_not_called()
        voice.disconnect.assert_not_awaited()
        ticks = 0

        async def tick(_seconds):
            nonlocal ticks
            ticks += 1
            if ticks == 1:
                voice.play.assert_not_called()
            elif ticks == 2:
                voice.is_connected.return_value = True
            elif ticks == 3:
                voice.play.assert_called_once()
                assert session.mix.music is pcm and session.elapsed == 17
                assert list(session.queue) == [second]
                assert not session.reconnecting
            else:
                assert ticks == 4
                # The voice client was removed, e.g. a moderator disconnected it.
                channel.guild.voice_client = None

        monkeypatch.setattr(media_voice.asyncio, "sleep", tick)
        await cog._watch_voice(session)
        assert ticks == 4 and session.closed and not cog.sessions
        voice.play.assert_called_once()
        voice.disconnect.assert_not_awaited()
    finally:
        await cog.cog_unload()


@pytest.mark.asyncio
async def test_output_failure_does_not_drop_pending_requests(monkeypatch, languages):
    voice = Mock(spec=discord.VoiceClient)
    voice.is_connected.return_value = True
    session = VoiceSession(voice, channel_for(42), "ffmpeg", Mock())
    monkeypatch.setattr(session, "_play", lambda *_: asyncio.Event().wait())
    first, second = (QueueEntry(Track(name, name, 100, ""), None) for name in "ab")
    try:
        session.add(first)
        session.add(second)
        session.mix.music = PCMInput()
        session._output_finished(OSError("sender failed"))
        assert session.current is first and list(session.queue) == [second]
        assert session.mix.music_paused
        session.connection_lost()
        session.resume_connection()
        voice.play.assert_not_called()
        session.toggle_pause()
        voice.play.assert_called_once()
        assert not session.mix.music_paused
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_speech_is_forwarded_before_synthesis_ends():
    sent = asyncio.Event()
    finish = asyncio.Event()

    async def stream():
        yield b"first"
        await finish.wait()
        yield b"second"

    pipe = Mock(drain=AsyncMock())
    chunks = []

    def write(chunk):
        chunks.append(chunk)
        sent.set()

    pipe.write.side_effect = write
    task = asyncio.create_task(audio._write_mp3(pipe, stream()))
    try:
        await asyncio.wait_for(sent.wait(), 1)
        assert chunks == [b"first"]
        pipe.close.assert_not_called()
    finally:
        finish.set()
        await asyncio.wait_for(task, 1)
    assert chunks == [b"first", b"second"]
    pipe.close.assert_called_once()


@pytest.mark.asyncio
async def test_speech_prefetch_is_bounded_and_preserves_order(monkeypatch):
    voice = Mock()
    session = VoiceSession(voice, channel_for(42), "ffmpeg", Mock())
    session.set_tts_language("zh-tw")
    started = []
    release = asyncio.Event()
    decoded = {name: asyncio.Event() for name in ("first", "second", "third")}
    synth = Mock(side_effect=lambda text, _connector, *, language: text)
    monkeypatch.setattr(playback, "synthesize", synth)

    async def decode(pcm, _ffmpeg, _source, *, speech):
        started.append(speech)
        if speech == "first":
            await release.wait()
        for _ in range(5):
            await pcm.put(speech.encode())
        decoded[speech].set()

    async def read_line(expected):
        async with asyncio.timeout(1):
            await decoded[expected.decode()].wait()
            task = session._speech_queue[0].task
            pcm = session.mix.speech
            assert [pcm.read() for _ in range(5)] == [expected] * 5
            assert pcm.read() is None
            await task

    monkeypatch.setattr(playback, "decode_pcm", decode)
    try:
        session.speak("first")
        session.speak("second")
        session.set_tts_language("auto")
        session.speak("third")
        await asyncio.wait_for(decoded["second"].wait(), 1)
        assert started == ["first", "second"]
        assert session.mix.speech is None
        voice.play.assert_not_called()
        release.set()
        await read_line(b"first")
        await read_line(b"second")
        await read_line(b"third")
        assert started == ["first", "second", "third"]
        assert [call.kwargs["language"] for call in synth.call_args_list] == [
            "zh-tw",
            "zh-tw",
            "auto",
        ]
        assert not session._speech_queue
        voice.play.assert_called_once()
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_tts_failure_advances_and_disable_cancels_prefetch(monkeypatch):
    session = VoiceSession(Mock(), channel_for(42), "ffmpeg", Mock())
    session.mix.music = music = PCMInput()
    cancelled = []
    monkeypatch.setattr(
        playback, "synthesize", lambda text, _connector, *, language: text
    )

    async def decode(pcm, _ffmpeg, _source, *, speech):
        if speech == "timeout":
            raise TimeoutError
        try:
            for _ in range(5):
                await pcm.put(b"speech")
            await asyncio.Event().wait()
        finally:
            cancelled.append(speech)

    monkeypatch.setattr(playback, "decode_pcm", decode)
    try:
        for name in ("timeout", "playing", "next", "waiting"):
            session.speak(name)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert session.mix.speech.read() == b"speech"
        connector = session._tts_connector
        session.set_tts(enabled=False)
        await asyncio.gather(*session._tasks, return_exceptions=True)
        assert sorted(cancelled) == ["next", "playing"]
        assert not session._speech_queue and session.mix.speech is None
        assert session.mix.music is music
    finally:
        await session.close()
    assert connector.closed


@pytest.mark.asyncio
async def test_tts_auto_streams_each_language_in_order(monkeypatch):
    japanese = "おはようございます。SEGA の音声テストです。"
    english = "This is an English speech test."
    chinese = "今天來測試 CHUNITHM 的文字朗讀。"
    korean = "안녕하세요. 한국어 테스트입니다."
    text = f"{japanese}\n{japanese}\n{english}\n\n{chinese}\n{korean}"
    calls = []

    def communicate(section, voice, **_kwargs):
        calls.append((voice, section))

        async def stream():
            yield {"type": "WordBoundary"}
            yield {"type": "audio", "data": section.encode()}

        return SimpleNamespace(stream=stream)

    monkeypatch.setattr(audio.edge_tts, "Communicate", communicate)
    chunks = [chunk async for chunk in audio.synthesize(text, Mock(), language="auto")]
    assert calls == [
        (audio.TTS_VOICES["ja"], f"{japanese}\n{japanese}"),
        (audio.TTS_VOICES["auto"], english),
        (audio.TTS_VOICES["zh-tw"], chinese),
        (audio.TTS_VOICES["ko"], korean),
    ]
    assert chunks == [section.encode() for _, section in calls]
    assert audio.speech_sections(text, "zh-hk") == [(audio.TTS_VOICES["zh-hk"], text)]
    many_lines = "\n".join([japanese, english] * audio.MAX_TTS_SECTIONS)
    sections = audio.speech_sections(many_lines, "auto")
    assert len(sections) == audio.MAX_TTS_SECTIONS
    assert "\n".join(section for _, section in sections) == many_lines


@pytest.mark.asyncio
async def test_tts_language_command_and_panel(monkeypatch, languages):
    cog = media_voice.MediaVoice(Mock())
    session = VoiceSession(Mock(), channel_for(42), "ffmpeg", Mock())
    other = VoiceSession(Mock(), channel_for(43), "ffmpeg", Mock())
    ctx = SimpleNamespace(guild=SimpleNamespace(id=42), author=Mock(), send=AsyncMock())
    monkeypatch.setattr(cog, "require_session", Mock(return_value=session))
    panel = ControlView(cog, session)
    try:
        assert session.tts_language == other.tts_language == "auto"
        assert "自動辨識" in panel.render().footer.text
        await cog.ttslang.callback(cog, ctx, language="JA")
        assert session.tts_language == "ja"
        assert other.tts_language == "auto"
        assert "日文" in ctx.send.await_args.args[0]
        with pytest.raises(commands.BadArgument, match="選擇朗讀語言"):
            await cog.ttslang.callback(cog, ctx, language="unsupported")
        assert session.tts_language == "ja"
        await cog.ttslang.callback(cog, ctx, language="auto")
        await cog.tts.callback(cog, ctx, enabled=False)
        assert not session.tts_enabled and session.tts_language == "auto"
    finally:
        panel.stop()
        await session.close()
        await other.close()


@pytest.mark.asyncio
async def test_tts_reads_only_messages_in_the_active_voice_channel(monkeypatch):
    guild = SimpleNamespace(id=42)
    channel = Mock(spec=discord.VoiceChannel, id=9, guild=guild)
    voice = Mock(spec=discord.VoiceClient, channel=channel)
    voice.is_connected.return_value = True
    member = Mock(spec=discord.Member, guild=guild, id=19, bot=False)
    cog = media_voice.MediaVoice(Mock())
    session = VoiceSession(voice, channel, "ffmpeg", Mock())
    session.speak = Mock()
    cog.sessions[guild.id] = session
    monkeypatch.setattr(cog, "_check_permission", Mock())
    context = AsyncMock(
        side_effect=[
            SimpleNamespace(prefix="!"),
            SimpleNamespace(prefix=None),
            SimpleNamespace(prefix=None),
        ]
    )
    monkeypatch.setattr(commands.Bot, "get_context", context)

    long_message = "日本語のテストです。" * 40 + "\nAn English paragraph.\n中文段落。"
    for channel_id, text in (
        (8, "其他頻道"),
        (9, "!p 歌名"),
        (9, "你好 https://example.test"),
        (9, long_message),
    ):
        message = Mock(
            author=member, channel=SimpleNamespace(id=channel_id), clean_content=text
        )
        message.is_system.return_value = False
        await cog.on_message(message)

    assert [call.args[0] for call in session.speak.call_args_list] == [
        "你好",
        long_message,
    ]
    session.set_tts(enabled=False)
    await cog.on_message(message)
    assert context.await_count == 3
