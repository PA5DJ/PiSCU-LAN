from piscu_lan.protocol import Channel, MsgType, encode
from piscu_lan.protocol import messages as m
from piscu_lan.protocol.constants import AUTH_KEY, AUTH_SEQ, INIT_PACKETS
from piscu_lan.tools.decode import describe, main


def test_describe_init_packet():
    assert describe(INIT_PACKETS[0]).startswith("seq=  1 key=0x5d CTRL  KEEPALIVE")


def test_describe_hides_password():
    d = encode(AUTH_SEQ, Channel.CTRL, MsgType.AUTH, m.build_auth_request("op", "hunter2"), key=AUTH_KEY)
    out = describe(d)
    assert "user='op'" in out and "hunter2" not in out


def test_describe_cat_and_invalid():
    d = encode(2, Channel.CAT, MsgType.DATA_RESPONSE, m.build_cat_response(4, "FA007007000;"))
    assert "'FA007007000;'" in describe(d)
    assert describe(b"\x00\x01").startswith("INVALID")


def test_main_cli(capsys):
    assert main([INIT_PACKETS[1].hex(), "zz"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "KEEPALIVE" in out[0]
    assert out[1].startswith("not hex")
