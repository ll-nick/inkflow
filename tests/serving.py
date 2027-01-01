"""Runs `inkflow.server.serve` within a test."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import NamedTuple, TypeVar, cast

from inkflow import server
from inkflow.logging import Levels

_Result = TypeVar("_Result")


class Ports(NamedTuple):
    http: int
    ws: int


@contextlib.asynccontextmanager
async def serving(project: Path, *, allow_edits: bool = False) -> AsyncGenerator[Ports]:
    with socket.socket() as first, socket.socket() as second:
        for free in (first, second):
            free.bind(("127.0.0.1", 0))
        ports = Ports(
            cast("int", first.getsockname()[1]), cast("int", second.getsockname()[1])
        )
    levels = Levels(logging.INFO, logging.INFO, logging.INFO, None)
    task = asyncio.create_task(
        server.serve(
            project / "deck.py", "127.0.0.1", *ports, levels, allow_edits=allow_edits
        )
    )
    try:
        yield ports
    finally:
        _ = task.cancel()
        _ = await asyncio.gather(task, return_exceptions=True)


async def once_started(connect: Callable[[], Awaitable[_Result]]) -> _Result:
    for _ in range(100):
        with contextlib.suppress(ConnectionRefusedError):
            return await connect()
        await asyncio.sleep(0.05)
    raise AssertionError("the server does not start")
