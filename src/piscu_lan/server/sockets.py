"""UDP sockets that answer from the address that the client used.

A Pi with a cable and Wi-Fi in the same network has two addresses there. A
plain socket answers from the one of the cable, also to a client that sent to
the other one, and such a client ignores that. So on Linux every answer gets
the right source address (IP_PKTINFO, see ip(7)).
"""

from __future__ import annotations

import asyncio
import socket
import struct
import sys
from collections.abc import Callable

#: Linux; Python has no name for it in every version.
IP_PKTINFO = 8
#: struct in_pktinfo: interface, our address, address in the packet.
PKTINFO = struct.Struct("=i4s4s")
#: Clients to remember the address for. Only the newest one matters.
MAX_CLIENTS = 64
#: Packets to read before other work gets a turn.
MAX_BURST = 32

Address = tuple[str, int]


class ReplySocket:
    """Like an asyncio datagram transport, for one IPv4 port."""

    def __init__(self, sock: socket.socket, protocol: asyncio.DatagramProtocol) -> None:
        self._sock = sock
        self._protocol = protocol
        self._ours: dict[Address, bytes] = {}  # client -> our address
        self._closed = False

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._loop.add_reader(self._sock.fileno(), self.read)

    def read(self) -> None:
        for _ in range(MAX_BURST):
            if self._closed:
                return
            try:
                data, extra, _, addr = self._sock.recvmsg(65535, 64)
            except (BlockingIOError, InterruptedError):
                return
            except OSError as exc:
                self._protocol.error_received(exc)
                return
            for level, kind, info in extra:
                if (level, kind) == (socket.IPPROTO_IP, IP_PKTINFO) and len(info) >= PKTINFO.size:
                    self._ours.pop(addr, None)
                    if len(self._ours) >= MAX_CLIENTS:
                        del self._ours[next(iter(self._ours))]
                    self._ours[addr] = PKTINFO.unpack_from(info)[1]
            self._protocol.datagram_received(data, addr)

    def sendto(self, data: bytes, addr: Address) -> None:
        if self._closed:
            return
        ours = self._ours.get(addr)
        try:
            if ours is not None:
                # Interface 0: Linux picks the best one, the address stays ours.
                info = PKTINFO.pack(0, ours, bytes(4))
                self._sock.sendmsg([data], [(socket.IPPROTO_IP, IP_PKTINFO, info)], 0, addr)
            else:
                self._sock.sendto(data, addr)
        except OSError as exc:  # also a full buffer: UDP may lose a packet
            self._protocol.error_received(exc)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._loop.remove_reader(self._sock.fileno())
            self._sock.close()
            self._protocol.connection_lost(None)


async def open_udp(protocol: Callable[[], asyncio.DatagramProtocol], local: Address):
    """Returns (transport, protocol)."""
    if sys.platform != "linux":
        return await asyncio.get_running_loop().create_datagram_endpoint(protocol, local_addr=local)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setblocking(False)
        sock.setsockopt(socket.IPPROTO_IP, IP_PKTINFO, 1)
        sock.bind(local)
    except OSError:
        sock.close()
        raise
    made = protocol()
    transport = ReplySocket(sock, made)
    transport.start()
    return transport, made
