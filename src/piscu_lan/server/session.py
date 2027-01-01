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
from dataclasses import dataclass, field

from ..audio.formats import AudioFormat, RxEncoder, TxDecoder
from ..protocol import Channel, MsgType, Packet, ProtocolError, SeqCounter, encode
from ..protocol import messages as m
from ..protocol.constants import (
    CAT_TABLE_FILE,
    DEFAULT_CAPABILITIES,
    SETUP_ID_AUDIO,
    SETUP_ID_CAT,
    SETUP_ID_CONTINUATION,
)
from .ptt import PttConfig, PttGuard

log = logging.getLogger(__name__)

#: Seconds the web panel has to answer somebody who wants to connect. No answer is a yes: that one logged in with
#: the right password, and there is nobody at the page.
ASK_TIME = 30.0
#: A program that was declined and keeps trying asks nothing new until it was quiet this long (s).
DECLINED_QUIET = 15.0
#: A login is still worth an answer for this long (s); after that the program gave up and has to try again.
LOGIN_WAITS = 5.0

#: Largest file a client may upload, in bytes.
MAX_UPLOAD = 16384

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
class CatToSerial:
    """A CAT answer for the client on the serial link (Bluetooth)."""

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


@dataclass(frozen=True, slots=True)
class CatTable:
    """The client's list of CAT answers with binary data: prefix -> length."""

    lengths: dict[str, int]


Action = Send | CatToRadio | CatToSerial | SessionStarted | SessionEnded | TxState | TxAudioToRadio | CatTable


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
    audio_seq: int = 0  # 16 bits
    channels_ready: set[Channel] = field(default_factory=set)
    setup_acked: set[Channel] = field(default_factory=set)
    tx_audio_seq: int = 0
    upload_name: str = ""
    upload: bytearray = field(default_factory=bytearray)
    tx_audio_at: float | None = None  # time of the last TX audio packet
    tx_audio_refused: bool = False
    tx_audio_last: bytes = b""
    tx_decoder: TxDecoder = field(default_factory=TxDecoder)
    rx_encoder: RxEncoder = field(default_factory=lambda: RxEncoder(AudioFormat()))
    audio_open: tuple = ()  # what the client last chose, for the log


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


@dataclass
class Request:
    """A client that wants the radio while the web panel has it."""

    who: str
    since: float
    seen: float  # its last login
    login: tuple[Address, Packet] | None = None  # to answer after a "yes"; None on the serial link


