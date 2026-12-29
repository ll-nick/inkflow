"""Two windows on one running server, and a deck that changes while it is shown."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from inkflow.chromium import DevToolsConnection

from .comparison import describe_differences
from .live_server import serve_live
from .presenter import Key, Position, Presenter, open_presenter

pytestmark = pytest.mark.browser

_DECK = """\
from inkflow import Deck, Inline, Slide, transitions

STEPS = "\\n\\n::step::\\nFirst reveal.\\n\\n::step::\\nSecond reveal.\\n"
LINK = "\\n\\n[Back](<slide:first one>)"


def main() -> Deck:
    return Deck(
        transition=transitions.Crossfade(duration=0.5),
        slides=[
            Slide("first one", svg="content", md=Inline("# One" + STEPS)),
            Slide("two", svg="content", md=Inline("# Two" + STEPS)),
            Slide("three", svg="content", md=Inline("# Three" + LINK + STEPS)),
        ],
    )
"""


@pytest.fixture
def deck_path(tmp_path: Path) -> Path:
    path = tmp_path / "project" / "deck.py"
    path.parent.mkdir()
    path.write_text(_DECK)
    return path


@pytest.fixture
def base_url(deck_path: Path, tmp_path: Path) -> Generator[str]:
    with serve_live(deck_path, tmp_path / "serve.log") as url:
        yield url


@pytest.fixture
def first(browser: DevToolsConnection, base_url: str) -> Generator[Presenter]:
    with open_presenter(browser, base_url) as window:
        window.open()
        window.wait_until_connected()
        yield window


@pytest.fixture
def second(browser: DevToolsConnection, base_url: str) -> Generator[Presenter]:
    with open_presenter(browser, base_url) as window:
        window.open()
        window.wait_until_connected()
        yield window


def _assert_same_stage(actual: Presenter, expected: Presenter) -> None:
    assert describe_differences(actual.snapshot(), expected.snapshot()) == []


def test_each_window_follows_the_other(first: Presenter, second: Presenter) -> None:
    moves = [
        (first, second, Key.ADVANCE, Position(1, 1)),
        (first, second, Key.NEXT_SLIDE, Position(2, 0)),
        (second, first, Key.ADVANCE, Position(2, 1)),
        (second, first, Key.RETREAT, Position(2, 0)),
        (second, first, Key.RETREAT, Position(1, 2)),
        (first, second, Key.RETREAT, Position(1, 1)),
    ]
    for mover, follower, key, destination in moves:
        mover.press(key)
        mover.settle()
        assert mover.position == destination
        follower.wait_for(destination)
        _assert_same_stage(follower, mover)


def test_a_new_window_adopts_the_current_position(
    browser: DevToolsConnection, base_url: str, first: Presenter
) -> None:
    first.press(Key.NEXT_SLIDE)
    first.settle()
    with open_presenter(browser, base_url) as newcomer:
        newcomer.open()
        newcomer.wait_for(Position(2, 0))


def test_a_deep_link_moves_the_other_window(
    browser: DevToolsConnection, base_url: str, first: Presenter
) -> None:
    with open_presenter(browser, base_url) as newcomer:
        newcomer.open(Position(3, 1))
        first.wait_for(Position(3, 1))
        assert newcomer.position == Position(3, 1)
        _assert_same_stage(first, newcomer)


def test_a_link_leads_to_the_slide_with_that_name(
    first: Presenter, second: Presenter
) -> None:
    first.jump(Position(3, 1))
    first.click("#stage a")
    assert first.position == Position(1, 0)
    second.wait_for(Position(1, 0))
    _assert_same_stage(second, first)


def test_a_rebuild_keeps_the_position(deck_path: Path, first: Presenter) -> None:
    first.press(Key.NEXT_SLIDE)
    first.settle()
    first.press(Key.ADVANCE)
    first.settle()
    deck_path.write_text(_DECK.replace("# Two", "# Changed"))
    first.wait_for_text("Changed")
    assert first.position == Position(2, 1)
    assert first.problems_at_rest() == []


# ── A window must keep sending, whatever happens to an incoming position ─────


def test_a_window_sends_while_an_incoming_slide_change_plays(
    browser: DevToolsConnection, base_url: str, first: Presenter
) -> None:
    with open_presenter(browser, base_url) as newcomer:
        newcomer.open(Position(3, 1))
        first.wait_for_animation()
        first.press(Key.RETREAT)
        first.settle()
        newcomer.wait_for(Position(3, 0))


def test_a_window_still_sends_after_a_failed_transition(
    first: Presenter, second: Presenter
) -> None:
    second.tab.evaluate(
        "inkflow.registerTransition('crossfade', () => ({"
        + "start: () => Promise.reject(new Error('broken on purpose'))}))"
    )
    first.press(Key.NEXT_SLIDE)
    first.settle()
    second.wait_for(Position(2, 0))
    second.press(Key.ADVANCE)
    second.settle()
    first.wait_for(Position(2, 1))


def test_a_window_still_sends_after_replacing_a_waiting_slide_change(
    first: Presenter, second: Presenter
) -> None:
    second.press(Key.ZOOM_IN)
    second.settle()
    first.press(Key.NEXT_SLIDE)
    first.settle()
    # The incoming change now waits for the zoom to ease out.
    second.wait_for_animation()
    second.press(Key.NEXT_SLIDE)
    second.settle()
    first.wait_for(Position(3, 0))
