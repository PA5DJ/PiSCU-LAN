"""Message bodies, and a full handshake played client-side through the codec."""

import struct
from pathlib import Path

import pytest

from piscu_lan.protocol import Channel, MsgType, ProtocolError, SeqCounter, decode, encode
from piscu_lan.protocol import messages as m
from piscu_lan.protocol.constants import (
    AUTH_KEY,
    AUTH_SEQ,
    DEFAULT_CAPABILITIES,
    INIT_PACKETS,
    SETUP_ID_AUDIO,
    SETUP_ID_CAT,
    SETUP_ID_CONTINUATION,
)

# ------------------------------------------------------------------------ auth


def test_auth_request_layout():
    body = m.build_auth_request("defaultuser", "secret")
    assert len(body) == 68
    assert body[:2] == b"\x01\x00"
    assert body[2:13] == b"defaultuser" and body[13:35] == bytes(22)
    assert body[35:41] == b"secret" and body[41:] == bytes(27)


def test_auth_request_roundtrip():
    a = m.parse_auth_request(m.build_auth_request("u" * 32, "p"))
    assert a == m.AuthRequest("u" * 32, "p")


def test_auth_request_limits():
    with pytest.raises(ValueError):
        m.build_auth_request("x" * 33, "p")
    with pytest.raises(ProtocolError):
        m.parse_auth_request(b"\x01\x00" + bytes(10))
    with pytest.raises(ProtocolError):
        m.parse_auth_request(b"\x02\x00" + bytes(66))


def test_auth_response_layout():
    body = m.build_auth_response(0x22)
    assert body == bytes.fromhex("22 0000000000000000 0125013f0b".replace(" ", ""))
    r = m.parse_auth_response(body)
    assert r.session_id == 0x22 and r.capabilities == DEFAULT_CAPABILITIES


def test_auth_response_custom_caps():
    ftdx10_caps = bytes.fromhex("0125013fea")
    assert m.parse_auth_response(m.build_auth_response(5, ftdx10_caps)).capabilities == ftdx10_caps
    with pytest.raises(ValueError):
        m.build_auth_response(5, b"\x01")


# ----------------------------------------------------------------------- setup


def test_setup_bodies_match_spec():
    assert m.build_continuation(0x24) == bytes([0x24, 0, 0, 0, 0x51, 0xC3, 0x00, 0x96, 0, 0])
    assert m.build_setup(0x24, SETUP_ID_CAT) == bytes([0x24, 0, 0, 0, 0x52, 0xC3])
    assert m.build_setup(0x24, SETUP_ID_AUDIO) == bytes([0x24, 0, 0, 0, 0x53, 0xC3])
    assert m.build_port_init(0x24) == bytes([0x24, 0, 0, 0])
    with pytest.raises(ValueError):
        m.build_setup(0x24, 0x51)


def test_parse_session_body():
    assert m.parse_session_body(m.build_continuation(7)).setup_id == SETUP_ID_CONTINUATION
    assert m.parse_session_body(m.build_setup(7, SETUP_ID_AUDIO)).setup_id == SETUP_ID_AUDIO
    s = m.parse_session_body(m.build_port_init(7))
    assert s.session_id == 7 and s.setup_id is None
    with pytest.raises(ProtocolError):
        m.parse_session_body(b"\x07")


# ------------------------------------------------------------------------- CAT


def test_cat_command_layout():
    body = m.build_cat_command(0x22, 3, "FA;")
    assert body == bytes([0x22, 0, 0, 0, 3, 0, 0, 0]) + b"FA;"
    assert m.parse_cat_command(body) == m.CatCommand(0x22, 3, "FA;")


def test_cat_response_layout():
    body = m.build_cat_response(9, "FA007007000;")
    assert body == bytes([9, 0, 0, 0]) + b"FA007007000;"
    assert m.parse_cat_response(body) == m.CatResponse(9, "FA007007000;")


def test_cat_too_short():
    with pytest.raises(ProtocolError):
        m.parse_cat_command(bytes(7))
    with pytest.raises(ProtocolError):
        m.parse_cat_response(bytes(3))


@pytest.mark.parametrize(
    "text, parts",
    [
        ("FA;", ["FA;"]),
        ("FA;MD0;", ["FA;", "MD0;"]),
        ("FA;MD", ["FA;", "MD"]),
        ("", []),
        (";;", [";", ";"]),
    ],
)
def test_split_cat(text, parts):
    assert m.split_cat(text) == parts


def test_cat_dedup_drops_second_copy():
    d = m.CatDeduplicator()
    a = m.CatCommand(1, 5, "FA;")
    assert d.is_new(a)
    assert not d.is_new(a)
    assert d.is_new(m.CatCommand(1, 6, "FA;"))
    d.reset()
    assert d.is_new(m.CatCommand(1, 6, "FA;"))


