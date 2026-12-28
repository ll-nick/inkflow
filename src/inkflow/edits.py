"""Changes applied on top of the deck that ``main()`` returns.

Commands such as ``inkflow slide move`` change the code of ``deck.py`` where that is
safe. Everything else they record in an ``EDITS`` list in ``deck.py``, so they work on
every deck, however its slides are built. Inkflow writes the list and the decorator
that applies it:

```python
from inkflow import Deck, edits

EDITS = [
    edits.Move("summary", after="intro"),
    edits.Remove("backup"),
]


@edits.apply(EDITS)
def main() -> Deck:
    return build_deck()
```

Edits are applied in order. They name a slide by its ``id``, or if it has none by the
name of its Markdown or SVG file. Slides that share such a name need an ``id`` before
an edit can name them.

An edit whose slide is missing, or whose name fits several slides, is skipped with a
warning, and ``inkflow verify`` reports it as an error. If the list removes the missing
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

from inkflow.ids import slide_ids, slide_name
from inkflow.logging import logger
from inkflow.manifest import Deck, Slide
from inkflow.provenance import SourceTracked, source_location

__all__ = [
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

    slide: str
    """The slide to change, by its id or the name of its file."""

    @property
    def slides_needed(self) -> tuple[str, ...]:
        """The slides that the edit has to find, by name."""
        return (self.slide,)

    @abstractmethod
    def apply(self, deck: Deck) -> Deck:
        """The changed deck. The one passed in stays as it is."""


@dataclass(frozen=True)
class Remove(Edit):
    """Take a slide out of the deck."""

    @override
    def apply(self, deck: Deck) -> Deck:
        slides = list(deck.slides)
        del slides[_position(slides, self.slide)]
        return _with_slides(deck, slides)


@dataclass(frozen=True)
class Move(Edit):
    """Move a slide right before or right after another one."""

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
    def slides_needed(self) -> tuple[str, ...]:
        return (self.slide, self._anchor)

    @override
    def apply(self, deck: Deck) -> Deck:
        slides = list(deck.slides)
        slide = slides.pop(_position(slides, self.slide))
        position = _position(slides, self._anchor)
        slides.insert(position if self.before is not None else position + 1, slide)
        return _with_slides(deck, slides)


def _position(slides: Sequence[Slide], name: str) -> int:
    names = [slide_name(slide) for slide in slides]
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
    """Why a name does not lead to exactly one slide."""

    name: str
    count: int
    """How many slides have the name."""

    @property
    def message(self) -> str:
        if self.count == 0:
            return f"the deck has no slide {self.name!r}"
        return (
            f"{self.count} slides are called {self.name!r}. "
            + "Give them an id in deck.py to edit them"
        )


def _name_problem(name: str, deck: Deck) -> SlideProblem | None:
    names = [slide_name(slide) for slide in deck.slides]
    if name not in names:
        # An id such as `media-2` depends on the other slides called `media`.
        names_by_id = dict(zip(slide_ids(deck.slides), names, strict=True))
        name = names_by_id.get(name, name)
    count = names.count(name)
    return SlideProblem(name, count) if count != 1 else None


def slide_problem(edit: Edit, deck: Deck) -> SlideProblem | None:
    """What keeps ``edit`` from finding its slides, or None if it can be applied."""
    problems = (_name_problem(name, deck) for name in edit.slides_needed)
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
            f"edits.{kind} of slide {self.edit.slide!r}{line} is skipped: "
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
        own_problem = _name_problem(edit.slide, result)
        moot = (own_problem is None or own_problem.count == 0) and any(
            isinstance(later, Remove) and later.slide == edit.slide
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