class SessionManager:
    """One client at a time, like the real unit. A new login replaces the old.

    The client can also be a program on a serial link (Bluetooth), with CAT
    only. Then the network has to wait, and the other way around.

    Or the radio panel of the web interface, after "Start control": it ends the
    network session or serial link that has the radio. Who wants to connect
    after that is a ``request``, for the panel to accept or decline.
    """

    def __init__(self, config: SessionConfig, first_session_id: int | None = None) -> None:
        self.config = config
        if first_session_id is None:
            first_session_id = 1  # as the real unit after power-up
        self._next_sid = first_session_id & 0xFF
        self.session: Session | None = None
        self.serial = ""  # name of the client on the serial link
        self.web = ""  # who has the radio through the web panel
        self.web_seen = 0.0  # the web panel's last sign of life, for the PTT guard
        self.request: Request | None = None  # who wants the radio while the web panel has it
        self._declined: dict[str, float] = {}  # who was declined, and when that one last tried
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
            return [self._send(port, port, MsgType.KEEPALIVE_ACK, m.DATA_KEEPALIVE_ACK_BODY)]

        if packet.msg_type is MsgType.DISCONNECT:
            return self._on_disconnect(port, packet, now)

        if packet.msg_type is MsgType.SETUP:
            return self._on_setup(port, packet)

        if packet.msg_type is MsgType.PORT_INIT:
            return self._on_port_init(port, packet)

        if packet.msg_type is MsgType.DATA:
            if port is Channel.CAT:
                return self._on_cat(packet, now)
            if port is Channel.AUDIO:
                return self._on_tx_audio(packet, now)
            if port is Channel.CTRL:
                return self._on_file(packet)
            return []

        return []

    def tick(self, now: float) -> list[Action]:
        """Call regularly. Ends a session whose client went quiet."""
        s = self.session
        if s is not None and now - s.last_seen > self.config.timeout:
            return self._end("timeout", now)
        was_keyed = self.ptt.keyed
        seen = s.last_seen if s is not None else self.web_seen if self.web else None
        text = self.ptt.tick(now, seen)
        actions = self._cat_actions(text, was_keyed)
        if self.request is not None and now - self.request.since >= ASK_TIME:
            actions += self.answer(True, now)  # nobody at the page
        return actions

    def cat_from_radio(self, text: str) -> list[Action]:
        """Forward one CAT frame from the radio to the client, if any."""
        own = self.ptt.from_radio(text)
        if self.serial:
            # Such a program expects only the answers to its own questions.
            return [] if own else [CatToSerial(text)]
        s = self.session
        if s is None or Channel.CAT not in s.channels_ready:
            return []
        body = m.build_cat_response(s.resp_seq.next(), text)
        return self._send_twice(Channel.CAT, body)

    def audio_chunk(self, pcm: bytes) -> list[Action]:
        """Wrap 10 ms of 16 kHz stereo PCM (640 bytes) for the audio port."""
        s = self.session
        if s is None or Channel.AUDIO not in s.channels_ready:
            return []
        fmt = s.rx_encoder.format
        frame = m.AudioFrame(
            frame_seq=s.audio_seq,
            pcm=s.rx_encoder(pcm),
            sample_rate=fmt.rate,
            codec=fmt.codec,
        )
        s.audio_seq = (s.audio_seq + 1) & 0xFFFF
        return self._send_twice(Channel.AUDIO, m.build_rx_audio(frame))

    def scope_frame(self, body: bytes) -> list[Action]:
        """Send one 4096-byte scope body to the scope port."""
        s = self.session
        if s is None or Channel.SCOPE not in s.channels_ready:
            return []
        return [self._send(Channel.SCOPE, Channel.SCOPE, MsgType.DATA_RESPONSE, body)]

    def close(self, now: float = 0.0) -> list[Action]:
        return self.serial_close(now) if self.serial else self._end("server shutdown", now)

    # ------------------------------------------------------------ serial link

    def web_take(self, name: str, now: float) -> list[Action]:
        """The web panel takes the radio: the network session ends, the serial link is let go (the
        server closes it). Until web_release, other clients have to ask."""
        actions: list[Action] = []
        if self.session is not None:
            log.warning("the web panel takes the radio from %s", self.session.username)
            actions += self._end("taken over by the web panel", now)
        if self.serial:
            log.warning("the web panel takes the radio from %s on Bluetooth", self.serial)
            actions += self.serial_close(now)
        self.request = None
        self._declined.clear()
        self.web = name or "web"  # never empty: empty means free
        self.web_seen = now
        self.ptt.new_session()
        return actions

    def web_ptt(self, on: bool, now: float) -> list[Action]:
        """PTT from the web panel, through the same guard as a client's TX1;/TX0;. Only while it has the radio."""
        if not self.web:
            return []
        self.web_seen = now
        was_keyed = self.ptt.keyed
        return self._cat_actions(self.ptt.from_client("TX1;" if on else "TX0;", now), was_keyed)

    def web_alive(self, now: float) -> None:
        """The web panel still holds PTT: without this the guard ends the transmission (link_timeout)."""
        self.web_seen = now

    def web_stop(self, reason: str, now: float) -> list[Action]:
        """End the web panel's transmission; it must unkey before it can key again."""
        if not self.web:
            return []
        was_keyed = self.ptt.keyed
        return self._cat_actions(self.ptt.release(reason, now), was_keyed)

    def web_release(self, now: float = 0.0) -> list[Action]:
        """The web panel lets go of the radio: a transmission of its own stops. Nothing when it does
        not have the radio (any more): the transmission is then another client's."""
        if not self.web:
            return []
        self.web = ""
        self.request = None
        return self._unkey("the web panel let go of the radio", now)

    def ask(self, who: str, now: float, login: tuple[Address, Packet] | None = None) -> None:
        """Somebody with a right to the radio wants it while the web panel has it. Programs repeat
        their login: that is the same request, and after a "no" not a new one until it was quiet for a while."""
        if who in self._declined:
            quiet = now - self._declined[who]
            self._declined[who] = now
            if quiet < DECLINED_QUIET:
                return
            del self._declined[who]
        if self.request is None:
            log.info("%s wants to connect: asking the web panel of %s", who, self.web)
            self.request = Request(who, now, now, login)
        elif self.request.who == who:
            self.request.seen, self.request.login = now, login

    def answer(self, yes: bool, now: float) -> list[Action]:
        """The answer to ``request``. Yes: the web panel loses the radio, and a login of just now is answered."""
        r, self.request = self.request, None
        if r is None or not self.web:
            return []
        log.info("%s may %s", r.who, "connect: the web panel lets go of the radio" if yes else "not connect")
        if not yes:
            self._declined[r.who] = now
            return []
        actions = self.web_release(now)
        if r.login is not None and now - r.seen < LOGIN_WAITS:
            actions += self._on_auth(*r.login, now)
        return actions

    def serial_open(self, name: str) -> bool:
        """A program connected on the serial link. False: the radio is in use."""
        if self.web:
            return False
        if self.session is not None or self.serial:
            return False
        self.serial = name
        self.ptt.new_session()
        return True

    def serial_data(self, data: bytes, now: float) -> list[Action]:
        was_keyed = self.ptt.keyed
        return self._cat_actions(self.ptt.from_client(data.decode("latin-1"), now), was_keyed)

    def serial_close(self, now: float) -> list[Action]:
        self.serial = ""
        return self._unkey("the serial link closed", now)

    # -------------------------------------------------------------- internals

    def _send(
        self, port: Channel, channel_id: Channel, msg_type: MsgType, body: bytes, counter: Channel | None = None
    ) -> Send:
        """``counter``: whose packet numbers to use, if not the port's own."""
        s = self.session
        assert s is not None
        addr = s.addrs[port]
        return Send(port, addr, encode(s.seq[counter or port].next(), channel_id, msg_type, body))

    def _send_twice(self, port: Channel, body: bytes) -> list[Action]:
        """The unit sends CAT and audio twice, in case one gets lost. Clients drop the copy."""
        return [self._send(port, port, MsgType.DATA_RESPONSE, body) for _ in range(2)]

    def _on_disconnect(self, port: Channel, packet: Packet, now: float) -> list[Action]:
        assert self.session is not None
        try:
            if port is not Channel.CTRL or m.parse_disconnect(packet.body) != self.session.session_id:
                return []
        except ProtocolError:
            return []
        ack = self._send(Channel.CTRL, packet.channel, MsgType.DISCONNECT_ACK, m.DISCONNECT_ACK_BODY)
        return [ack, *self._end("client disconnected", now)]

    def _on_file(self, packet: Packet) -> list[Action]:
        """Yaesu's software uploads its ``catcmd_table`` first and waits for these answers."""
        s = self.session
        assert s is not None
        if self._session_body(packet) is None:
            return []
        try:
            message = m.parse_file_message(packet.body)
        except ProtocolError as exc:
            log.debug("dropped CTRL data: %s", exc)
            return []

        def answer(body: bytes) -> Send:
            return self._send(Channel.CTRL, Channel.CTRL, MsgType.DATA_RESPONSE, body)

        if isinstance(message, str):
            s.upload_name = message
            s.upload.clear()
            return [answer(m.build_file_text(s.session_id, "Ready"))]
        if not s.upload_name:
            return []
        if len(s.upload) + len(message.data) > MAX_UPLOAD:
            log.warning("file %r from the client is too large", s.upload_name)
            s.upload_name = ""
            return []
        s.upload += message.data
        actions: list[Action] = [answer(m.build_file_chunk_ack(s.session_id, message.number))]
        if message.last:
            actions.append(answer(m.build_file_text(s.session_id, "Receive")))
            if s.upload_name == CAT_TABLE_FILE and (table := m.parse_cat_table(bytes(s.upload))):
                actions.append(CatTable(table))
            s.upload_name = ""
        return actions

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
        if self.serial:
            log.warning("login from %s refused: the radio is in use by %s", ip, self.serial)
            return []

        if self.web:
            self.ask(f"{req.username} from {ip}", now, (addr, packet))
            return []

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
        # The real unit answers the software's repeated setup only once per channel, with that
        # channel's packet numbers (1 here, 2 for the port init that follows).
        s = self.session
        assert s is not None
        if packet.channel in s.setup_acked:
            return []
        s.setup_acked.add(packet.channel)
        return [self._send(Channel.CTRL, packet.channel, MsgType.SETUP_ACK, m.SETUP_ACK_BODY, counter=packet.channel)]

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
        # Late packets would be out of place. The packet number cannot tell:
        # Yaesu's software does not count it up one by one. The frame number
        # it can, but after a pause that byte may have wrapped.
        recent = s.tx_audio_at is not None and now - s.tx_audio_at < 0.5
        if recent and 0 < (s.tx_audio_seq - audio.frame_seq) & 0xFF < 16:
            return []
        s.tx_audio_last = packet.body
        s.tx_audio_seq = audio.frame_seq
        s.tx_audio_at = now
        return [TxAudioToRadio(s.tx_decoder(fmt, audio.data))]

    def _on_audio_open(self, fmt: AudioFormat, audio: m.TxAudio) -> None:
        s = self.session
        assert s is not None
        chosen = (fmt, audio.send_buffer, audio.receive_buffer)
        if chosen == s.audio_open:
            return  # the second copy
        log.info("client chose audio %s, buffers %g / %g ms", fmt, chosen[1] / 10, chosen[2] / 10)
        s.audio_open = chosen
        encoder = RxEncoder(fmt)
        if encoder.format != s.rx_encoder.format:
            s.rx_encoder = encoder

    def _end(self, reason: str, now: float) -> list[Action]:
        s = self.session
        if s is None:
            return []
        self.session = None
        return [SessionEnded(s.session_id, reason), *self._unkey(f"session ended ({reason})", now)]

    def _unkey(self, reason: str, now: float) -> list[Action]:
        """The client is gone: make sure the radio does not transmit."""
        was_keyed = self.ptt.keyed
        text = self.ptt.release(reason, now)
        actions = self._cat_actions(text, was_keyed)
        if self.config.on_session_end and self.config.on_session_end != text:
            actions.append(CatToRadio(self.config.on_session_end))
        return actions
