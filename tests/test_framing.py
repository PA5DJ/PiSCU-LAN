"""Framing and obfuscation, checked against the spec's published values."""

import random

import pytest

from piscu_lan.protocol import Channel, MsgType, ProtocolError, SeqCounter, decode, encode
from piscu_lan.protocol.constants import AUTH_KEY, AUTH_SEQ, INIT_PACKETS
from piscu_lan.protocol.framing import GTABLE, scramble

# First 256 gTable values as printed in SPEC.md.
SPEC_GTABLE_256 = bytes.fromhex(
    """
    06 05 04 0B 0A 09 08 0F 0E 0D 0C 13 12 11 10 17
    16 15 14 1B 1A 19 18 1F 1E 1D 1C 23 22 21 20 27
    26 25 24 2B 2A 29 28 2F 2E 2D 2C 33 32 31 30 37
    36 35 34 3B 3A 39 38 3F 3E 3D 3C 43 42 41 40 47
    46 45 44 4B 4A 49 48 4F 4E 4D 4C 53 52 51 50 57
    56 55 54 5B 5A 59 58 5F 5E 5D 5C 63 62 61 60 67
    66 65 64 6B 6A 69 68 6F 6E 6D 6C 73 72 71 70 77
    76 75 74 7B 7A 79 78 7F 7E 7D 7C 83 82 81 80 87
    86 85 84 8B 8A 89 88 8F 8E 8D 8C 93 92 91 90 97
    96 95 94 9B 9A 99 98 9F 9E 9D 9C A3 A2 A1 A0 A7
    A6 A5 A4 AB AA A9 A8 AF AE AD AC B3 B2 B1 B0 B7
    B6 B5 B4 BB BA B9 B8 BF BE BD BC C3 C2 C1 C0 C7
    C6 C5 C4 CB CA C9 C8 CF CE CD CC D3 D2 D1 D0 D7
    D6 D5 D4 DB DA D9 D8 DF DE DD DC E3 E2 E1 E0 E7
    E6 E5 E4 EB EA E9 E8 EF EE ED EC F3 F2 F1 F0 F7
    F6 F5 F4 FB FA F9 F8 FF FE FD FC 03 02 01 00 07
    """.replace("\n", " ")
)


# ---- independent reference: the spec's own Python, transcribed literally ----
def spec_build_header(seq, channel_id, msg_type, body_len, key):
    return bytes(
        [
            seq,
            key ^ seq ^ 0xFC,
            key ^ channel_id,
            key ^ 0x03,
            key ^ msg_type,
            key,
            key ^ (body_len & 0xFF),
            key ^ (0x07 ^ ((body_len >> 8) & 0xFF)),
        ]
    )


def spec_frame_packet(header, plaintext):
    key = header[5]
    encrypted = bytes(p ^ key ^ GTABLE[i] for i, p in enumerate(plaintext))
    payload = header + encrypted
    length = len(payload) + 2
    return b"\x5a\x5a" + length.to_bytes(2, "little") + b"\x00\x01" + payload


# ------------------------------------------------------------------------------


def test_gtable_matches_spec():
    assert GTABLE[:256] == SPEC_GTABLE_256
    assert len(GTABLE) >= 4096


@pytest.mark.parametrize("n", [0, 1, 3, 4, 5, 68, 664, 4096])
def test_scramble_matches_bytewise_reference(n):
    rng = random.Random(n)
    data = bytes(rng.randrange(256) for _ in range(n))
    key = rng.randrange(256)
    expected = bytes(b ^ key ^ GTABLE[i] for i, b in enumerate(data))
    assert scramble(data, key) == expected
    assert scramble(expected, key) == data


def test_scramble_rejects_oversized_body():
    with pytest.raises(ProtocolError):
        scramble(bytes(len(GTABLE) + 1), 0)


@pytest.mark.parametrize("index", range(5))
def test_init_packets_decode(index):
    """The five hardcoded pre-auth keepalives are valid CTRL keepalives, seq 1..5.

    Note: SPEC.md says their payload is 04 04 04 04, but the spec's own
    formulas give 00 00 00 00. We follow the formulas.
    """
    p = decode(INIT_PACKETS[index])
    assert p.seq == index + 1
    assert p.channel is Channel.CTRL
    assert p.msg_type is MsgType.KEEPALIVE
    assert p.body == b"\x00\x00\x00\x00"


