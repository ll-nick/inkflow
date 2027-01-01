from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from inkflow import server
from inkflow.assets import AssetRoots
from inkflow.edit import EditCommands
from inkflow.enums import ColorMode
from inkflow.logging import Levels
from inkflow.pipeline import EditableFile, SlideData
from inkflow.server import (
    State,
    _coerce_nav_position,  # pyright: ignore[reportPrivateUsage]
    _resolve_asset,  # pyright: ignore[reportPrivateUsage]
    _resolve_edit_request,  # pyright: ignore[reportPrivateUsage]
    build_html,
    rebuild,
)

from .serving import once_started, serving

_EMPTY_STATE: State = {
    "slides": [],
    "transitions": [],
    "ws_clients": set(),
    "error": None,
    "styles_css": "",
    "scripts_js": "",
    "mode": ColorMode.DARK,
    "position": {"slideIndex": 0, "step": 0},
    "logs": [],
    "title": "Inkflow",
    "theme_dir": None,
}


def _state(**overrides: object) -> State:
    return cast(State, {**_EMPTY_STATE, **overrides})  # pyright: ignore[reportInvalidCast]


# ── build_html ────────────────────────────────────────────────────────────────

_TOKENS = [
    "__CSS__",
    "__JS__",
    "__STYLES__",
    "__DATA_THEME__",
    "__SLIDES_JSON__",
    "__WS_PORT__",
    "__EDIT_COMMANDS_JSON__",
    "__ERROR_JSON__",
    "__TRANSITIONS_JSON__",
    "__LOGS_JSON__",
]


def test_build_html_no_tokens_remain() -> None:
    html = build_html(_state(), ws_port=7778).decode()
    for token in _TOKENS:
        assert token not in html, f"unreplaced token: {token}"


def test_build_html_returns_bytes() -> None:
    result = build_html(_state(), ws_port=7778)
    assert isinstance(result, bytes)
    assert result  # non-empty


def test_build_html_ws_port_embedded() -> None:
    html = build_html(_state(), ws_port=9001).decode()
    assert "9001" in html


def test_build_html_ws_port_null_when_none() -> None:
    html = build_html(_state(), ws_port=None).decode()
    assert "null" in html


def test_build_html_styles_css_embedded() -> None:
    html = build_html(
        _state(styles_css="body { color: hotpink; }"), ws_port=7778
    ).decode()
    assert "body { color: hotpink; }" in html


def test_build_html_dark_mode() -> None:
    dark = build_html(_state(mode=ColorMode.DARK), ws_port=7778).decode()
    light = build_html(_state(mode=ColorMode.LIGHT), ws_port=7778).decode()
    assert dark != light


def test_build_html_light_mode_data_theme() -> None:
    html = build_html(_state(mode=ColorMode.LIGHT), ws_port=7778).decode()
    assert "light" in html


def test_build_html_slides_json_embedded() -> None:
    html = build_html(
        _state(slides=["<svg>a</svg>", "<svg>b</svg>"]), ws_port=7778
    ).decode()
    assert json.dumps(["<svg>a</svg>", "<svg>b</svg>"]) in html


def test_build_html_error_json_embedded() -> None:
    html = build_html(_state(error="traceback goes here"), ws_port=7778).decode()
    assert "traceback goes here" in html


def test_build_html_null_error_when_no_error() -> None:
    html = build_html(_state(error=None), ws_port=7778).decode()
    assert "null" in html


def test_build_html_transitions_json_embedded() -> None:
    html = build_html(_state(transitions=[{"type": "fade"}]), ws_port=7778).decode()
    assert json.dumps([{"type": "fade"}]) in html


def test_build_html_edit_commands_default_both_false() -> None:
    html = build_html(_state(), ws_port=7778).decode()
    assert json.dumps({"default": False, "svg": False}) in html


def test_build_html_edit_commands_reflects_configured() -> None:
    html = build_html(
        _state(),
        ws_port=7778,
        edit_commands=EditCommands(svg="code {path}", default=None),
    ).decode()
    assert json.dumps({"default": False, "svg": True}) in html


def test_build_html_logs_json_embedded() -> None:
    logs = [
        {"level": "warning", "message": 'font "Inter" not found in any font directory'}
    ]
    html = build_html(_state(logs=logs), ws_port=7778).decode()
    assert json.dumps(logs) in html


# ── _resolve_asset ────────────────────────────────────────────────────────────


