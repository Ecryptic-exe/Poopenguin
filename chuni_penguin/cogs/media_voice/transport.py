"""Bridge discord.py 2.7.1's voice gateway to davey 0.2, only for this cog.

https://github.com/Snazzah/davey/wiki/Migrating-to-0.2.0
"""

import asyncio
import logging
from struct import unpack_from
from typing import Any, override

import aiohttp
import davey
import discord
from discord.gateway import DiscordVoiceWebSocket
from discord.voice_state import ConnectionFlowState, VoiceConnectionState

_log = logging.getLogger(__name__)
_WS_TIMEOUT = 12
_WS_RETRY_DELAY = 1


class VoiceEncryptionTimeout(TimeoutError):
    """The transport connected but the media encryption keys never became usable."""


class _MediaWebSocket(DiscordVoiceWebSocket):
    @override
    async def received_binary_message(self, msg: bytes) -> None:
        if msg[2] not in (self.MLS_ANNOUNCE_COMMIT_TRANSITION, self.MLS_WELCOME):
            await super().received_binary_message(msg)
            return

        self.seq_ack, opcode, transition_id = unpack_from(">HBH", msg)
        state = self._connection
        session = state.dave_session
        if session is None:
            return
        try:
            if opcode == self.MLS_WELCOME:
                session.process_welcome(msg[5:])
            elif not session.process_commit(msg[5:]):
                return  # davey ignored the commit. Do not acknowledge it.
            session.prepare_transition(transition_id, state.dave_protocol_version)
        except (ValueError, RuntimeError):
            _log.warning(
                "DAVE rejected voice transition %d, resynchronizing", transition_id
            )
            await state._recover_from_invalid_commit(transition_id)
            return

        # davey applies transition zero immediately. Others wait for opcode 22.
        if transition_id:
            state.dave_pending_transitions[transition_id] = state.dave_protocol_version
            await self.send_transition_ready(transition_id)

    @override
    async def received_message(self, msg: dict[str, Any]) -> None:
        state = self._connection
        session = state.dave_session
        op = msg["op"]
        if session is not None and op in (
            self.DAVE_PREPARE_TRANSITION,
            self.DAVE_EXECUTE_TRANSITION,
        ):
            data = msg["d"]
            transition_id = data["transition_id"]
            if op == self.DAVE_PREPARE_TRANSITION:
                session.prepare_transition(transition_id, data["protocol_version"])
            elif transition_id and transition_id in state.dave_pending_transitions:
                session.execute_transition(transition_id)
        # discord.py handles sequence numbers, pending IDs, acknowledgements and hooks.
        await super().received_message(msg)


class _MediaConnection(VoiceConnectionState):
    @property
    @override
    def can_encrypt(self) -> bool:
        # A prepared session may be ready to receive before it can send.
        session = self.dave_session
        return super().can_encrypt and session is not None and session.can_encrypt

    @override
    async def _connect_websocket(self, resume: bool) -> DiscordVoiceWebSocket:
        # Stay in the same voice session. Repeating channel.connect() would
        # instead leave the channel and race the corresponding gateway event.
        attempt = 1
        while True:
            try:
                async with asyncio.timeout(_WS_TIMEOUT):
                    ws = await _MediaWebSocket.from_connection_state(
                        self,
                        resume=resume,
                        hook=self.hook,
                        seq_ack=self.ws.seq_ack if self.ws else -1,
                    )
            except (
                aiohttp.ClientConnectorDNSError,
                ConnectionResetError,
                TimeoutError,
            ) as exc:
                _log.warning(
                    "Voice WebSocket attempt %d/2 failed for channel %s (%s)",
                    attempt,
                    self.voice_client.channel.id,
                    type(exc).__name__,
                )
                if attempt == 2 or self.state is ConnectionFlowState.disconnected:
                    raise
                await asyncio.sleep(_WS_RETRY_DELAY)
                if self.state is ConnectionFlowState.disconnected:
                    raise
                attempt += 1
            else:
                self.state = ConnectionFlowState.websocket_connected
                return ws

    @override
    async def _handshake_websocket(self) -> None:
        try:
            await super()._handshake_websocket()
        except (TimeoutError, asyncio.CancelledError):
            stage = "voice server ready"
            if self.ip:
                stage = "session description"
            elif self.endpoint_ip:
                stage = "UDP discovery"
            _log.warning("Voice handshake interrupted while waiting for %s", stage)
            raise
        # Session Description establishes UDP before the first DAVE key arrives.
        # The normal websocket poller starts only after this handshake returns.
        try:
            async with asyncio.timeout(8):
                while self.dave_protocol_version and not self.can_encrypt:
                    await self.ws.poll_event()
        except TimeoutError as exc:
            raise VoiceEncryptionTimeout from exc


class MediaVoiceClient(discord.VoiceClient):
    @override
    async def disconnect(self, *, force: bool = False) -> None:
        # discord.py may already have cleaned up a timed-out handshake before
        # VoiceChannel.connect calls disconnect again. There is no second
        # leave event to wait for, and a newer client may own the channel.
        if (
            self._connection.state is ConnectionFlowState.disconnected
            and self.guild.voice_client is not self
        ):
            return
        await super().disconnect(force=force)

    @override
    def create_connection_state(self) -> VoiceConnectionState:
        # Keep the compatibility layer local to the affected library versions.
        if discord.version_info[:3] <= (2, 7, 1) and hasattr(
            davey.DaveSession, "prepare_transition"
        ):
            return _MediaConnection(self)
        return super().create_connection_state()

    @override
    def send_audio_packet(self, data: bytes, *, encode: bool = True) -> None:
        # Membership changes can leave the sender temporarily without a key.
        if self._connection.dave_protocol_version and not self._connection.can_encrypt:
            return
        super().send_audio_packet(data, encode=encode)
