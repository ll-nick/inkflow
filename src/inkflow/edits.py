"""Changes applied on top of the deck that ``main()`` returns.

Commands such as ``inkflow slide move`` change the code of ``deck.py`` where that is
safe. Everything else they record in an ``EDITS`` list in ``deck.py``, so they work on
every deck, however its slides are built. Inkflow writes the list and the decorator
that applies it:

```python
from inkflow import Deck, Slide, edits

EDITS = [
    edits.Add(Slide("outlook", svg="content"), after="summary"),
    edits.Move("summary", after="intro"),
    edits.Remove("backup"),
]


@edits.apply(EDITS)
def main() -> Deck:
    return build_deck()
```

Edits are applied in order, and each one says by name which slide it changes.

An edit whose slide is missing, or whose name several slides have, is skipped with a
warning, and ``inkflow verify`` reports it as an error. So is an ``Add`` whose slide has
the name of one that the deck already has. If the list removes the missing
slide anyway, nothing is lost: the edit is skipped silently, and Inkflow drops it the
next time it writes the list.
"""

from __future__ import annotations

import copy
import functools
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import ParamSpec, cast

from typing_extensions import override

from inkflow.logging import logger
from inkflow.manifest import Deck, Slide
from inkflow.provenance import SourceTracked, source_location

__all__ = [
    "Add",
    "Edit",
    "Move",
    "Remove",
    "apply",
]

P = ParamSpec("P")

# Plain attributes, not dataclass fields, so they stay out of the deck's own data.
_SKIPPED = "_inkflow_skipped_edits"
_APPLIES = "_inkflow_applies_edits"
_UNEDITED = "_inkflow_unedited_deck"


@dataclass(frozen=True)
class Edit(SourceTracked, ABC):
    """Base class of all edits."""

    @property
    @abstractmethod
    def changed_slide(self) -> str:
        """The name of the slide that the edit adds, moves or removes."""

    @property
    @abstractmethod
    def slides_needed(self) -> tuple[str, ...]:
        """The slides that the edit has to find, by name."""

    @abstractmethod
    def apply(self, deck: Deck) -> Deck:
        """The changed deck. The one passed in stays as it is."""


@dataclass(frozen=True)
class Remove(Edit):
    """Take a slide out of the deck."""

    slide: str
    """The name of the slide to remove."""

    @property
    @override
    def changed_slide(self) -> str:
        return self.slide

    @property
    @override
    def slides_needed(self) -> tuple[str, ...]:
        return (self.slide,)

    @override
    def apply(self, deck: Deck) -> Deck:
        slides = list(deck.slides)
        del slides[_position(slides, self.slide)]
        return _with_slides(deck, slides)


@dataclass(frozen=True)
class Move(Edit):
    """Move a slide right before or right after another one."""

    slide: str
    """The name of the slide to move."""
    before: str | None = None
    """The slide to move in front of."""
    after: str | None = None
    """The slide to move behind. Give either this or ``before``."""

    def __post_init__(self) -> None:
        if (self.before is None) == (self.after is None):
            raise ValueError("a move needs either before or after, and not both")
        if self.slide == self._anchor:
            raise ValueError(f"slide {self.slide!r} cannot move next to itself")

    @property
    def _anchor(self) -> str:
        return cast("str", self.before if self.before is not None else self.after)

    @property
    @override
    def changed_slide(self) -> str:
        return self.slide

    @property
    @override
    def slides_needed(self) -> tuple[str, ...]:
        return (self.slide, self._anchor)

    @override
    def apply(self, deck: Deck) -> Deck:
        slides = list(deck.slides)
        slide = slides.pop(_position(slides, self.slide))
        position = _position(slides, self._anchor)
        slides.insert(position if self.before is not None else position + 1, slide)
        return _with_slides(deck, slides)


@dataclass(frozen=True)
class Add(Edit):
    """Add a slide right before or after another one, or at the end of the deck."""

    slide: Slide
    """The new slide. No other slide may have its name."""
    before: str | None = None
    """The slide to add it in front of."""
    after: str | None = None
    """The slide to add it behind. Without this and ``before`` it goes to the end."""

    def __post_init__(self) -> None:
        if self.before is not None and self.after is not None:
            raise ValueError("a new slide goes before or after another one, not both")

    @property
    @override
    def changed_slide(self) -> str:
        return self.slide.name

    @property
    @override
    def slides_needed(self) -> tuple[str, ...]:
        anchor = self.before if self.before is not None else self.after
        return () if anchor is None else (anchor,)

    @override
    def apply(self, deck: Deck) -> Deck:
        slides = list(deck.slides)
        position = len(slides)
        for anchor in self.slides_needed:
            position = _position(slides, anchor) + (self.after is not None)
        # main() can run more than once, and its decks must not share the slide.
        slides.insert(position, copy.copy(self.slide))
        return _with_slides(deck, slides)


