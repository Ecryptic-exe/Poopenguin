"""Exercise the voice gateway locally with two real, ephemeral DAVE sessions."""

import asyncio
from struct import pack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import davey
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from discord.gateway import DiscordVoiceWebSocket as WS
from discord.voice_state import ConnectionFlowState

from chuni_penguin.cogs.media_voice import transport
from chuni_penguin.cogs.media_voice.transport import (
    MediaVoiceClient,
    VoiceEncryptionTimeout,
)


def _vector(data: bytes) -> bytes:
    """Encode a short MLS variable-length vector (RFC 9420 section 2.1.2)."""
    n = len(data)
    assert n < 16384
    return (bytes([n]) if n < 64 else pack(">H", 0x4000 | n)) + data


def _join_pair(channel_id: int):
    # Our test gateway signs a single MLS Add proposal (RFC 9420 section 6).
    gateway = ec.generate_private_key(ec.SECP256R1())
    key = gateway.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    sender = _vector(key) + pack(">H", 1) + _vector(pack(">Q", 9000))
    host = davey.DaveSession(1, 1001, channel_id)
    guest = davey.DaveSession(1, 1002, channel_id)
    host.set_external_sender(sender)
    guest.set_external_sender(sender)
    proposal = (
        pack(">HH", 1, 1)  # MLS 1.0 public message
        + _vector(pack(">Q", channel_id))
        + pack(">QBI", 0, 2, 0)  # epoch 0, external sender 0
        + _vector(b"")
        + pack(">BH", 2, 1)  # proposal, Add
        + guest.get_serialized_key_package()
    )
    signature = gateway.sign(
        _vector(b"MLS 1.0 FramedContentTBS") + _vector(proposal),
        ec.ECDSA(hashes.SHA256()),
    )
    messages = host.process_proposals(
        davey.ProposalsOperationType.append, _vector(proposal + _vector(signature))
    )
    assert messages and messages.welcome
    return host, guest, messages.commit, messages.welcome


@pytest.fixture
def voice():
    http = SimpleNamespace(ws_connect=AsyncMock())
    client = SimpleNamespace(
        _connection=SimpleNamespace(http=http, user=SimpleNamespace(id=1001), loop=None)
    )
    vc = MediaVoiceClient(client, SimpleNamespace(id=9876543210))
    try:
        yield vc
    finally:
        vc._connection._socket_reader.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError(),
        ConnectionResetError(),
        aiohttp.ClientConnectorDNSError(Mock(), OSError(11001, "DNS")),
    ],
)
async def test_voice_websocket_retries_transient_failure_once(
    voice, monkeypatch, failure
):
    monkeypatch.setattr(transport, "_WS_RETRY_DELAY", 0)
    state = voice._connection
    state.state = ConnectionFlowState.got_both_voice_updates
    ws = Mock()
    connect = AsyncMock(side_effect=[failure, ws])
    monkeypatch.setattr(transport._MediaWebSocket, "from_connection_state", connect)
    assert await state._connect_websocket(resume=False) is ws
    assert connect.await_count == 2
    assert connect.await_args_list[0] == connect.await_args_list[1]
    assert state.state is ConnectionFlowState.websocket_connected


@pytest.mark.asyncio
async def test_voice_websocket_retry_limit_and_disconnect(voice, monkeypatch):
    monkeypatch.setattr(transport, "_WS_RETRY_DELAY", 0)
    state = voice._connection
    state.state = ConnectionFlowState.got_both_voice_updates
    connect = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(transport._MediaWebSocket, "from_connection_state", connect)
    with pytest.raises(TimeoutError):
        await state._connect_websocket(resume=False)
    assert connect.await_count == 2

    async def leave_during_backoff(_delay):
        state.state = ConnectionFlowState.disconnected

    connect.reset_mock()
    monkeypatch.setattr(transport.asyncio, "sleep", leave_during_backoff)
    with pytest.raises(TimeoutError):
        await state._connect_websocket(resume=False)
    connect.assert_awaited_once()


@pytest.mark.asyncio
async def test_voice_websocket_does_not_retry_cancellation(voice, monkeypatch):
    state = voice._connection
    state.state = ConnectionFlowState.got_both_voice_updates
    connect = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(transport._MediaWebSocket, "from_connection_state", connect)
    with pytest.raises(asyncio.CancelledError):
        await state._connect_websocket(resume=False)
    connect.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_join_skips_only_the_redundant_disconnect(voice, monkeypatch):
    voice.channel.guild = SimpleNamespace(voice_client=voice)
    disconnect = AsyncMock()
    monkeypatch.setattr(voice._connection, "disconnect", disconnect)
    monkeypatch.setattr(voice, "cleanup", Mock())
    await voice.disconnect(force=True)
    disconnect.assert_awaited_once_with(force=True, wait=True)
    voice.channel.guild.voice_client = None
    await voice.disconnect(force=True)
    voice.channel.guild.voice_client = object()
    await voice.disconnect(force=True)
    disconnect.assert_awaited_once()
    voice.cleanup.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("transition_id", [0, 42])
