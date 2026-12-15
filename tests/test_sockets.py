"""Answers come from the address that the client used, also with cable and Wi-Fi in one network."""

import asyncio
import socket
import sys

import pytest

from piscu_lan.cat import SimulatedRadio
from piscu_lan.client import ScuLanClient
from piscu_lan.config import parse
from piscu_lan.server.sockets import IP_PKTINFO, MAX_CLIENTS, PKTINFO, ReplySocket, open_udp
from piscu_lan.server.udp import ScuLanServer

from test_web import ACCOUNT, free_udp_base

CABLE, WIFI = bytes([192, 168, 1, 254]), bytes([192, 168, 1, 233])


class Echo(asyncio.DatagramProtocol):
    def __init__(self):
        self.errors = []

    def datagram_received(self, data, addr):
        self.transport.sendto(data, addr)

    def error_received(self, exc):
        self.errors.append(exc)


class FakeSocket:
    def __init__(self, packets):
        self.packets, self.sent = packets, []

    def recvmsg(self, size, extra):
        if not self.packets:
            raise BlockingIOError
        data, ours, addr = self.packets.pop(0)
        return data, [(socket.IPPROTO_IP, IP_PKTINFO, PKTINFO.pack(3, ours, ours))], 0, addr

    def sendmsg(self, parts, extra, flags, addr):
        [(_, kind, info)] = extra
        assert kind == IP_PKTINFO
        self.sent.append((b"".join(parts), PKTINFO.unpack(info), addr))


def test_each_answer_has_the_address_that_was_asked():
    pc, phone = ("192.168.0.30", 5000), ("192.168.0.31", 5000)
    sock = FakeSocket([(b"a", WIFI, pc), (b"b", CABLE, phone), (b"c", CABLE, pc)])
    echo = Echo()
    echo.transport = ReplySocket(sock, echo)
    echo.transport.read()
    none = bytes(4)
    assert sock.sent == [(b"a", (0, WIFI, none), pc), (b"b", (0, CABLE, none), phone), (b"c", (0, CABLE, none), pc)]
    sock.packets = [(b"x", WIFI, ("10.0.0.1", port)) for port in range(1, 30)] * 4
    for _ in range(8):
        echo.transport.read()
    assert len(echo.transport._ours) <= MAX_CLIENTS and not echo.errors


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux has every 127.x address")
def test_on_real_sockets_with_two_addresses():
    async def main():
        base = free_udp_base()
        transport, echo = await open_udp(Echo, ("0.0.0.0", base))
        echo.transport = transport
        loop = asyncio.get_running_loop()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.setblocking(False)
            client.bind(("127.0.0.1", 0))
            for ours in ("127.0.0.2", "127.0.0.1", "127.0.0.3"):
                await loop.sock_sendto(client, b"hello", (ours, base))
                assert await asyncio.wait_for(loop.sock_recvfrom(client, 100), 5) == (b"hello", (ours, base))
        transport.close()
        # The port is free at once.
        again, _ = await open_udp(Echo, ("0.0.0.0", base))
        again.close()

        cfg = parse({"network": {"base_port": base}, **ACCOUNT})
        async with ScuLanServer(cfg.server, SimulatedRadio("FTDX10")):
            async with ScuLanClient("127.0.0.2", base, "op", "x") as c:
                assert await c.query("ID;") == "ID0761;"

    asyncio.run(main())