def _position(slides: Sequence[Slide], name: str) -> int:
    names = [slide.name for slide in slides]
    if names.count(name) != 1:
        raise ValueError(f"no single slide is called {name!r}")
    return names.index(name)


def _with_slides(deck: Deck, slides: list[Slide]) -> Deck:
    # Unlike `dataclasses.replace`, a copy keeps where the deck was constructed and
    # does not run a `__post_init__` again.
    changed = copy.copy(deck)
    changed.slides = slides
    return changed


@dataclass(frozen=True)
class SlideProblem:
    """Why a name does not lead to exactly one slide, or is not free for a new one."""

    name: str
    count: int
    """How many slides have the name."""
    is_new: bool = False
    """Whether the name is that of a slide to add."""

    @property
    def message(self) -> str:
        if self.is_new:
            return (
                f"the deck already has a slide {self.name!r}. "
                + "Give one of them another name or delete one"
            )
        if self.count == 0:
            return f"the deck has no slide {self.name!r}"
        return f"{self.count} slides are called {self.name!r}"


def lookup_problem(name: str, deck: Deck) -> SlideProblem | None:
    """What keeps ``name`` from meaning one slide, or None."""
    count = [slide.name for slide in deck.slides].count(name)
    return SlideProblem(name, count) if count != 1 else None


def slide_problem(edit: Edit, deck: Deck) -> SlideProblem | None:
    """What keeps ``edit`` from finding its slides, or None if it can be applied."""
    if isinstance(edit, Add):
        names = [slide.name for slide in deck.slides]
        if count := names.count(edit.changed_slide):
            return SlideProblem(edit.changed_slide, count, is_new=True)
    problems = (lookup_problem(name, deck) for name in edit.slides_needed)
    return next((problem for problem in problems if problem is not None), None)


@dataclass(frozen=True)
class SkippedEdit:
    """An edit that was not applied, because it does not find its slides."""

    edit: Edit
    problem: SlideProblem
    moot: bool
    """Whether the edit's slide is gone or removed anyway, so nothing is lost."""

    @property
    def message(self) -> str:
        kind = type(self.edit).__name__
        location = source_location(self.edit)
        line = f" ({location.path.name}:{location.line})" if location else ""
        advice = ". Fix the name or delete the entry" if not self.problem.count else ""
        return (
            f"edits.{kind} of slide {self.edit.changed_slide!r}{line} is skipped: "
            + self.problem.message
            + advice
        )


def skipped(deck: Deck) -> tuple[SkippedEdit, ...]:
    """The edits that were skipped when ``main()`` returned ``deck``."""
    return cast("tuple[SkippedEdit, ...]", getattr(deck, _SKIPPED, ()))


def applied_by(main: object) -> Sequence[Edit] | None:
    """The list that ``main`` was decorated with, or None if it was not."""
    return cast("Sequence[Edit] | None", getattr(main, _APPLIES, None))


def edited(deck: Deck, edits: Sequence[Edit]) -> Deck:
    """``deck`` with ``edits`` applied in order, without those that are skipped."""
    # A deck from another deck's main() can carry edits that were skipped there.
    skipped_edits = list(skipped(deck))
    result = copy.copy(deck)
    for index, edit in enumerate(edits):
        problem = slide_problem(edit, result)
        if problem is None:
            result = edit.apply(result)
            continue
        own_problem = lookup_problem(edit.changed_slide, result)
        moot = (own_problem is None or own_problem.count == 0) and any(
            isinstance(later, Remove) and later.slide == edit.changed_slide
            for later in edits[index:]
        )
        skipped_edits.append(SkippedEdit(edit, problem, moot))
    setattr(result, _SKIPPED, tuple(skipped_edits))
    setattr(result, _UNEDITED, deck)
    return result


def unedited(deck: Deck) -> Deck:
    """What ``main()`` returned before its edits were applied."""
    return cast("Deck", getattr(deck, _UNEDITED, deck))


def apply(edits: Sequence[Edit]) -> Callable[[Callable[P, Deck]], Callable[P, Deck]]:
    """Decorator that applies ``edits`` to the deck ``main()`` returns."""

    def decorate(main: Callable[P, Deck]) -> Callable[P, Deck]:
        @functools.wraps(main)
        def edited_main(*args: P.args, **kwargs: P.kwargs) -> Deck:
            deck = cast("object", main(*args, **kwargs))
            if not isinstance(deck, Deck):
                raise TypeError(f"main() must return a Deck, not {deck!r}")
            result = edited(deck, edits)
            for entry in skipped(result)[len(skipped(deck)) :]:
                if not entry.moot:
                    logger.warning(entry.message)
            return result

        setattr(edited_main, _APPLIES, edits)
        return edited_main

    return decorate
