"""Decode SCU-LAN10 datagrams given as hex, e.g. copied from Wireshark.

    piscu-decode 5a5a0e00000101a0a15e585d595a5b585956
    piscu-decode -          # one hex datagram per line on stdin
"""

from __future__ import annotations

import argparse
import sys

from ..protocol import Channel, MsgType, ProtocolError, decode
from ..protocol import messages as m


def describe(datagram: bytes) -> str:
    try:
        p = decode(datagram)
    except ProtocolError as exc:
        return f"INVALID: {exc}"

    head = (
        f"seq={p.seq:3d} key=0x{p.key:02x} {p.channel.name:<5} "
        f"{p.msg_type.name:<14} body={len(p.body)}B"
    )
    detail = ""
    try:
        if p.msg_type is MsgType.AUTH:
            a = m.parse_auth_request(p.body)
            detail = f"user={a.username!r} password={'*' * len(a.password)}"
        elif p.msg_type is MsgType.AUTH_RESPONSE:
            r = m.parse_auth_response(p.body)
            detail = f"session=0x{r.session_id:02x} caps={r.capabilities.hex(' ')}"
        elif p.channel is Channel.CAT and p.msg_type is MsgType.DATA:
            c = m.parse_cat_command(p.body)
            detail = f"session=0x{c.session_id:02x} cmd_seq={c.cmd_seq} {c.text!r}"
        elif p.channel is Channel.CAT and p.msg_type is MsgType.DATA_RESPONSE:
            r = m.parse_cat_response(p.body)
            detail = f"resp_seq={r.resp_seq} {r.text!r}"
        elif p.channel is Channel.AUDIO and p.msg_type is MsgType.DATA_RESPONSE:
            a = m.parse_rx_audio(p.body)
            detail = f"frame={a.frame_seq} rate={a.sample_rate} pcm={len(a.pcm)}B"
        elif p.channel is Channel.AUDIO and p.msg_type is MsgType.DATA:
            t = m.parse_tx_audio(p.body)
            what = f"tx {len(t.data)}B" if t.data else "audio open"
            detail = f"session=0x{t.session_id:02x} {what} codec={t.codec} rate={t.sample_rate} header={p.body[4:28].hex(' ')}"
        elif p.channel is Channel.SCOPE and p.msg_type is MsgType.DATA_RESPONSE:
            main = m.scope_main_row(p.body)
            sub = m.scope_sub_row(p.body)
            if main:
                detail = f"main: strongest={255 - min(main)} sub={'yes' if any(sub) else 'none'}"
            else:
                detail = "(empty scope frame)"
        elif p.msg_type in (MsgType.SETUP, MsgType.PORT_INIT):
            s = m.parse_session_body(p.body)
            sid = s.setup_id
            detail = f"session=0x{s.session_id:02x}" + (f" setup_id=0x{sid:02x}" if sid else "")
    except ProtocolError as exc:
        detail = f"(body not understood: {exc})"

    if not detail and len(p.body) <= 32:
        detail = p.body.hex(" ")
    return f"{head}  {detail}".rstrip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("hex", nargs="+", help="datagram(s) as hex, or - to read lines from stdin")
    args = ap.parse_args(argv)

    lines = sys.stdin.read().split() if args.hex == ["-"] else args.hex
    for line in lines:
        try:
            datagram = bytes.fromhex(line.replace(":", ""))
        except ValueError:
            print(f"not hex: {line[:40]}")
            continue
        print(describe(datagram))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
