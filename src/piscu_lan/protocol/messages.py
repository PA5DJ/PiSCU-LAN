"""Plaintext message bodies of the SCU-LAN10 protocol.

Everything here works on *bodies* (already de-obfuscated). Use
:mod:`piscu_lan.protocol.framing` to turn a body into a datagram and back.
Builders and parsers exist for both directions, so the same code serves the
emulator (server) and test clients.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from .constants import (
    AUDIO_CHANNELS,
    AUDIO_INNER_HEADER_LEN,
    AUDIO_SAMPLE_RATE,
    AUDIO_TX_HEADER_LEN,
    AUTH_PREFIX,
    CREDENTIAL_FIELD_LEN,
    CREDENTIAL_MAX_LEN,
    DEFAULT_CAPABILITIES,
    FILE_CHUNK_HEADER_LEN,
    FILE_COMMAND,
    FILE_REQUEST_LEN,
    SCOPE_BODY_LEN,
    SETUP_ID_AUDIO,
    SETUP_ID_CAT,
    SETUP_ID_CONTINUATION,
    SETUP_MARKER,
)
from .framing import ProtocolError

_PAD3 = b"\x00\x00\x00"

#: Body of keepalives and of setup / port-init acks.
ZERO4 = b"\x00\x00\x00\x00"
KEEPALIVE_BODY = ZERO4
SETUP_ACK_BODY = ZERO4
PORT_INIT_ACK_BODY = ZERO4
#: The server acks a CTRL keepalive with a single zero byte, one on a data port with four.
KEEPALIVE_ACK_BODY = b"\x00"
DATA_KEEPALIVE_ACK_BODY = ZERO4
DISCONNECT_ACK_BODY = ZERO4


def _session_prefix(session_id: int) -> bytes:
    if not 0 <= session_id <= 0xFF:
        raise ValueError(f"session id out of range: {session_id}")
    return bytes((session_id,)) + _PAD3


def parse_disconnect(body: bytes) -> int:
    """The session id, which is in the second byte here: ``01 sid`` and seven zeros."""
    if len(body) < 2 or body[0] != 1:
        raise ProtocolError("unknown disconnect body")
    return body[1]


# --------------------------------------------------------------------------- auth


@dataclass(frozen=True, slots=True)
class AuthRequest:
    username: str
    password: str


def _credential_field(value: str) -> bytes:
    raw = value.encode("ascii")
    if len(raw) > CREDENTIAL_MAX_LEN:
        raise ValueError(f"credential longer than {CREDENTIAL_MAX_LEN} characters")
    return raw.ljust(CREDENTIAL_FIELD_LEN, b"\x00")


def _parse_credential(field: bytes) -> str:
    return field.split(b"\x00", 1)[0].decode("ascii", errors="replace")


def build_auth_request(username: str, password: str) -> bytes:
    """68-byte auth body: ``01 00`` + username[33] + password[33]."""
    return AUTH_PREFIX + _credential_field(username) + _credential_field(password)


def parse_auth_request(body: bytes) -> AuthRequest:
    expected = len(AUTH_PREFIX) + 2 * CREDENTIAL_FIELD_LEN
    if len(body) != expected:
        raise ProtocolError(f"auth body is {len(body)} bytes, expected {expected}")
    if body[:2] != AUTH_PREFIX:
        raise ProtocolError(f"unexpected auth prefix {body[:2].hex()}")
    user = body[2 : 2 + CREDENTIAL_FIELD_LEN]
    pw = body[2 + CREDENTIAL_FIELD_LEN :]
    return AuthRequest(_parse_credential(user), _parse_credential(pw))


@dataclass(frozen=True, slots=True)
class AuthResponse:
    session_id: int
    capabilities: bytes


def build_auth_response(session_id: int, capabilities: bytes = DEFAULT_CAPABILITIES) -> bytes:
    """14-byte body: session id, 8 zero bytes, 5 capability bytes."""
    if len(capabilities) != 5:
        raise ValueError("capabilities must be 5 bytes")
    return _session_prefix(session_id)[:1] + bytes(8) + bytes(capabilities)


def parse_auth_response(body: bytes) -> AuthResponse:
    if len(body) != 14:
        raise ProtocolError(f"auth response is {len(body)} bytes, expected 14")
    return AuthResponse(session_id=body[0], capabilities=bytes(body[9:14]))


# -------------------------------------------------------------------------- setup


@dataclass(frozen=True, slots=True)
class SessionBody:
    """A body that starts with ``[sid, 0, 0, 0]`` (setup, port-init)."""

    session_id: int
    rest: bytes

    @property
    def setup_id(self) -> int | None:
        """``0x51`` continuation, ``0x52`` CAT, ``0x53`` audio; None if absent."""
        if len(self.rest) >= 2 and self.rest[1] == SETUP_MARKER:
            return self.rest[0]
        return None


def parse_session_body(body: bytes) -> SessionBody:
    if len(body) < 4:
        raise ProtocolError(f"body too short for a session id: {len(body)} bytes")
    return SessionBody(session_id=body[0], rest=bytes(body[4:]))


def build_continuation(session_id: int) -> bytes:
    """Phase 4 body (sent as SETUP on the CAT channel id, to the CTRL port)."""
    return _session_prefix(session_id) + bytes(
        (SETUP_ID_CONTINUATION, SETUP_MARKER, 0x00, 0x96, 0x00, 0x00)
    )


def build_setup(session_id: int, setup_id: int) -> bytes:
    """Phase 5 CTRL setup body for CAT (``0x52``) or audio (``0x53``)."""
    if setup_id not in (SETUP_ID_CAT, SETUP_ID_AUDIO):
        raise ValueError(f"unknown setup id 0x{setup_id:02x}")
    return _session_prefix(session_id) + bytes((setup_id, SETUP_MARKER))


def build_port_init(session_id: int) -> bytes:
    """Phase 5 port-init body, sent to the data port itself."""
    return _session_prefix(session_id)


# -------------------------------------------------------------------- file upload


@dataclass(frozen=True, slots=True)
class FileChunk:
    number: int  # counts from 1
    data: bytes
    last: bool


def build_file_request(session_id: int, name: str) -> bytes:
    return (_session_prefix(session_id) + ZERO4 + FILE_COMMAND + name.encode("ascii")).ljust(FILE_REQUEST_LEN, b"\x00")


def build_file_chunk(session_id: int, number: int, data: bytes, block_size: int = 256) -> bytes:
    return (
        _session_prefix(session_id)
        + number.to_bytes(4, "little")
        + bytes(2)
        + len(data).to_bytes(2, "little")
        + block_size.to_bytes(2, "little")
        + bytes(2)
        + data
    )


def parse_file_message(body: bytes) -> str | FileChunk:
    """A DATA body on the CTRL port: the name of the file that comes, or a piece of it."""
    if len(body) < 8:
        raise ProtocolError(f"file message too short: {len(body)} bytes")
    number = int.from_bytes(body[4:8], "little")
    if number == 0:
        if not body[8:].startswith(FILE_COMMAND):
            raise ProtocolError("unknown CTRL command")
        return _parse_credential(body[8 + len(FILE_COMMAND) :])
    if len(body) < FILE_CHUNK_HEADER_LEN:
        raise ProtocolError(f"file chunk too short: {len(body)} bytes")
    data = bytes(body[FILE_CHUNK_HEADER_LEN:])
    length = int.from_bytes(body[10:12], "little")
    if length != len(data):
        raise ProtocolError(f"file chunk holds {len(data)} bytes, header says {length}")
    # UNVERIFIED: only a one-chunk file has been seen; 256 looks like the block size.
    return FileChunk(number, data, last=length < int.from_bytes(body[12:14], "little"))


def build_file_text(session_id: int, text: str) -> bytes:
    """The unit's answers ``Ready`` and ``Receive``."""
    return _session_prefix(session_id) + ZERO4 + text.encode("ascii") + b"\x00"


