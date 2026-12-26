"""Walks every feature deck in a real browser.

A stop is one step of one slide. However it is reached, it must look the same as
loading the page there. Animations run on a manual clock, so nothing here says
anything about smoothness.
"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import pytest

from inkflow.chromium import DevToolsConnection, serve_directory
from inkflow.export import build_static_html

from .comparison import describe_differences
from .presenter import Key, Position, Presenter, open_presenter

pytestmark = pytest.mark.browser

_DECK_PATHS = sorted((Path(__file__).parents[1] / "decks").glob("*.py"))
_MAX_STOPS = 500

# Early enough to hit the transition rather than the entry animation after it.
_LATEST_INTERRUPTION_MS = 200
_SHORTEST_INTERRUPTIBLE_MS = 100


@pytest.fixture
def presenter(
    deck_path: Path, tmp_path: Path, browser: DevToolsConnection
) -> Generator[Presenter]:
    build_static_html(deck_path, tmp_path / "site")
    with (
        serve_directory(tmp_path / "site") as base_url,
        open_presenter(browser, base_url) as presenter,
    ):
        yield presenter


@dataclass
class DeckReport:
    """Collects problems over a whole deck, so one run shows all of them."""

    presenter: Presenter
    screenshot_dir: Path
    problems: list[str] = field(default_factory=list[str])
    _references: dict[Position, tuple[str, bytes]] = field(
        default_factory=dict[Position, tuple[str, bytes]]
    )

    def load_references(self, positions: list[Position]) -> None:
        for position in positions:
            self.presenter.open(position)
            self._note(position, "loading", self.presenter.problems_at_rest())
            self._references[position] = (
                self.presenter.snapshot(),
                self.presenter.screenshot(),
            )

    def check(self, expected: Position, how: str) -> None:
        """Check the current stop, which was reached as ``how`` describes."""
        problems = self.presenter.problems_at_rest()
        if (actual := self.presenter.position) != expected:
            problems.append(f"the URL says {actual}")
        reference, reference_image = self._references[expected]
        differences = describe_differences(self.presenter.snapshot(), reference)
        if differences:
            name = f"slide{expected.slide}-step{expected.step}-{how.replace(' ', '-')}"
            self.screenshot_dir.mkdir(exist_ok=True)
            actual_path = self.screenshot_dir / f"{name}.png"
            actual_path.write_bytes(self.presenter.screenshot())
            actual_path.with_suffix(".expected.png").write_bytes(reference_image)
            differences.append(f"screenshots: {actual_path}")
        self._note(expected, how, problems + differences)

    def fail_on_problems(self) -> None:
        if self.problems:
            pytest.fail("\n".join(self.problems), pytrace=False)

    def _note(self, position: Position, how: str, problems: list[str]) -> None:
        self.problems += [f"{position}, {how}: {problem}" for problem in problems]


@pytest.fixture
def report(presenter: Presenter, tmp_path: Path) -> DeckReport:
    return DeckReport(presenter, tmp_path / "screenshots")


def _discover_stops(presenter: Presenter) -> list[Position]:
    """Every stop in order, found by advancing until nothing moves any more."""
    presenter.open()
    stops = [presenter.position]
    slide_count = presenter.slide_count
    while len(stops) < _MAX_STOPS:
        here = stops[-1]
        last_cue_step = presenter.last_cue_step
        presenter.press(Key.ADVANCE)
        presenter.settle()
        reached = presenter.position
        if reached != Position(here.slide, here.step + 1):
            assert here.step >= last_cue_step, f"advancing skips cues after {here}"
            if reached == here:
                assert here.slide == slide_count, f"advancing stops early at {here}"
                return stops
            assert reached == Position(here.slide + 1, 0), f"{here} leads to {reached}"
        stops.append(reached)
    raise AssertionError(f"the deck has more than {_MAX_STOPS} stops")


every_deck = pytest.mark.parametrize(
    "deck_path", _DECK_PATHS, ids=[path.stem for path in _DECK_PATHS]
)


@every_deck
def test_every_path_to_a_stop_looks_the_same(
    presenter: Presenter, report: DeckReport
) -> None:
    stops = _discover_stops(presenter)
    report.load_references(stops)

    presenter.open()
    for stop in stops[1:]:
        presenter.press(Key.ADVANCE)
        presenter.settle()
        report.check(stop, "advancing")
    for stop in reversed(stops[:-1]):
        presenter.press(Key.RETREAT)
        presenter.settle()
        report.check(stop, "retreating")
    # Alternating between the two ends makes nearly every jump cross slides.
    halfway = len(stops) // 2
    for early, late in zip(stops[:halfway], reversed(stops[halfway:]), strict=False):
        for stop in (late, early):
            presenter.jump(stop)
            report.check(stop, "jumping")
    report.fail_on_problems()


@every_deck
def test_interrupting_an_animation_leaves_no_trace(
    presenter: Presenter, report: DeckReport
) -> None:
    stops = _discover_stops(presenter)
    report.load_references(stops)
    for key, route in ((Key.ADVANCE, stops), (Key.RETREAT, stops[::-1])):
        for index, (origin, destination) in enumerate(pairwise(route)):
            presenter.open(origin)
            presenter.press(key)
            duration = presenter.settle()
            if duration < _SHORTEST_INTERRUPTIBLE_MS:
                continue
            interrupt_after = min(duration / 2, _LATEST_INTERRUPTION_MS)

            presenter.open(origin)
            presenter.press(key)
            presenter.play(interrupt_after)
            presenter.press(key)
            presenter.settle()
            report.check(destination, f"snapping with {key}")

            presenter.open(origin)
            presenter.press(key)
            presenter.play(interrupt_after)
            presenter.press(key.opposite)
            presenter.settle()
            report.check(origin, f"reversing {key}")
            # What the reversal left behind can stay hidden until the next move.
            if index > 0:
                presenter.press(key.opposite)
                presenter.settle()
                report.check(route[index - 1], f"moving on after reversing {key}")
    report.fail_on_problems()
