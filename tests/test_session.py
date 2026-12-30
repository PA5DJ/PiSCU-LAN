"""Session rules of the emulator, without sockets."""

import hashlib

import pytest

from piscu_lan.protocol import Channel, MsgType, decode, encode
from piscu_lan.protocol import messages as m
from piscu_lan.protocol.constants import AUTH_KEY, AUTH_SEQ, INIT_PACKETS, SETUP_ID_AUDIO, SETUP_ID_CAT
from piscu_lan.server.session import (
    Account,
    CatToRadio,
    Send,
    SessionConfig,
    SessionEnded,
    SessionManager,
    SessionStarted,
)

CLIENT = ("10.0.0.5", 40000)
PORTS = {Channel.CTRL: 40000, Channel.CAT: 40001, Channel.AUDIO: 40002, Channel.SCOPE: 40003}


def addr(port: Channel, ip: str = "10.0.0.5"):
    return (ip, PORTS[port])


def mgr(**kw) -> SessionManager:
    cfg = SessionConfig(accounts=(Account("op", "secret123"),), **kw)
    return SessionManager(cfg, first_session_id=0x22)


def pkt(channel, msg_type, body=b"", seq=1):
    return decode(encode(seq, channel, msg_type, body))


def auth(user="op", pw="secret123"):
    return decode(encode(AUTH_SEQ, Channel.CTRL, MsgType.AUTH, m.build_auth_request(user, pw), key=AUTH_KEY))


def sends(actions):
    return [a for a in actions if isinstance(a, Send)]


def decoded(actions):
    return [(s.port, s.addr, decode(s.datagram)) for s in sends(actions)]


def login(sm: SessionManager, now=0.0, ip="10.0.0.5") -> int:
    actions = sm.handle(Channel.CTRL, addr(Channel.CTRL, ip), auth(), now)
    (_, _, reply), = decoded(actions)
    return m.parse_auth_response(reply.body).session_id


def full_setup(sm: SessionManager, sid: int, now=0.0):
    out = []
    out += sm.handle(Channel.CTRL, addr(Channel.CTRL), pkt(Channel.CAT, MsgType.SETUP, m.build_continuation(sid)), now)
    out += sm.handle(Channel.CAT, addr(Channel.CAT), pkt(Channel.CAT, MsgType.PORT_INIT, m.build_port_init(sid)), now)
    out += sm.handle(Channel.CTRL, addr(Channel.CTRL), pkt(Channel.AUDIO, MsgType.SETUP, m.build_setup(sid, SETUP_ID_CAT)), now)
    out += sm.handle(Channel.AUDIO, addr(Channel.AUDIO), pkt(Channel.AUDIO, MsgType.PORT_INIT, m.build_port_init(sid)), now)
    out += sm.handle(Channel.CTRL, addr(Channel.CTRL), pkt(Channel.SCOPE, MsgType.SETUP, m.build_setup(sid, SETUP_ID_AUDIO)), now)
    out += sm.handle(Channel.SCOPE, addr(Channel.SCOPE), pkt(Channel.SCOPE, MsgType.PORT_INIT, m.build_port_init(sid)), now)
    return out


# ---------------------------------------------------------------------- login


def test_init_keepalives_are_ignored():
    sm = mgr()
    for p in INIT_PACKETS:
        assert sm.handle(Channel.CTRL, CLIENT, decode(p), 0.0) == []


def test_good_login_gets_auth_response():
    sm = mgr(capabilities=bytes.fromhex("0125013fea"))
    actions = sm.handle(Channel.CTRL, CLIENT, auth(), 1.0)
    assert SessionStarted(0x22, "10.0.0.5", "op") in actions
    (port, to, reply), = decoded(actions)
    assert (port, to) == (Channel.CTRL, CLIENT)
    assert reply.msg_type is MsgType.AUTH_RESPONSE
    r = m.parse_auth_response(reply.body)
    assert r.session_id == 0x22 and r.capabilities == bytes.fromhex("0125013fea")


def test_bad_login_is_silent_and_backs_off():
    sm = mgr()
    assert sm.handle(Channel.CTRL, CLIENT, auth(pw="wrong"), 0.0) == []
    # Correct password inside the back-off window is ignored too.
    assert sm.handle(Channel.CTRL, CLIENT, auth(), 0.5) == []
    assert sm.session is None
    assert login(sm, now=1.5) == 0x22


def test_auth_only_on_ctrl_port():
    assert mgr().handle(Channel.CAT, CLIENT, auth(), 0.0) == []


