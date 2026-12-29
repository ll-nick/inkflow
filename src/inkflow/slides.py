"""The files behind a slide: its SVG, its Markdown and its notes."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from inkflow.layout import resolve_parent_path
from inkflow.loaders import LoadedText
from inkflow.manifest import Inline, Slide
from inkflow.markdown import markdown_to_html

if TYPE_CHECKING:
    from inkflow.themes import Theme

__all__ = ["find_md", "find_notes", "find_svg", "load_md", "load_notes"]


def find_svg(slide: Slide, project_dir: Path, theme: Theme | None = None) -> Path:
    """The SVG the slide is built on.

    A bare name is looked up in ``slides/`` first, then as a layout. Everything else
    has the grammar of ``inkflow:parent``.
    """
    src = slide.src
    p = Path(src)
    if (
        not p.is_absolute()
        and len(p.parts) == 1
        and not src.startswith(("local:", "theme:", "builtin:", "./", "../"))
    ):
        name = src if p.suffix else src + ".svg"
        slides_candidate = project_dir / "slides" / name
        if slides_candidate.exists():
            return slides_candidate
    return resolve_parent_path(src, project_dir, project_dir, theme)


def find_md(slide: Slide, project_dir: Path) -> Path | None:
    """The slide's Markdown file, or None if it has none."""
    if slide.md is None or isinstance(slide.md, Inline):
        return None
    p = Path(slide.md)
    if p.is_absolute():
        return p if p.suffix else p.with_suffix(".md")
    if len(p.parts) == 1:
        name = p.stem if p.suffix else slide.md
        return project_dir / "slides" / (name + ".md")
    if not p.suffix:
        p = p.with_suffix(".md")
    return (project_dir / p).resolve()


def find_notes(slide: Slide, project_dir: Path) -> Path | None:
    """The slide's notes file, or None if it has none."""
    if not slide.notes or isinstance(slide.notes, Inline):
        return None
    return project_dir / slide.notes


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
