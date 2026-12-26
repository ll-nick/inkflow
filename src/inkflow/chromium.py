"""Headless Chromium: discovery, a driver over DevTools, and printing to PDF.

The browser may run sandboxed (flatpak, snap) with its own ``/tmp`` and a partial
view of the filesystem, so nothing crosses as a file: the page is served over
loopback, which every sandbox shares, and the PDF comes back in the protocol reply.
"""

from __future__ import annotations

import base64
import contextlib
import functools
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import IO, Protocol, cast

from typing_extensions import override
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from inkflow.logging import logger
from inkflow.os_compat import kill_process_tree

# ── discovery ─────────────────────────────────────────────────────────────────

_CHROMIUM_NAMES = (
    "chrome",
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "msedge",  # Chromium-based Edge, ships with Windows
)

# Flatpak launchers are named by app id and live outside PATH by default.
_FLATPAK_CHROMIUM_APP_IDS = (
    "org.chromium.Chromium",
    "com.google.Chrome",
    "io.github.ungoogled_software.ungoogled_chromium",
    "com.brave.Browser",
    "com.microsoft.Edge",
)

# Snap's bin dir is added to PATH by a login-shell profile script, so a
# non-login shell (or an IDE task runner) can miss it.
_SNAP_BIN_DIR = Path("/snap/bin")

_SYSTEM_FLATPAK_EXPORT_DIR = Path("/var/lib/flatpak/exports/bin")


def _flatpak_export_dirs() -> list[Path]:
    user_data_home = os.environ.get("XDG_DATA_HOME") or str(
        Path.home() / ".local" / "share"
    )
    return [
        Path(user_data_home) / "flatpak" / "exports" / "bin",
        _SYSTEM_FLATPAK_EXPORT_DIR,
    ]


def find_chromium() -> str | None:
    for name in _CHROMIUM_NAMES:
        if found := shutil.which(name):
            return found
    for name in _CHROMIUM_NAMES:
        if found := shutil.which(name, path=_SNAP_BIN_DIR):
            return found
    for export_dir in _flatpak_export_dirs():
        for app_id in _FLATPAK_CHROMIUM_APP_IDS:
            if found := shutil.which(app_id, path=export_dir):
                return found
    return None


# ── serving the page ──────────────────────────────────────────────────────────


class _QuietRequestHandler(SimpleHTTPRequestHandler):
    @override
    def log_message(self, format: str, *args: object) -> None:
        pass


class _LoopbackServer(ThreadingHTTPServer):
    # Chromium hangs up on a <video> once it has the metadata it needs, mid-way
    # through the full file this handler sends, so a disconnect is routine.
    @override
    def handle_error(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: object,
    ) -> None:
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionResetError, BrokenPipeError)):
            logger.debug(f"Chromium closed a request early: {error}")
            return
        super().handle_error(request, client_address)


@contextmanager
def serve_directory(directory: Path) -> Generator[str]:
    """Serve ``directory`` on an ephemeral loopback port; yields the base URL."""
    handler = functools.partial(_QuietRequestHandler, directory=str(directory))
    with _LoopbackServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()


# ── DevTools protocol ─────────────────────────────────────────────────────────

_STARTUP_TIMEOUT_SECONDS = 30.0
_REPLY_TIMEOUT_SECONDS = 30.0
_LOAD_TIMEOUT_SECONDS = 120.0
_PRINT_TIMEOUT_SECONDS = 120.0
_SHUTDOWN_TIMEOUT_SECONDS = 10.0

_DEVTOOLS_URL_PATTERN = re.compile(r"DevTools listening on (ws://\S+)")

JsonObject = dict[str, object]


class MessageChannel(Protocol):
    def send(self, message: str) -> None: ...

    def recv(self, timeout: float | None = None) -> str | bytes: ...