def test_resolve_asset_path_traversal(tmp_path: Path) -> None:
    assert _resolve_asset(AssetRoots(tmp_path), "/../etc/passwd.png") is None


def test_resolve_asset_url_encoded_traversal(tmp_path: Path) -> None:
    assert _resolve_asset(AssetRoots(tmp_path), "/%2e%2e/etc/passwd.png") is None


def test_resolve_asset_disallowed_suffix(tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_bytes(b"secret")
    assert _resolve_asset(AssetRoots(tmp_path), "/secret.txt") is None


def test_resolve_asset_missing_file(tmp_path: Path) -> None:
    assert _resolve_asset(AssetRoots(tmp_path), "/nonexistent.png") is None


def test_resolve_asset_valid(tmp_path: Path) -> None:
    img = tmp_path / "slide.png"
    img.write_bytes(b"\x89PNG")
    result = _resolve_asset(AssetRoots(tmp_path), "/slide.png")
    assert result == img


def test_resolve_asset_theme_namespace(tmp_path: Path) -> None:
    # The canonical form the pipeline writes for a theme asset must resolve to the
    # theme, not to a project directory that happens to share the name.
    theme = tmp_path / "theme"
    theme.mkdir()
    logo = theme / "logo.png"
    logo.write_bytes(b"\x89PNG")
    project = tmp_path / "project"
    project.mkdir()
    roots = AssetRoots(project, theme)
    assert _resolve_asset(roots, "/_theme/logo.png") == logo


def test_resolve_asset_theme_traversal(tmp_path: Path) -> None:
    theme = tmp_path / "theme"
    theme.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    roots = AssetRoots(project, theme)
    assert _resolve_asset(roots, "/_theme/../../etc/passwd.png") is None


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="creating symlinks needs Developer Mode/admin rights on Windows",
)
def test_resolve_asset_symlink_outside_project(tmp_path: Path) -> None:
    # A symlink inside project_dir that points outside it should be served.
    outside = tmp_path / "shared"
    outside.mkdir()
    real_img = outside / "photo.png"
    real_img.write_bytes(b"\x89PNG")
    project = tmp_path / "project"
    project.mkdir()
    (project / "photo.png").symlink_to(real_img)
    result = _resolve_asset(AssetRoots(project), "/photo.png")
    assert result == real_img.resolve()


# ── _coerce_nav_position ──────────────────────────────────────────────────────


def test_coerce_nav_non_numeric_index_is_dropped() -> None:
    assert _coerce_nav_position({"slideIndex": "x", "step": 0}, 5) is None


def test_coerce_nav_null_index_is_dropped() -> None:
    assert _coerce_nav_position({"slideIndex": None, "step": 0}, 5) is None


def test_coerce_nav_non_numeric_step_is_dropped() -> None:
    assert _coerce_nav_position({"slideIndex": 2, "step": "y"}, 5) is None


def test_coerce_nav_clamps_high_index() -> None:
    assert _coerce_nav_position({"slideIndex": 99, "step": 3}, 5) == {
        "slideIndex": 4,
        "step": 3,
    }


def test_coerce_nav_clamps_negative_index_and_step() -> None:
    assert _coerce_nav_position({"slideIndex": -2, "step": -1}, 5) == {
        "slideIndex": 0,
        "step": 0,
    }


def test_coerce_nav_empty_deck_pins_index_to_zero() -> None:
    assert _coerce_nav_position({"slideIndex": 2, "step": 1}, 0) == {
        "slideIndex": 0,
        "step": 1,
    }


def test_coerce_nav_defaults_when_fields_absent() -> None:
    assert _coerce_nav_position({}, 5) == {"slideIndex": 0, "step": 0}


# ── _resolve_edit_request ──────────────────────────────────────────────────────


def _slide_with_files(*files: EditableFile) -> SlideData:
    return {
        "name": "s",
        "svg": "",
        "title": "",
        "notes": "",
        "editableFiles": list(files),
    }


def test_resolve_edit_request_valid_path_and_configured_command() -> None:
    slides = [
        _slide_with_files(
            {"label": "Layout", "name": "slide.svg", "path": "/deck/slide.svg"}
        )
    ]
    commands = EditCommands(svg="code -r {path}", default=None)
    assert _resolve_edit_request({"path": "/deck/slide.svg"}, slides, commands) == (
        Path("/deck/slide.svg"),
        "code -r {path}",
    )


