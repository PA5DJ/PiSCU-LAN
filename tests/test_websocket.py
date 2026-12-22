"""The WebSocket in the web server, and the scope pushed over it."""

import asyncio
import base64
import hashlib
import os
import struct
from dataclasses import replace
from pathlib import Path

from piscu_lan.config import parse
from piscu_lan.web import app as web_app
from piscu_lan.web import http
from piscu_lan.web.app import SCOPE_HEAD
from piscu_lan.web.http import Upgrade, serve

from test_web import ACCOUNT, build, with_app

KEY = base64.b64encode(os.urandom(16)).decode()


def accept(key):
    return base64.b64encode(hashlib.sha1(key.encode() + http.WS_GUID).digest()).decode()


class Client:
    """A browser's side: masks every frame."""

    def __init__(self, reader, writer):
        self.r, self.w = reader, writer

    @classmethod
    async def open(cls, port, path="/", cookie="", origin="http://pi", host="pi", key=KEY, extra=""):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        head = f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: keep-alive, Upgrade\r\n"
        head += f"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {key}\r\n"
        if origin:
            head += f"Origin: {origin}\r\n"
        if cookie:
            head += f"Cookie: {cookie}\r\n"
        w.write((head + extra + "\r\n").encode())
        answer = (await r.readuntil(b"\r\n\r\n")).decode()
        return cls(r, w), answer

    def frame(self, opcode, payload=b"", fin=True, masked=True):
        n = len(payload)
        b1 = (0x80 if fin else 0) | opcode
        if n < 126:
            head = struct.pack(">BB", b1, (0x80 if masked else 0) | n)
        else:
            head = struct.pack(">BBH", b1, (0x80 if masked else 0) | 126, n)
        if not masked:
            return head + payload
        mask = os.urandom(4)
        return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))

    async def send(self, opcode, payload=b"", **kw):
        self.w.write(self.frame(opcode, payload, **kw))
        await self.w.drain()

    async def receive(self, timeout=3.0):
        async def one():
            b1, b2 = await self.r.readexactly(2)
            assert not b2 & 0x80, "the server must not mask"
            n = b2 & 0x7F
            if n == 126:
                (n,) = struct.unpack(">H", await self.r.readexactly(2))
            elif n == 127:
                (n,) = struct.unpack(">Q", await self.r.readexactly(8))
            return b1 & 0x0F, await self.r.readexactly(n)

        return await asyncio.wait_for(one(), timeout)

    def close(self):
        self.w.close()


def run(handler, test):
    async def main():
        server = await serve(handler, "127.0.0.1", 0)
        try:
            await test(server.sockets[0].getsockname()[1])
        finally:
            server.close()

    asyncio.run(main())


async def echo_handler(request):
    async def echo(ws):
        while True:
            await ws.send(await ws.receive())

    return Upgrade(echo)


def test_handshake_answers_as_the_rfc_says():
    assert accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="  # RFC 6455, 1.3

    async def test(port):
        c, head = await Client.open(port)
        assert head.startswith("HTTP/1.1 101 ")
        assert f"Sec-WebSocket-Accept: {accept(KEY)}" in head
        c.close()
        for key in ("", "short", "!!!!"):
            _, head = await Client.open(port, key=key)
            assert head.startswith("HTTP/1.1 400 ")
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(b"GET / HTTP/1.1\r\nHost: pi\r\n\r\n")  # no upgrade asked
        assert (await r.read()).startswith(b"HTTP/1.1 400 ")
        w.close()

    run(echo_handler, test)


def test_messages_pings_and_fragments():
    async def test(port):
        c, _ = await Client.open(port)
        await c.send(0x1, "hallo 73".encode())
        assert await c.receive() == (0x1, b"hallo 73")
        await c.send(0x2, bytes(range(256)) * 2)  # 512 bytes: a 16-bit length
        assert await c.receive() == (0x2, bytes(range(256)) * 2)
        await c.send(0x9, b"ping?")
        assert await c.receive() == (0xA, b"ping?")
        await c.send(0x1, b"in ", fin=False)
        await c.send(0x9, b"")  # a control frame may come between the parts
        assert await c.receive() == (0xA, b"")
        await c.send(0x0, b"parts")
        assert await c.receive() == (0x1, b"in parts")
        await c.send(0x8, struct.pack(">H", 1000))
        assert await c.receive() == (0x8, struct.pack(">H", 1000))
        c.close()

    run(echo_handler, test)


