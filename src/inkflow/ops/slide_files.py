"""Copies of the files of a slide, for a duplicate."""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from inkflow.manifest import Content, Slide
from inkflow.ops.changeset import FileEdit, OpError
from inkflow.ops.registry import OpContext
from inkflow.slides import (
    FileField,
    file_by_name,
    find_md,
    find_notes,
    find_svg,
    uses_layout,
)

__all__ = ["SlideCopy", "copy_slide"]


@dataclass(frozen=True)
class SlideCopy:
    slide: Slide
    files: tuple[FileEdit, ...]
    shared: str
    """The files outside the project, which the copy uses as well."""


def copy_slide(
    slide: Slide, name: str, context: OpContext, project_dir: Path
) -> SlideCopy:
    """``slide`` as ``name``, with copies of its own files.

    The copies lie next to the originals, so relative references in them keep working.
    """
    new_slide = copy.copy(slide)
    new_slide.name = name
    copies: dict[Path, FileEdit] = {}
    originals: dict[Path, Path] = {}
    shared: list[str] = []
    files = _files(slide, context, project_dir)
    for field, path in files.items():
        written = cast("object", getattr(slide, field))
        if not _is_inside(path, project_dir):
            if not isinstance(written, Path):
                raise OpError(
                    f"{path.relative_to(project_dir).as_posix()} cannot be copied, "
                    + "because its folder lies outside the project"
                )
            shared.append(written.as_posix())
            continue
        new_path = path.with_name(f"{name}{path.suffix}")
        if isinstance(written, Path):
            reference = written.with_name(new_path.name)
            if written.is_absolute():
                # As from `HERE / "a.svg"`. It would be wrong on other computers.
                folder = new_path.parent.resolve().relative_to(project_dir.resolve())
                reference = folder / new_path.name
            setattr(new_slide, field, reference)
        label = _relative(new_path, project_dir)
        if originals.setdefault(new_path, path) != path:
            both = " and ".join(
                _relative(p, project_dir) for p in (originals[new_path], path)
            )
            raise OpError(f"the copies of {both} would both be called {label}")
        copied_from = f"copy of {_relative(path, project_dir)}"
        text = _text_of(path, context)
        copies[new_path] = FileEdit(new_path, None, text, copied_from)
    _check_are_free([*copies, *_found_by_name(slide, name, project_dir)], project_dir)
    return SlideCopy(new_slide, tuple(copies.values()), ", ".join(shared))


def _files(
    slide: Slide, context: OpContext, project_dir: Path
) -> dict[FileField, Path]:
    """The files that belong to the slide, so not its layout."""
    files: dict[FileField, Path | None] = {}
    try:
        if not uses_layout(slide):
            files["svg"] = find_svg(slide, project_dir, context.theme)
        files["md"] = find_md(slide, project_dir)
        files["notes"] = find_notes(slide, project_dir)
    except ValueError as exc:
        raise OpError(str(exc)) from exc
    return {field: path for field, path in files.items() if path is not None}


def _is_inside(path: Path, project_dir: Path) -> bool:
    """Whether a file next to ``path`` is in the project, also if a folder is a link."""
    return path.parent.resolve().is_relative_to(project_dir.resolve())


def _found_by_name(slide: Slide, name: str, project_dir: Path) -> list[Path]:
    """The optional files that a slide called ``name`` would pick up."""
    fields: dict[FileField, Content] = {"md": slide.md, "notes": slide.notes}
    return [
        file_by_name(field, name, project_dir)
        for field, written in fields.items()
        if written is None
    ]


def _check_are_free(paths: list[Path], project_dir: Path) -> None:
    for path in paths:
        if os.path.lexists(path):
            label = _relative(path, project_dir)
            raise OpError(f"{label} exists already. Pass --name with another name")


def _relative(path: Path, project_dir: Path) -> str:
    if path.is_relative_to(project_dir):
        path = path.relative_to(project_dir)
    return path.as_posix()


def _text_of(path: Path, context: OpContext) -> str:
    try:
        return path.read_bytes().decode()
    except UnicodeDecodeError as exc:
        raise OpError(f"{context.label(path)} is not saved as UTF-8") from exc
