"""Drives a built deck in a real browser, through key presses and on a manual clock."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple, cast
from urllib.parse import parse_qs, urlsplit

from typing_extensions import override

from inkflow.chromium import BrowserTab, DevToolsConnection, JsonObject

_PROBE_SOURCE = (Path(__file__).parent / "probe.js").read_text(encoding="utf-8")

_VIEWPORT: JsonObject = {
    "width": 1280,
    "height": 800,
    "deviceScaleFactor": 1,
    "mobile": False,
}
_FRAME_MS = 50
_SETTLE_LIMIT_MS = 60_000
_OUTSIDE_CHANGE_TIMEOUT_SECONDS = 5.0


class Position(NamedTuple):
    slide: int
    step: int

    @override
    def __str__(self) -> str:
        return f"slide {self.slide}, step {self.step}"

    @property
    def fragment(self) -> str:
        steps = f"&steps={self.step}" if self.step else ""
        return f"#slide={self.slide}{steps}"


class Key(StrEnum):
    ADVANCE = "ArrowRight"
    RETREAT = "ArrowLeft"
    NEXT_SLIDE = "ArrowDown"
    ZOOM_IN = "+"

    @property
    def opposite(self) -> Key:
        return _OPPOSITE_KEYS[self]


_OPPOSITE_KEYS = {Key.ADVANCE: Key.RETREAT, Key.RETREAT: Key.ADVANCE}
_VIRTUAL_KEY_CODES = {
    Key.ADVANCE: 39,
    Key.RETREAT: 37,
    Key.NEXT_SLIDE: 40,
    Key.ZOOM_IN: 187,
}


@dataclass
class Presenter:
    """The presenter page of one built deck in one tab."""

    tab: BrowserTab
    base_url: str
    _page_loads: int = 0

    # ── moving ───────────────────────────────────────────────────────────────

    def open(self, position: Position | None = None) -> None:
        """Load the page afresh, optionally on a position."""
        # A URL that differs only in its fragment would not reload the page.
        self._page_loads += 1
        fragment = position.fragment if position else ""
        self.tab.load(f"{self.base_url}/index.html?load={self._page_loads}{fragment}")
        self.settle()

    def press(self, key: Key) -> None:
        event: JsonObject = {
            "key": key.value,
            "code": key.value,
            "windowsVirtualKeyCode": _VIRTUAL_KEY_CODES[key],
        }
        self.tab.call("Input.dispatchKeyEvent", {"type": "rawKeyDown", **event})
        self.tab.call("Input.dispatchKeyEvent", {"type": "keyUp", **event})

    def click(self, selector: str) -> None:
        self.tab.evaluate(
            f"document.querySelector({json.dumps(selector)}).dispatchEvent("
            + "new MouseEvent('click', {bubbles: true, cancelable: true}))"
        )
        self.settle()

    def jump(self, position: Position) -> None:
        """Change the URL's fragment in place, like following a link to a slide."""
        self.tab.evaluate(f"location.hash = {json.dumps(position.fragment)}")
        self.settle()

    def play(self, duration_ms: float) -> None:
        """Let animations run for a while, leaving them in flight."""
        self.tab.evaluate(f"inkflowProbe.play({_FRAME_MS}, {duration_ms})")

    def settle(self) -> float:
        """Run every animation to its end and return how many milliseconds it took."""
        duration = self.tab.evaluate(
            f"inkflowProbe.settle({_FRAME_MS}, {_SETTLE_LIMIT_MS})"
        )
        if duration is None:
            raise AssertionError(
                f"the page was still animating after {_SETTLE_LIMIT_MS} ms"
            )
        return cast(float, duration)

    def wait_for(self, position: Position) -> None:
        """Wait for a change that comes from outside this tab, then settle."""
        self._wait_until(lambda: self.position == position, f"reach {position}")
        self.settle()

    def wait_until_connected(self) -> None:
        self._wait_until(
            lambda: (
                self.tab.evaluate("document.getElementById('ws-dot').className")
                == "connected"
            ),
            "connect to the server",
        )

    def wait_for_text(self, text: str) -> None:
        """Wait until the slide contains ``text``, then settle."""
        script = f"document.getElementById('stage').textContent.includes({text!r})"
        self._wait_until(lambda: self.tab.evaluate(script) is True, f"show {text!r}")
        self.settle()

    def wait_for_animation(self) -> None:
        """Wait until something from outside this tab sets the page in motion."""
        self._wait_until(
            lambda: self.tab.evaluate("inkflowProbe.isAnimating()") is True, "animate"
        )

    def _wait_until(self, condition: Callable[[], bool], expected: str) -> None:
        deadline = time.monotonic() + _OUTSIDE_CHANGE_TIMEOUT_SECONDS
        while not condition():
            if time.monotonic() > deadline:
                raise AssertionError(
                    f"the page did not {expected} in time, it is at {self.position}"
                )
            time.sleep(0.02)

    # ── observing ────────────────────────────────────────────────────────────

    @property
    def position(self) -> Position:
        url = urlsplit(str(self.tab.evaluate("location.href")))
        parameters = parse_qs(url.fragment)
        return Position(
            int(parameters["slide"][0]), int(parameters.get("steps", ["0"])[0])
        )

    @property
    def slide_count(self) -> int:
        text = self.tab.evaluate("document.getElementById('slide-info').textContent")
        return int(str(text).split("/")[1])

    @property
    def last_cue_step(self) -> int:
        return cast(int, self.tab.evaluate("inkflowProbe.lastCueStep()"))

    def snapshot(self) -> str:
        return str(self.tab.evaluate("inkflowProbe.snapshot()"))

    def problems_at_rest(self) -> list[str]:
        """What is wrong with the current stop on its own, without a comparison."""
        step = self.position.step
        problems = self.tab.evaluate(f"inkflowProbe.problemsAtRest({step})")
        return [*cast(list[str], problems), *self._reported_errors()]

    def _reported_errors(self) -> list[str]:
        errors: list[str] = []
        for event in self.tab.devtools.take_events(self.tab.session_id):
            parameters = cast(JsonObject, event.get("params", {}))
            method = event.get("method")
            if method == "Runtime.exceptionThrown":
                errors.append(f"uncaught exception: {json.dumps(parameters)}")
            elif method == "Runtime.consoleAPICalled" and (
                parameters.get("type") == "error"
            ):
                errors.append(f"console error: {json.dumps(parameters['args'])}")
            elif method == "Log.entryAdded":
                entry = cast(JsonObject, parameters["entry"])
                if entry.get("level") == "error":
                    errors.append(f"{entry.get('text')} ({entry.get('url')})")
        return errors

    def screenshot(self) -> bytes:
        captured = self.tab.call("Page.captureScreenshot", {"format": "png"})
        return base64.b64decode(str(captured["data"]))


@contextmanager
def open_presenter(devtools: DevToolsConnection, base_url: str) -> Generator[Presenter]:
    tab = BrowserTab.open(devtools)
    tab.call("Runtime.enable")
    tab.call("Log.enable")
    tab.call("Emulation.setDeviceMetricsOverride", _VIEWPORT)
    # Only one tab can have real focus, and an unfocused one ignores key presses.
    tab.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
    tab.call("Page.addScriptToEvaluateOnNewDocument", {"source": _PROBE_SOURCE})
    yield Presenter(tab, base_url)
