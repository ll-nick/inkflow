"""The id each slide is linked by, and the name edits find it by."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import count
from pathlib import Path

from inkflow.manifest import Inline, Slide
from inkflow.provenance import written_at

__all__ = ["duplicate_id_errors", "slide_ids", "slide_name"]


def slide_name(slide: Slide) -> str:
    """The explicit id, or the one inferred from the slide's own files.

    Several slides can share an inferred name, but unlike an id with a suffix it does
    not depend on the other slides.
    """
    if slide.id:
        return slide.id
    if slide.md is not None and not isinstance(slide.md, Inline):
        return Path(slide.md).stem
    src = Path(slide.src)
    return src.stem if src.suffix else slide.src.replace("/", "-").replace(":", "-")


def slide_ids(slides: Sequence[Slide]) -> list[str]:
    """The id of each slide, given every slide of the deck, hidden ones included.

    An explicit ``id=`` is kept as written. An inferred id that is already in use gets
    a suffix, which never takes a name that belongs to another slide.
    """
    names = [slide_name(slide) for slide in slides]
    in_use = {slide.id for slide in slides if slide.id}
    reserved = set(names)
    result: list[str] = []
    for slide, name in zip(slides, names, strict=True):
        slide_id = name
        if not slide.id and name in in_use:
            candidates = (f"{name}-{suffix}" for suffix in count(2))
            slide_id = next(c for c in candidates if c not in reserved)
            reserved.add(slide_id)
        in_use.add(slide_id)
        result.append(slide_id)
    return result


def duplicate_id_errors(slides: Sequence[Slide], project_dir: Path) -> dict[str, str]:
    """A message for each explicit ``id=`` that several slides set, by that id."""
    slides_by_id: dict[str, list[Slide]] = {}
    for slide in slides:
        if slide.id:
            slides_by_id.setdefault(slide.id, []).append(slide)
    return {
        slide_id: f"duplicate id {slide_id!r}: "
        + ", ".join(
            ("" if slide.visible else "hidden ")
            + slide.src
            + written_at(slide, project_dir)
            for slide in sharing
        )
        for slide_id, sharing in slides_by_id.items()
        if len(sharing) > 1
    }
