"""What every op that changes the deck has in common.

An op turns its request into one or more typed edits. `plan_edits` applies them to the
loaded deck and plans the new text of ``deck.py``: in the code where that is safe, in
``EDITS`` otherwise.
"""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
import re
from collections.abc import Generator, Sequence
from contextlib import contextmanager

from inkflow.deck_merging import DeckDraft, MergeError
from inkflow.deck_writer import DeckModule, WriteError
from inkflow.edits import (
    Add,
    Change,
    Edit,
    Remove,
    SlideProblem,
    applied_by,
    lookup_problem,
    skipped,
    slide_problem,
)
from inkflow.manifest import Deck
from inkflow.ops.changeset import ChangeSet, FileEdit, OpError
from inkflow.ops.registry import OpContext
from inkflow.slides import name_errors

__all__ = [
    "check_slide_is_found",
    "draft_of",
    "loaded_module",
    "plan_edits",
    "plan_write",
    "refusing_invalid_edits",
    "without_moot_edits",
]


@contextmanager
def refusing_invalid_edits() -> Generator[None]:
    """Show the `ValueError` of an edit that makes no sense to the user."""
    try:
        yield
    except ValueError as exc:
        raise OpError(str(exc)) from exc


def plan_edits(
    new_edits: Sequence[Edit],
    context: OpContext,
    summary: str,
    *,
    copy_of: str | None = None,
    new_files: Sequence[FileEdit] = (),
) -> ChangeSet:
    """Make ``new_edits`` in ``deck.py``, or nothing if the deck stays the same.

    ``summary`` says what the edits do. ``copy_of`` names the slide that an added one
    was copied from, and ``new_files`` are the files it brings along.
    """
    module = loaded_module(context)
    deck = module.deck
    for edit in new_edits:
        problem = slide_problem(edit, deck)
        if problem is not None:
            raise _not_found(problem, deck, module)
        deck = edit.apply(deck)
    if deck == module.deck:
        return ChangeSet(f"{summary}: the deck is like that already")
    draft = draft_of(module)
    reasons: list[str] = []
    is_in_code = is_taken_out = False
    for edit in new_edits:
        try:
            draft = draft.merged(edit, copy_of)
            is_in_code = True
            continue
        except MergeError as exc:
            left, problems = edit, [str(exc)]
        if isinstance(edit, Change) and len(edit.changes) > 1:
            before = draft
            draft, left, problems = _merged_one_by_one(edit, draft)
            is_in_code = is_in_code or draft is not before
            if not problems:
                continue
        draft = draft.recorded(left)
        if left in draft.pending:
            reasons += problems
        else:
            is_taken_out = True
    details: list[str] = []
    if reasons:
        place = "changed in the code and in EDITS" if is_in_code else "added to EDITS"
        details.append(f"{place} ({'; '.join(dict.fromkeys(reasons))})")
    elif is_in_code:
        details.append("changed in the code")
    if is_taken_out:
        details.append("taken out of EDITS")
    if draft.copy_problem is not None:
        details.append(f"with its values written out, because {draft.copy_problem}")
    changes = plan_write(draft, module, summary, "; ".join(details))
    # A running server reloads on deck.py, and should find the files then.
    return ChangeSet(changes.summary, (*new_files, *changes.edits))


def _merged_one_by_one(
    change: Change, draft: DeckDraft
) -> tuple[DeckDraft, Change, list[str]]:
    """The draft with the settings that can change in the code, the edit with the
    others, and what keeps those out of the code. They cannot all change there."""
    problems: dict[str, str] = {}
    # What an older entry sets is named again, so that the new one can replace it.
    listed = {
        name
        for older in draft.pending
        if isinstance(older, Change) and older.changed_slide == change.changed_slide
        for name in older.changes
    }
    for name in change.changes:
        setting = change.only([name])
        if name not in listed and setting.apply(draft.deck) == draft.deck:
            continue
        try:
            draft = draft.merged(setting)
        except MergeError as exc:
            problems[name] = str(exc)
    return draft, change.only(problems), list(problems.values())


def loaded_module(context: OpContext) -> DeckModule:
    """The deck to edit. One whose slides cannot be told apart is refused."""
    module = context.deck_module
    if module is None:
        raise OpError("there is no deck to edit")
    errors = name_errors(module.deck, module.path.parent)
    if errors:
        raise OpError("; ".join(errors.values()))
    return module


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
    dropped = [str(edit.changed_slide) for edit in module.edits if id(edit) in moot]
    if dropped:
        listed = ", ".join(dict.fromkeys(dropped))
        summary += f", older edits dropped because the slide is gone: {listed}"
    kept = {id(edit) for edit in draft.pending} | moot
    for edit in (entry.edit for entry in skipped(module.deck)):
        if isinstance(edit, Add) and id(edit) not in kept:
            name = edit.changed_slide
            summary += f", and with it the skipped edits.Add of slide {name!r}"
    details = [detail]
    project_dir = re.escape(module.path.parent.as_posix())
    absolute_path = re.compile(rf'Path\("(?:/|[A-Za-z]:/)|{project_dir}')
    if len(absolute_path.findall(content)) > len(absolute_path.findall(module.source)):
        details.append("it now has an absolute path, which is wrong on other computers")
    if draft.removed_comments:
        details.append(f"removed with their slide: {' '.join(draft.removed_comments)}")
    detail = "; ".join(filter(None, details))
    before_hash = hashlib.sha256(module.content).hexdigest()
    return ChangeSet(summary, (FileEdit(module.path, before_hash, content, detail),))


def _moot_edits(deck: Deck) -> set[int]:
    return {id(entry.edit) for entry in skipped(deck) if entry.moot}


def _cannot_edit(module: DeckModule, reason: WriteError) -> OpError:
    return OpError(f"cannot edit {module.path.name}: {reason}")


def check_slide_is_found(name: str, module: DeckModule) -> None:
    """Refuse a name that does not mean exactly one slide."""
    problem = lookup_problem(name, module.deck)
    if problem is not None:
        raise _not_found(problem, module.deck, module)


def _not_found(problem: SlideProblem, deck: Deck, module: DeckModule) -> OpError:
    if problem.count:
        return OpError(problem.message)
    pending = applied_by(module.module.__dict__.get("main")) or ()
    if any(isinstance(e, Remove) and e.slide == problem.name for e in pending):
        reason = f", because EDITS in {module.path.name} removes it"
    else:
        names = [slide.name for slide in deck.slides]
        close = difflib.get_close_matches(problem.name, names, n=1)
        reason = f", did you mean {close[0]!r}?" if close else ""
    return OpError(problem.message + reason)
