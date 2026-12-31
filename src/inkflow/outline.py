"""A structured description of a deck: what ``inkflow deck show`` prints.

Its JSON form is the machine-readable interface for tools and editors, versioned
as `API_VERSION`. Values are reported as the deck *wrote* them (``None``
where a slide inherits), so a consumer can tell an override from a default.
``md`` and ``notes`` are the exception: they give the file that is used, also when
it was found by the slide's name.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field, fields
from enum import Enum, StrEnum
from pathlib import Path
from typing import cast

from lxml import etree
from rich import box
from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from inkflow.animations import Cue
from inkflow.assets import AssetRoots, AssetSource
from inkflow.enums import FrameTarget
from inkflow.layout import (
    SLIDE_NUMBER_ZONE_IDS,
    discover_layouts,
    resolve_chain,
    resolve_default_zone,
)
from inkflow.manifest import Content, Deck, Slide
from inkflow.pipeline import (
    SlideSvg,
    infer_slide_title,
    resolve_overlay_chains,
)
from inkflow.provenance import SourceLocation, source_location
from inkflow.references import ComposableSvg, Overlay, reference_text
from inkflow.slides import (
    SlideFileError,
    find_md,
    find_notes,
    find_svg,
    load_md,
    name_errors,
)
from inkflow.sync import slide_overlays
from inkflow.titles import resolve_deck_title
from inkflow.transitions import Transition
from inkflow.zones import ParsedMarkdown, build_slide_content, parse_markdown_zones

__all__ = ["API_VERSION", "DeckOutline", "JsonValue", "SlideOutline", "build_outline"]

API_VERSION = "v0"

_ZONE_PREFIX = "zone-"

JsonValue = str | int | float | bool | None


class ContentKind(StrEnum):
    FILE = "file"
    INLINE = "inline"


@dataclass(frozen=True)
class SourceSpan:
    """A `SourceLocation` with its path made relative to the project when inside it."""

    path: str
    line: int
    column: int | None
    """0-based UTF-8 byte offset, as Python's ``ast`` counts."""
    end_line: int | None
    end_column: int | None


@dataclass(frozen=True)
class ContentRef:
    """A ``Content`` field: a file (by path) or inline text."""

    kind: ContentKind
    path: str | None


@dataclass(frozen=True)
class ValueOutline:
    """A DSL value such as a transition, by Python type name and its fields.

    Requests take it in the same shape, where a field left out has its default. A
    class in ``deck.py`` can have fields of types that a request cannot give.
    """

    type: str
    fields: dict[str, JsonValue] = field(default_factory=dict)


@dataclass(frozen=True)
class CueOutline:
    type: str
    element: str | None
    """Target element id; ``None`` for a `Frame` on the full slide."""
    trigger: str
    defined_at: SourceSpan | None


@dataclass(frozen=True)
class ZonesOutline:
    available: list[str]
    """Content zone names (without ``zone-``) in the composed slide, overlays
    included."""
    filled: list[str]
    """Zones that receive content from ``md`` or ``zones``."""
    default: str | None
    """Where unmarked Markdown goes; ``None`` when the slide has no default zone."""
    numbered: bool
    """Whether the slide shows its number or the deck's total; those zones are
    filled by the pipeline and not listed in ``available``."""


@dataclass(frozen=True)
class SlideOutline:
    index: int
    """Position in ``Deck.slides``, hidden slides included (0-based)."""
    number: int | None
    """Presentation number (1-based); ``None`` for a hidden slide."""
    name: str
    """Unique unless ``errors`` says otherwise."""
    title: str
    visible: bool
    svg: str | None
    """As written, a layout's name or a file's path; ``None`` when the SVG is found by
    the slide's name. A `Layout` around a path is not told from the path itself."""
    path: str | None
    """The SVG file; ``None`` when there is none."""
    parents: list[str]
    """The ``inkflow:parent`` chain, nearest ancestor last."""
    md: ContentRef | None
    """The Markdown the slide uses, whether written or found by its name."""
    notes: ContentRef | None
    """The notes the slide uses, whether written or found by its name."""
    transition: ValueOutline | None
    overlays: list[str] | None
    font_size: int | None
    zones: ZonesOutline | None
    """``None`` when the slide's SVG could not be composed (see ``errors``)."""
    cues: list[CueOutline]
    defined_at: SourceSpan | None
    errors: list[str]


