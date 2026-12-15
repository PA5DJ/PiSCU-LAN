"""PTT safety rules, without sockets."""

import pytest

from piscu_lan.protocol import Channel, MsgType, decode
from piscu_lan.protocol import messages as m
from piscu_lan.server.ptt import PttConfig, PttGuard
from piscu_lan.server.session import CatToRadio, SessionEnded, TxAudioToRadio, TxState

from test_session import addr, full_setup, login, mgr, pkt


def guard(**kw) -> PttGuard:
    return PttGuard(PttConfig(**kw))


def test_ordinary_commands_pass_unchanged():
    g = guard()
    assert g.from_client("FA;MD0;TX;", 0) == "FA;MD0;TX;"
    assert not g.keyed


def test_max_tx_time_and_rekey_lock():
    g = guard(max_tx=10)
    assert g.from_client("TX1;", 0) == "TX1;"
    assert g.from_client("TX1;", 9) == "TX1;"  # repeating does not restart the clock
    assert g.tick(9.9, 9.9) == ""
    assert g.tick(10, 10) == "TX0;"
    assert g.from_client("TX1;FA;", 10.1) == "FA;"  # locked until the client unkeys
    assert g.from_client("TX0;TX1;", 10.2) == "TX0;TX1;"
    assert g.keyed


def test_link_loss_stops_transmission():
    g = guard(link_timeout=2.5)
    g.from_client("TX1;", 0)
    assert g.tick(2.5, 0) == ""
    assert g.tick(2.6, 0) == "TX0;"
    assert not g.keyed


def test_limits_can_be_disabled():
    g = guard(max_tx=0, link_timeout=0)
    g.from_client("TX1;", 0)
    assert g.tick(10_000, 0) == ""


def test_stop_is_repeated_until_confirmed():
    g = guard(max_tx=1)
    g.from_client("TX1;", 0)
    assert g.tick(1, 1) == "TX0;"
    g.from_radio("TX0;")  # answer to an older query: does not count
    assert g.tick(1.5, 1.5) == ""
    assert g.tick(2, 2) == "TX0;TX;"
    g.from_radio("TX1;")
    assert g.tick(3, None) == "TX0;TX;"  # also without a client
    g.from_radio("TX0;")
    assert g.tick(99, None) == ""


def test_client_unkey_is_confirmed_too():
    g = guard()
    g.from_client("TX1;", 0)
    g.from_client("TX0;", 5)
    assert g.tick(5.5, 5.5) == ""
    assert g.tick(6, 6) == "TX0;TX;"


def test_rekeying_cancels_the_repeated_stop():
    g = guard()
    g.from_client("TX1;TX0;TX1;", 0)
    assert g.tick(2, 2) == ""
    assert g.keyed


def test_mox_is_guarded():
    g = guard(max_tx=5)
    assert g.from_client("mx1;", 0) == "mx1;"
    assert g.tick(5, 5) == "TX0;MX0;"


def test_split_keying_command_is_seen():
    g = guard()
    assert g.from_client("T", 0) == ""
    assert g.from_client("X1;F", 0) == "TX1;"
    assert g.keyed
    g.new_session()
    assert g.from_client("FA;", 0) == "FA;"  # leftover of the old client is gone


# ------------------------------------------------------------ in the session


def cat(sm, sid, n, text, now):
    body = m.build_cat_command(sid, n, text)
    return sm.handle(Channel.CAT, addr(Channel.CAT), pkt(Channel.CAT, MsgType.DATA, body), now)


def tx_audio(sm, sid, seq, fill=1, now=0.0, frame=None):
    body = m.build_tx_audio(sid, m.AudioFrame(seq if frame is None else frame, bytes([fill]) * 640))
    return sm.handle(Channel.AUDIO, addr(Channel.AUDIO), pkt(Channel.AUDIO, MsgType.DATA, body, seq=seq), now)


def connected(**kw):
    sm = mgr(**kw)
    sid = login(sm)
    full_setup(sm, sid)
    return sm, sid


@pytest.mark.parametrize("on_end", ["TX0;", ""])
def test_session_end_while_keyed_always_unkeys(on_end):
    sm, sid = connected(on_session_end=on_end)
    assert cat(sm, sid, 1, "TX1;", 0) == [CatToRadio("TX1;"), TxState(True)]
    assert sm.close() == [SessionEnded(sid, "server shutdown"), CatToRadio("TX0;"), TxState(False)]