def build_file_chunk_ack(session_id: int, number: int) -> bytes:
    return _session_prefix(session_id) + number.to_bytes(4, "little") + ZERO4 + b"\x02\x00\x00\x00"


def parse_cat_table(data: bytes) -> dict[str, int]:
    """Lines ``length,prefix length,prefix``, e.g. ``16,3,SPM``. Skips what it cannot read."""
    table = {}
    for line in data.decode("latin-1").splitlines():
        length, _, rest = line.partition(",")
        size, _, prefix = rest.partition(",")
        if length.isdecimal() and size.isdecimal() and prefix and len(prefix) == int(size) < int(length) <= 65536:
            table[prefix] = int(length)
    return table


# ---------------------------------------------------------------------------- CAT
#
# latin-1 maps every byte to one character and back: some commands and answers
# (``SPr``, ``SPM``) carry binary data.


@dataclass(frozen=True, slots=True)
class CatCommand:
    """Client to server CAT body."""

    session_id: int
    cmd_seq: int
    text: str


@dataclass(frozen=True, slots=True)
class CatResponse:
    """Server to client CAT body."""

    resp_seq: int
    text: str


def build_cat_command(session_id: int, cmd_seq: int, text: str) -> bytes:
    """``[sid, 0,0,0, cmd_seq, 0,0,0] + ASCII``."""
    return _session_prefix(session_id) + bytes((cmd_seq & 0xFF,)) + _PAD3 + text.encode("latin-1", errors="replace")