@dataclass
class DevToolsConnection:
    """Request/response over a DevTools channel, buffering events that arrive
    while something else is awaited so a later `wait_for_event` still sees them."""

    channel: MessageChannel
    _last_id: int = 0
    _pending_events: list[JsonObject] = field(default_factory=list[JsonObject])

    def call(
        self,
        method: str,
        params: JsonObject | None = None,
        session_id: str | None = None,
        timeout: float = _REPLY_TIMEOUT_SECONDS,
    ) -> JsonObject:
        self._last_id += 1
        request: JsonObject = {
            "id": self._last_id,
            "method": method,
            "params": params or {},
        }
        if session_id is not None:
            request["sessionId"] = session_id
        deadline = time.monotonic() + timeout
        self.channel.send(json.dumps(request))
        while True:
            message = self._receive(deadline, method)
            if message.get("id") != self._last_id:
                self._pending_events.append(message)
                continue
            if isinstance(error := message.get("error"), dict):
                details = cast(JsonObject, error)
                reason = details.get("message", details)
                raise RuntimeError(f"Chromium refused {method}: {reason}")
            result = message.get("result", {})
            return cast(JsonObject, result) if isinstance(result, dict) else {}

    def wait_for_event(
        self, method: str, session_id: str, timeout: float = _REPLY_TIMEOUT_SECONDS
    ) -> JsonObject:
        def is_awaited(message: JsonObject) -> bool:
            return (
                message.get("method") == method
                and message.get("sessionId") == session_id
            )

        for index, message in enumerate(self._pending_events):
            if is_awaited(message):
                return self._pending_events.pop(index)
        deadline = time.monotonic() + timeout
        while not is_awaited(message := self._receive(deadline, method)):
            self._pending_events.append(message)
        return message

    def take_events(self, session_id: str) -> list[JsonObject]:
        """Remove and return the events a session has buffered so far."""
        taken = [e for e in self._pending_events if e.get("sessionId") == session_id]
        self._pending_events = [
            e for e in self._pending_events if e.get("sessionId") != session_id
        ]
        return taken

    def _receive(self, deadline: float, awaited: str) -> JsonObject:
        remaining = max(deadline - time.monotonic(), 0.0)
        try:
            parsed = cast(object, json.loads(self.channel.recv(timeout=remaining)))
        except TimeoutError:
            raise RuntimeError(f"Chromium did not finish {awaited} in time.") from None
        return cast(JsonObject, parsed) if isinstance(parsed, dict) else {}


@dataclass(frozen=True)
class BrowserTab:
    """One tab of a running browser."""

    devtools: DevToolsConnection
    session_id: str

    @classmethod
    def open(cls, devtools: DevToolsConnection) -> BrowserTab:
        target = devtools.call("Target.createTarget", {"url": "about:blank"})
        attached = devtools.call(
            "Target.attachToTarget", {"targetId": target["targetId"], "flatten": True}
        )
        tab = cls(devtools, str(attached["sessionId"]))
        tab.call("Page.enable")
        return tab

    def call(
        self,
        method: str,
        params: JsonObject | None = None,
        timeout: float = _REPLY_TIMEOUT_SECONDS,
    ) -> JsonObject:
        return self.devtools.call(method, params, self.session_id, timeout)

    def load(self, url: str) -> None:
        """Navigate to ``url`` and wait until the page and its fonts have loaded."""
        navigation = self.call(
            "Page.navigate", {"url": url}, timeout=_LOAD_TIMEOUT_SECONDS
        )
        if error_text := navigation.get("errorText"):
            raise RuntimeError(f"Chromium could not load {url}: {error_text}")
        self.devtools.wait_for_event(
            "Page.loadEventFired", self.session_id, timeout=_LOAD_TIMEOUT_SECONDS
        )
        # A web font requested only once layout runs can still be loading when the
        # load event fires; rendering then would set its text in the fallback font.
        self.evaluate(
            "document.fonts.ready.then(() => true)", timeout=_LOAD_TIMEOUT_SECONDS
        )

    def evaluate(
        self, expression: str, timeout: float = _REPLY_TIMEOUT_SECONDS
    ) -> object:
        """The JSON value of a JavaScript expression, awaited if it is a promise."""
        reply = self.call(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": True, "returnByValue": True},
            timeout=timeout,
        )
        if isinstance(raised := reply.get("exceptionDetails"), dict):
            details = cast(JsonObject, raised)
            exception = cast(JsonObject, details.get("exception") or {})
            reason = exception.get("description") or details.get("text")
            raise RuntimeError(f"The page raised an exception: {reason}")
        return cast(JsonObject, reply.get("result") or {}).get("value")


