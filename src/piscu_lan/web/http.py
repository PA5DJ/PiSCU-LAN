"""A small HTTP/1.1 server on asyncio: one request per connection, JSON in and out.

A request can also become a WebSocket (RFC 6455): the handler answers with :class:`Upgrade`.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import ssl
import struct
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

MAX_BODY = 64 * 1024
TIMEOUT = 15.0

#: WebSocket: the largest message taken from the browser.
WS_MAX_MESSAGE = 64 * 1024
#: A ping this often; a browser that sent nothing for WS_DEAD seconds is gone.
WS_PING = 15.0
WS_DEAD = 45.0
WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class HttpError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(slots=True)
class Request:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes = b""
    #: Came over HTTPS.
    secure: bool = False
    #: The address of the browser (or of the SSH tunnel: then 127.0.0.1).
    client: str = ""

    def json(self) -> dict:
        # Other sites cannot send this type without the browser asking us first.
        if self.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HttpError(415, "JSON expected")
        try:
            data = json.loads(self.body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise HttpError(400, "invalid JSON")
        return data

    def cookie(self, name: str) -> str:
        for part in self.headers.get("cookie", "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return ""

    def same_origin(self) -> bool:
        """A browser names the page that opens a WebSocket in Origin; it must be ours.

        Compared with Host, not with a fixed name, so an SSH tunnel (localhost:8080) works too.
        Programs that are not browsers send no Origin, and cannot be misused by another site.
        """
        origin = self.headers.get("origin")
        if origin is None:
            return True
        host = self.headers.get("host", "").lower()
        return bool(host) and urlsplit(origin).netloc.lower() == host


@dataclass(slots=True)
class Response:
    body: bytes
    status: int = 200
    type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def json(cls, data: object, status: int = 200, **headers: str) -> Response:
        return cls(json.dumps(data).encode(), status, headers=headers)

    def encode(self) -> bytes:
        headers = {
            "Content-Type": self.type,
            "Content-Length": str(len(self.body)),
            "Connection": "close",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; frame-ancestors 'none'",
            **self.headers,
        }
        head = f"HTTP/1.1 {self.status} {HTTPStatus(self.status).phrase}\r\n"
        head += "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        return head.encode("latin-1") + b"\r\n" + self.body


class Closed(ConnectionError):
    """The WebSocket is closed."""


class WebSocket:
    """One WebSocket from a browser. The server's frames are not masked, the browser's must be."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader, self._writer = reader, writer
        self._messages: asyncio.Queue[bytes | str] = asyncio.Queue(32)
        self._sending = asyncio.Lock()
        self._heard = asyncio.get_running_loop().time()
        self.closed = asyncio.Event()

    async def send(self, data: bytes | str) -> None:
        """Text for a str, binary for bytes."""
        if isinstance(data, str):
            await self._frame(0x1, data.encode())
        else:
            await self._frame(0x2, data)

    async def receive(self) -> bytes | str:
        get = asyncio.ensure_future(self._messages.get())
        closed = asyncio.ensure_future(self.closed.wait())
        try:
            await asyncio.wait({get, closed}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            closed.cancel()
            if not get.done():  # also when this receive is cancelled: no task is left waiting on the queue
                get.cancel()
        if get.done() and not get.cancelled():
            return get.result()
        raise Closed("closed")

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed.is_set():
            return
        try:
            await self._frame(0x8, struct.pack(">H", code) + reason.encode()[:120])
        except (ConnectionError, TimeoutError):
            pass
        self.closed.set()

    async def _frame(self, opcode: int, payload: bytes) -> None:
        if self.closed.is_set():
            raise Closed("closed")
        n = len(payload)
        if n < 126:
            head = struct.pack(">BB", 0x80 | opcode, n)
        elif n < 65536:
            head = struct.pack(">BBH", 0x80 | opcode, 126, n)
        else:
            head = struct.pack(">BBQ", 0x80 | opcode, 127, n)
        async with self._sending:
            self._writer.write(head + payload)
            try:
                await asyncio.wait_for(self._writer.drain(), TIMEOUT)
            except (ConnectionError, TimeoutError):
                self.closed.set()
                raise Closed("the browser does not take data") from None

    async def _read_frame(self) -> tuple[bool, int, bytes]:
        b1, b2 = await self._reader.readexactly(2)
        fin, opcode, length = bool(b1 & 0x80), b1 & 0x0F, b2 & 0x7F
        if b1 & 0x70 or not b2 & 0x80:  # no extensions; a browser masks every frame
            raise ProtocolError(1002)
        if length == 126:
            (length,) = struct.unpack(">H", await self._reader.readexactly(2))
        elif length == 127:
            (length,) = struct.unpack(">Q", await self._reader.readexactly(8))
        if opcode >= 0x8 and (length > 125 or not fin):
            raise ProtocolError(1002)
        if length > WS_MAX_MESSAGE:
            raise ProtocolError(1009)
        mask = await self._reader.readexactly(4)
        data = await self._reader.readexactly(length)
        if length:  # unmask all bytes at once, as one big number
            key = (mask * (length // 4 + 1))[:length]
            data = (int.from_bytes(data, "big") ^ int.from_bytes(key, "big")).to_bytes(length, "big")
        self._heard = asyncio.get_running_loop().time()
        return fin, opcode, data

    async def _read(self) -> None:
        """Takes the browser's frames: answers pings and closes, queues the messages."""
        parts: list[bytes] = []
        kind = 0
        try:
            while not self.closed.is_set():
                fin, opcode, data = await self._read_frame()
                if opcode == 0x8:
                    code = data[:2] if len(data) >= 2 else struct.pack(">H", 1000)
                    await self._frame(0x8, code)
                    break
                if opcode == 0x9:
                    await self._frame(0xA, data)
                    continue
                if opcode == 0xA:
                    continue
                if opcode in (0x1, 0x2):
                    if parts:
                        raise ProtocolError(1002)
                    kind = opcode
                elif opcode != 0x0 or not parts and not kind:
                    raise ProtocolError(1002)
                parts.append(data)
                if sum(map(len, parts)) > WS_MAX_MESSAGE:
                    raise ProtocolError(1009)
                if fin:
                    message = b"".join(parts)
                    parts, done, kind = [], kind, 0
                    if done == 0x1:
                        try:
                            await self._messages.put(message.decode())
                        except UnicodeDecodeError:
                            raise ProtocolError(1007) from None
                    else:
                        await self._messages.put(message)
        except ProtocolError as exc:
            await self.close(exc.code)
        except (asyncio.IncompleteReadError, ConnectionError, TimeoutError):
            pass
        finally:
            self.closed.set()

    async def _ping(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while not self.closed.is_set():
                await asyncio.sleep(WS_PING)
                if loop.time() - self._heard > WS_DEAD:
                    log.info("web socket: the browser is gone")
                    await self.close(1001)
                    return
                await self._frame(0x9, b"")
        except Closed:
            pass


class ProtocolError(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


@dataclass(slots=True)
class Upgrade:
    """A handler's answer that turns the request into a WebSocket, served by ``run``."""

    run: Callable[[WebSocket], Awaitable[None]]


def upgrade_head(request: Request) -> bytes:
    """The 101 answer, or HttpError when the request is no proper WebSocket handshake."""
    h = request.headers
    if (
        request.method != "GET"
        or h.get("upgrade", "").lower() != "websocket"
        or "upgrade" not in [p.strip().lower() for p in h.get("connection", "").split(",")]
    ):
        raise HttpError(400, "WebSocket expected")
    if h.get("sec-websocket-version") != "13":
        raise HttpError(426, "WebSocket version 13 expected")
    key = h.get("sec-websocket-key", "")
    try:
        if len(base64.b64decode(key, validate=True)) != 16:
            raise ValueError
    except (binascii.Error, ValueError):
        raise HttpError(400, "bad WebSocket key") from None
    accept = base64.b64encode(hashlib.sha1(key.encode() + WS_GUID).digest()).decode()
    return (
        "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
    ).encode()


async def _serve_websocket(answer: Upgrade, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    ws = WebSocket(reader, writer)
    tasks = [asyncio.create_task(ws._read(), name="ws-read"), asyncio.create_task(ws._ping(), name="ws-ping")]
    try:
        await answer.run(ws)
    except Closed:
        pass
    except Exception:  # noqa: BLE001
        log.exception("web socket failed")
        await ws.close(1011)
    finally:
        await ws.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


Handler = Callable[[Request], Awaitable["Response | Upgrade"]]


async def read_request(reader: asyncio.StreamReader) -> Request:
    try:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
    except asyncio.LimitOverrunError:
        raise HttpError(431, "headers too large") from None
    first, *lines = head.split("\r\n")
    parts = first.split(" ")
    if len(parts) != 3 or not parts[1].startswith("/"):
        raise HttpError(400, "bad request")
    headers = {}
    for line in lines:
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    length = headers.get("content-length", "0")
    if not (length.isascii() and length.isdigit()) or "transfer-encoding" in headers:
        raise HttpError(400, "bad request")
    if int(length) > MAX_BODY:
        raise HttpError(413, "too large")
    return Request(parts[0], parts[1].split("?")[0], headers, await reader.readexactly(int(length)))


async def serve(handler: Handler, bind: str, port: int, tls: ssl.SSLContext | None = None) -> asyncio.Server:
    async def connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                request = await asyncio.wait_for(read_request(reader), TIMEOUT)
                request.secure = tls is not None
                peer = writer.get_extra_info("peername")
                request.client = str(peer[0]) if peer else ""
                response = await handler(request)
                if isinstance(response, Upgrade):
                    writer.write(upgrade_head(request))
                    await asyncio.wait_for(writer.drain(), TIMEOUT)
                    await _serve_websocket(response, reader, writer)
                    return
            except HttpError as exc:
                response = Response.json({"error": str(exc)}, exc.status)
            except (asyncio.IncompleteReadError, TimeoutError, ConnectionError):
                return
            except Exception:  # noqa: BLE001
                log.exception("web request failed")
                response = Response.json({"error": "internal error, see the log"}, 500)
            writer.write(response.encode())
            await asyncio.wait_for(writer.drain(), TIMEOUT)
        except (ConnectionError, TimeoutError):
            pass
        finally:
            writer.close()

    if tls is None:
        return await asyncio.start_server(connection, bind, port, limit=16 * 1024)
    return await asyncio.start_server(connection, bind, port, limit=16 * 1024, ssl=tls, ssl_handshake_timeout=TIMEOUT)