def parse_cat_command(body: bytes) -> CatCommand:
    if len(body) < 8:
        raise ProtocolError(f"CAT command body too short: {len(body)} bytes")
    return CatCommand(
        session_id=body[0],
        cmd_seq=body[4],
        text=body[8:].decode("latin-1"),
    )


def build_cat_response(resp_seq: int, text: str) -> bytes:
    """``[resp_seq, 0,0,0] + ASCII``."""
    return bytes((resp_seq & 0xFF,)) + _PAD3 + text.encode("latin-1", errors="replace")


def parse_cat_response(body: bytes) -> CatResponse:
    if len(body) < 4:
        raise ProtocolError(f"CAT response body too short: {len(body)} bytes")
    return CatResponse(resp_seq=body[0], text=body[4:].decode("latin-1"))


def split_cat(text: str) -> list[str]:
    """Split ``"FA;MD0;"`` into ``["FA;", "MD0;"]``. A trailing fragment is kept."""
    parts = [p + ";" for p in text.split(";")]
    if parts and parts[-1] == ";":
        parts.pop()
    elif parts:
        parts[-1] = parts[-1][:-1]
    return [p for p in parts if p]


class CatDeduplicator:
    """Clients send every CAT command twice with the same ``cmd_seq``.

    :meth:`is_new` returns True only for the first copy. A program that sends
    from two threads mixes the copies (1, 2, 1, 2), so a few are remembered.
    """

    __slots__ = ("_recent",)

    def __init__(self) -> None:
        self._recent: deque[CatCommand] = deque(maxlen=8)

    def is_new(self, cmd: CatCommand) -> bool:
        if cmd in self._recent or (self._recent and cmd.cmd_seq == self._recent[-1].cmd_seq):
            return False
        self._recent.append(cmd)
        return True

    def reset(self) -> None:
        self._recent.clear()


# -------------------------------------------------------------------------- audio


@dataclass(frozen=True, slots=True)
class AudioFrame:
    """One RX audio packet: 10 ms, interleaved stereo. ``pcm`` is u-Law if codec is 3."""

    frame_seq: int  # 16 bits
    pcm: bytes
    sample_rate: int = AUDIO_SAMPLE_RATE
    param_a: int = 2000
    param_b: int = 1000
    levels: tuple[int, int] = (100, 100)
    codec: int = 1


