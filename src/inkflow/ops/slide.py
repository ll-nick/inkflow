"""Ops on the slides of the deck."""

from __future__ import annotations

from dataclasses import dataclass, field

from inkflow.edits import Edit, Move, Remove
from inkflow.ops.changeset import ChangeSet
from inkflow.ops.deck_edits import plan_edits
from inkflow.ops.registry import (
    DeckUse,
    OpContext,
    described,
    register,
    register_group,
)

__all__ = ["GROUP", "SlideMoveRequest", "SlideRemoveRequest", "move", "remove"]

GROUP = register_group("slide", "Change the slides of the deck.")


@dataclass(frozen=True)
class SlideRemoveRequest:
    slides: tuple[str, ...] = field(metadata=described("Slides to remove.", "ID..."))

    def edits(self) -> tuple[Edit, ...]:
        return tuple(Remove(slide) for slide in dict.fromkeys(self.slides))


@register(GROUP, "remove", SlideRemoveRequest, ChangeSet, deck=DeckUse.REQUIRED)
def remove(request: SlideRemoveRequest, context: OpContext) -> ChangeSet:
    """Remove slides from the deck, by id. Their files stay on disk.

    `inkflow deck show` lists the ids. If one of them is not in the deck, nothing
    is removed. Slides that share a name, such as two on the same layout, need an
    `id` in deck.py first.
    """
    removed = [edit.slide for edit in request.edits()]
    noun = "slide" if len(removed) == 1 else "slides"
    return plan_edits(request, context, f"{noun} {', '.join(removed)} removed")


@dataclass(frozen=True)
class SlideMoveRequest:
    slide: str = field(metadata=described("The slide to move.", "ID"))
    before: str | None = field(
        default=None, metadata=described("Move it in front of this slide.", "ID")
    )
    after: str | None = field(
        default=None, metadata=described("Move it behind this slide.", "ID")
    )

    def edits(self) -> tuple[Edit, ...]:
        return (Move(self.slide, before=self.before, after=self.after),)


@register(GROUP, "move", SlideMoveRequest, ChangeSet, deck=DeckUse.REQUIRED)
def move(request: SlideMoveRequest, context: OpContext) -> ChangeSet:
    """Move a slide in front of or behind another one, by id.

    Pass either --before or --after. `inkflow deck show` lists the ids. Slides that
    share a name, such as two on the same layout, need an `id` in deck.py first.

    \b
        inkflow slide move summary --after intro
    """
    place = (
        f"before {request.before}"
        if request.before is not None
        else f"after {request.after}"
    )
    return plan_edits(request, context, f"slide {request.slide} moved {place}")
