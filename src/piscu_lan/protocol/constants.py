"""Constants of the SCU-LAN10 UDP protocol.

Values follow the reverse-engineered specification at
https://github.com/greenclock/sculan10-protocol (MIT).
"""

from __future__ import annotations

from enum import IntEnum

MAGIC = b"\x5a\x5a"
PACKET_TYPE = b"\x00\x01"

#: Bytes before the 8-byte header: magic (2) + length (2) + type (2).
PREFIX_LEN = 6
HEADER_LEN = 8
#: The length field counts type + header + body, i.e. ``body_len + 10``.
LENGTH_OVERHEAD = 10

DEFAULT_BASE_PORT = 50000
#: Range the real unit accepts for its ports.
PORT_RANGE = range(49990, 50010)

HEADER_CONST = 0x03
VERIFY_CONST = 0xFC
LEN_HI_CONST = 0x07

#: Largest body seen on the wire (scope). The gTable is built a bit larger.
MAX_BODY_LEN = 8192


class Channel(IntEnum):
    """Logical channel, carried in header byte b2 (``b2 ^ key``)."""

    CTRL = 0xFC
    CAT = 0xFD
    AUDIO = 0xFE
    SCOPE = 0xFA

    @property
    def port_offset(self) -> int:
        """Offset of this channel's UDP port from the base port."""
        return _PORT_OFFSETS[self]


_PORT_OFFSETS = {Channel.CTRL: 0, Channel.CAT: 1, Channel.AUDIO: 2, Channel.SCOPE: 3}


class MsgType(IntEnum):
    """Message type, carried in header byte b4 (``b4 ^ key``).

    Bit 7 is set on server-to-client messages.
    """

    DISCONNECT = 0x00
    SETUP = 0x01
    AUTH = 0x03
    KEEPALIVE = 0x05
    PORT_INIT = 0x06
    DATA = 0x07

    DISCONNECT_ACK = 0x80
    SETUP_ACK = 0x81
    AUTH_RESPONSE = 0x83
    KEEPALIVE_ACK = 0x85
    PORT_INIT_ACK = 0x86
    DATA_RESPONSE = 0x87

    @property
    def from_server(self) -> bool:
        return bool(self & 0x80)


#: Fixed key used by clients for the auth packet.
AUTH_KEY = 0x3A
#: Header sequence number of the auth packet.
AUTH_SEQ = 0x06

#: Factory credentials of a real SCU-LAN10.
DEFAULT_USERNAME = "defaultuser"
DEFAULT_PASSWORD = "defaultuser"
#: Username and password fields are 33 bytes (max 32 characters + NUL).
CREDENTIAL_FIELD_LEN = 33
CREDENTIAL_MAX_LEN = 32
AUTH_PREFIX = b"\x01\x00"

#: Capability bytes at the end of the auth response. Meaning unknown.
#: A real SCU-LAN10 with an FTDX10 sent ``01 25 01 3F 0B`` (December 2026); the spec's
#: captures had ``... 51``, an FTDX10 owner reported ``... EA``.
DEFAULT_CAPABILITIES = bytes.fromhex("0125013f0b")

#: Setup payload markers (byte 4 of a setup body, followed by 0xC3).
SETUP_MARKER = 0xC3
SETUP_ID_CONTINUATION = 0x51  # 'Q'
SETUP_ID_CAT = 0x52  # 'R'
SETUP_ID_AUDIO = 0x53  # 'S'

#: Five hardcoded keepalives every client sends to CTRL before auth (seq 1-5).
INIT_PACKETS = tuple(
    bytes.fromhex(h)
    for h in (
        "5a5a0e00000101a0a15e585d595a5b585956",
        "5a5a0e000001024042bdbbbebab9b8bbbab5",
        "5a5a0e00000103e0e31c1a1f1b18191a1b14",
        "5a5a0e0000010480847b7d787c7f7e7d7c73",
        "5a5a0e000001052025dadcd9dddedfdcddd2",
    )
)

# File upload on the CTRL channel. Yaesu's own software sends "catcmd_table"
# right after the login and does not go on without the answers.
FILE_REQUEST_LEN = 264
FILE_CHUNK_HEADER_LEN = 16
FILE_COMMAND = b"putfile "
CAT_TABLE_FILE = "catcmd_table"

#: CAT answers with binary data, which may contain ``;``: prefix -> total length.
#: This is the catcmd_table that Yaesu's software uploads for an FTDX10.
BINARY_CAT_LENGTHS = {
    "SPM": 16,
    "SPW": 9,
    "SPR": 9,
    "SPw": 9,
    "SPr": 9,
    "SPA": 427,
    "SPN": 7,
    "E0": 229,
    "E8": 10573,
    "EX040101": 21,
}

# Audio
AUDIO_SAMPLE_RATE = 16000
AUDIO_CHANNELS = 2
AUDIO_FRAMES_PER_PACKET = 160  # 10 ms at 16 kHz
AUDIO_PCM_LEN = AUDIO_FRAMES_PER_PACKET * AUDIO_CHANNELS * 2  # 640 bytes
AUDIO_INNER_HEADER_LEN = 24
AUDIO_RX_BODY_LEN = AUDIO_INNER_HEADER_LEN + AUDIO_PCM_LEN  # 664
#: TX audio has the 4-byte session prefix before the inner header.
AUDIO_TX_HEADER_LEN = 4 + AUDIO_INNER_HEADER_LEN  # 28
AUDIO_TX_BODY_LEN = AUDIO_TX_HEADER_LEN + AUDIO_PCM_LEN  # 668

# Scope
SCOPE_BODY_LEN = 4096