def build_rx_audio(frame: AudioFrame) -> bytes:
    """24-byte inner header + audio: 664 bytes for 10 ms of PCM 16 kHz."""
    header = (
        (frame.frame_seq & 0xFFFF).to_bytes(2, "little")
        + bytes((frame.codec, AUDIO_CHANNELS))
        + frame.sample_rate.to_bytes(4, "little")
        + b"\x01"
        + bytes(7)
        + frame.param_a.to_bytes(2, "little")
        + frame.param_b.to_bytes(2, "little")
        + bytes(frame.levels)
        + len(frame.pcm).to_bytes(2, "little")
    )
    assert len(header) == AUDIO_INNER_HEADER_LEN
    return header + frame.pcm


def parse_rx_audio(body: bytes) -> AudioFrame:
    if len(body) < AUDIO_INNER_HEADER_LEN:
        raise ProtocolError(f"audio body too short: {len(body)} bytes")
    pcm_len = int.from_bytes(body[22:24], "little")
    pcm = body[AUDIO_INNER_HEADER_LEN : AUDIO_INNER_HEADER_LEN + pcm_len]
    if len(pcm) != pcm_len:
        raise ProtocolError(f"audio body holds {len(pcm)} PCM bytes, header says {pcm_len}")
    return AudioFrame(
        frame_seq=int.from_bytes(body[0:2], "little"),
        pcm=bytes(pcm),
        sample_rate=int.from_bytes(body[4:8], "little"),
        param_a=int.from_bytes(body[16:18], "little"),
        param_b=int.from_bytes(body[18:20], "little"),
        levels=(body[20], body[21]),
        codec=body[2],
    )


@dataclass(frozen=True, slots=True)
class TxAudio:
    """A packet from the client on the audio port.

    With data it is audio for the radio. Without, it is the "audio open"
    that chooses the format and the buffers for the session.
    """

    session_id: int
    frame_seq: int  # the low byte: what the next one means differs per client
    codec: int  # 1 = PCM, 3 = u-Law
    channels: int
    sample_rate: int
    send_buffer: int  # in 0.1 ms, like the RX header's 2000 / 1000
    receive_buffer: int
    data: bytes


def build_tx_audio(session_id: int, frame: AudioFrame) -> bytes:
    """The usual ``[sid, 0,0,0]`` prefix + an RX-shaped body: 668 bytes for PCM 16 kHz."""
    return _session_prefix(session_id) + build_rx_audio(frame)


def build_audio_open(session_id: int, codec: int, sample_rate: int, send_ms: int = 200, receive_ms: int = 100) -> bytes:
    """28 bytes, as ShackAssistant and RemoteShareManaged send it after the handshake."""
    body = bytearray(AUDIO_TX_HEADER_LEN)
    body[0], body[6], body[7], body[12] = session_id, codec, AUDIO_CHANNELS, 1
    body[8:12] = sample_rate.to_bytes(4, "little")
    body[20:22] = (send_ms * 10).to_bytes(2, "little")
    body[22:24] = (receive_ms * 10).to_bytes(2, "little")
    body[24:26] = b"\x64\x64"
    return bytes(body)


def parse_tx_audio(body: bytes) -> TxAudio:
    if len(body) < AUDIO_TX_HEADER_LEN:
        raise ProtocolError(f"TX audio body too short: {len(body)} bytes")
    data = bytes(body[AUDIO_TX_HEADER_LEN:])
    length = int.from_bytes(body[26:28], "little")
    if length != len(data):
        raise ProtocolError(f"TX audio body holds {len(data)} bytes, header says {length}")
    return TxAudio(
        session_id=body[0],
        frame_seq=body[4],
        codec=body[6],
        channels=body[7],
        sample_rate=int.from_bytes(body[8:12], "little"),
        send_buffer=int.from_bytes(body[20:22], "little"),
        receive_buffer=int.from_bytes(body[22:24], "little"),
        data=data,
    )


