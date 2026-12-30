"""The names of the slides, and the files found by them.

A slide is built from ``slides/<name>.svg``, ``slides/<name>.md`` and
``notes/<name>.md`` unless a field says otherwise. What is written wins over that
convention and has to exist.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from inkflow.layout import discover_layouts, find_named, resolve_reference
from inkflow.loaders import LoadedText
from inkflow.manifest import Content, Deck, Slide
from inkflow.markdown import markdown_to_html
from inkflow.provenance import written_at
from inkflow.references import SLIDES_FOLDER, Layout, as_layout, slide_advice

if TYPE_CHECKING:
    from inkflow.themes import Theme

__all__ = [
    "NOTES_FOLDER",
    "SLIDES_FOLDER",
    "FileField",
    "SlideFileError",
    "file_by_name",
    "find_md",
    "find_notes",
    "find_svg",
    "load_md",
    "load_notes",
    "name_errors",
    "uses_layout",
]

NOTES_FOLDER = "notes"

FileField = Literal["svg", "md", "notes"]
"""The fields of a slide that a file can fill."""


class SlideFileError(ValueError):
    """A file of a slide does not exist; the message says which and what to write."""


# ── Names ─────────────────────────────────────────────────────────────────────


def name_errors(deck: Deck, project_dir: Path) -> dict[str, str]:
    """A message for each name that several slides have, hidden slides included."""
    slides_by_name: dict[str, list[Slide]] = {}
    for slide in deck.slides:
        slides_by_name.setdefault(slide.name, []).append(slide)
    return {
        name: f"{len(slides)} slides are called {name!r}"
        + _places(slides, project_dir)
        + _layout_hint(slides[0], project_dir, deck.theme)
        for name, slides in slides_by_name.items()
        if len(slides) > 1
    }


def _places(slides: Sequence[Slide], project_dir: Path) -> str:
    places = [
        ("" if slide.visible else "hidden ") + written_at(slide, project_dir)[2:-1]
        for slide in slides
        if written_at(slide, project_dir)
    ]
    return f" ({', '.join(places)})" if places else ""


# ── Files ─────────────────────────────────────────────────────────────────────


def file_by_name(field: FileField, name: str, project_dir: Path) -> Path:
    """The file that the slide called ``name`` uses if ``field`` is not set."""
    folder = NOTES_FOLDER if field == "notes" else SLIDES_FOLDER
    extension = "svg" if field == "svg" else "md"
    return project_dir / folder / f"{name}.{extension}"


def uses_layout(slide: Slide) -> bool:
    """Whether the slide is built on a layout instead of a drawing of its own."""
    return slide.svg is not None and isinstance(as_layout(slide.svg), Layout)


def find_svg(slide: Slide, project_dir: Path, theme: Theme | None = None) -> Path:
    """The SVG the slide is built on. Raises `ValueError` if there is none."""
    if slide.svg is None:
        path = file_by_name("svg", slide.name, project_dir)
        if not path.is_file():
            hint = _layout_hint(slide, project_dir, theme)
            raise SlideFileError(f"{SLIDES_FOLDER}/{path.name} not found{hint}")
        return path
    reference = as_layout(slide.svg)
    try:
        return resolve_reference(reference, project_dir, project_dir, theme)
    except ValueError as exc:
        name = reference.qualified_name if isinstance(reference, Layout) else None
        if name is None or name.namespace is not None:
            raise
        in_slides = f"{SLIDES_FOLDER}/{name.name}.svg"
        if (project_dir / in_slides).is_file():
            raise SlideFileError(
                f"layout {name.name!r} not found. "
                + f'For the file write svg=Path("{in_slides}")'
            ) from exc
        raise SlideFileError(_missing_layout(name.name, project_dir, theme)) from exc


def _missing_layout(name: str, project_dir: Path, theme: Theme | None) -> str:
    available = sorted({path.stem for _, path in discover_layouts(project_dir, theme)})
    return f"layout {name!r} not found. Available: {', '.join(available)}"


def _layout_hint(slide: Slide, project_dir: Path, theme: Theme | None) -> str:
    """What to write if the slide's name was meant as a layout."""
    name = slide.name
    if slide.svg is not None or (project_dir / SLIDES_FOLDER / f"{name}.svg").is_file():
        return ""
    try:
        _ = find_named(Layout(name), project_dir, theme)
    except ValueError:
        return ""
    md_names = {path.stem for path in (project_dir / SLIDES_FOLDER).glob("*.md")}
    # A string can be meant as a file, which this whole mistake suggests.
    meant = (
        slide.md.removeprefix(f"{SLIDES_FOLDER}/").removesuffix(".md")
        if isinstance(slide.md, str)
        else None
    )
    if isinstance(slide.md, Path):
        new_name = slide.md.stem
    elif meant in md_names:
        new_name = meant
    elif name in md_names:
        new_name = name
    else:
        new_name = "<name>"
    return f". {name!r} is a layout" + slide_advice(new_name, name)


def find_md(slide: Slide, project_dir: Path) -> Path | None:
    """The slide's Markdown file, or None if it has none.

    Raises `SlideFileError` if ``md`` names a file that does not exist.
    """
    return _find_text("md", slide.md, slide.name, project_dir)


def find_notes(slide: Slide, project_dir: Path) -> Path | None:
    """The slide's notes file, or None if it has none.

    Raises `SlideFileError` if ``notes`` names a file that does not exist.
    """
    return _find_text("notes", slide.notes, slide.name, project_dir)


def _find_text(
    field: FileField, written: Content, name: str, project_dir: Path
) -> Path | None:
    if isinstance(written, str):
        return None
    by_name = file_by_name(field, name, project_dir)
    if written is None:
        return by_name if by_name.is_file() else None
    path = Path(os.path.normpath(project_dir / written))
    if path.is_file():
        return path
    with_extension = f"{written.as_posix().removesuffix('.md')}.md"
    for candidate in (with_extension, f"{by_name.parent.name}/{with_extension}"):
        if (project_dir / candidate).is_file():
            hint = f'. Write {field}=Path("{candidate}")'
            break
    else:
        hint = ""
    raise SlideFileError(f"{field} file not found: {written.as_posix()}{hint}")


def load_md(slide: Slide, project_dir: Path) -> LoadedText | None:
    """The slide's raw Markdown, or None if it has none."""
    if isinstance(slide.md, str):
        return LoadedText(slide.md, None)
    path = find_md(slide, project_dir)
    return LoadedText(path.read_text(encoding="utf-8"), path) if path else None


def load_notes(slide: Slide, project_dir: Path) -> LoadedText:
    """The slide's notes as HTML. Notes are always Markdown."""
    if isinstance(slide.notes, str):
        return LoadedText(markdown_to_html(slide.notes), None)
    path = find_notes(slide, project_dir)
    if path is None:
        return LoadedText("", None)
    return LoadedText(markdown_to_html(path.read_text(encoding="utf-8")), path)