@pytest.mark.parametrize("index", range(5))
def test_init_packets_reencode_identically(index):
    p = decode(INIT_PACKETS[index])
    assert encode(p.seq, p.channel, p.msg_type, p.body, key=p.key) == INIT_PACKETS[index]


def test_encode_matches_spec_reference_code():
    rng = random.Random(1234)
    for _ in range(200):
        seq = rng.randrange(256)
        key = rng.randrange(256)
        ch = rng.choice(list(Channel))
        mt = rng.choice(list(MsgType))
        body = bytes(rng.randrange(256) for _ in range(rng.choice([0, 1, 4, 14, 300, 664, 4096])))
        expected = spec_frame_packet(spec_build_header(seq, ch, mt, len(body), key), body)
        assert encode(seq, ch, mt, body, key=key) == expected


def test_auth_packet_matches_spec_example():
    from piscu_lan.protocol.messages import build_auth_request

    body = build_auth_request("defaultuser", "defaultuser")
    u = b"defaultuser".ljust(33, b"\x00")
    expected = spec_frame_packet(
        spec_build_header(0x06, 0xFC, 0x03, 68, 0x3A), b"\x01\x00" + u + u
    )
    assert encode(AUTH_SEQ, Channel.CTRL, MsgType.AUTH, body, key=AUTH_KEY) == expected
    assert len(expected) == 6 + 8 + 68


def test_length_field_is_body_plus_ten():
    d = encode(1, Channel.SCOPE, MsgType.DATA_RESPONSE, bytes(4096), key=0x11)
    assert len(d) == 4110
    assert int.from_bytes(d[2:4], "little") == 4106


def test_roundtrip_random_key():
    body = b"FA;"
    d = encode(9, Channel.CAT, MsgType.DATA, body)
    p = decode(d)
    assert (p.seq, p.channel, p.msg_type, p.body) == (9, Channel.CAT, MsgType.DATA, body)


def _corrupt(datagram: bytes, index: int, xor: int = 0x01) -> bytes:
    b = bytearray(datagram)
    b[index] ^= xor
    return bytes(b)


@pytest.mark.parametrize(
    "index, reason",
    [
        (0, "magic"),
        (4, "type"),
        (2, "length"),
        (7, "b1"),
        (9, "b3"),
        (12, "b6"),
        (13, "b7"),
        (6, "seq -> b1"),
        (11, "key -> b1"),
    ],
)
def test_decode_rejects_inconsistent_packets(index, reason):
    good = encode(3, Channel.CTRL, MsgType.KEEPALIVE, b"\x00\x00\x00\x00", key=0x42)
    decode(good)
    with pytest.raises(ProtocolError):
        decode(_corrupt(good, index))


def test_decode_rejects_unknown_channel_and_type():
    with pytest.raises(ProtocolError, match="channel"):
        decode(encode(1, 0x10, MsgType.DATA, b"", key=0))
    with pytest.raises(ProtocolError, match="message type"):
        decode(encode(1, Channel.CAT, 0x42, b"", key=0))


def test_decode_rejects_truncated():
    good = encode(3, Channel.CAT, MsgType.DATA, b"FA;", key=1)
    for n in range(len(good)):
        with pytest.raises(ProtocolError):
            decode(good[:n])


def test_encode_validates_ranges():
    with pytest.raises(ValueError):
        encode(256, Channel.CTRL, MsgType.KEEPALIVE)
    with pytest.raises(ValueError):
        encode(1, Channel.CTRL, MsgType.KEEPALIVE, key=300)


def test_channel_port_offsets():
    assert [c.port_offset for c in (Channel.CTRL, Channel.CAT, Channel.AUDIO, Channel.SCOPE)] == [
        0,
        1,
        2,
        3,
    ]


def test_msgtype_direction():
    assert not MsgType.AUTH.from_server
    assert MsgType.AUTH_RESPONSE.from_server


def test_seq_counter_wraps():
    c = SeqCounter(0xFE)
    assert c.next() == 0xFF
    assert c.next() == 0x00
    assert c.value == 0
