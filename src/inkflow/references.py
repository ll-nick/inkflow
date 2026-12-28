"""What ``deck.py`` can refer to: slide names, layouts, overlays, files and URLs.

The objects in ``deck.py`` keep what the author wrote. They check it when they are
constructed, and whoever uses a value gets its type from here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import ClassVar, NamedTuple, TypeVar

from inkflow.provenance import DeckError, SourceTracked

__all__ = [
    "SLIDES_FOLDER",
    "AssetKind",
    "ComposableSvg",
    "Layout",
    "Namespace",
    "Overlay",
    "QualifiedName",
    "Url",
    "as_layout",
    "as_overlays",
    "from_attribute",
    "media_source",
    "name_fault",
    "name_problem",
    "overlays_problem",
    "reference_problem",
    "reference_text",
    "slide_advice",
    "style_problem",
]

SLIDES_FOLDER = "slides"


# ── Layouts and overlays ──────────────────────────────────────────────────────


class AssetKind(StrEnum):
    """A composable SVG asset kind, and the directory it is searched in.

    Layouts and overlays share one resolution grammar but live in separate
    namespaces, so a bare name always means one or the other and never both.
    """

    LAYOUT = "layouts"
    OVERLAY = "overlays"

    @property
    def singular(self) -> str:
        """The kind as a singular noun, for user-facing messages."""
        return self.value.removesuffix("s")


class Namespace(StrEnum):
    """Where a name is searched if it is pinned, as in ``builtin:content``."""

    LOCAL = "local"
    THEME = "theme"
    BUILTIN = "builtin"


class QualifiedName(NamedTuple):
    """The name of a layout or overlay, split into its parts."""

    namespace: Namespace | None
    """``None`` searches the project, then the theme, then the built-in theme."""
    name: str
    """With slashes for subfolders, but only in a namespace. Without one, a slash marks
    a path in ``inkflow:parent``, so it cannot mean a subfolder in ``deck.py``."""

    @classmethod
    def parse(cls, text: str, kind: AssetKind) -> QualifiedName:
        """Raises `ValueError` if the text is not a name."""
        prefix, colon, name = text.partition(":")
        if not colon:
            namespace, name = None, text
        elif prefix in list(Namespace):
            namespace = Namespace(prefix)
        else:
            raise ValueError(
                f"{kind.singular} {text!r}: a name cannot contain ':', except after "
                + ", ".join(Namespace)
            )
        if not name.strip():
            raise ValueError(f"{kind.singular} {text!r}: the name is empty")
        folders_allowed = namespace is not None
        if "\\" in name or ":" in name or ("/" in name and not folders_allowed):
            raise ValueError(f"{kind.singular} {text!r}: a name is not a path")
        if any(part.strip() in ("", ".", "..") for part in name.split("/")):
            raise ValueError(
                f"{kind.singular} {text!r}: a name cannot have '.', '..' or nothing "
                + "between slashes"
            )
        return cls(namespace, name)


@dataclass
class ComposableSvg(SourceTracked):
    """An SVG that slides are composed with, given by its name or as a file."""

    kind: ClassVar[AssetKind]

    src: Path | str
    """A string (e.g. ``"footer"``) is a name. It is searched in the project, then the
    theme, then the built-in theme; prefix it with ``local:``, ``theme:``, or
    ``builtin:`` to pin one. With a prefix the SVG can be in a subfolder
    (``"local:drafts/footer"``). A ``Path`` is an SVG file, relative to ``deck.py``."""

    def __post_init__(self) -> None:
        problem = reference_problem(self.src, self.kind)
        if problem is not None:
            raise DeckError(problem, self)

    @property
    def qualified_name(self) -> QualifiedName | None:
        """The parsed name, or None if this is a file."""
        if isinstance(self.src, Path):
            return None
        return QualifiedName.parse(self.src, self.kind)


@dataclass
class Layout(ComposableSvg):
    """An SVG in ``layouts/`` that slides are built on.

    ``Slide(svg="content")`` is short for ``Slide(svg=Layout("content"))``. Write it out
    for a layout that is stored somewhere else:

    ```python
    Slide("agenda", svg=Layout(Path("shared/frame.svg")))
    ```

    A plain ``Path`` works as well, but counts as the slide's own drawing, so
    ``inkflow verify`` does not warn if the slide leaves it empty.
    """

    kind: ClassVar[AssetKind] = AssetKind.LAYOUT


@dataclass
class Overlay(ComposableSvg):
    """An SVG in ``overlays/`` that is composited on top of the finished slide.

    A name or a ``Path`` in an ``overlays`` list is short for an ``Overlay``.

    ```python
    Deck(
        overlays=["footer", "logo"],
        slides=[
            Slide("title", overlays=[]),   # no chrome on the title
            Slide("intro", svg="content"),   # inherits the deck's two
        ],
    )
    ```

    List order is paint order. Resolution is `Slide.overlays` → `Deck.overlays` →
    `Theme.overlays`, each an override: ``None`` inherits, ``[]`` means none.
    Layouts and overlays are separate namespaces, so a name never resolves to a layout.

    An overlay may set `inkflow:parent` to another *overlay*, which composites behind
    it inside the overlay group while the group as a whole stays on top of the slide.
    That is how a shared brand bar is extended per deck without duplicating it.
    """

    kind: ClassVar[AssetKind] = AssetKind.OVERLAY


_Reference = TypeVar("_Reference", bound=ComposableSvg)


def reference_problem(src: object, kind: AssetKind) -> str | None:
    """Why ``deck.py`` cannot give this as a layout or overlay, and what to write."""
    if not isinstance(src, str):
        return None
    try:
        name = QualifiedName.parse(src, kind)
    except ValueError as exc:
        prefix, _, rest = src.partition(":")
        if prefix == Namespace.LOCAL and rest.strip():
            rest = rest.replace("\\", "/")
            path = f"{kind}/{rest.removesuffix('.svg')}.svg"
        elif prefix in list(Namespace) or not src.strip():
            return str(exc)
        else:
            path = src.replace("\\", "/").removesuffix(".svg") + ".svg"
        advice = f'{exc}. For a file write Path("{path}")'
        if _is_name(f"{Namespace.LOCAL}:{src}", kind):
            advice += f', for one in {kind}/ "{Namespace.LOCAL}:{src}"'
        return advice
    if name.name.lower().endswith(".svg"):
        return (
            f"{kind.singular} {src!r}: a name has no extension. "
            + f'Write "{src[: -len(".svg")]}", or for a file Path("...")'
        )
    return None


def _is_name(text: str, kind: AssetKind) -> bool:
    try:
        name = QualifiedName.parse(text, kind).name
    except ValueError:
        return False
    return not name.lower().endswith(".svg")


def as_layout(svg: Layout | Path | str) -> Layout | Path:
    """``Slide.svg`` with a string as the layout it names."""
    return Layout(svg) if isinstance(svg, str) else svg


def as_overlays(overlays: Sequence[Overlay | Path | str]) -> list[Overlay]:
    """An ``overlays`` list with names and files as the overlays they stand for."""
    return [
        overlay if isinstance(overlay, Overlay) else Overlay(overlay)
        for overlay in overlays
    ]


def overlays_problem(overlays: Sequence[Overlay | Path | str] | None) -> str | None:
    """Why ``deck.py`` cannot give this as its overlays."""
    if isinstance(overlays, str):
        # A string is a sequence too, of one overlay per letter.
        return f'overlays is a list. Write overlays=["{overlays}"]'
    problems = (reference_problem(o, AssetKind.OVERLAY) for o in overlays or ())
    return next((problem for problem in problems if problem is not None), None)


def from_attribute(text: str, reference: type[_Reference]) -> _Reference:
    """The layout or overlay that an attribute in an SVG refers to.

    An attribute has only strings, in which a path is told by its slash. The extension
    is optional. Raises `ValueError` if the text is neither a path nor a name.
    """
    is_pinned = text.partition(":")[0] in list(Namespace)
    if not is_pinned and ("/" in text or Path(text).is_absolute()):
        path = Path(text)
        return reference(path if path.suffix else path.with_suffix(".svg"))
    name = text[: -len(".svg")] if text.lower().endswith(".svg") else text
    _ = QualifiedName.parse(name, reference.kind)
    if name.lower().endswith(".svg"):
        raise ValueError(f"{reference.kind.singular} {text!r}: a name has no extension")
    return reference(name)


def reference_text(reference: ComposableSvg | Path | str) -> str:
    """The reference as text, for markers and output."""
    if isinstance(reference, ComposableSvg):
        reference = reference.src
    return reference.as_posix() if isinstance(reference, Path) else reference


# ── Styles ────────────────────────────────────────────────────────────────────


def style_problem(field_name: str, css: Path | str | None) -> str | None:
    """Why ``deck.py`` cannot give this as CSS.

    A path is no error in CSS. The browser would drop it without a word.
    """
    if not isinstance(css, str) or not css.strip().lower().endswith(".css"):
        return None
    path = css.strip().replace("\\", "/")
    return (
        f"{field_name} {css!r}: a string is the CSS itself. "
        + f'For a file write Path("{path}")'
    )


# ── Media ─────────────────────────────────────────────────────────────────────


class Url(str):
    """An address that is left as it is, not a file of the project."""

    __slots__: tuple[str, ...] = ()

    PREFIXES: ClassVar[tuple[str, ...]] = ("http://", "https://", "//", "data:")


def media_source(src: Path | str) -> Path | Url:
    """The file or URL that an ``Image`` or ``Video`` shows."""
    if isinstance(src, str) and src.startswith(Url.PREFIXES):
        return Url(src)
    return Path(src)


# ── Slide names ───────────────────────────────────────────────────────────────


def name_fault(name: str) -> str | None:
    """Why a slide cannot have this name, or None if it can."""
    if not name.strip():
        return "a slide needs a name"
    if ":" in name:
        return f"slide name {name!r} cannot contain ':'"
    if "/" in name or "\\" in name:
        return f"slide name {name!r} cannot be a path"
    if name.lower().endswith((".svg", ".md")):
        return f"slide name {name!r} cannot have a file extension"
    return None


def name_problem(name: str) -> str | None:
    """`name_fault` with what to write in ``deck.py`` instead."""
    problem = name_fault(name)
    if problem is None or not name.strip():
        return problem
    if ":" in name:
        layout = name if name.partition(":")[0] in list(Namespace) else None
        return problem + slide_advice("<name>", layout)
    if "/" in name or "\\" in name:
        path = PurePosixPath(name.replace("\\", "/"))
        extension = path.suffix.lower()
        if extension not in (".svg", ".md"):
            path = PurePosixPath(f"{path}.svg")
            if path.parts[0] != SLIDES_FOLDER:
                path = SLIDES_FOLDER / path
        if path.parent == PurePosixPath(SLIDES_FOLDER):
            return problem + slide_advice(path.stem)
        if extension == ".md":
            return f'{problem}. Write Slide("{path.stem}", md=Path("{path}"))'
        return problem + slide_advice(path.stem, path)
    return problem + slide_advice(PurePosixPath(name).stem)


def slide_advice(name: str, svg: PurePosixPath | str | None = None) -> str:
    if svg is None:
        return f'. Write Slide("{name}")'
    is_file = isinstance(svg, PurePosixPath)
    argument = f'Path("{svg.as_posix()}")' if is_file else f'"{svg}"'
    return f'. Write Slide("{name}", svg={argument})'
