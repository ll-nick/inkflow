"""What every op that changes the deck has in common.

An op's request stands for one or more typed edits. `plan_edits` applies them to the
loaded deck and plans the new text of ``deck.py``: in the code where that is safe, in
``EDITS`` otherwise.
"""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
from typing import Protocol

from inkflow.deck_merging import DeckDraft, MergeError
from inkflow.deck_writer import DeckModule, WriteError
from inkflow.edits import (
    Edit,
    Remove,
    applied_by,
    skipped,
    slide_problem,
)
from inkflow.ids import duplicate_id_errors, slide_name
from inkflow.manifest import Deck
from inkflow.ops.changeset import ChangeSet, FileEdit, OpError
from inkflow.ops.registry import OpContext

__all__ = [
    "DeckEditRequest",
    "draft_of",
    "loaded_module",
    "plan_edits",
    "plan_write",
    "without_moot_edits",
]


class DeckEditRequest(Protocol):
    """A request that changes the deck."""

    def edits(self) -> tuple[Edit, ...]:
        """The edits the request stands for. A `ValueError` is shown to the user."""
        ...


def plan_edits(request: DeckEditRequest, context: OpContext, summary: str) -> ChangeSet:
    """Make the request's edits in ``deck.py``, or nothing if the deck stays the same.

    ``summary`` says what the edits do.
    """
    module = loaded_module(context)
    duplicates = duplicate_id_errors(module.deck.slides, module.path.parent)
    if duplicates:
        raise OpError("; ".join(duplicates.values()))
    try:
        new_edits = request.edits()
    except ValueError as exc:
        raise OpError(str(exc)) from exc

    deck = module.deck
    for edit in new_edits:
        _check_slides_are_found(edit, deck, module)
        deck = edit.apply(deck)
    if _same_slides(module.deck, deck):
        return ChangeSet(f"{summary}: the deck is like that already")
    draft = draft_of(module)
    reasons: list[str] = []
    for edit in new_edits:
        try:
            draft = draft.merged(edit)
        except MergeError as exc:
            draft = draft.recorded(edit)
            reasons.append(str(exc))
    if not reasons:
        detail = "changed in the code"
    elif len(reasons) < len(new_edits):
        detail = "changed in the code and in EDITS"
    else:
        detail = "added to EDITS"
    if reasons:
        detail += f" ({'; '.join(dict.fromkeys(reasons))})"
    return plan_write(draft, module, summary, detail)


def loaded_module(context: OpContext) -> DeckModule:
    if context.deck_module is None:
        raise OpError("there is no deck to edit")
    return context.deck_module


def draft_of(module: DeckModule) -> DeckDraft:
    """A draft of ``deck.py`` without the edits whose slide is gone anyway."""
    try:
        return without_moot_edits(DeckDraft(module, module.edits))
    except WriteError as exc:
        raise _cannot_edit(module, exc) from exc


def without_moot_edits(draft: DeckDraft) -> DeckDraft:
    moot = _moot_edits(draft.deck)
    kept = tuple(edit for edit in draft.pending if id(edit) not in moot)
    return dataclasses.replace(draft, pending=kept)


def plan_write(
    draft: DeckDraft, module: DeckModule, summary: str, detail: str = ""
) -> ChangeSet:
    """The change from ``module``, as loaded, to ``draft``."""
    try:
        content = draft.text
    except WriteError as exc:
        raise _cannot_edit(module, exc) from exc
    moot = _moot_edits(module.deck)
    dropped = [edit.slide for edit in module.edits if id(edit) in moot]
    if dropped:
        listed = ", ".join(dict.fromkeys(dropped))
        summary += f", older edits dropped because the slide is gone: {listed}"
    if draft.removed_comments:
        removed = f"removed with their slide: {' '.join(draft.removed_comments)}"
        detail = "; ".join(filter(None, (detail, removed)))
    before_hash = hashlib.sha256(module.content).hexdigest()
    return ChangeSet(summary, (FileEdit(module.path, before_hash, content, detail),))


def _moot_edits(deck: Deck) -> set[int]:
    return {id(entry.edit) for entry in skipped(deck) if entry.moot}


def _cannot_edit(module: DeckModule, reason: WriteError) -> OpError:
    return OpError(f"cannot edit {module.path.name}: {reason}")


def _check_slides_are_found(edit: Edit, deck: Deck, module: DeckModule) -> None:
    problem = slide_problem(edit, deck)
    if problem is None:
        return
    if problem.count:
        raise OpError(problem.message)
    pending = applied_by(module.module.__dict__.get("main")) or ()
    if any(isinstance(e, Remove) and e.slide == problem.name for e in pending):
        reason = f", because EDITS in {module.path.name} removes it"
    else:
        names = [slide_name(slide) for slide in deck.slides]
        close = difflib.get_close_matches(problem.name, names, n=1)
        reason = f", did you mean {close[0]!r}?" if close else ""
    raise OpError(problem.message + reason)


def _same_slides(before: Deck, after: Deck) -> bool:
    # An edit never changes a slide in place, so a changed one is another object.
    return [id(slide) for slide in before.slides] == [
        id(slide) for slide in after.slides
    ]
