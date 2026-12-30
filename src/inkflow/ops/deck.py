"""Ops on the deck as a whole."""

from __future__ import annotations

from dataclasses import dataclass

from inkflow.code_layout import on_one_line
from inkflow.deck_merging import MergeError
from inkflow.deck_writer import WriteError, value_code
from inkflow.edits import Add, Edit
from inkflow.ops.changeset import ChangeSet
from inkflow.ops.deck_edits import (
    draft_of,
    loaded_module,
    plan_write,
    without_moot_edits,
)
from inkflow.ops.registry import DeckUse, OpContext, register, register_group

__all__ = ["GROUP", "MergeEditsRequest", "merge_edits"]

GROUP = register_group("deck", "Work on the deck as a whole.")


@dataclass(frozen=True)
class MergeEditsRequest:
    pass


@register(GROUP, "merge-edits", MergeEditsRequest, ChangeSet, deck=DeckUse.REQUIRED)
def merge_edits(_request: MergeEditsRequest, context: OpContext) -> ChangeSet:
    """Merge the edits in EDITS into the code of deck.py where that is safe.

    Commands such as `inkflow slide move` keep a change in EDITS when the code cannot
    express it, for example because a loop builds the slides. After you or an agent
    changed the code, more of them may fit.

    An edit merges when the slides it names are entries of the list in
    `Deck(slides=[...])`, one per line or all on one line. The others stay, and the
    command says why. The deck itself never changes, but another deck that uses the
    same code can.
    """
    module = loaded_module(context)
    draft = draft_of(module)
    before = draft.pending
    reasons: dict[int, str] = {}
    for edit in before:
        try:
            draft = draft.pending_merged(edit)
        except MergeError as exc:
            reasons[id(edit)] = str(exc)
    # Merging an edit can take away the slide that another one needed.
    draft = without_moot_edits(draft)
    count = len(before) - len(draft.pending)
    noun = "edit" if len(before) == 1 else "edits"
    summary = (
        f"{count} of {len(before)} {noun} merged into the code"
        if before
        else "there are no edits to merge"
    )
    staying_for: dict[str, list[str]] = {}
    for edit in draft.pending:
        staying_for.setdefault(reasons[id(edit)], []).append(_shown(edit))
    staying = "; ".join(
        f"{', '.join(shown)} {'stays' if len(shown) == 1 else 'stay'}: {reason}"
        for reason, shown in staying_for.items()
    )
    if len(draft.pending) == len(module.edits):
        return ChangeSet(f"{summary}. {staying}" if staying else summary)
    return plan_write(draft, module, summary, staying)


def _shown(edit: Edit) -> str:
    if isinstance(edit, Add):
        return f"edits.Add of slide {edit.changed_slide!r}"
    try:
        return on_one_line(value_code(edit).node)
    except WriteError:
        return repr(edit)
