"""What Yaesu's own software sends, captured with a real SCU-LAN10 and an FTDX10.

The login itself is left out: it contains a password.
"""

from piscu_lan.cat import FrameSplitter
from piscu_lan.protocol import Channel, MsgType, decode, encode
from piscu_lan.protocol import messages as m
from piscu_lan.protocol.constants import BINARY_CAT_LENGTHS
from piscu_lan.server.session import CatTable, CatToRadio, SessionEnded

from test_session import CLIENT, addr, decoded, full_setup, login, mgr, pkt

# Session 2: "putfile catcmd_table", the file, and what the unit answered.
PUTFILE = bytes.fromhex(
    "5a5a120100018543c6393d3a323c3e3f3e31303332354442424f41474f0d4f4e5a424d477d5145454a7c181b1a1d1c1f1e111013121514"
) + b""
FILE = bytes.fromhex(
    "5a5a8100000184e367989c9bec9c9f9e9f90909293949596f088898b8b8cbcb8a3b3add1d3c9888cbe948a96e8eceab3b5899d819fe7e5"
    "e4baa290869880fefed8adab9b8f9789f5f7aad4d0efeeeaf2ecfc828292d9dfe1fbfbe5999b82c0c4fdf2f8eef1e880f6caf2c8cacecbce"
    "d2cddcb4cafefec7c7dbd0c5afb3dcd9deded0d0efe9"
)
ANSWERS = [
    bytes.fromhex(h)
    for h in (
        "5a5a18000001024042bd39beb0b9babbbab5b4b7b6b1e2d6d3c9d5af",
        "5a5a1a00000103e0e31c981f0f181b1a1b14141617101112130c0f0e0f08",
        "5a5a1a0000010480847bff78687f7c7d7c73727170772410170e031f0d6f",
    )
]
DISCONNECT = bytes.fromhex("5a5a130000018863eb1417171e101013131c1d1e1f1819")  # of session 1
DISCONNECT_ACK = bytes.fromhex("5a5a0e000001080008f774f4f0f3f2f1f0ff")


def session(number):
    sm = mgr()
    sm._next_sid = number
    assert login(sm) == number
    return sm


def test_file_upload_gets_the_real_units_answers():
    sm = session(2)
    request = encode(0x85, Channel.CTRL, MsgType.DATA, m.build_file_request(2, "catcmd_table"), key=0x3A)
    assert request.startswith(PUTFILE) and len(request) == 278
    out = sm.handle(Channel.CTRL, CLIENT, decode(request), 0)
    out += sm.handle(Channel.CTRL, CLIENT, decode(FILE), 0)
    assert CatTable(BINARY_CAT_LENGTHS) in out
    sent = [(p.channel, p.msg_type, p.body) for _, _, p in decoded(out)]
    assert sent == [(p.channel, p.msg_type, p.body) for p in map(decode, ANSWERS)]


def test_file_in_several_chunks():
    sm = session(2)
    table = b"16,3,SPM\r\n" * 30
    send = lambda body: sm.handle(Channel.CTRL, CLIENT, pkt(Channel.CTRL, MsgType.DATA, body), 0)  # noqa: E731
    assert send(m.build_file_chunk(2, 1, table[:10])) == []  # no request first
    send(m.build_file_request(2, "catcmd_table"))
    assert len(send(m.build_file_chunk(2, 1, table[:256]))) == 1
    assert send(m.build_file_chunk(2, 2, table[256:]))[-1] == CatTable({"SPM": 16})


def test_bad_file_messages_are_dropped():
    sm = session(2)
    good = m.build_file_chunk(2, 1, b"abc")
    for body in (b"", bytes(8), b"\x02" + bytes(20), good[:-1], good[:10], m.build_file_request(9, "x")):
        assert sm.handle(Channel.CTRL, CLIENT, pkt(Channel.CTRL, MsgType.DATA, body), 0) == []


def test_disconnect_has_the_session_id_in_the_second_byte():
    sm = session(0x3C)
    bye = lambda h: sm.handle(Channel.CTRL, CLIENT, pkt(Channel.CTRL, MsgType.DISCONNECT, bytes.fromhex(h)), 0)  # noqa: E731
    assert bye("3c0100000000000000") == bye("010200000000000000") == bye("") == []
    assert SessionEnded(0x3C, "client disconnected") in bye("013c00000000000000")


def test_disconnect_ends_the_session_at_once():
    sm = session(1)
    ack, *rest = sm.handle(Channel.CTRL, CLIENT, decode(DISCONNECT), 0)
    assert decode(ack.datagram).body == decode(DISCONNECT_ACK).body
    assert decode(ack.datagram).msg_type is decode(DISCONNECT_ACK).msg_type
    assert rest == [SessionEnded(1, "client disconnected"), CatToRadio("TX0;")]
    assert sm.session is None


def test_binary_cat_survives_both_ways():
    sm = session(2)
    full_setup(sm, 2)
    command = b"SPr\xff\xff\x13;ST;"
    body = bytes((2, 0, 0, 0, 1, 0, 0, 0)) + command
    (action,) = sm.handle(Channel.CAT, addr(Channel.CAT), pkt(Channel.CAT, MsgType.DATA, body), 0)
    assert action.text.encode("latin-1") == command

    meters = b"SPM\x88;\x00\x00\x00\x00\xca\x05\x00;\x00S;"  # 16 bytes, with ";" inside
    splitter = FrameSplitter()
    assert splitter.feed(b"ST0;" + meters[:6]) == ["ST0;"]
    frames = splitter.feed(meters[6:] + b"VS0;")
    assert [f.encode("latin-1") for f in frames] == [meters, b"VS0;"]
    sent = [p.body for _, _, p in decoded(sm.cat_from_radio(frames[0]))]
    assert sent == [b"\x01\0\0\0" + meters] * 2


def test_splitter_recovers_when_a_binary_answer_lost_bytes():
    s = FrameSplitter()
    assert s.feed(b"SPM\x88\x00;FA014074000;ID0761;")[-1] == "ID0761;"