def test_cat_dedup_recognises_mixed_copies():
    """As ShackAssistant sends them, whose panel and main window ask at the same time."""
    d = m.CatDeduplicator()
    a, b, c = (m.CatCommand(1, seq, text) for seq, text in ((1, "SS05;"), (3, "SS06;"), (2, "ID;")))
    assert [x.text for x in (a, a, b, c, b, c) if d.is_new(x)] == ["SS05;", "SS06;", "ID;"]
    for i in range(4, 300):  # the number is one byte and starts again
        assert d.is_new(m.CatCommand(1, i & 0xFF, "FA;"))


# ----------------------------------------------------------------------- audio


def test_rx_audio_inner_header_matches_spec():
    pcm = bytes(range(256)) * 2 + bytes(128)
    body = m.build_rx_audio(m.AudioFrame(frame_seq=0x2A, pcm=pcm))
    assert len(body) == 664
    h = body[:24]
    assert h[0] == 0x2A
    assert h[1:4] == b"\x00\x01\x02"
    assert struct.unpack_from("<I", h, 4)[0] == 16000
    assert h[8:16] == b"\x01" + bytes(7)  # as captured from a real SCU-LAN10
    assert struct.unpack_from("<HH", h, 16) == (2000, 1000)
    assert h[20:22] == b"\x64\x64"
    assert struct.unpack_from("<H", h, 22)[0] == 640
    assert body[24:] == pcm


def test_rx_audio_roundtrip():
    pcm = struct.pack("<320h", *range(-160, 160))
    frame = m.AudioFrame(frame_seq=255, pcm=pcm)
    assert m.parse_rx_audio(m.build_rx_audio(frame)) == frame


def test_rx_audio_validation():
    body = m.build_rx_audio(m.AudioFrame(0, bytes(640)))
    with pytest.raises(ProtocolError):
        m.parse_rx_audio(body[:-1])
    with pytest.raises(ProtocolError):
        m.parse_rx_audio(body[:10])


# ----------------------------------------------------------------------- scope


def test_scope_padding():
    body = m.build_scope(b"\x10" * 100)
    assert len(body) == 4096
    assert body[100:] == b"\xff" * 3996
    with pytest.raises(ValueError):
        m.build_scope(bytes(4097))


def test_scope_marker_and_bins():
    line = bytes([200] * 1900) + b"\x01" + bytes([233] * 2195)
    assert m.find_spectrum_end(line) == 1900


def test_scope_marker_ignores_strong_signal_before_500():
    line = bytearray([220] * 4096)
    line[100] = 0  # very strong signal, not a marker
    line[1800] = 1
    assert m.find_spectrum_end(bytes(line)) == 1800


def test_scope_marker_fallbacks():
    # No marker, but a reference block (avg > 225) starting at 1524.
    line = bytes([150] * 1524) + bytes([233] * (4096 - 1524))
    assert m.find_spectrum_end(line) == 1524 - 100
    # Neither marker nor reference block.
    assert m.find_spectrum_end(bytes([150] * 4096)) == 2000


# --------------------------------------------------- full handshake, end to end


