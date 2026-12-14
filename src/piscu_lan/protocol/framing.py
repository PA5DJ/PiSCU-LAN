"""Packet framing, header and body obfuscation.

Wire layout of one UDP datagram::

    5A 5A | length (u16 LE) | 00 01 | header (8 bytes) | body (N bytes)

``length = N + 10``. Header bytes b1..b7 are XORed with a random per-packet
key (b5); the body is XORed with the key and a fixed position table.
This is obfuscation, not encryption.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from .constants import (
    HEADER_CONST,
    HEADER_LEN,
    LEN_HI_CONST,
    LENGTH_OVERHEAD,
    MAGIC,
    MAX_BODY_LEN,
    PACKET_TYPE,
    PREFIX_LEN,
    VERIFY_CONST,
    Channel,
    MsgType,
)


class ProtocolError(ValueError):
    """A datagram that is not a valid SCU-LAN10 packet."""


def build_gtable(size: int = MAX_BODY_LEN) -> bytes:
    """Position-dependent scramble table used for the body."""
    offsets = (0, 0xFF, 0xFE, 5)
    return bytes(((4 * (i // 4) + 6 + offsets[i % 4]) & 0xFF) for i in range(size))


GTABLE = build_gtable()
# One XOR table per key, so obfuscating a body is a single big-int XOR.
_GTABLE_INT = int.from_bytes(GTABLE, "little")


def scramble(data: bytes, key: int) -> bytes:
    """XOR ``data`` with ``key`` and the gTable. Its own inverse."""
    n = len(data)
    if n == 0:
        return b""
    if n > len(GTABLE):
        raise ProtocolError(f"body of {n} bytes exceeds maximum {len(GTABLE)}")
    mask = (_GTABLE_INT & ((1 << (8 * n)) - 1)) ^ int.from_bytes(bytes([key]) * n, "little")
    return (int.from_bytes(data, "little") ^ mask).to_bytes(n, "little")


@dataclass(frozen=True, slots=True)
class Packet:
    """A decoded packet. ``body`` is plaintext."""

    seq: int
    channel: Channel
    msg_type: MsgType
    body: bytes
    key: int


def build_header(seq: int, channel: int, msg_type: int, body_len: int, key: int) -> bytes:
    return bytes(
        (
            seq & 0xFF,
            key ^ seq ^ VERIFY_CONST,
            key ^ channel,
            key ^ HEADER_CONST,
            key ^ msg_type,
            key,
            key ^ (body_len & 0xFF),
            key ^ (LEN_HI_CONST ^ ((body_len >> 8) & 0xFF)),
        )
    )


def encode(
    seq: int,
    channel: Channel | int,
    msg_type: MsgType | int,
    body: bytes = b"",
    key: int | None = None,
) -> bytes:
    """Build one framed datagram. A random key is used when ``key`` is None."""
    if not 0 <= seq <= 0xFF:
        raise ValueError(f"seq out of range: {seq}")
    if key is None:
        key = secrets.randbelow(256)
    elif not 0 <= key <= 0xFF:
        raise ValueError(f"key out of range: {key}")
    body = bytes(body)
    header = build_header(seq & 0xFF, int(channel), int(msg_type), len(body), key)
    length = len(body) + LENGTH_OVERHEAD
    return MAGIC + length.to_bytes(2, "little") + PACKET_TYPE + header + scramble(body, key)


def encode_packet(packet: Packet) -> bytes:
    return encode(packet.seq, packet.channel, packet.msg_type, packet.body, packet.key)


def decode(datagram: bytes) -> Packet:
    """Validate and decode one datagram, the way the real unit checks it.

    Raises :class:`ProtocolError` for anything the SCU-LAN10 would drop.
    """
    if len(datagram) < PREFIX_LEN + HEADER_LEN:
        raise ProtocolError(f"datagram too short: {len(datagram)} bytes")
    if datagram[0:2] != MAGIC:
        raise ProtocolError("bad magic")
    if datagram[4:6] != PACKET_TYPE:
        raise ProtocolError(f"unknown packet type {datagram[4:6].hex()}")

    length = int.from_bytes(datagram[2:4], "little")
    h = datagram[PREFIX_LEN : PREFIX_LEN + HEADER_LEN]
    body_enc = datagram[PREFIX_LEN + HEADER_LEN :]
    if length != len(body_enc) + LENGTH_OVERHEAD:
        raise ProtocolError(
            f"length field {length} does not match datagram ({len(body_enc)}-byte body)"
        )

    seq, key = h[0], h[5]
    if h[1] != key ^ seq ^ VERIFY_CONST:
        raise ProtocolError("header verify byte (b1) mismatch")
    if h[3] != key ^ HEADER_CONST:
        raise ProtocolError("header constant byte (b3) mismatch")
    body_len = (h[6] ^ key) | (((h[7] ^ key) ^ LEN_HI_CONST) << 8)
    if body_len != len(body_enc):
        raise ProtocolError(f"header body length {body_len} != actual {len(body_enc)}")

    try:
        channel = Channel(h[2] ^ key)
    except ValueError:
        raise ProtocolError(f"unknown channel 0x{h[2] ^ key:02x}") from None
    try:
        msg_type = MsgType(h[4] ^ key)
    except ValueError:
        raise ProtocolError(f"unknown message type 0x{h[4] ^ key:02x}") from None

    return Packet(seq=seq, channel=channel, msg_type=msg_type, body=scramble(body_enc, key), key=key)


class SeqCounter:
    """Per-channel, per-direction header sequence counter (wraps at 0xFF)."""

    __slots__ = ("_value",)

    def __init__(self, start: int = 0) -> None:
        self._value = start & 0xFF

    @property
    def value(self) -> int:
        return self._value

    def next(self) -> int:
        """Advance and return the new value."""
        self._value = (self._value + 1) & 0xFF
        return self._value
