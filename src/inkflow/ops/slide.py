"""Ops on the slides of the deck."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING, cast

from inkflow.edits import Add, ChangeSlide, Move, Remove
from inkflow.manifest import Deck, Slide
from inkflow.ops.changeset import ChangeSet, OpError, read_svg
from inkflow.ops.deck_edits import (
    check_slide_is_found,
    loaded_module,
    plan_edits,
    refusing_invalid_edits,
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
    parse_reference,
    with_preview_hint,
)
from inkflow.ops.slide_files import copy_slide
from inkflow.outline import ValueOutline
from inkflow.references import Layout, name_fault
from inkflow.slides import SlideFileError, file_by_name, find_svg

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = [
    "GROUP",
    "SlideAddRequest",
    "SlideDuplicateRequest",
    "SlideMoveRequest",
    "SlideRemoveRequest",
    "SlideSetRequest",
    "SlideSetting",
    "add",
    "duplicate",
    "move",
    "remove",
    "set",
]

GROUP = register_group("slide", "Change the slides of the deck.")


@dataclass(frozen=True)
class SlideRemoveRequest:
    slides: tuple[str, ...] = field(metadata=described("Slides to remove.", "NAME..."))


@register(GROUP, "remove", SlideRemoveRequest, ChangeSet, deck=DeckUse.REQUIRED)
def remove(request: SlideRemoveRequest, context: OpContext) -> ChangeSet:
    """Remove slides from the deck, by name. Their files stay on disk.

    `inkflow deck show` lists the names. If one of them is not in the deck, nothing
    is removed.
    """
    removed = list(dict.fromkeys(request.slides))
    if not removed:
        raise OpError("name at least one slide")
    noun = "slide" if len(removed) == 1 else "slides"
    summary = f"{noun} {', '.join(removed)} removed"
    return plan_edits([Remove(slide) for slide in removed], context, summary)


@dataclass(frozen=True)
class SlideMoveRequest:
    slide: str = field(metadata=described("The slide to move.", "NAME"))
    before: str | None = field(
        default=None, metadata=described("Move it in front of this slide.", "NAME")
    )
    after: str | None = field(
        default=None, metadata=described("Move it behind this slide.", "NAME")
    )


@register(GROUP, "move", SlideMoveRequest, ChangeSet, deck=DeckUse.REQUIRED)
def move(request: SlideMoveRequest, context: OpContext) -> ChangeSet:
    """Move a slide in front of or behind another one, by name.

    Pass either --before or --after. `inkflow deck show` lists the names.

    \b
        inkflow slide move summary --after intro
    """
    with refusing_invalid_edits():
        edit = Move(request.slide, before=request.before, after=request.after)
    summary = f"slide {request.slide} moved {_place(request.before, request.after)}"
    return plan_edits([edit], context, summary)


@dataclass(frozen=True)
class SlideAddRequest:
    name: str = field(metadata=described("Name of the new slide.", "NAME"))
    svg: str | None = field(
        default=None,
        metadata=described(
            "Layout, or path of an SVG (default: slides/NAME.svg).", "LAYOUT|PATH"
        ),
    )
    md: str | None = field(
        default=None,
        metadata=described("Markdown file (default: slides/NAME.md).", "PATH"),
    )
    notes: str | None = field(
        default=None,
        metadata=described("File with speaker notes (default: notes/NAME.md).", "PATH"),
    )
    title: str | None = field(
        default=None, metadata=described("Title of the slide.", "TEXT")
    )
    before: str | None = field(
        default=None, metadata=described("Add it in front of this slide.", "NAME")
    )
    after: str | None = field(
        default=None, metadata=described("Add it behind this slide.", "NAME")
    )


@register(GROUP, "add", SlideAddRequest, ChangeSet, deck=DeckUse.REQUIRED)
def add(request: SlideAddRequest, context: OpContext) -> ChangeSet:
    """Add a slide to the deck, at the end unless --before or --after is given.

    Its files are found by its name, as for every slide in deck.py. --svg, --md and
    --notes are for a layout and for files that are called differently. Paths start at
    the folder of deck.py, and in --svg they need a slash. The files have to exist:
    `inkflow svg new` creates an SVG, and `inkflow layout list` shows the layouts.

    \b
        inkflow slide add diagram
        inkflow slide add summary --svg content --after intro
        inkflow slide add plot --svg figures/plot.svg
    """
    module = loaded_module(context)
    project_dir = module.path.parent
    name = request.name
    check_new_name(name, module.deck)
    slide = Slide(
        name,
        svg=parse_reference(request.svg, Layout) if request.svg else None,
        md=Path(request.md) if request.md else None,
        notes=Path(request.notes) if request.notes else None,
        title=request.title or None,
    )
    _check_files_exist((slide.md, slide.notes), context, project_dir)
    _ = read_svg(_existing_svg(slide, context, project_dir))
    with refusing_invalid_edits():
        edit = Add(slide, before=request.before, after=request.after)
    summary = f"slide {name} added {_place(request.before, request.after)}"
    return plan_edits([edit], context, summary)


@dataclass(frozen=True)
class SlideDuplicateRequest:
    slide: str = field(metadata=described("The slide to copy.", "SLIDE"))
    name: str | None = field(
        default=None,
        metadata=described("Name of the copy (default: SLIDE with a number).", "NAME"),
    )
    before: str | None = field(
        default=None, metadata=described("Add the copy in front of this slide.", "NAME")
    )
    after: str | None = field(
        default=None,
        metadata=described("Add the copy behind this slide (default: SLIDE).", "NAME"),
    )


@register(GROUP, "duplicate", SlideDuplicateRequest, ChangeSet, deck=DeckUse.REQUIRED)
def duplicate(request: SlideDuplicateRequest, context: OpContext) -> ChangeSet:
    """Copy a slide together with its files, right behind the original.

    The copies of its SVG, Markdown and notes files lie next to the originals and have
    the name of the new slide. Layouts, media, CSS files and everything outside the
    project stay shared. Nothing is overwritten.

    \b
        inkflow slide duplicate intro
        inkflow slide duplicate intro --name outro --after summary
    """
    module = loaded_module(context)
    check_slide_is_found(request.slide, module)
    name = request.name or free_name(request.slide, module.deck)
    check_new_name(name, module.deck)
    original = next(s for s in module.deck.slides if s.name == request.slide)
    copied = copy_slide(original, name, context, module.path.parent)
    is_placed = request.before is not None or request.after is not None
    after = request.after if is_placed else request.slide
    with refusing_invalid_edits():
        edit = Add(copied.slide, before=request.before, after=after)
    summary = f"slide {request.slide} copied as {name} {_place(request.before, after)}"
    if copied.shared:
        summary += f", still shared because outside the project: {copied.shared}"
    return plan_edits(
        [edit], context, summary, copy_of=request.slide, new_files=copied.files
    )


class SlideSetting(StrEnum):
    """What `inkflow slide set` can change."""

    SVG = "svg"
    MD = "md"
    NOTES = "notes"
    TITLE = "title"
    TRANSITION = "transition"
    OVERLAYS = "overlays"
    VISIBLE = "visible"
    FONT_SIZE = "font_size"


@dataclass(frozen=True)
class SlideSetRequest:
    slide: str = field(metadata=described("The slide to change.", "NAME"))
    svg: str | None = field(
        default=None, metadata=described("Layout, or path of an SVG.", "LAYOUT|PATH")
    )
    md: str | None = field(default=None, metadata=described("Markdown file.", "PATH"))
    notes: str | None = field(
        default=None, metadata=described("File with speaker notes.", "PATH")
    )
    title: str | None = field(
        default=None, metadata=described("Title of the slide.", "TEXT")
    )
    transition: ValueOutline | None = field(
        default=None,
        metadata=described("Transition into the slide.", "'TYPE KEY=VALUE...'"),
    )
    overlays: tuple[str, ...] | None = field(
        default=None,
        metadata=described("Overlays on the slide, '' for none.", "'OVERLAY|PATH...'"),
    )
    visible: bool | None = field(
        default=None, metadata=described("Show or hide the slide.")
    )
    font_size: int | None = field(
        default=None, metadata=described("Base font size in px.", "PX")
    )
    reset: tuple[SlideSetting, ...] = field(
        default=(),
        metadata=described("Restore the default. Can be given several times."),
    )


@register(GROUP, "set", SlideSetRequest, ChangeSet, deck=DeckUse.REQUIRED)
def set(request: SlideSetRequest, context: OpContext) -> ChangeSet:
    """Change settings of a slide. What is not named stays as it is.

    A transition is written like a reveal in Markdown: its type, then key=value.
    Several overlays are separated by spaces. Paths start at the folder of deck.py,
    and in --svg and --overlays they need a slash. The files have to exist.

    \b
        inkflow slide set intro --svg content --title Hello
        inkflow slide set intro --transition "Push direction=right duration=0.8"
        inkflow slide set intro --overlays "footer logo" --no-visible
        inkflow slide set intro --reset transition --reset overlays
    """
    module = loaded_module(context)
    project_dir = module.path.parent
    check_slide_is_found(request.slide, module)
    given = {
        "svg": None if request.svg is None else parse_reference(request.svg, Layout),
        "md": None if request.md is None else Path(request.md),
        "notes": None if request.notes is None else Path(request.notes),
        "title": request.title,
        "transition": None
        if request.transition is None
        else make_transition(request.transition, module),
        "overlays": None
        if request.overlays is None
        else checked_overlays(request.overlays, project_dir, context),
        "visible": request.visible,
        "font_size": request.font_size,
    }
    settings = changed_settings(given, request.reset, Slide)
    # Its keywords are the names of the settings.
    edit = cast("Callable[..., ChangeSlide]", ChangeSlide)(request.slide, **settings)
    changed = next(
        slide for slide in edit.apply(module.deck).slides if slide.name == request.slide
    )
    if "svg" in settings:
        _ = read_svg(_existing_svg(changed, context, project_dir))
    texts = [settings.get(name) for name in ("md", "notes")]
    _check_files_exist(texts, context, project_dir)
    summary = f"{listed_settings(settings)} of slide {request.slide} changed"
    return with_preview_hint(plan_edits([edit], context, summary), settings)


def check_new_name(name: str, deck: Deck) -> None:
    """Refuse a name that a new slide cannot have."""
    fault = name_fault(name)
    if fault is not None:
        raise OpError(fault)
    if name in {slide.name for slide in deck.slides}:
        raise OpError(
            f"the deck already has a slide {name!r}. "
            + f"A free name is {free_name(name, deck)!r}"
        )


def free_name(name: str, deck: Deck) -> str:
    taken = {slide.name for slide in deck.slides}
    return next(c for n in count(2) if (c := f"{name}-{n}") not in taken)


def _check_files_exist(
    files: Sequence[object], context: OpContext, project_dir: Path
) -> None:
    root = project_dir.resolve()
    for file in files:
        if not isinstance(file, Path):
            continue
        path = (root / file).resolve()
        if context.texts_stay_in_project and not path.is_relative_to(root):
            raise OpError(f"{file.as_posix()} is outside the project")
        if not path.is_file():
            missing = context.label(project_dir / file)
            with_extension = f"{file.as_posix()}.md"
            is_near = (project_dir / with_extension).is_file()
            hint = f", did you mean {with_extension}?" if is_near else ""
            raise OpError(f"file not found: {missing}{hint}")


def _existing_svg(slide: Slide, context: OpContext, project_dir: Path) -> Path:
    if isinstance(slide.svg, str):
        try:
            return find_svg(slide, project_dir, context.theme)
        except SlideFileError as exc:
            raise OpError(
                f"there is no layout {slide.svg!r}. `inkflow layout list` shows them. "
                + f"A file needs a slash, as in ./{slide.svg}.svg"
            ) from exc
        except ValueError as exc:
            raise OpError(str(exc)) from exc
    if isinstance(slide.svg, Path):
        path, advice = project_dir / slide.svg, ""
    else:
        path = file_by_name("svg", slide.name, project_dir)
        advice = ". Create it, or pass --svg with a layout or an SVG, as in "
        advice += "`--svg content`"
    if not path.is_file():
        raise OpError(f"file not found: {context.label(path)}{advice}")
    if path.suffix.lower() != ".svg":
        raise OpError(f"{context.label(path)} is not an SVG")
    return path


def _place(before: str | None, after: str | None) -> str:
    if before is not None:
        return f"before {before}"
    return f"after {after}" if after is not None else "at the end"