def test_bad_frames_close_the_socket():
    async def test(port):
        for frame, code in [
            (dict(opcode=0x1, payload=b"x", masked=False), 1002),  # a browser always masks
            (dict(opcode=0x0, payload=b"x"), 1002),  # a continuation without a start
            (dict(opcode=0x1, payload=b"\xff\xfe"), 1007),  # text that is no UTF-8
            (dict(opcode=0x2, payload=bytes(http.WS_MAX_MESSAGE + 1)), 1009),
        ]:
            c, _ = await Client.open(port)
            c.w.write(c.frame(**frame) if frame["opcode"] != 0x2 else c.frame(0x2, frame["payload"][:1], fin=False))
            if frame["opcode"] == 0x2:  # too large: in parts, each one allowed
                for _ in range(2):
                    c.w.write(c.frame(0x0, bytes(http.WS_MAX_MESSAGE // 2), fin=False))
            await c.w.drain()
            assert await c.receive() == (0x8, struct.pack(">H", code))
            c.close()

    run(echo_handler, test)


def test_a_silent_browser_is_dropped(monkeypatch):
    monkeypatch.setattr(http, "WS_PING", 0.05)
    monkeypatch.setattr(http, "WS_DEAD", 0.2)

    async def test(port):
        c, _ = await Client.open(port)
        assert (await c.receive())[0] == 0x9  # pinged
        while (frame := await c.receive())[0] == 0x9:
            pass  # no pong sent
        assert frame == (0x8, struct.pack(">H", 1001))
        c.close()

    run(echo_handler, test)


def test_scope_is_pushed_to_a_logged_in_page_of_this_site(tmp_path, monkeypatch):
    async def test(app, browser, path):
        _, head = await Client.open(app.port, "/api/ws/scope")
        assert head.startswith("HTTP/1.1 401 ")
        await browser("/api/login", {"code": app.code})
        for origin, host in (("http://evil.example", "pi"), ("http://pi", "other")):
            _, head = await Client.open(app.port, "/api/ws/scope", browser.cookie, origin, host)
            assert head.startswith("HTTP/1.1 403 ")
        # Through an SSH tunnel: Origin and Host both localhost:8080. Without Origin: not a browser.
        for origin, host in (("http://localhost:8080", "localhost:8080"), ("", "pi")):
            c, head = await Client.open(app.port, "/api/ws/scope", browser.cookie, origin, host)
            assert head.startswith("HTTP/1.1 101 ")
            c.close()

        c, _ = await Client.open(app.port, "/api/ws/scope", browser.cookie)
        assert await c.receive() == (0x2, SCOPE_HEAD.pack(0, 0, 0, 0, 0, 0, 0, 0))  # no scope yet
        app.server = build(parse(ACCOUNT))
        frame = bytearray(4096)
        frame[:850] = bytes(i % 256 for i in range(850))
        frame[3038:3042] = (14074000).to_bytes(4, "big")
        frame[0x0BD6] = 0x04  # 20 kHz CENTER around 14.074 MHz
        frame[0x0BE2:0x0BE6] = (14074000).to_bytes(4, "big")
        frame[0x0BDA:0x0BDE] = (14075500).to_bytes(4, "big")  # the filter centre in USB
        app.server._on_scope_frame(bytes(frame))
        kind, message = await c.receive()
        assert kind == 0x2
        assert message[: SCOPE_HEAD.size] == SCOPE_HEAD.pack(1, 14074000, 14064000, 14084000, 1, 200, 0, 14075500)
        # The row on the span, then the audio spectrum.
        assert message[SCOPE_HEAD.size :] == bytes(frame[29:821]) + bytes(frame[1700:1900])
        app.server._on_scope_frame(bytes(frame))
        assert (await c.receive())[1][:4] == (2).to_bytes(4, "big")  # each new frame once

        # An FTDX101: both receivers, each with its own row, range and audio spectrum.
        app.config = replace(app.config, radio=replace(app.config.radio, model="FTDX101MP"))
        real = (Path(__file__).parent / "data" / "ftdx101-frame.bin").read_bytes()
        app.server._on_scope_frame(real)
        for rx, vfo, low, row, af in ((0, 14096520, 13996520, 29, 1700), (1, 14075960, 13975960, 879, 2300)):
            _, message = await c.receive()
            head = SCOPE_HEAD.unpack(message[: SCOPE_HEAD.size])
            assert head == (3, vfo, low, low + 200_000, 1, 200, rx, vfo - 105)
            assert message[SCOPE_HEAD.size :] == real[row : row + 792] + real[af : af + 200]

        await browser("/api/logout", {})
        assert await c.receive() == (0x8, struct.pack(">H", 4001) + b"log in first")
        c.close()
        app.server = None

    with_app(tmp_path, test, "")


def test_open_sockets_are_limited(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "MAX_SOCKETS", 2)

    async def test(app, browser, path):
        await browser("/api/login", {"code": app.code})
        open_ = []
        for _ in range(2):
            c, head = await Client.open(app.port, "/api/ws/scope", browser.cookie)
            assert head.startswith("HTTP/1.1 101 ")
            await c.receive()
            open_.append(c)
        _, head = await Client.open(app.port, "/api/ws/scope", browser.cookie)
        assert head.startswith("HTTP/1.1 503 ")
        for c in open_:
            c.close()

    with_app(tmp_path, test, "")


def test_a_cancelled_receive_leaves_no_task_waiting():
    # A handler that is cancelled while it waits for a message (the page goes away) must not leave
    # the queue's get() behind: asyncio would log "Task was destroyed but it is pending!".
    async def main():
        reader = asyncio.StreamReader()
        ws = http.WebSocket(reader, None)
        waiting = asyncio.ensure_future(ws.receive())
        await asyncio.sleep(0)
        before = asyncio.all_tasks() - {asyncio.current_task(), waiting}
        assert before  # the get() and the wait for closing
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        await asyncio.sleep(0)
        assert all(task.done() for task in before)

    asyncio.run(main())
