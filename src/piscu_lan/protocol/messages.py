"""Plaintext message bodies of the SCU-LAN10 protocol.

Everything here works on *bodies* (already de-obfuscated). Use
:mod:`piscu_lan.protocol.framing` to turn a body into a datagram and back.
Builders and parsers exist for both directions, so the same code serves the
emulator (server) and test clients.
"""

from __future__ import annotations

from dataclasses import dataclass

from .constants import (
    AUDIO_FORMAT_ID,
    AUDIO_INNER_HEADER_LEN,
    AUDIO_PCM_LEN,
    AUDIO_SAMPLE_RATE,
    AUDIO_TX_BODY_LEN,
    AUTH_PREFIX,
    CREDENTIAL_FIELD_LEN,
    CREDENTIAL_MAX_LEN,
    DEFAULT_CAPABILITIES,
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
#: The server acks a CTRL keepalive with a single zero byte.
KEEPALIVE_ACK_BODY = b"\x00"


def _session_prefix(session_id: int) -> bytes:
    if not 0 <= session_id <= 0xFF:
        raise ValueError(f"session id out of range: {session_id}")
    return bytes((session_id,)) + _PAD3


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


# ---------------------------------------------------------------------------- CAT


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
    return _session_prefix(session_id) + bytes((cmd_seq & 0xFF,)) + _PAD3 + text.encode("ascii")


def parse_cat_command(body: bytes) -> CatCommand:
    if len(body) < 8:
        raise ProtocolError(f"CAT command body too short: {len(body)} bytes")
    return CatCommand(
        session_id=body[0],
        cmd_seq=body[4],
        text=body[8:].decode("ascii", errors="replace"),
    )


def build_cat_response(resp_seq: int, text: str) -> bytes:
    """``[resp_seq, 0,0,0] + ASCII``."""
    return bytes((resp_seq & 0xFF,)) + _PAD3 + text.encode("ascii")


def parse_cat_response(body: bytes) -> CatResponse:
    if len(body) < 4:
        raise ProtocolError(f"CAT response body too short: {len(body)} bytes")
    return CatResponse(resp_seq=body[0], text=body[4:].decode("ascii", errors="replace"))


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

    :meth:`is_new` returns True only for the first copy.
    """

    __slots__ = ("_last",)

    def __init__(self) -> None:
        self._last: int | None = None

    def is_new(self, cmd: CatCommand) -> bool:
        if cmd.cmd_seq == self._last:
            return False
        self._last = cmd.cmd_seq
        return True

    def reset(self) -> None:
        self._last = None


# -------------------------------------------------------------------------- audio


@dataclass(frozen=True, slots=True)
class AudioFrame:
    """One RX audio packet: 10 ms of 16 kHz, 16-bit LE, interleaved stereo."""

    frame_seq: int
    pcm: bytes
    sample_rate: int = AUDIO_SAMPLE_RATE
    param_a: int = 2000
    param_b: int = 1000
    levels: tuple[int, int] = (100, 100)


def build_rx_audio(frame: AudioFrame) -> bytes:
    """664-byte body: 24-byte inner header + 640 bytes PCM."""
    if len(frame.pcm) != AUDIO_PCM_LEN:
        raise ValueError(f"PCM must be {AUDIO_PCM_LEN} bytes, got {len(frame.pcm)}")
    header = (
        bytes((frame.frame_seq & 0xFF,))
        + AUDIO_FORMAT_ID
        + frame.sample_rate.to_bytes(4, "little")
        + bytes(8)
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
        frame_seq=body[0],
        pcm=bytes(pcm),
        sample_rate=int.from_bytes(body[4:8], "little"),
        param_a=int.from_bytes(body[16:18], "little"),
        param_b=int.from_bytes(body[18:20], "little"),
        levels=(body[20], body[21]),
    )


@dataclass(frozen=True, slots=True)
class TxAudio:
    """One TX audio packet from the client."""

    session_id: int
    pcm: bytes


def build_tx_audio(session_id: int, frame: AudioFrame) -> bytes:
    """668-byte body: the usual ``[sid, 0,0,0]`` prefix + an RX-shaped body."""
    return _session_prefix(session_id) + build_rx_audio(frame)


def parse_tx_audio(body: bytes) -> TxAudio:
    """Split a TX audio body.

    UNVERIFIED: the 24-byte inner header is assumed to have the RX layout, as
    in ftdx-scu-client. Its contents are therefore not checked; only the
    total length is, which is known from captures.
    """
    if len(body) != AUDIO_TX_BODY_LEN:
        raise ProtocolError(f"TX audio body must be {AUDIO_TX_BODY_LEN} bytes, got {len(body)}")
    return TxAudio(session_id=body[0], pcm=bytes(body[-AUDIO_PCM_LEN:]))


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


def scope_sub_row(body: bytes) -> bytes:
    """Sub receiver's row: bytes 850-1699 (all zero on an FTDX10)."""
    return bytes(body[SCOPE_ROW_LEN : 2 * SCOPE_ROW_LEN])
