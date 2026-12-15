"""Server-side session logic of the SCU-LAN10 emulator.

Pure state machine: it takes decoded packets, the current time and CAT
text from the radio, and returns *actions* (datagrams to send, CAT text for
the radio, session events). No sockets, no clock of its own, so every rule
here is unit-testable.

Behaviour follows the reverse-engineered spec. Where the spec is silent the
choice made is marked ``UNVERIFIED``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass, field

from ..audio.formats import AudioFormat, RxEncoder, TxDecoder
from ..protocol import Channel, MsgType, Packet, ProtocolError, SeqCounter, encode
from ..protocol import messages as m
from ..protocol.constants import (
    DEFAULT_CAPABILITIES,
    SETUP_ID_AUDIO,
    SETUP_ID_CAT,
    SETUP_ID_CONTINUATION,
)
from .ptt import PttConfig, PttGuard

log = logging.getLogger(__name__)

Address = tuple[str, int]


# ---------------------------------------------------------------------- actions


@dataclass(frozen=True, slots=True)
class Send:
    """Send ``datagram`` from the server's ``port`` to ``addr``."""

    port: Channel
    addr: Address
    datagram: bytes


@dataclass(frozen=True, slots=True)
class CatToRadio:
    text: str


@dataclass(frozen=True, slots=True)
class SessionStarted:
    session_id: int
    client: str
    username: str


@dataclass(frozen=True, slots=True)
class SessionEnded:
    session_id: int
    reason: str


@dataclass(frozen=True, slots=True)
class TxState:
    """The client keyed (``on``) or the radio was unkeyed, by anyone."""

    on: bool


@dataclass(frozen=True, slots=True)
class TxAudioToRadio:
    """16 kHz stereo PCM for the radio's audio input, 10 or 20 ms."""

    pcm: bytes


Action = Send | CatToRadio | SessionStarted | SessionEnded | TxState | TxAudioToRadio


# --------------------------------------------------------------------- accounts


@dataclass(frozen=True, slots=True)
class Account:
    """A login. Give either ``password`` or ``password_sha256`` (hex)."""

    username: str
    password: str | None = None
    password_sha256: str | None = None

    def check(self, username: str, password: str) -> bool:
        if not hmac.compare_digest(username.encode(), self.username.encode()):
            return False
        if self.password_sha256 is not None:
            digest = hashlib.sha256(password.encode()).hexdigest()
            return hmac.compare_digest(digest, self.password_sha256.lower())
        if self.password is not None:
            return hmac.compare_digest(password.encode(), self.password.encode())
        return False


# ---------------------------------------------------------------------- session


@dataclass
class Session:
    session_id: int
    client_ip: str
    username: str
    last_seen: float
    addrs: dict[Channel, Address] = field(default_factory=dict)
    seq: dict[Channel, SeqCounter] = field(
        default_factory=lambda: {c: SeqCounter() for c in Channel}
    )
    cat_dedup: m.CatDeduplicator = field(default_factory=m.CatDeduplicator)
    resp_seq: SeqCounter = field(default_factory=SeqCounter)
    audio_seq: SeqCounter = field(default_factory=lambda: SeqCounter(0xFF))
    channels_ready: set[Channel] = field(default_factory=set)
    tx_audio_seq: int = 0
    tx_audio_at: float | None = None  # time of the last TX audio packet
    tx_audio_refused: bool = False
    tx_audio_last: bytes = b""
    tx_decoder: TxDecoder = field(default_factory=TxDecoder)
    rx_encoder: RxEncoder = field(default_factory=lambda: RxEncoder(AudioFormat()))
    #: The client's send and receive buffer, echoed in RX packets (0.1 ms).
    audio_buffers: tuple[int, int] = (2000, 1000)


@dataclass(frozen=True, slots=True)
class SessionConfig:
    accounts: tuple[Account, ...]
    capabilities: bytes = DEFAULT_CAPABILITIES
    #: Seconds without any packet from the client before the session ends.
    timeout: float = 5.0
    #: Ignore further auth attempts from an IP for this long after a failure.
    auth_backoff: float = 1.0
    #: CAT text sent to the radio when a session ends (safety: unkey).
    on_session_end: str = "TX0;"
    ptt: PttConfig = PttConfig()