@dataclass(frozen=True)
class DeckOutline:
    project_dir: str
    """Absolute; every other path is relative to it when inside it."""
    deck_file: str
    title: str
    theme: str
    mode: str
    transition: ValueOutline | None
    overlays: list[str] | None
    font_size: int | None
    embed_fonts: bool
    slides: list[SlideOutline]

    def to_json(self) -> dict[str, object]:
        return asdict(self)

    def render(self) -> RenderableType:
        header = Text.assemble(
            (self.title, "bold"),
            (f"  {self.deck_file} · theme {self.theme} · {self.mode}", "dim"),
        )
        table = Table(box=box.ROUNDED, header_style="bold", show_header=True)
        table.add_column("#", justify="right")
        table.add_column("NAME", style="bold")
        table.add_column("SVG")
        table.add_column("ZONES")
        table.add_column("CUES", justify="right")
        table.add_column("DEFINED", style="dim")
        for slide in self.slides:
            location = slide.defined_at
            table.add_row(
                Text(str(slide.number)) if slide.number else Text("hidden", "dim"),
                Text(slide.name),
                Text(slide.svg or slide.path or ""),
                _zones_cell(slide.zones),
                Text(str(len(slide.cues)) if slide.cues else ""),
                Text(f"{location.path}:{location.line}" if location else ""),
                style="dim" if not slide.visible else None,
            )
        errors = [
            Text.assemble(("error", "bold red"), f"  {slide.name}  ", (error, "red"))
            for slide in self.slides
            for error in slide.errors
        ]
        return Group(header, table, *errors)


def _zones_cell(zones: ZonesOutline | None) -> Text:
    if zones is None:
        return Text("?", "red")
    if not zones.available:
        return Text("—", "dim")
    parts: list[Text] = []
    for zone in zones.available:
        style = "bold" if zone in zones.filled else "dim"
        if zone == zones.default:
            style += " underline"
        parts.append(Text(zone, style))
    return Text(", ").join(parts)


def build_outline(deck: Deck, project_dir: Path, deck_path: Path) -> DeckOutline:
    project_dir = project_dir.resolve()
    deck_path = deck_path.resolve()
    errors = name_errors(deck, project_dir)

    outliner = _SlideOutliner.create(deck, project_dir)
    slides: list[SlideOutline] = []
    number = 0
    for index, slide in enumerate(deck.slides):
        if slide.visible:
            number += 1
        slides.append(
            outliner.outline(
                slide,
                index,
                number if slide.visible else None,
                errors.get(slide.name),
            )
        )

    return DeckOutline(
        project_dir=project_dir.as_posix(),
        deck_file=_display_path(deck_path, project_dir),
        title=resolve_deck_title(deck, project_dir),
        theme=deck.theme.name,
        mode=deck.effective_mode,
        transition=_value_outline(deck.transition),
        overlays=_overlay_srcs(deck.overlays),
        font_size=deck.font_size,
        embed_fonts=deck.embed_fonts,
        slides=slides,
    )