async def test_commit_and_welcome_enable_peer_audio(voice, transition_id):
    host, guest, commit, welcome = _join_pair(voice.channel.id)
    state = voice._connection
    voice.loop = asyncio.get_running_loop()
    state.dave_protocol_version = 1
    state.ssrc = 1
    state.mode = "aead_xchacha20_poly1305_rtpsize"
    state.socket = Mock()
    # Observe the DAVE payload just before discord.py's UDP transport layer.
    voice._encrypt_aead_xchacha20_poly1305_rtpsize = Mock(return_value=b"packet")
    opus = b"\xf8\x01\x02\x03"
    for session, op, payload in (
        (host, WS.MLS_ANNOUNCE_COMMIT_TRANSITION, commit),
        (guest, WS.MLS_WELCOME, welcome),
    ):
        state.dave_session = session
        state.ws = await state._connect_websocket(resume=False)
        ws = state.ws
        ws.send_transition_ready = AsyncMock()
        await ws.received_binary_message(pack(">HBH", 7, op, transition_id) + payload)
        assert ws.seq_ack == 7
        if transition_id:
            ws.send_transition_ready.assert_awaited_once_with(transition_id)
            assert not session.can_encrypt
            voice.send_audio_packet(opus, encode=False)
            state.socket.sendall.assert_not_called()
            await ws.received_message(
                {
                    "op": WS.DAVE_EXECUTE_TRANSITION,
                    "d": {"transition_id": transition_id},
                }
            )
        else:
            ws.send_transition_ready.assert_not_awaited()
        assert state.can_encrypt and session.can_encrypt
        assert not state.dave_pending_transitions

    for source, peer in ((host, guest), (guest, host)):
        state.dave_session = source
        voice.send_audio_packet(opus, encode=False)
        frame = voice._encrypt_aead_xchacha20_poly1305_rtpsize.call_args.args[1]
        assert peer.decrypt(source.user_id, davey.MediaType.audio, frame) == opus
    assert state.socket.sendall.call_count == 2


@pytest.mark.asyncio
async def test_ignored_commit_does_not_acknowledge_or_install_keys(voice):
    voice.loop = asyncio.get_running_loop()
    state = voice._connection
    state.dave_protocol_version = 1
    state.dave_session = Mock()
    state.dave_session.process_commit.return_value = False
    state.ws = await state._connect_websocket(resume=False)
    state.ws.send_transition_ready = AsyncMock()
    await state.ws.received_binary_message(
        pack(">HBH", 9, WS.MLS_ANNOUNCE_COMMIT_TRANSITION, 11) + b"ignored"
    )
    state.ws.send_transition_ready.assert_not_awaited()
    state.dave_session.prepare_transition.assert_not_called()
    assert not state.dave_pending_transitions


@pytest.mark.asyncio
async def test_ready_for_receiving_does_not_finish_outgoing_handshake(voice):
    voice.loop = asyncio.get_running_loop()
    state = voice._connection
    state.dave_protocol_version = 1
    state.dave_session = Mock(ready=True, can_encrypt=False)
    state.ip = "127.0.0.1"
    state.ws = await state._connect_websocket(resume=False)
    state.ws.secret_key = [0] * 32
    state.ws.poll_event = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(VoiceEncryptionTimeout):
        await state._handshake_websocket()

    async def receive_transition():
        state.dave_session.can_encrypt = True

    state.ws.poll_event = AsyncMock(side_effect=receive_transition)
    await state._handshake_websocket()
    state.ws.poll_event.assert_awaited_once()


@pytest.mark.asyncio
async def test_protocol_transition_on_resumed_websocket(voice):
    voice.loop = asyncio.get_running_loop()
    state = voice._connection
    state.dave_protocol_version = 1
    state.dave_session = Mock()
    state.ws = SimpleNamespace(seq_ack=19)
    state.ws = await state._connect_websocket(resume=True)
    assert state.ws.seq_ack == 19
    await state.ws.received_message(
        {
            "op": WS.DAVE_PREPARE_TRANSITION,
            "seq": 20,
            "d": {"transition_id": 9, "protocol_version": 1},
        }
    )
    state.dave_session.prepare_transition.assert_called_once_with(9, 1)
    state.dave_session.execute_transition.assert_not_called()
    await state.ws.received_message(
        {"op": WS.DAVE_EXECUTE_TRANSITION, "seq": 21, "d": {"transition_id": 9}}
    )
    state.dave_session.execute_transition.assert_called_once_with(9)
    assert state.ws.seq_ack == 21
    assert not state.dave_pending_transitions