def test_sha256_account():
    digest = hashlib.sha256(b"pw-hashed").hexdigest()
    a = Account("op", password_sha256=digest.upper())
    assert a.check("op", "pw-hashed")
    assert not a.check("op", "pw-hashe")
    assert not a.check("OP", "pw-hashed")
    assert not Account("op").check("op", "")


def test_session_ids_increment_and_skip_zero():
    sm = SessionManager(SessionConfig(accounts=(Account("op", "secret123"),)), first_session_id=0xFF)
    assert login(sm) == 0xFF
    assert login(sm) == 0x01


def test_new_login_replaces_session_and_unkeys():
    sm = mgr()
    login(sm)
    actions = sm.handle(Channel.CTRL, ("10.0.0.9", 5000), auth(), 1.0)
    assert SessionEnded(0x22, "replaced by new login") in actions
    assert CatToRadio("TX0;") in actions
    assert sm.session.session_id == 0x23 and sm.session.client_ip == "10.0.0.9"


# ---------------------------------------------------------------------- setup


def test_full_setup_acks():
    sm = mgr()
    sid = login(sm)
    acks = decoded(full_setup(sm, sid))
    assert [(p, a.msg_type) for p, _, a in acks] == [
        (Channel.CTRL, MsgType.SETUP_ACK),
        (Channel.CAT, MsgType.PORT_INIT_ACK),
        (Channel.CTRL, MsgType.SETUP_ACK),
        (Channel.AUDIO, MsgType.PORT_INIT_ACK),
        (Channel.CTRL, MsgType.SETUP_ACK),
        (Channel.SCOPE, MsgType.PORT_INIT_ACK),
    ]
    assert all(a.body == b"\x00\x00\x00\x00" for _, _, a in acks)
    # Each reply goes to the source address of that port.
    assert [to for _, to, _ in acks] == [addr(p) for p, _, _ in acks]
    # As the real unit: each setup ack carries its channel's id and that channel's packet
    # number, 1; the port init ack on that channel's own port follows with 2.
    assert [(a.channel, a.seq) for p, _, a in acks] == [
        (Channel.CAT, 1), (Channel.CAT, 2), (Channel.AUDIO, 1), (Channel.AUDIO, 2), (Channel.SCOPE, 1), (Channel.SCOPE, 2)
    ]


def test_repeated_setup_is_answered_once():
    """Yaesu's software sends every setup twice. The real unit answers once; answering both made the
    software send keepalives every 3 s instead of every second and end the session after ~28 s."""
    sm = mgr()
    sid = login(sm)
    setup = pkt(Channel.CAT, MsgType.SETUP, m.build_continuation(sid))
    assert len(sm.handle(Channel.CTRL, CLIENT, setup, 0)) == 1
    assert sm.handle(Channel.CTRL, CLIENT, setup, 0) == []
    # A new session is set up afresh.
    sid = login(sm)
    assert len(sm.handle(Channel.CTRL, CLIENT, pkt(Channel.CAT, MsgType.SETUP, m.build_continuation(sid)), 0)) == 1


def test_session_ids_start_at_1_like_the_real_unit():
    sm = SessionManager(SessionConfig(accounts=(Account("op", "secret123"),)))
    assert sm._next_sid == 1


def test_setup_with_wrong_session_id_is_dropped():
    sm = mgr()
    sid = login(sm)
    assert sm.handle(Channel.CTRL, CLIENT, pkt(Channel.CAT, MsgType.SETUP, m.build_continuation(sid + 1)), 0) == []
    assert sm.handle(Channel.CAT, CLIENT, pkt(Channel.CAT, MsgType.PORT_INIT, m.build_port_init(sid + 1)), 0) == []


def test_packets_from_other_ip_are_ignored():
    sm = mgr()
    sid = login(sm)
    other = ("10.0.0.66", 1234)
    assert sm.handle(Channel.CTRL, other, pkt(Channel.CTRL, MsgType.KEEPALIVE, m.KEEPALIVE_BODY), 0) == []
    cmd = m.build_cat_command(sid, 1, "TX1;")
    assert sm.handle(Channel.CAT, other, pkt(Channel.CAT, MsgType.DATA, cmd), 0) == []


def test_server_messages_are_never_accepted():
    sm = mgr()
    login(sm)
    assert sm.handle(Channel.CTRL, CLIENT, pkt(Channel.CTRL, MsgType.AUTH_RESPONSE, m.build_auth_response(1)), 0) == []


# ------------------------------------------------------------------ keepalive