def test_handshake_through_codec():
    """Play the spec's 7-phase handshake as a client; decode as the server would."""
    sid = 0x27
    seq = {c: SeqCounter() for c in Channel}
    seq[Channel.CTRL] = SeqCounter(AUTH_SEQ)

    wire: list[tuple[Channel, bytes]] = [(Channel.CTRL, p) for p in INIT_PACKETS]
    wire.append(
        (
            Channel.CTRL,
            encode(AUTH_SEQ, Channel.CTRL, MsgType.AUTH, m.build_auth_request("op", "pw12345678"), key=AUTH_KEY),
        )
    )
    # Continuation: SETUP with channel id CAT, sent to the CTRL port.
    wire.append((Channel.CTRL, encode(seq[Channel.CTRL].next(), Channel.CAT, MsgType.SETUP, m.build_continuation(sid))))
    wire.append((Channel.CAT, encode(seq[Channel.CAT].next(), Channel.CAT, MsgType.PORT_INIT, m.build_port_init(sid))))
    wire.append((Channel.CTRL, encode(seq[Channel.CTRL].next(), Channel.AUDIO, MsgType.SETUP, m.build_setup(sid, SETUP_ID_CAT))))
    wire.append((Channel.AUDIO, encode(seq[Channel.AUDIO].next(), Channel.AUDIO, MsgType.PORT_INIT, m.build_port_init(sid))))
    wire.append((Channel.CTRL, encode(seq[Channel.CTRL].next(), Channel.SCOPE, MsgType.SETUP, m.build_setup(sid, SETUP_ID_AUDIO))))
    wire.append((Channel.SCOPE, encode(seq[Channel.SCOPE].next(), Channel.SCOPE, MsgType.PORT_INIT, m.build_port_init(sid))))
    for ch in Channel:
        wire.append((ch, encode(seq[ch].next(), ch, MsgType.KEEPALIVE, m.KEEPALIVE_BODY)))
    cmd = m.build_cat_command(sid, 1, "FA;")
    wire.append((Channel.CAT, encode(seq[Channel.CAT].next(), Channel.CAT, MsgType.DATA, cmd)))
    wire.append((Channel.CAT, encode(seq[Channel.CAT].next(), Channel.CAT, MsgType.DATA, cmd)))

    decoded = [(port, decode(d)) for port, d in wire]

    auth = decoded[5][1]
    assert m.parse_auth_request(auth.body) == m.AuthRequest("op", "pw12345678")

    setups = [p for _, p in decoded if p.msg_type is MsgType.SETUP]
    assert [m.parse_session_body(p.body).setup_id for p in setups] == [0x51, 0x52, 0x53]
    assert [p.channel for p in setups] == [Channel.CAT, Channel.AUDIO, Channel.SCOPE]

    ctrl_seqs = [p.seq for port, p in decoded if port is Channel.CTRL]
    assert ctrl_seqs == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

    dedup = m.CatDeduplicator()
    cats = [m.parse_cat_command(p.body) for _, p in decoded if p.msg_type is MsgType.DATA]
    assert [c.text for c in cats if dedup.is_new(c)] == ["FA;"]
    assert all(c.session_id == sid for c in cats)

    # Server replies decode on the client side too.
    reply = decode(encode(1, Channel.CTRL, MsgType.AUTH_RESPONSE, m.build_auth_response(sid)))
    assert m.parse_auth_response(reply.body).session_id == sid


def test_scope_rows():
    body = bytes([10] * 850) + bytes([20] * 850) + b"\x01" + bytes(4096 - 1701)
    assert m.scope_main_row(body) == bytes([10] * 850)
    assert m.scope_sub_row(body) == bytes([20] * 850)


def ftdx10_frame():
    """The first frame of the real FTDX10 capture: 20 kHz CENTER, VFO 863 kHz, a carrier on 864 kHz."""
    data = (Path(__file__).parent / "data" / "ftdx10-ton-1k-excerpt.bin").read_bytes()
    while data[2:3] != b"F":
        data = data[8 + int.from_bytes(data[4:6], "little") :]
    return data[8 : 8 + int.from_bytes(data[4:6], "little")]


def test_scope_range_of_a_real_frame_puts_the_carrier_where_it_is():
    frame = ftdx10_frame()
    shown = m.scope_range(frame)
    assert shown == m.ScopeRange(853_000, 873_000, "CENTER", 864_500)  # the filter: 1.5 kHz above the VFO
    row = m.scope_main_row(frame)[m.SCOPE_HIDDEN : -m.SCOPE_HIDDEN]
    assert len(row) == 792
    peak = row.index(min(row))  # inverted: 0 = strongest
    hz = shown.low + peak / (len(row) - 1) * (shown.high - shown.low)
    assert abs(hz - 864_000) < 50  # one point is 25 Hz


def test_the_audio_spectrum_of_a_real_frame_puts_the_1000_hz_tone_where_it_is():
    # An AM carrier 1 kHz above the VFO in USB: a 1000 Hz tone, 20 Hz a point from 0 Hz.
    af = m.scope_af(ftdx10_frame())
    assert len(af) == 200
    peak = min(range(1, 200), key=lambda i: af[i])  # inverted: 0 = strongest; point 0 is DC
    assert abs(peak * 20 - 1000) <= 40
    assert m.scope_af(bytes(1800)) == b""


def test_scope_range_in_cursor_and_fix_starts_at_the_left_edge():
    frame = bytearray(ftdx10_frame())
    frame[0x0BD6] = 0x47  # CURSOR, 200 kHz
    frame[0x0BE6:0x0BEA] = (7_000_000).to_bytes(4, "big")
    assert m.scope_range(bytes(frame)) == m.ScopeRange(7_000_000, 7_200_000, "CURSOR")  # 864.5 kHz: no filter
    frame[0x0BDA:0x0BDE] = (7_101_500).to_bytes(4, "big")
    assert m.scope_range(bytes(frame)).filter == 7_101_500
    frame[0x0BD6] = 0x89  # FIX, 1 MHz
    assert m.scope_range(bytes(frame)) == m.ScopeRange(7_000_000, 8_000_000, "FIX", 7_101_500)


