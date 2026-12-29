"""The names of the slides, and the files found by them.

A slide is built from ``slides/<name>.svg``, ``slides/<name>.md`` and
``notes/<name>.md`` unless a field says otherwise. What is written wins over that
convention and has to exist.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from inkflow.layout import (
    LAYOUT_PREFIXES,
    discover_layouts,
    names_layout,
    resolve_parent_path,
)
from inkflow.loaders import LoadedText
from inkflow.manifest import Content, Deck, Inline, Slide
from inkflow.markdown import markdown_to_html
from inkflow.provenance import written_at

if TYPE_CHECKING:
    from inkflow.themes import Theme

__all__ = [
    "NOTES_FOLDER",
    "SLIDES_FOLDER",
    "SlideFileError",
    "find_md",
    "find_notes",
    "find_svg",
    "load_md",
    "load_notes",
    "name_errors",
    "name_problem",
    "uses_layout",
]

SLIDES_FOLDER = "slides"
NOTES_FOLDER = "notes"


class SlideFileError(ValueError):
    """A file of a slide does not exist; the message says which and what to write."""


# ── Names ─────────────────────────────────────────────────────────────────────


def name_problem(name: str) -> str | None:
    """Why a slide cannot have this name, or None if it can."""
    if not name.strip():
        return "a slide needs a name"
    if ":" in name:
        layout = name if name.startswith(LAYOUT_PREFIXES) else None
        return "a slide name cannot contain ':'" + _advice("<name>", layout)
    if "/" in name or "\\" in name:
        path = Path(name.replace("\\", "/"))
        is_conventional = path.parent == Path(SLIDES_FOLDER) and path.suffix in (
            "",
            ".svg",
        )
        # `Path` drops a leading "./", without which a bare file name is a layout.
        written = path.as_posix() if len(path.parts) > 1 else f"./{path}"
        svg = None if is_conventional else written
        return "a slide name cannot be a path" + _advice(path.stem, svg)
    if name.lower().endswith((".svg", ".md")):
        return "a slide name has no file extension" + _advice(Path(name).stem)
    return None


def _advice(name: str, svg: str | None = None) -> str:
    argument = f', svg="{svg}"' if svg is not None else ""
    return f'. Write Slide("{name}"{argument})'


def name_errors(deck: Deck, project_dir: Path) -> dict[str, str]:
    """A message for each name that is not allowed or that several slides have.

    Hidden slides count too.
    """
    slides_by_name: dict[str, list[Slide]] = {}
    for slide in deck.slides:
        slides_by_name.setdefault(slide.name, []).append(slide)
    errors: dict[str, str] = {}
    for name, slides in slides_by_name.items():
        problem = name_problem(name)
        if problem is not None:
            errors[name] = f"{name!r}{_places(slides[:1], project_dir)}: {problem}"
        elif len(slides) > 1:
            hint = _layout_hint(slides[0], project_dir, deck.theme)
            errors[name] = (
                f"{len(slides)} slides are called {name!r}"
                + _places(slides, project_dir)
                + hint
            )
    return errors


def _places(slides: Sequence[Slide], project_dir: Path) -> str:
    places = [
        ("" if slide.visible else "hidden ") + written_at(slide, project_dir)[2:-1]
        for slide in slides
        if written_at(slide, project_dir)
    ]
    return f" ({', '.join(places)})" if places else ""


# ── Files ─────────────────────────────────────────────────────────────────────


def uses_layout(slide: Slide) -> bool:
    """Whether ``svg`` names a layout. Its spelling alone decides that."""
    return slide.svg is not None and names_layout(slide.svg)


def find_svg(slide: Slide, project_dir: Path, theme: Theme | None = None) -> Path:
    """The SVG the slide is built on. Raises `ValueError` if there is none."""
    if slide.svg is None:
        path = project_dir / SLIDES_FOLDER / f"{slide.name}.svg"
        if not path.is_file():
            hint = _layout_hint(slide, project_dir, theme)
            raise SlideFileError(f"{SLIDES_FOLDER}/{path.name} not found{hint}")
        return path
    try:
        path = resolve_parent_path(slide.svg, project_dir, project_dir, theme)
    except ValueError as exc:
        if slide.svg.startswith(LAYOUT_PREFIXES):
            raise
        raise SlideFileError(_missing_layout(slide.svg, project_dir, theme)) from exc
    if not path.is_file():
        raise SlideFileError(f"SVG not found: {slide.svg}")
    return path


def _missing_layout(name: str, project_dir: Path, theme: Theme | None) -> str:
    in_slides = f"{SLIDES_FOLDER}/{name.removesuffix('.svg')}.svg"
    if (project_dir / in_slides).is_file():
        return f'layout {name!r} not found. For the file write svg="{in_slides}"'
    available = sorted({path.stem for _, path in discover_layouts(project_dir, theme)})
    return f"layout {name!r} not found. Available: {', '.join(available)}"


def _layout_hint(slide: Slide, project_dir: Path, theme: Theme | None) -> str:
    """What to write if the slide's name was meant as a layout."""
    name = slide.name
    if slide.svg is not None or (project_dir / SLIDES_FOLDER / f"{name}.svg").is_file():
        return ""
    try:
        _ = resolve_parent_path(name, project_dir, project_dir, theme)
    except ValueError:
        return ""
    if slide.md is not None and not isinstance(slide.md, Inline):
        new_name = Path(slide.md).stem
    elif (project_dir / SLIDES_FOLDER / f"{name}.md").is_file():
        new_name = name
    else:
        new_name = "<name>"
    return f". {name!r} is a layout" + _advice(new_name, name)


def find_md(slide: Slide, project_dir: Path) -> Path | None:
    """The slide's Markdown file, or None if it has none.

    Raises `SlideFileError` if ``md`` names a file that does not exist.
    """
    return _find_text("md", slide.md, slide.name, SLIDES_FOLDER, project_dir)


def find_notes(slide: Slide, project_dir: Path) -> Path | None:
    """The slide's notes file, or None if it has none.

    Raises `SlideFileError` if ``notes`` names a file that does not exist.
    """
    return _find_text("notes", slide.notes, slide.name, NOTES_FOLDER, project_dir)


def _find_text(
    field: str, written: Content, name: str, folder: str, project_dir: Path
) -> Path | None:
    if isinstance(written, Inline):
        return None
    if written is None:
        path = project_dir / folder / f"{name}.md"
        return path if path.is_file() else None
    path = Path(os.path.normpath(project_dir / written))
    if path.is_file():
        return path
    with_extension = f"{written.removesuffix('.md')}.md"
    for candidate in (with_extension, f"{folder}/{with_extension}"):
        if (project_dir / candidate).is_file():
            hint = f'. Write {field}="{candidate}"'
            break
    else:
        hint = ""
    raise SlideFileError(f"{field} file not found: {written!r}{hint}")


def load_md(slide: Slide, project_dir: Path) -> LoadedText | None:
    """The slide's raw Markdown, or None if it has none."""
    if isinstance(slide.md, Inline):
        return LoadedText(str(slide.md), None)
    path = find_md(slide, project_dir)
    return LoadedText(path.read_text(encoding="utf-8"), path) if path else None


def load_notes(slide: Slide, project_dir: Path) -> LoadedText:
    """The slide's notes as HTML. Notes are always Markdown."""
    if isinstance(slide.notes, Inline):
        return LoadedText(markdown_to_html(str(slide.notes)), None)
    path = find_notes(slide, project_dir)
    if path is None:
        return LoadedText("", None)
    return LoadedText(markdown_to_html(path.read_text(encoding="utf-8")), path)