def test_keepalives_are_acked_on_every_port():
    sm = mgr()
    sid = login(sm)
    full_setup(sm, sid)
    (p, _, ack), = decoded(sm.handle(Channel.CTRL, CLIENT, pkt(Channel.CTRL, MsgType.KEEPALIVE, m.KEEPALIVE_BODY), 1))
    assert ack.msg_type is MsgType.KEEPALIVE_ACK and ack.body == b"\x00"
    (p, to, ack), = decoded(sm.handle(Channel.SCOPE, addr(Channel.SCOPE), pkt(Channel.SCOPE, MsgType.KEEPALIVE, m.KEEPALIVE_BODY), 1))
    assert (p, to, ack.msg_type, ack.body) == (Channel.SCOPE, addr(Channel.SCOPE), MsgType.KEEPALIVE_ACK, bytes(4))


def test_timeout_ends_session_and_unkeys():
    sm = mgr(timeout=5.0)
    login(sm, now=0.0)
    sm.handle(Channel.SCOPE, addr(Channel.SCOPE), pkt(Channel.SCOPE, MsgType.KEEPALIVE, m.KEEPALIVE_BODY), 4.0)
    assert sm.tick(8.9) == []  # any port's keepalive counts
    assert sm.tick(9.1) == [SessionEnded(0x22, "timeout"), CatToRadio("TX0;")]
    assert sm.session is None
    assert sm.tick(20.0) == []


def test_on_session_end_can_be_disabled():
    sm = mgr(on_session_end="")
    login(sm)
    assert sm.close() == [SessionEnded(0x22, "server shutdown")]


# ------------------------------------------------------------------------ CAT


def test_cat_command_goes_to_radio_once():
    sm = mgr()
    sid = login(sm)
    full_setup(sm, sid)
    body = m.build_cat_command(sid, 1, "FA;")
    first = sm.handle(Channel.CAT, addr(Channel.CAT), pkt(Channel.CAT, MsgType.DATA, body, seq=2), 1)
    second = sm.handle(Channel.CAT, addr(Channel.CAT), pkt(Channel.CAT, MsgType.DATA, body, seq=3), 1)
    assert first == [CatToRadio("FA;")]
    assert second == []


def test_cat_with_wrong_session_is_dropped():
    sm = mgr()
    sid = login(sm)
    full_setup(sm, sid)
    body = m.build_cat_command(sid ^ 0x40, 1, "TX1;")
    assert sm.handle(Channel.CAT, addr(Channel.CAT), pkt(Channel.CAT, MsgType.DATA, body), 1) == []


def test_radio_reply_goes_to_cat_port_with_counter():
    sm = mgr()
    assert sm.cat_from_radio("FA014074000;") == []  # nobody connected
    sid = login(sm)
    assert sm.cat_from_radio("FA014074000;") == []  # CAT port not initialised yet
    full_setup(sm, sid)
    out = [decoded(sm.cat_from_radio(t))[0] for t in ("FA014074000;", "RM1123000;")]
    assert [(p, to) for p, to, _ in out] == [(Channel.CAT, addr(Channel.CAT))] * 2
    replies = [m.parse_cat_response(pk.body) for _, _, pk in out]
    assert replies == [m.CatResponse(1, "FA014074000;"), m.CatResponse(2, "RM1123000;")]
    assert all(pk.msg_type is MsgType.DATA_RESPONSE and pk.channel is Channel.CAT for _, _, pk in out)


def test_client_port_change_is_followed():
    """NAT may change the client's source port; replies follow the last one seen."""
    sm = mgr()
    sid = login(sm)
    full_setup(sm, sid)
    new = ("10.0.0.5", 41111)
    sm.handle(Channel.CAT, new, pkt(Channel.CAT, MsgType.KEEPALIVE, m.KEEPALIVE_BODY), 1)
    assert [to for _, to, _ in decoded(sm.cat_from_radio("FA014074000;"))] == [new, new]


@pytest.mark.parametrize("bad", [b"", b"\x01\x00"])
def test_garbage_bodies_do_not_crash(bad):
    sm = mgr()
    login(sm)
    for ch, mt in [(Channel.CTRL, MsgType.SETUP), (Channel.CAT, MsgType.PORT_INIT), (Channel.CAT, MsgType.DATA)]:
        assert sm.handle(ch, addr(ch), pkt(ch, mt, bad), 0) == []
    assert sm.handle(Channel.CTRL, CLIENT, pkt(Channel.CTRL, MsgType.AUTH, bad, seq=6), 5) == []


# ---------------------------------------------------------------- audio, scope