def test_resolve_edit_request_unknown_path_dropped() -> None:
    slides = [
        _slide_with_files(
            {"label": "Layout", "name": "slide.svg", "path": "/deck/slide.svg"}
        )
    ]
    commands = EditCommands(svg="code -r {path}", default=None)
    assert _resolve_edit_request({"path": "/etc/passwd"}, slides, commands) is None


def test_resolve_edit_request_missing_path_field_dropped() -> None:
    slides = [
        _slide_with_files(
            {"label": "Layout", "name": "slide.svg", "path": "/deck/slide.svg"}
        )
    ]
    commands = EditCommands(svg="code -r {path}", default=None)
    assert _resolve_edit_request({}, slides, commands) is None


def test_resolve_edit_request_no_command_configured_dropped() -> None:
    slides = [
        _slide_with_files(
            {"label": "Layout", "name": "slide.svg", "path": "/deck/slide.svg"}
        )
    ]
    commands = EditCommands(svg=None, default=None)
    assert _resolve_edit_request({"path": "/deck/slide.svg"}, slides, commands) is None


# ── rebuild ───────────────────────────────────────────────────────────────────


def test_a_mistake_in_deck_py_is_shown_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Restored afterwards, because the server keeps its state in the module.
    monkeypatch.setitem(server._state, "error", None)  # pyright: ignore[reportPrivateUsage]
    deck_path = tmp_path / "deck.py"
    deck_path.write_text(
        "from inkflow import Deck, Slide\n"
        + "def main():\n"
        + "    return Deck(slides=[Slide('a.svg')])\n",
        encoding="utf-8",
    )
    ui = MagicMock()
    levels = Levels(logging.INFO, logging.INFO, logging.INFO, None)
    asyncio.run(rebuild(deck_path, ui, levels))
    ui.set_error.assert_called_once_with(  # pyright: ignore[reportAny]
        "deck.py:3: slide name 'a.svg' cannot have a file extension. Write Slide(\"a\")"
    )


# ── Who may connect to the WebSocket ──────────────────────────────────────────


def _may_connect(
    project: Path, monkeypatch: pytest.MonkeyPatch, origin: str | None, host: str
) -> bool:
    """Connect to a running server as a page from ``origin`` that asks for ``host``."""
    # The server keeps its state in the module.
    monkeypatch.setattr(server, "_state", _state())
    (project / "deck.py").write_text(
        "from inkflow import Deck\ndef main():\n    return Deck(slides=[])\n",
        encoding="utf-8",
    )

    async def run() -> bool:
        async with serving(project) as ports:

            async def receive_first_message() -> str | bytes:
                async with connect(
                    f"ws://{host}",
                    host="127.0.0.1",
                    port=ports.ws,
                    origin=None if origin is None else Origin(origin),
                    proxy=None,
                ) as websocket:
                    return await websocket.recv()

            try:
                message = await once_started(receive_first_message)
            except InvalidStatus as refused:
                assert refused.response.status_code == 403
                return False
            received = cast("dict[str, object]", json.loads(message))
            assert received["type"] == "position"
            return True

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("origin", "host"),
    [
        ("http://localhost:7777", "localhost:7778"),
        ("http://192.168.0.5:7777", "192.168.0.5:7778"),
        ("http://[::1]:7777", "[::1]:7778"),
        # A tunnel that gives the page another port.
        ("http://localhost:9000", "localhost:7778"),
        # A program, because a browser always sends an origin.
        (None, "localhost:7778"),
    ],
)
def test_the_page_of_the_deck_may_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str | None, host: str
) -> None:
    assert _may_connect(tmp_path, monkeypatch, origin, host)


@pytest.mark.parametrize(
    ("origin", "host"),
    [
        ("https://evil.example", "localhost:7778"),
        ("http://localhost.evil.example:7777", "localhost:7778"),
        ("http://evil-deck.example", "deck.example:7778"),
        ("http://192.168.0.5:7777", "localhost:7778"),
        # Something else that runs on the computer of a visitor.
        ("http://localhost:3000", "192.168.0.5:7778"),
        # A file from disk or a sandboxed frame, which any website can make.
        ("null", "localhost:7778"),
    ],
)
def test_another_website_may_not_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str, host: str
) -> None:
    assert not _may_connect(tmp_path, monkeypatch, origin, host)