@pytest.mark.parametrize("byte, at, hz", [(0x0A, 0x0BE2, 863_000), (0x24, 0x0BE2, 863_000), (0x04, 0x0BE2, 0), (0x44, 0x0BE6, 0)])
def test_scope_range_is_none_when_the_block_makes_no_sense(byte, at, hz):
    frame = bytearray(ftdx10_frame())
    frame[0x0BD6] = byte
    frame[at : at + 4] = hz.to_bytes(4, "big")
    assert m.scope_range(bytes(frame)) is None
    assert m.scope_range(bytes(frame[:3000])) is None


def test_tx_audio_is_prefix_plus_rx_shape():
    frame = m.AudioFrame(5, bytes(range(256)) * 2 + bytes(128))
    body = m.build_tx_audio(0x22, frame)
    assert len(body) == 668 and body[:4] == b"\x22\0\0\0" and body[4:] == m.build_rx_audio(frame)
    assert m.parse_tx_audio(body) == m.TxAudio(0x22, 5, 1, 2, 16000, 2000, 1000, frame.pcm)
    for bad in (body[:-1], body[:20]):
        with pytest.raises(ProtocolError):
            m.parse_tx_audio(bad)


def test_audio_open():
    body = m.build_audio_open(0x22, 3, 8000, send_ms=300, receive_ms=100)
    assert body.hex() == "22000000000003024 01f0000 01000000 00000000 b80b e803 6464 0000".replace(" ", "")
    assert m.parse_tx_audio(body) == m.TxAudio(0x22, 0, 3, 2, 8000, 3000, 1000, b"")


def test_both_receivers_of_a_real_ftdx101_frame():
    """The capture: MAIN 14.09652 and SUB 14.07596 MHz, both 200 kHz CENTER, so the same signals in both."""
    frame = (Path(__file__).parent / "data" / "ftdx101-frame.bin").read_bytes()
    main, sub = m.SCOPE_LAYOUTS["FTDX101MP"]
    assert (m.scope_vfo(frame, main), m.scope_vfo(frame, sub)) == (14_096_520, 14_075_960)
    a, b = m.scope_range(frame, main), m.scope_range(frame, sub)
    assert a == m.ScopeRange(13_996_520, 14_196_520, "CENTER", 14_096_415)
    assert b == m.ScopeRange(13_975_960, 14_175_960, "CENTER", 14_075_855)
    rows = [frame[x.row : x.row + 850][m.SCOPE_HIDDEN : -m.SCOPE_HIDDEN] for x in (main, sub)]

    def alike(k):  # correlation of MAIN with SUB, k points further
        x, y = rows[0][: 792 - k], rows[1][k:]
        mx, my = sum(x) / len(x), sum(y) / len(y)
        top = sum((p - mx) * (q - my) for p, q in zip(x, y, strict=True))
        return top / (sum((p - mx) ** 2 for p in x) * sum((q - my) ** 2 for q in y)) ** 0.5

    best = max(range(200), key=alike)
    assert alike(best) > 0.7 and abs(best * 200_000 / 792 - (a.low - b.low)) < 253  # one point


def test_the_audio_spectrum_of_the_ftdx101_follows_its_filter():
    # Both receivers stand in RTTY-L, the filter 105 Hz below the VFO: 2125 + 105 Hz of audio.
    frame = (Path(__file__).parent / "data" / "ftdx101-frame.bin").read_bytes()
    for layout in m.SCOPE_LAYOUTS["FTDX101D"]:
        af = m.scope_af(frame, layout)
        passed = [i for i in range(2, 200) if af[i] < 115]
        assert abs((passed[0] + passed[-1]) / 2 * 20 - 2230) < 30


def test_scope_range_of_an_ft710_frame():
    # No capture of this radio: the places are wfview's.
    frame = bytearray(4096)
    frame[2932], frame[2952] = 0x84, 0
    for at, hz in ((3032, 14_075_500), (3036, 14_074_000), (3040, 14_075_500), (3044, 14_000_000)):
        frame[at : at + 4] = hz.to_bytes(4, "big")
    (layout,) = m.SCOPE_LAYOUTS["FT-710"]
    assert m.scope_vfo(bytes(frame), layout) == 14_074_000
    assert m.scope_range(bytes(frame), layout) == m.ScopeRange(14_065_500, 14_085_500, "CENTER", 14_075_500)
    frame[2952] = 2
    assert m.scope_range(bytes(frame), layout) == m.ScopeRange(14_000_000, 14_020_000, "FIX")
    frame[2952] = 7
    assert m.scope_range(bytes(frame), layout) is None


def test_the_radios_own_scope_mode_and_span_win():
    frame = (Path(__file__).parent / "data" / "ftdx101-frame.bin").read_bytes()
    main, _sub = m.SCOPE_LAYOUTS["FTDX101D"]
    assert m.scope_range(frame, main, "FIX").low == 14_080_000
    assert m.scope_range(frame, main, "CENTER", 4) == m.ScopeRange(14_086_520, 14_106_520, "CENTER", 14_096_415)