def test_audio_and_scope_only_after_port_init():
    sm = mgr()
    pcm = bytes(640)
    assert sm.audio_chunk(pcm) == [] and sm.scope_frame(bytes(4096)) == []
    sid = login(sm)
    assert sm.audio_chunk(pcm) == [] and sm.scope_frame(bytes(4096)) == []
    full_setup(sm, sid)

    (port, to, pk), (_, _, copy) = decoded(sm.audio_chunk(pcm))
    assert copy.body == pk.body and copy.seq != pk.seq
    assert (port, to) == (Channel.AUDIO, addr(Channel.AUDIO))
    assert pk.msg_type is MsgType.DATA_RESPONSE and pk.channel is Channel.AUDIO
    frame = m.parse_rx_audio(pk.body)
    assert frame.frame_seq == 0 and frame.sample_rate == 16000 and frame.pcm == pcm
    assert m.parse_rx_audio(decoded(sm.audio_chunk(pcm))[0][2].body).frame_seq == 1

    body = bytes(range(256)) * 16
    (port, to, pk), = decoded(sm.scope_frame(body))
    assert (port, to) == (Channel.SCOPE, addr(Channel.SCOPE))
    assert pk.body == body and pk.msg_type is MsgType.DATA_RESPONSE


def test_audio_stops_when_session_ends():
    sm = mgr()
    sid = login(sm)
    full_setup(sm, sid)
    sm.close()
    assert sm.audio_chunk(bytes(640)) == [] and sm.scope_frame(bytes(4096)) == []


# ------------------------------------------------------------------ web panel


def mgr_web():
    sm = mgr()
    sm.web_take("dev", 0.0)
    return sm


def asked():
    sm = mgr()
    sm.web_take("dev", 0.0)
    assert CatToRadio("TX1;") in sm.web_ptt(True, 0.5)
    assert sm.handle(Channel.CTRL, CLIENT, auth(pw="wrong"), 0.6) == [] and sm.request is None
    assert sm.handle(Channel.CTRL, ("10.0.0.6", 1), auth(), 1.0) == []
    assert sm.request.who == "op from 10.0.0.6" and sm.web == "dev" and sm.ptt.keyed and sm.session is None
    return sm


def test_the_web_panel_accepts_a_client():
    sm = asked()
    sm.handle(Channel.CTRL, ("10.0.0.6", 2), auth(), 9.0)  # it tries again: still one request
    assert sm.request.since == 1.0
    actions = sm.answer(True, 10.0)
    # The panel's transmission ends before the session begins, and the login that waits is answered.
    assert actions.index(CatToRadio("TX0;")) < next(i for i, a in enumerate(actions) if isinstance(a, SessionStarted))
    assert sends(actions)[0].addr == ("10.0.0.6", 2)
    assert sm.web == "" and sm.session is not None and sm.request is None and not sm.ptt.keyed
    assert sm.web_ptt(True, 10.1) == [] and not sm.ptt.keyed
    assert sm.web_release(10.2) == [] and sm.session is not None  # not the client's transmission


def test_the_web_panel_declines_a_client():
    sm = asked()
    assert sm.answer(False, 2.0) == [] and sm.web == "dev" and sm.ptt.keyed
    for now in (3.0, 10.0, 24.0):  # it keeps trying: not asked again
        assert sm.handle(Channel.CTRL, ("10.0.0.6", 1), auth(), now) == [] and sm.request is None
    sm.handle(Channel.CTRL, ("10.0.0.6", 1), auth(), 60.0)
    assert sm.request is not None


def test_nobody_answers_the_request():
    sm = asked()
    sm.web_alive(30.0)
    sm.tick(30.0)
    assert sm.web == "dev" and sm.request is not None
    sm.tick(31.1)
    # The login is too old to answer: the radio is free for the next one.
    assert sm.web == "" and sm.session is None and sm.request is None
    login(sm, 40.0)
    assert sm.session is not None


def test_start_control_ends_the_client_that_has_the_radio():
    sm = mgr()
    sid = login(sm)
    ended = [a for a in sm.web_take("dev", 1.0) if isinstance(a, SessionEnded)]
    assert ended == [SessionEnded(sid, "taken over by the web panel")] and sm.session is None
    sm2 = mgr()
    assert sm2.serial_open("WSJT-X") and not mgr_web().serial_open("WSJT-X")
    sm2.web_take("dev", 1.0)
    assert sm2.serial == "" and sm2.web == "dev"


def test_a_web_user_without_a_name_still_has_the_radio():
    sm = mgr()
    sm.web_take("", 0.0)
    assert sm.web
