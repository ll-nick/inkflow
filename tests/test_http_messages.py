from __future__ import annotations

import asyncio

import pytest

from inkflow.http_messages import BadRequest, Request, read_request


def _read(*chunks: bytes) -> Request | None:
    async def read() -> Request | None:
        reader = asyncio.StreamReader()

        async def feed() -> None:
            for chunk in chunks:
                reader.feed_data(chunk)
                await asyncio.sleep(0)
            reader.feed_eof()

        feeding = asyncio.create_task(feed())
        try:
            return await read_request(reader)
        finally:
            await feeding

    return asyncio.run(read())


def test_a_request_that_arrives_in_pieces() -> None:
    raw = b"POST /a%20b?c HTTP/1.1\r\nX-Name:  v:1 \r\ncontent-LENGTH: 5\r\n\r\nabcde"
    request = _read(raw[:17], raw[17:40], raw[40:-3], raw[-3:])

    assert request is not None
    assert (request.method, request.path) == ("POST", "/a%20b?c")
    assert request.headers["x-name"] == "v:1"
    assert request.body == b"abcde"


def test_a_connection_without_a_request() -> None:
    assert _read() is None


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"GET / HTTP/1.1\r\nHost", "ends in its headers"),
        (b"GET\r\n\r\n", "request line"),
        (b"GET / HTTP/1.1\r\nX: " + b"a" * 70_000 + b"\r\n\r\n", "too long"),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n", "Content-Length"),
        (b"POST / HTTP/1.1\r\nContent-Length: -1\r\n\r\n", "not a number"),
        (b"POST / HTTP/1.1\r\nContent-Length: 2000000\r\n\r\n", "larger than"),
        (b"POST / HTTP/1.1\r\nContent-Length: " + b"9" * 5000 + b"\r\n\r\n", "larger"),
        (b"POST / HTTP/1.1\r\nContent-Length: 5\r\n\r\nabc", "shorter"),
    ],
)
def test_requests_that_cannot_be_read(raw: bytes, message: str) -> None:
    with pytest.raises(BadRequest, match=message):
        _ = _read(raw)
