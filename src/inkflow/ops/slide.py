"""Ops on the slides of the deck."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import count
from pathlib import Path

from inkflow.edits import Add, Move, Remove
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
from inkflow.ops.slide_files import copy_slide
from inkflow.references import Layout, from_attribute, name_fault
from inkflow.slides import SlideFileError, file_by_name, find_svg

__all__ = [
    "GROUP",
    "SlideAddRequest",
    "SlideDuplicateRequest",
    "SlideMoveRequest",
    "SlideRemoveRequest",
    "add",
    "duplicate",
    "move",
    "remove",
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
        svg=_given_svg(request.svg) if request.svg else None,
        md=Path(request.md) if request.md else None,
        notes=Path(request.notes) if request.notes else None,
        title=request.title or None,
    )
    for file in (slide.md, slide.notes):
        if isinstance(file, Path) and not (project_dir / file).is_file():
            missing = context.label(project_dir / file)
            with_extension = f"{file.as_posix()}.md"
            is_near = (project_dir / with_extension).is_file()
            hint = f", did you mean {with_extension}?" if is_near else ""
            raise OpError(f"file not found: {missing}{hint}")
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


def _given_svg(text: str) -> Path | str:
    # Shells on Windows complete paths with backslashes.
    text = text.replace("\\", "/")
    if text.endswith("/"):
        raise OpError(f"{text} is a folder, not an SVG")
    try:
        return from_attribute(text, Layout).src
    except ValueError as exc:
        raise OpError(str(exc)) from exc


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