def test_new_login_can_key_after_forced_stop():
    sm, sid = connected()
    cat(sm, sid, 1, "TX1;", 0)
    assert TxState(False) in sm.tick(3)
    sid = login(sm, now=3)
    assert TxState(True) in cat(sm, sid, 1, "TX1;", 3)


def test_tx_audio_streams_regardless_of_ptt():
    sm, sid = connected()
    assert tx_audio(sm, sid, 10, 3) == [TxAudioToRadio(b"\x03" * 640)]
    cat(sm, sid, 1, "TX1;", 0)
    assert len(tx_audio(sm, sid, 11)) == 1
    cat(sm, sid, 2, "TX0;", 0)
    assert len(tx_audio(sm, sid, 12)) == 1
    assert tx_audio(sm, sid ^ 0x40, 13) == []  # other session
    sm.close()
    assert tx_audio(sm, sid, 14) == []


def test_tx_audio_order():
    sm, sid = connected()
    assert len(tx_audio(sm, sid, 254)) == 1
    assert tx_audio(sm, sid, 254) == []  # duplicate
    assert tx_audio(sm, sid, 250) == []  # late
    assert len(tx_audio(sm, sid, 1)) == 1  # wraps, with a gap
    assert len(tx_audio(sm, sid, 0, now=2.0)) == 1  # after a pause any number is fine


def test_every_audio_packet_comes_twice():
    """As ShackAssistant and Yaesu's software send them: own packet numbers, same contents."""
    sm, sid = connected()
    played = [len(tx_audio(sm, sid, 2 * n + copy, frame=n)) for n in range(5) for copy in (0, 1)]
    assert played == [1, 0] * 5
    assert tx_audio(sm, sid, 7, frame=3) == []  # a copy overtaken by the next packet


def test_tx_audio_with_the_packet_numbers_of_yaesus_software():
    """They jump back and forth (captured); only the frame number counts up."""
    sm, sid = connected()
    numbers = [192, 193, 196, 197, 217, 216, 219, 218, 223, 222, 211, 210, 213, 212, 234, 235]
    played = [len(tx_audio(sm, sid, seq, frame=198 + i // 2)) for i, seq in enumerate(numbers)]
    assert played == [1, 0] * 8


def audio_body(sm, body, seq=1):
    return sm.handle(Channel.AUDIO, addr(Channel.AUDIO), pkt(Channel.AUDIO, MsgType.DATA, body, seq=seq), 0)


def rx_frame(sm):
    first, copy = (decode(a.datagram).body for a in sm.audio_chunk(bytes(640)))
    assert first == copy
    return m.parse_rx_audio(first)


@pytest.mark.parametrize(
    "codec, rate, expected",
    [(1, 16000, (1, 16000, 640)), (1, 8000, (1, 8000, 320)), (3, 16000, (1, 16000, 640)), (3, 8000, (3, 8000, 160))],
)
def test_audio_open_sets_what_the_client_receives(codec, rate, expected):
    sm, sid = connected()
    for seq in (1, 2):
        assert audio_body(sm, m.build_audio_open(sid, codec, rate, 500, 300), seq) == []
    f = rx_frame(sm)
    assert (f.codec, f.sample_rate, len(f.pcm)) == expected
    assert (f.param_a, f.param_b) == (2000, 1000)  # the real unit does not echo them


@pytest.mark.parametrize("codec, rate, size, pcm", [(3, 16000, 640, 1280), (3, 8000, 160, 640), (1, 8000, 320, 640)])
def test_tx_audio_formats(codec, rate, size, pcm):
    sm, sid = connected()
    frame = m.AudioFrame(1, b"\xff" * size if codec == 3 else bytes(size), sample_rate=rate, codec=codec)
    assert audio_body(sm, m.build_tx_audio(sid, frame)) == [TxAudioToRadio(bytes(pcm))]


def test_unknown_audio_format_is_reported_once(caplog):
    sm, sid = connected()
    for seq in range(3):
        assert audio_body(sm, m.build_tx_audio(sid, m.AudioFrame(seq, bytes(640), codec=9)), seq) == []
    assert caplog.text.count("cannot use") == 1
    assert rx_frame(sm).codec == 1
