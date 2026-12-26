"""Runs `inkflow serve` as a user would, in a process of its own."""

from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Generator
from contextlib import contextmanager
from http.client import HTTPResponse
from pathlib import Path
from typing import cast

from inkflow.os_compat import kill_process_tree

_STARTUP_TIMEOUT_SECONDS = 30.0


def _free_ports(count: int) -> list[int]:
    # Held open together, so that no port is handed out twice.
    sockets = [socket.create_server(("127.0.0.1", 0)) for _ in range(count)]
    ports = [cast(tuple[str, int], listener.getsockname())[1] for listener in sockets]
    for listener in sockets:
        listener.close()
    return ports


def _serves_a_slide(url: str) -> bool:
    # The server accepts requests before its first build has finished.
    try:
        with cast(HTTPResponse, urllib.request.urlopen(url, timeout=5)) as response:
            return b"inkflow-slide-1" in response.read()
    except OSError:
        return False


@contextmanager
def serve_live(deck_path: Path, log_path: Path) -> Generator[str]:
    """Serve ``deck_path`` for the duration of the block and yield the base URL."""
    http_port, ws_port = _free_ports(2)
    with log_path.open("w") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from inkflow.cli import main; main()",
                "serve",
                f"--deck={deck_path}",
                "--host=localhost",
                f"--port={http_port}",
                f"--ws-port={ws_port}",
            ],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
    try:
        base_url = f"http://localhost:{http_port}"
        deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
        while not _serves_a_slide(base_url):
            if process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"inkflow serve failed:\n{log_path.read_text()}")
            time.sleep(0.05)
        yield base_url
    finally:
        kill_process_tree(process)
