"""Ops on the deck as a whole."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, cast

from inkflow.code_layout import on_one_line
from inkflow.deck_merging import MergeError
from inkflow.deck_writer import WriteError, value_code
from inkflow.edits import Add, ChangeDeck, Edit
from inkflow.enums import ColorMode
from inkflow.manifest import Deck
from inkflow.ops.changeset import ChangeSet, OpError
from inkflow.ops.deck_edits import (
    draft_of,
    loaded_module,
    plan_edits,
    plan_write,
    without_moot_edits,
)
from inkflow.ops.registry import (
    DeckUse,
    OpContext,
    described,
    register,
    register_group,
)
from inkflow.ops.settings import (
    changed_settings,
    checked_overlays,
    listed_settings,
    make_transition,
    with_preview_hint,
)
from inkflow.outline import DeckOutline, ValueOutline, build_outline

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "GROUP",
    "DeckSetRequest",
    "DeckSetting",
    "DeckShowRequest",
    "MergeEditsRequest",
    "merge_edits",
    "set",
    "show",
]

GROUP = register_group("deck", "Work on the deck as a whole.")


@dataclass(frozen=True)
class DeckShowRequest:
    pass


@register(GROUP, "show", DeckShowRequest, DeckOutline, deck=DeckUse.REQUIRED)
def show(_request: DeckShowRequest, context: OpContext) -> DeckOutline:
    """Describe every slide: name, SVG, zones and cues.

    Hidden slides are included. ZONES lists every zone the composed slide offers,
    with the filled ones in bold and the default zone underlined.

    A slide that cannot be composed is reported with its error instead of failing
    the command. `--json` prints the same outline as a versioned JSON document.
    """
    module = context.deck_module
    if module is None:
        raise OpError("there is no deck to show")
    return build_outline(module.deck, module.path.parent, module.path)


class DeckSetting(StrEnum):
    """What `inkflow deck set` can change."""

    TITLE = "title"
    TRANSITION = "transition"
    OVERLAYS = "overlays"
    MODE = "mode"
    FONT_SIZE = "font_size"
    EMBED_FONTS = "embed_fonts"


@dataclass(frozen=True)
class DeckSetRequest:
    title: str | None = field(
        default=None, metadata=described("Title of the presentation.", "TEXT")
    )
    transition: ValueOutline | None = field(
        default=None,
        metadata=described("Transition between slides.", "'TYPE KEY=VALUE...'"),
    )
    overlays: tuple[str, ...] | None = field(
        default=None,
        metadata=described(
            "Overlays on every slide, '' for none.", "'OVERLAY|PATH...'"
        ),
    )
    mode: ColorMode | None = field(
        default=None, metadata=described("Dark or light color mode.")
    )
    font_size: int | None = field(
        default=None, metadata=described("Base font size in px.", "PX")
    )
    embed_fonts: bool | None = field(
        default=None, metadata=described("Embed the fonts used in the slides, or not.")
    )
    reset: tuple[DeckSetting, ...] = field(
        default=(),
        metadata=described("Restore the default. Can be given several times."),
    )


@register(GROUP, "set", DeckSetRequest, ChangeSet, deck=DeckUse.REQUIRED)
def set(request: DeckSetRequest, context: OpContext) -> ChangeSet:
    """Change settings of the deck. What is not named stays as it is.

    A transition is written like a reveal in Markdown: its type, then key=value.
    Several overlays are separated by spaces, and a path needs a slash. A slide with a
    transition, overlays or a font size of its own keeps them.

    \b
        inkflow deck set --mode light --font-size 32
        inkflow deck set --transition "Push direction=right duration=0.8"
        inkflow deck set --overlays "footer logo"
        inkflow deck set --reset overlays
    """
    module = loaded_module(context)
    given = {
        "title": request.title,
        "transition": None
        if request.transition is None
        else make_transition(request.transition, module),
        "overlays": None
        if request.overlays is None
        else checked_overlays(request.overlays, module.path.parent, context),
        "mode": request.mode,
        "font_size": request.font_size,
        "embed_fonts": request.embed_fonts,
    }
    settings = changed_settings(given, request.reset, Deck)
    # Its keywords are the names of the settings.
    edit = cast("Callable[..., ChangeDeck]", ChangeDeck)(**settings)
    summary = f"{listed_settings(settings)} of the deck changed"
    return with_preview_hint(plan_edits([edit], context, summary), settings)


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
    `Deck(slides=[...])`, one per line or all on one line. A changed setting merges
    when that entry is a `Slide(...)` and does not compute the old value. The other
    edits stay, and the command says why. The deck itself never changes, but another
    deck that uses the same code can.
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