# -------------------------------------------------------------------------- scope


def build_scope(data: bytes) -> bytes:
    """A 4096-byte scope body. Shorter data is padded with 0xFF (no signal)."""
    if len(data) > SCOPE_BODY_LEN:
        raise ValueError(f"scope data longer than {SCOPE_BODY_LEN} bytes")
    return bytes(data) + b"\xff" * (SCOPE_BODY_LEN - len(data))


def find_spectrum_end(body: bytes) -> int:
    """The spec's boundary-marker heuristic, kept for diagnostics only.

    First byte <= 1 between 500 and 3000, else the first 64-byte block
    averaging above 225, else 2000. It finds 1700 on an FTdx101 (byte 1700 is
    the always-``01`` DC point of the AF-FFT) but 850 on an FTDX10, whose
    bytes 850-1699 are zero. Use :func:`scope_main_row` instead.
    """
    for i in range(500, min(len(body), 3000)):
        if body[i] <= 1:
            return i
    block = 64
    for start in range(500, min(len(body) - block, 3000), block):
        if sum(body[start : start + block]) / block > 225:
            return max(100, start - 100)
    return min(len(body), 2000)


#: Points per receiver in a scope frame.
SCOPE_ROW_LEN = 850


def scope_main_row(body: bytes) -> bytes:
    """Main receiver's scope row: bytes 0-849, low frequency first.

    Inverted (0 = strongest). Same place on the FTdx101 and FTDX10, measured
    from the ACC socket by the Yaesu_ACC_Spectrum project.
    """
    return bytes(body[:SCOPE_ROW_LEN])