def print_page(devtools: DevToolsConnection, url: str) -> bytes:
    """Load ``url`` in a fresh tab and return it printed as PDF bytes."""
    tab = BrowserTab.open(devtools)
    tab.load(url)
    printed = tab.call(
        "Page.printToPDF",
        {
            "printBackground": True,
            "preferCSSPageSize": True,
            "displayHeaderFooter": False,
        },
        timeout=_PRINT_TIMEOUT_SECONDS,
    )
    return base64.b64decode(str(printed["data"]))


# ── the browser process ───────────────────────────────────────────────────────


def _forward_stderr(stream: IO[str], devtools_urls: queue.Queue[str | None]) -> None:
    """Echo Chromium's stderr and report the DevTools URL it announces there.

    The pipe has to be drained for the browser's whole lifetime, or Chromium
    blocks on a full buffer once it has logged enough.
    """
    for line in stream:
        if match := _DEVTOOLS_URL_PATTERN.search(line):
            devtools_urls.put(match.group(1))
        else:
            sys.stderr.write(line)
    devtools_urls.put(None)


def _wait_for_devtools_url(
    process: subprocess.Popen[str], devtools_urls: queue.Queue[str | None]
) -> str:
    try:
        url = devtools_urls.get(timeout=_STARTUP_TIMEOUT_SECONDS)
    except queue.Empty:
        raise RuntimeError("Chromium did not start in time.") from None
    if url is None:
        raise RuntimeError(
            f"Chromium exited (code {process.wait()}) before it was ready; "
            + "see its output above."
        )
    return url


@contextmanager
def launch_chromium(
    executable: str, no_sandbox: bool = False, extra_flags: Sequence[str] = ()
) -> Generator[DevToolsConnection]:
    """Run a headless browser for the duration of the block.

    The browser is asked to close when the block ends, and killed if it does not.
    Killing a flatpak browser can leave one of its sandbox helpers running.
    """
    cmd = [
        executable,
        *(["--no-sandbox"] if no_sandbox else []),
        "--headless",
        "--disable-gpu",
        "--remote-debugging-port=0",
        *extra_flags,
        "about:blank",
    ]
    try:
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            # `kill_process_tree` needs the browser to lead its own process group.
            start_new_session=True,
        )
    except OSError as exc:
        raise RuntimeError(f"Could not start Chromium at {executable}: {exc}") from exc
    devtools_urls: queue.Queue[str | None] = queue.Queue()
    assert process.stderr is not None
    threading.Thread(
        target=_forward_stderr, args=(process.stderr, devtools_urls), daemon=True
    ).start()
    try:
        devtools_url = _wait_for_devtools_url(process, devtools_urls)
        # A PDF arrives base64-encoded in a single message, often megabytes.
        # A proxy from the environment would only get in the way of loopback.
        with connect(devtools_url, max_size=None, proxy=None) as websocket:
            try:
                yield DevToolsConnection(websocket)
            finally:
                # Also after an error: a flatpak browser has helpers outside its
                # process tree, which only end when it shuts down by itself.
                with contextlib.suppress(OSError, WebSocketException):
                    websocket.send(json.dumps({"id": 0, "method": "Browser.close"}))
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=_SHUTDOWN_TIMEOUT_SECONDS)
    except (OSError, WebSocketException) as exc:
        raise RuntimeError(f"Lost the connection to Chromium: {exc}") from exc
    finally:
        # Once the browser has exited, its launcher may still be cleaning up, and
        # killing that would leave flatpak's helpers behind.
        if process.poll() is None:
            kill_process_tree(process)


def print_to_pdf(executable: str, url: str, no_sandbox: bool = False) -> bytes:
    """Print ``url`` to PDF bytes with a headless browser at ``executable``."""
    with launch_chromium(executable, no_sandbox) as devtools:
        return print_page(devtools, url)