class SessionManager:
    """One client at a time, like the real unit. A new login replaces the old."""

    def __init__(self, config: SessionConfig, first_session_id: int | None = None) -> None:
        self.config = config
        if first_session_id is None:
            first_session_id = 0x20 + secrets.randbelow(0x60)
        self._next_sid = first_session_id & 0xFF
        self.session: Session | None = None
        self._auth_blocked_until: dict[str, float] = {}
        self.ptt = PttGuard(config.ptt)

    def start(self, now: float) -> None:
        """Unkey the radio at startup: a crashed predecessor may have left it keyed."""
        self.ptt.arm_confirm(now)

    # ------------------------------------------------------------------ input

    def handle(self, port: Channel, addr: Address, packet: Packet, now: float) -> list[Action]:
        """Process one valid packet received on ``port`` from ``addr``."""
        if packet.msg_type.from_server:
            return []  # a server never accepts server-to-client messages

        if packet.msg_type is MsgType.AUTH:
            if port is not Channel.CTRL:
                return []
            return self._on_auth(addr, packet, now)

        s = self.session
        if s is None or addr[0] != s.client_ip:
            # Includes the five pre-auth keepalives: the real unit ignores them.
            return []

        s.last_seen = now
        s.addrs[port] = addr  # the unit answers the last-seen source address per port

        if packet.msg_type is MsgType.KEEPALIVE:
            if port is Channel.CTRL:
                return [self._send(Channel.CTRL, packet.channel, MsgType.KEEPALIVE_ACK, m.KEEPALIVE_ACK_BODY)]
            return []

        if packet.msg_type is MsgType.SETUP:
            return self._on_setup(port, packet)

        if packet.msg_type is MsgType.PORT_INIT:
            return self._on_port_init(port, packet)

        if packet.msg_type is MsgType.DATA:
            if port is Channel.CAT:
                return self._on_cat(packet, now)
            if port is Channel.AUDIO:
                return self._on_tx_audio(packet, now)
            return []

        return []

    def tick(self, now: float) -> list[Action]:
        """Call regularly. Ends a session whose client went quiet."""
        s = self.session
        if s is not None and now - s.last_seen > self.config.timeout:
            return self._end("timeout", now)
        was_keyed = self.ptt.keyed
        text = self.ptt.tick(now, s.last_seen if s is not None else None)
        return self._cat_actions(text, was_keyed)

    def cat_from_radio(self, text: str) -> list[Action]:
        """Forward one CAT frame from the radio to the client, if any."""
        self.ptt.from_radio(text)
        s = self.session
        if s is None or Channel.CAT not in s.channels_ready:
            return []
        body = m.build_cat_response(s.resp_seq.next(), text)
        return [self._send(Channel.CAT, Channel.CAT, MsgType.DATA_RESPONSE, body)]

    def audio_chunk(self, pcm: bytes) -> list[Action]:
        """Wrap 10 ms of 16 kHz stereo PCM (640 bytes) for the audio port."""
        s = self.session
        if s is None or Channel.AUDIO not in s.channels_ready:
            return []
        fmt = s.rx_encoder.format
        frame = m.AudioFrame(
            frame_seq=s.audio_seq.next(),
            pcm=s.rx_encoder(pcm),
            sample_rate=fmt.rate,
            param_a=s.audio_buffers[0],
            param_b=s.audio_buffers[1],
            codec=fmt.codec,
        )
        body = m.build_rx_audio(frame)
        return [self._send(Channel.AUDIO, Channel.AUDIO, MsgType.DATA_RESPONSE, body)]

    def scope_frame(self, body: bytes) -> list[Action]:
        """Send one 4096-byte scope body to the scope port."""
        s = self.session
        if s is None or Channel.SCOPE not in s.channels_ready:
            return []
        return [self._send(Channel.SCOPE, Channel.SCOPE, MsgType.DATA_RESPONSE, body)]

    def close(self, now: float = 0.0) -> list[Action]:
        return self._end("server shutdown", now) if self.session else []

    # -------------------------------------------------------------- internals

    def _send(self, port: Channel, channel_id: Channel, msg_type: MsgType, body: bytes) -> Send:
        s = self.session
        assert s is not None
        addr = s.addrs[port]
        return Send(port, addr, encode(s.seq[port].next(), channel_id, msg_type, body))

    def _on_auth(self, addr: Address, packet: Packet, now: float) -> list[Action]:
        ip = addr[0]
        if now < self._auth_blocked_until.get(ip, 0.0):
            return []
        try:
            req = m.parse_auth_request(packet.body)
        except ProtocolError as exc:
            log.debug("bad auth body from %s: %s", ip, exc)
            return []
        if not any(a.check(req.username, req.password) for a in self.config.accounts):
            log.warning("login failed for user %r from %s", req.username, ip)
            self._auth_blocked_until[ip] = now + self.config.auth_backoff
            return []  # the real unit stays silent on bad credentials

        actions: list[Action] = []
        if self.session is not None:
            actions += self._end("replaced by new login", now)

        sid = self._next_sid
        self._next_sid = (self._next_sid + 1) & 0xFF or 1
        self.session = Session(session_id=sid, client_ip=ip, username=req.username, last_seen=now)
        self.session.addrs[Channel.CTRL] = addr
        self.ptt.new_session()
        actions.append(SessionStarted(sid, ip, req.username))
        actions.append(
            self._send(
                Channel.CTRL,
                Channel.CTRL,
                MsgType.AUTH_RESPONSE,
                m.build_auth_response(sid, self.config.capabilities),
            )
        )
        return actions

    def _session_body(self, packet: Packet) -> m.SessionBody | None:
        try:
            body = m.parse_session_body(packet.body)
        except ProtocolError:
            return None
        assert self.session is not None
        if body.session_id != self.session.session_id:
            log.debug("packet for stale session 0x%02x dropped", body.session_id)
            return None
        return body

    def _on_setup(self, port: Channel, packet: Packet) -> list[Action]:
        if port is not Channel.CTRL:
            return []
        body = self._session_body(packet)
        if body is None or body.setup_id not in (SETUP_ID_CONTINUATION, SETUP_ID_CAT, SETUP_ID_AUDIO):
            return []
        # UNVERIFIED: the ack echoes the request's channel id.
        return [self._send(Channel.CTRL, packet.channel, MsgType.SETUP_ACK, m.SETUP_ACK_BODY)]

    def _on_port_init(self, port: Channel, packet: Packet) -> list[Action]:
        if port is Channel.CTRL or self._session_body(packet) is None:
            return []
        assert self.session is not None
        self.session.channels_ready.add(port)
        return [self._send(port, port, MsgType.PORT_INIT_ACK, m.PORT_INIT_ACK_BODY)]

    def _on_cat(self, packet: Packet, now: float) -> list[Action]:
        s = self.session
        assert s is not None
        try:
            cmd = m.parse_cat_command(packet.body)
        except ProtocolError:
            return []
        if cmd.session_id != s.session_id or not s.cat_dedup.is_new(cmd):
            return []
        s.channels_ready.add(Channel.CAT)
        was_keyed = self.ptt.keyed
        return self._cat_actions(self.ptt.from_client(cmd.text, now), was_keyed)

    def _cat_actions(self, text: str, was_keyed: bool) -> list[Action]:
        """CAT text for the radio, plus a TxState if the guard's state changed."""
        actions: list[Action] = [CatToRadio(text)] if text else []
        if self.ptt.keyed != was_keyed:
            actions.append(TxState(self.ptt.keyed))
        return actions

    def _on_tx_audio(self, packet: Packet, now: float) -> list[Action]:
        """Audio for the radio, played whether or not it transmits: that is up to CAT."""
        s = self.session
        assert s is not None
        try:
            audio = m.parse_tx_audio(packet.body)
        except ProtocolError as exc:
            log.debug("dropped TX audio: %s", exc)
            return []
        if audio.session_id != s.session_id:
            return []
        fmt = AudioFormat(audio.codec, audio.sample_rate)
        if not fmt.supported or audio.channels != 2:
            if not s.tx_audio_refused:
                s.tx_audio_refused = True
                log.warning("cannot use the client's audio: %s, %d channels", fmt, audio.channels)
            return []
        if not audio.data:
            self._on_audio_open(fmt, audio)
            return []
        # Clients send every audio packet twice. The copies have packet numbers
        # of their own, but the same contents.
        if packet.body == s.tx_audio_last:
            return []
        # Late packets would be out of place. After a pause the one-byte
        # packet number may have wrapped, so it says nothing then.
        recent = s.tx_audio_at is not None and now - s.tx_audio_at < 0.5
        if recent and (s.tx_audio_seq - packet.seq) & 0xFF < 16:
            return []
        s.tx_audio_last = packet.body
        s.tx_audio_seq = packet.seq
        s.tx_audio_at = now
        return [TxAudioToRadio(s.tx_decoder(fmt, audio.data))]

    def _on_audio_open(self, fmt: AudioFormat, audio: m.TxAudio) -> None:
        s = self.session
        assert s is not None
        buffers = (audio.send_buffer, audio.receive_buffer)
        encoder = RxEncoder(fmt)
        if (encoder.format, buffers) == (s.rx_encoder.format, s.audio_buffers):
            return  # the second copy, or what we do already
        log.info("client chose audio %s, buffers %g / %g ms", fmt, buffers[0] / 10, buffers[1] / 10)
        s.rx_encoder = encoder
        s.audio_buffers = buffers

    def _end(self, reason: str, now: float) -> list[Action]:
        s = self.session
        if s is None:
            return []
        self.session = None
        actions: list[Action] = [SessionEnded(s.session_id, reason)]
        was_keyed = self.ptt.keyed
        text = self.ptt.release(f"session ended ({reason})", now)
        actions += self._cat_actions(text, was_keyed)
        if self.config.on_session_end and self.config.on_session_end != text:
            actions.append(CatToRadio(self.config.on_session_end))
        return actions