#: The spans in Hz, by SS05 index (the same on all models).
SCOPE_SPANS = (1_000, 2_000, 5_000, 10_000, 20_000, 50_000, 100_000, 200_000, 500_000, 1_000_000)
#: Points at each end of a row that lie outside the span: measured by ShackAssistant on the FTDX10. The
#: FTDX101 capture has the same: there MAIN and SUB show the same signals 81 points apart, which is what
#: their VFOs differ (20.56 kHz of 200 kHz) over 792 points. Taken for the FT-710 too.
SCOPE_HIDDEN = 29
#: Scope modes by the high nibble of the span byte.
SCOPE_MODES = {0: "CENTER", 4: "CURSOR", 8: "FIX"}
#: P3 of SS06: 0-2 3DSS, 3-5 waterfall CENTER, 6-8 CURSOR, 9-B FIX.
_SS06_MODES = {n: ("CENTER", "CURSOR", "FIX")[n if n < 3 else (n - 3) // 3] for n in range(12)}



@dataclass(frozen=True)
class ScopeRange:
    """What a frame shows: the span covers points SCOPE_HIDDEN .. 850 - SCOPE_HIDDEN."""

    low: int  # Hz at the first visible point
    high: int  # Hz at the last
    mode: str
    filter: int = 0  # Hz at the middle of the receive filter, 0 if not known


@dataclass(frozen=True)
class ScopeLayout:
    """Where the frame of one receiver has its fields. Frequencies are big-endian Hz."""

    span: int  # the span index, in the low nibble
    filter: int
    vfo: int
    centre: int  # the middle of the picture in CENTER: the filter or, by the menu SCOPE CTR, the carrier
    left: int  # the left edge in CURSOR and FIX
    row: int = 0  # the first of the 850 points
    af: int = 1700  # the first of the 200 points of the audio spectrum
    mode: int = 0  # the byte with the mode; 0 = the high nibble of the span byte
    modes: dict[int, str] = field(default_factory=lambda: SCOPE_MODES)
    vfo_bcd: bool = False  # the VFO as five bytes of decimal digits


FTDX10_SCOPE = ScopeLayout(span=0x0BD6, filter=0x0BDA, vfo=0x0BDE, centre=0x0BE2, left=0x0BE6)
#: Per model, one layout per receiver. FTDX10: measured. FTDX101 MAIN and SUB: read from one capture
#: (tests/data), with both in CENTER at 200 kHz and mode nibble 4; the other values are SS06's, not seen yet.
#: SUB's block repeats MAIN's VFO, so SUB's own comes from the memory-like record before it.
#: FT-710: from wfview, whose author reads that radio (span, mode, left edge and the three frequencies before it).
_FTDX101_SCOPE = (
    ScopeLayout(span=3062, filter=3064, vfo=3068, centre=3072, left=3076, modes=_SS06_MODES),
    ScopeLayout(span=3084, filter=3086, vfo=3008, centre=3094, left=3098, row=850, af=2300, modes=_SS06_MODES, vfo_bcd=True),
)
SCOPE_LAYOUTS = {
    "FTDX10": (FTDX10_SCOPE,),
    "FTDX101D": _FTDX101_SCOPE,
    "FTDX101MP": _FTDX101_SCOPE,
    "FT-710": (ScopeLayout(span=2932, filter=3032, vfo=3036, centre=3040, left=3044, mode=2952,
                           modes={0: "CENTER", 1: "CURSOR", 2: "FIX"}),),
}


def scope_vfo(body: bytes, layout: ScopeLayout = FTDX10_SCOPE) -> int:
    """The receiver's VFO in Hz; 0 if the frame has none that makes sense."""
    if layout.vfo_bcd:
        digits = body[layout.vfo : layout.vfo + 5].hex()
        hz = int(digits) if len(digits) == 10 and digits.isdigit() else 0
    else:
        hz = int.from_bytes(body[layout.vfo : layout.vfo + 4], "big")
    return hz if 30_000 <= hz <= 75_000_000 else 0  # the radios' tuning range


def scope_range(body: bytes, layout: ScopeLayout = FTDX10_SCOPE, mode: str = "", span: int | None = None) -> ScopeRange | None:
    """The frame's own range; None if the block is missing or makes no sense.

    ``mode`` and ``span`` (the SS05 index): where they are known better than from the frame. In CENTER the picture is
    centred on the drawn centre (on the FTDX10 the filter centre on receive, the carrier on
    transmit); in CURSOR and FIX it starts at the left edge.
    """
    if len(body) < layout.left + 4:
        return None
    if span is None:
        span = body[layout.span] & 0x0F
    mode = mode or layout.modes.get(body[layout.mode] if layout.mode else body[layout.span] >> 4, "")
    if span >= len(SCOPE_SPANS) or not mode:
        return None

    def hz(at: int) -> int:
        return int.from_bytes(body[at : at + 4], "big")

    width = SCOPE_SPANS[span]
    low = hz(layout.centre) - width // 2 if mode == "CENTER" else hz(layout.left)
    if low < 0 or not 30_000 <= low + width // 2 <= 75_000_000:  # the radio's tuning range
        return None
    middle = hz(layout.filter)
    if not low - width <= middle <= low + 2 * width:  # far off the picture: not a filter centre
        middle = 0
    return ScopeRange(low, low + width, mode, middle)


def scope_af(body: bytes, layout: ScopeLayout = FTDX10_SCOPE) -> bytes:
    """The receiver's audio spectrum (AF-FFT): 200 points, inverted like the row, from 0 to 4000 Hz, 20 Hz a
    point; point 0 is the DC point. Seen in both captures: on the FTDX10 a 1000 Hz tone peaks at point 49, on
    the FTDX101 the RTTY filter 105 Hz from the VFO passes around 2230 Hz (2125 + 105)."""
    return bytes(body[layout.af : layout.af + 200]) if len(body) >= layout.af + 200 else b""



def scope_sub_row(body: bytes) -> bytes:
    """Sub receiver's row: bytes 850-1699 (all zero on an FTDX10)."""
    return bytes(body[SCOPE_ROW_LEN : 2 * SCOPE_ROW_LEN])
