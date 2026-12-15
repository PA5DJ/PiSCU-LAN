"""A small HTTP/1.1 server on asyncio: one request per connection, JSON in and out."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from http import HTTPStatus

log = logging.getLogger(__name__)

MAX_BODY = 64 * 1024
TIMEOUT = 15.0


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
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
            **self.headers,
        }
        head = f"HTTP/1.1 {self.status} {HTTPStatus(self.status).phrase}\r\n"
        head += "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        return head.encode("latin-1") + b"\r\n" + self.body


Handler = Callable[[Request], Awaitable[Response]]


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


async def serve(handler: Handler, bind: str, port: int) -> asyncio.Server:
    async def connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                request = await asyncio.wait_for(read_request(reader), TIMEOUT)
                response = await handler(request)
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

    return await asyncio.start_server(connection, bind, port, limit=16 * 1024)