@dataclass(frozen=True)
class _SlideOutliner:
    deck: Deck
    project_dir: Path
    layout_references: dict[Path, str]
    """``builtin:content``-style names for layouts outside the project, so the
    outline names them as ``inkflow:parent`` would instead of by install path."""

    @classmethod
    def create(cls, deck: Deck, project_dir: Path) -> _SlideOutliner:
        references: dict[Path, str] = {}
        # discover_layouts lists builtin before theme, and the built-in theme's own
        # directory appears under both: the first name, `builtin:`, is the stable one.
        for source, path in discover_layouts(project_dir, deck.theme):
            if source != "local":
                references.setdefault(path.resolve(), f"{source}:{path.stem}")
        return cls(deck, project_dir, references)

    def _reference(self, path: Path) -> str:
        if path.is_relative_to(self.project_dir):
            return _display_path(path, self.project_dir)
        return self.layout_references.get(path.resolve(), path.as_posix())

    def outline(
        self,
        slide: Slide,
        index: int,
        number: int | None,
        name_error: str | None,
    ) -> SlideOutline:
        errors: list[str] = [name_error] if name_error is not None else []
        parsed = self._parsed_markdown(slide, errors)
        path, parents, zones = self._composition(slide, parsed, errors)
        title = infer_slide_title(slide, parsed)
        # The error of a missing ``md`` was already added when it was parsed.
        md = self._content_ref(slide, slide.md, find_md, [])
        notes = self._content_ref(slide, slide.notes, find_notes, errors)
        return SlideOutline(
            index=index,
            number=number,
            name=slide.name,
            title=title,
            visible=slide.visible,
            svg=_written_reference(slide.svg) if slide.svg is not None else None,
            path=path,
            parents=parents,
            md=md,
            notes=notes,
            transition=_value_outline(slide.transition),
            overlays=_overlay_srcs(slide.overlays),
            font_size=slide.font_size,
            zones=zones,
            cues=[self._cue_outline(cue) for cue in slide.animations],
            defined_at=self._span(source_location(slide)),
            errors=errors,
        )

    def _parsed_markdown(
        self, slide: Slide, errors: list[str]
    ) -> ParsedMarkdown | None:
        try:
            loaded = load_md(slide, self.project_dir)
        except SlideFileError as exc:
            errors.append(str(exc))
            return None
        except (OSError, UnicodeError) as exc:
            errors.append(f"markdown not readable: {exc}")
            return None
        return parse_markdown_zones(loaded.text) if loaded is not None else None

    def _composition(
        self, slide: Slide, parsed: ParsedMarkdown | None, errors: list[str]
    ) -> tuple[str | None, list[str], ZonesOutline | None]:
        theme = self.deck.theme
        try:
            src = find_svg(slide, self.project_dir, theme)
        except ValueError as exc:
            errors.append(str(exc))
            return None, [], None
        path = self._reference(src)
        try:
            chain = resolve_chain(src, self.project_dir, theme)
            overlay_chains = resolve_overlay_chains(
                slide_overlays(slide, self.deck), self.project_dir, theme
            )
            roots = AssetRoots(self.project_dir, theme.asset_dir())
            doc = SlideSvg.read(src, roots)
            doc.compose_ancestors(chain, roots)
            doc.compose_overlays(overlay_chains, roots)
        except (ValueError, OSError, etree.LxmlError) as exc:
            errors.append(f"could not compose SVG: {exc}")
            return path, [], None

        parents = [self._reference(parent) for parent in chain]
        zone_ids = doc.zone_ids()
        default_zone = resolve_default_zone(doc.root, zone_ids)
        # Only the zone structure matters here, so references resolve against the
        # plain project roots: nothing reported depends on where an asset points.
        plain_source = AssetSource.for_deck(AssetRoots(self.project_dir))
        try:
            filled = build_slide_content(
                parsed,
                slide.zones,
                plain_source,
                plain_source,
                available_zones=zone_ids,
                default_zone=default_zone,
            ).content
        except ValueError as exc:
            errors.append(f"could not route zone content: {exc}")
            filled = {}
        zones = ZonesOutline(
            available=_zone_names(zone_ids),
            filled=_zone_names(filled.keys()),
            default=default_zone or None,
            numbered=bool(zone_ids & SLIDE_NUMBER_ZONE_IDS),
        )
        return path, parents, zones

    def _content_ref(
        self,
        slide: Slide,
        written: Content,
        find: Callable[[Slide, Path], Path | None],
        errors: list[str],
    ) -> ContentRef | None:
        if isinstance(written, str):
            return ContentRef(ContentKind.INLINE, None)
        try:
            file = find(slide, self.project_dir)
        except SlideFileError as exc:
            errors.append(str(exc))
            return ContentRef(ContentKind.FILE, written.as_posix() if written else None)
        if file is None:
            return None
        return ContentRef(ContentKind.FILE, _display_path(file, self.project_dir))

    def _cue_outline(self, cue: Cue) -> CueOutline:
        return CueOutline(
            type=type(cue).__name__,
            element=None if cue.element == FrameTarget.FULL_SLIDE else cue.element,
            trigger=str(cue.trigger),
            defined_at=self._span(source_location(cue)),
        )

    def _span(self, location: SourceLocation | None) -> SourceSpan | None:
        if location is None:
            return None
        return SourceSpan(
            path=_display_path(location.path, self.project_dir),
            line=location.line,
            column=location.column,
            end_line=location.end_line,
            end_column=location.end_column,
        )


def _display_path(path: Path, project_dir: Path) -> str:
    if path.is_relative_to(project_dir):
        return path.relative_to(project_dir).as_posix()
    return path.as_posix()


def _zone_names(zone_ids: Iterable[str]) -> list[str]:
    return sorted(
        zone_id.removeprefix(_ZONE_PREFIX)
        for zone_id in zone_ids
        if zone_id not in SLIDE_NUMBER_ZONE_IDS
    )


def _overlay_srcs(
    overlays: Sequence[Overlay | Path | str] | None,
) -> list[str] | None:
    return None if overlays is None else [_written_reference(o) for o in overlays]


def _written_reference(reference: ComposableSvg | Path | str) -> str:
    """The reference as a request takes it, where only a slash tells a path."""
    text = reference_text(reference)
    source = reference.src if isinstance(reference, ComposableSvg) else reference
    is_bare_path = isinstance(source, Path) and "/" not in text
    return f"./{text}" if is_bare_path else text


def _value_outline(value: Transition | None) -> ValueOutline | None:
    if value is None:
        return None
    set_fields: dict[str, JsonValue] = {}
    for item in fields(value):
        if not item.init:
            continue
        field_value = cast("object", getattr(value, item.name))
        if isinstance(field_value, Enum):
            field_value = cast("object", field_value.value)
        set_fields[item.name] = (
            field_value
            if field_value is None or isinstance(field_value, str | int | float | bool)
            else str(field_value)
        )
    return ValueOutline(type=type(value).__name__, fields=set_fields)
