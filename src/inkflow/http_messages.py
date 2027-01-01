"""HTTP requests and responses as the server reads and writes them.

Only what `serve` needs: one request per connection, with a body of known length.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from http import HTTPStatus

__all__ = ["BadRequest", "Request", "Response", "read_request"]

_MAX_BODY_BYTES = 1024 * 1024


class BadRequest(Exception):
    """The client sent something that is not a request this server can read."""


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    """As sent, percent-encoded and with the query."""
    headers: Mapping[str, str]
    """By lower-case name."""
    body: bytes = b""


@dataclass(frozen=True)
class Response:
    status: HTTPStatus
    content_type: str
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict[str, str])

    def encode(self) -> bytes:
        headers = {
            "Content-Type": self.content_type,
            "Cache-Control": "no-store",
            "Connection": "close",
            "Content-Length": str(len(self.body)),
            **self.headers,
        }
        lines = [f"HTTP/1.1 {self.status.value} {self.status.phrase}"]
        lines += [f"{name}: {value}" for name, value in headers.items()]
        return "\r\n".join([*lines, "", ""]).encode() + self.body


async def read_request(reader: asyncio.StreamReader) -> Request | None:
    """The request, or None if the client closed the connection without one.
    Browsers open connections ahead of time and do not use all of them."""
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError as exc:
        if not exc.partial:
            return None
        raise BadRequest("the request ends in its headers") from exc
    except asyncio.LimitOverrunError as exc:
        raise BadRequest("the headers are too long") from exc
    request_line, *header_lines = head.decode(errors="replace").split("\r\n")
    parts = request_line.split(" ")
    if len(parts) != 3:
        raise BadRequest("the request line cannot be read")
    headers: dict[str, str] = {}
    for line in header_lines:
        name, _, value = line.partition(":")
        headers[name.lower()] = value.strip()
    return Request(parts[0], parts[1], headers, await _read_body(reader, headers))


async def _read_body(reader: asyncio.StreamReader, headers: Mapping[str, str]) -> bytes:
    if "transfer-encoding" in headers:
        raise BadRequest("the body needs a Content-Length")
    length = headers.get("content-length", "0")
    if not (length.isascii() and length.isdigit()):
        raise BadRequest("the Content-Length is not a number")
    # The digits are counted first, because int() refuses very long numbers.
    if len(length) > 20 or int(length) > _MAX_BODY_BYTES:
        raise BadRequest(f"the body is larger than {_MAX_BODY_BYTES} bytes")
    try:
        return await reader.readexactly(int(length))
    except asyncio.IncompleteReadError as exc:
        raise BadRequest("the body is shorter than its Content-Length") from exc
