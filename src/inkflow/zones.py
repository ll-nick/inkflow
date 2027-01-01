from __future__ import annotations

import itertools
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import cast

from lxml import etree
from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock
from markdown_it.rules_block.html_block import HTML_SEQUENCES, html_block

from inkflow.animations import Animation, FadeIn
from inkflow.assets import AssetSource
from inkflow.enums import Trigger
from inkflow.manifest import Media, TextBox, Video, ZoneContent
from inkflow.markdown import (
    create_parser,
    html_fragment_to_xml,
    markdown_to_html,
    render_md_with_steps,
)
from inkflow.parameters import (
    NAME,
    VALUE,
    ReadParameters,
    coerce_value,
    read_parameters,
    split_parameters,
)
from inkflow.references import reference_text
from inkflow.steps import StepResolver
from inkflow.svgio import SvgElement

# This module owns inkflow's own ``::zone::`` / ``::step::`` marker grammar and
# the assembly of parsed Markdown into per-zone slide content. It parses .md text
# into zones and chunks, then turns those into TextBox/Media for each layout zone.
# All Markdown-to-HTML rendering is delegated to ``inkflow.markdown``.

# ── Finding the markers ──────────────────────────────────────────────────────

_STEPS_END = "steps end"
_STEP_MARKERS = ("step", "steps", _STEPS_END)
_MARKER_LINE = re.compile(
    rf"::(?P<name>{_STEPS_END}|steps?|(?!steps?\b){NAME})"
    + rf"(?P<params>(?:\s+{NAME}={VALUE})*)::\s*"
)
# Possessive, else many comments in a row could match in exponentially many ways.
_NOTHING_SHOWN = re.compile(r"(?:\s|(?><!--.*?-->))*+", re.DOTALL)


def _match_marker(state: StateBlock, line: int) -> re.Match[str] | None:
    start = state.bMarks[line]
    # In a quote the line starts behind the ``>``, and there it is no marker.
    if start > 0 and state.src[start - 1] != "\n":
        return None
    return _MARKER_LINE.fullmatch(state.src, start, state.eMarks[line])


def _marker_rule(state: StateBlock, start: int, _end: int, silent: bool) -> bool:
    match = _match_marker(state, start)
    if match is None:
        return False
    if not silent:
        token = state.push("marker", "", 0)
        token.map = [start, start + 1]
        token.meta = {"marker": _Marker(match["name"], match["params"])}
        state.line = start + 1
    return True


def _ends_at_a_blank_line(html_line: str) -> bool:
    for opening, closing, _ in HTML_SEQUENCES:
        if opening.search(html_line):
            return closing.search("") is not None
    return False


def _html_rule(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    """Lets a marker end HTML that a blank line would end."""
    first = state.bMarks[start] + state.tShift[start]
    if not silent and _ends_at_a_blank_line(state.src[first : state.eMarks[start]]):
        for line in range(start + 1, end):
            if state.isEmpty(line):
                break
            if _match_marker(state, line):
                html = state.src[first : state.bMarks[line]]
                if html.rfind("<!--") <= html.rfind("-->"):
                    end = line
                    break
    return html_block(state, start, end, silent)


def _create_structure_parser() -> MarkdownIt:
    parser = create_parser()
    # The parser skips the rest of the file where the nesting gets deeper than this.
    parser.options["maxNesting"] = 100
    rules = parser.block.ruler
    interrupts = ["paragraph", "reference", "blockquote", "list"]
    rules.before("table", "marker", _marker_rule, {"alt": interrupts})
    rules.at("html_block", _html_rule, {"alt": interrupts[:3]})
    return parser


_structure_parser = _create_structure_parser()


@dataclass(frozen=True)
class _Marker:
    name: str
    raw_params: str

    @property
    def params(self) -> _ParamMap:
        return split_parameters(self.raw_params).named


_Piece = str | _Marker


def _read_pieces(source: str) -> list[_Piece]:
    """The Markdown between the markers, and the markers. Starts with Markdown.

    The Markdown parser finds the markers, so it decides what is code or a comment.
    """
    text = source.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    pieces: list[_Piece] = []
    position = 0
    for token in _structure_parser.parse(text):
        if token.type == "marker" and token.map is not None:
            start, end = token.map
            marker = cast("_Marker", token.meta["marker"])
            pieces += ["\n".join(lines[position:start]), marker]
            position = end
    return [*pieces, "\n".join(lines[position:])]


# ── Public output types ───────────────────────────────────────────────────────


@dataclass
class SlideContent:
    # zone-id (e.g. "zone-content") → content, with the text already rendered to HTML
    content: dict[str, TextBox | Media]
    notes: str
    animations: list[tuple[Animation, int]] = field(default_factory=list)
    """Reveal animations generated for ``::step::`` markers, each paired with its
    resolved step and keyed to the ``inkflow-step-*`` id stamped on its wrapper
    div. The pipeline routes these through the same annotate pass as deck.py cues,
    then continues the step count with the ``animations=[...]`` list."""
    max_step: int = 0
    """Highest step consumed by the markdown reveals (including code-highlight
    stages), used as the base for numbering the deck ``animations=[...]`` list."""


_ParamMap = dict[str, str]


@dataclass
class _StepMarker:
    """A ``::step::`` boundary, carrying the marker's ``type=``/param overrides."""

    params: _ParamMap = field(default_factory=dict)


@dataclass
class _StepsBlock:
    text: str  # markdown content inside a ::steps:: block
    params: _ParamMap = field(default_factory=dict)


# ── Internal types ────────────────────────────────────────────────────────────

Chunk = str | _StepMarker | _StepsBlock
_ZoneChunks = dict[str, list[Chunk]]
_ZoneParams = dict[str, _ParamMap]


@dataclass
class ParsedMarkdown:
    zones: _ZoneChunks
    params: _ZoneParams
    auto_zones: frozenset[str] = field(default_factory=frozenset)


# ── Step / steps parsing ──────────────────────────────────────────────────────


def _read_chunks(pieces: Sequence[_Piece]) -> list[Chunk]:
    """The content of one zone. Empty if there is nothing in it.

    Returns a list of Chunk values where:
    - str values are regular text segments (may be empty)
    - _StepMarker values mark a step boundary and carry its ``type=``/params
    - _StepsBlock values carry a block whose items reveal individually
    """
    if all(isinstance(p, str) and _NOTHING_SHOWN.fullmatch(p) for p in pieces):
        return []
    chunks: list[Chunk] = []
    block: _StepsBlock | None = None
    for piece in pieces:
        if isinstance(piece, str):
            if block is None:
                # Indentation at the very start is from the file, not meant as code.
                chunks.append(piece.strip("\n") if chunks else piece.strip())
            else:
                block.text = f"{block.text}\n\n{piece}".strip()
        elif piece.name == _STEPS_END:
            if block is None:
                # Shown, so that the author notices it.
                chunks.append(f"::{_STEPS_END}::")
            block = None
        elif piece.name == "steps":
            block = _StepsBlock("", piece.params)
            chunks.append(block)
        elif block is None:
            # Within a block, the block-level type applies to all items.
            chunks.append(_StepMarker(piece.params))
    return [c for c in chunks if not isinstance(c, _StepsBlock) or c.text]


# ── Reveal animation resolution ───────────────────────────────────────────────

_RevealSpec = tuple[type[Animation], dict[str, object]]
"""A resolved reveal: the animation type plus its coerced constructor kwargs."""


def _all_animation_subclasses() -> Iterator[type[Animation]]:
    """Every ``Animation`` subclass currently defined — built-ins plus any custom
    types the deck declared (they register as subclasses when ``deck.py`` runs)."""
    seen: set[type[Animation]] = set()
    stack = list(Animation.__subclasses__())
    while stack:
        cls = stack.pop()
        if cls in seen:
            continue
        seen.add(cls)
        yield cls
        stack.extend(cls.__subclasses__())


def _resolve_reveal(params: _ParamMap) -> _RevealSpec:
    """Turn a marker's params into a ``(type, kwargs)`` reveal spec.

    ``type=`` selects the animation class (default ``FadeIn``); the remaining
    params become coerced constructor kwargs. Both ``::step::`` and ``::steps::``
    resolve through here, so their grammar is identical.
    """
    cls, read = _read_reveal(params)
    return cls, read.values


def _read_reveal(params: _ParamMap) -> tuple[type[Animation], ReadParameters]:
    named = dict(params)
    type_name = named.pop("type", FadeIn.__name__)
    types = {cls.__name__: cls for cls in _all_animation_subclasses()}
    cls = types.get(type_name, FadeIn)
    read = read_parameters(cls, named, coerce_value, bound=("element",))
    if type_name not in types:
        problem = f"there is no animation {type_name!r}, FadeIn is used"
        read = replace(read, problems=[problem, *read.problems])
    return cls, read


def _read_zone_params(params: _ParamMap) -> ReadParameters:
    return read_parameters(TextBox, params, coerce_value, bound=("text",))


def marker_problems(parsed: ParsedMarkdown) -> list[str]:
    """What the markers say that does not fit, and is ignored when they are used."""
    problems: list[str] = []
    for zone in dict.fromkeys([*parsed.params, *parsed.zones]):
        found = _read_zone_params(parsed.params.get(zone, {})).problems
        for chunk in parsed.zones.get(zone, []):
            if not isinstance(chunk, str):
                found += _read_reveal(chunk.params)[1].problems
        problems += [f"zone {zone} in the Markdown: {problem}" for problem in found]
    return problems


def _spec_trigger(spec: _RevealSpec) -> Trigger:
    """The reveal's `Trigger` — the coerced ``trigger=`` param, else ``ON_CLICK``."""
    trigger = spec[1].get("trigger")
    return trigger if isinstance(trigger, Trigger) else Trigger.ON_CLICK


# ── Zone parsing ──────────────────────────────────────────────────────────────


def _split_heading(text: str, prefix: str) -> tuple[str, str] | None:
    """The heading and what follows it, if only comments are above it."""
    above = _NOTHING_SHOWN.match(text)
    start = above.end() if above else 0
    if not text.startswith(prefix, start) or text[:start].rpartition("\n")[2]:
        return None
    heading, _, rest = text[start:].partition("\n")
    return heading.rstrip(), rest


def _auto_extract(
    pieces: Sequence[_Piece], *, may_indent_title: bool = False
) -> _ZoneChunks:
    zones: _ZoneChunks = {}
    text, *others = pieces
    assert isinstance(text, str)
    title = _split_heading(text.lstrip() if may_indent_title else text, "# ")
    if title:
        heading, text = title
        zones["title"] = [heading]
        subtitle = _split_heading(text, "## ")
        if subtitle:
            heading, text = subtitle
            zones["subtitle"] = [heading]

    content = _read_chunks([text, *others])
    if content:
        zones["content"] = content

    return zones


def parse_markdown_zones(source: str) -> ParsedMarkdown:
    # Content before the first zone marker:
    # auto-extract title/subtitle, remainder → "content"
    unmarked: list[_Piece] = []
    sections: list[tuple[_Marker, list[_Piece]]] = []
    for piece in _read_pieces(source):
        if isinstance(piece, _Marker) and piece.name not in _STEP_MARKERS:
            sections.append((piece, []))
        elif sections:
            sections[-1][1].append(piece)
        else:
            unmarked.append(piece)

    zones = _auto_extract(unmarked, may_indent_title=bool(sections))
    auto_zones = frozenset(zones)
    params: _ZoneParams = {}
    for marker, pieces in sections:
        chunks = _read_chunks(pieces)
        if chunks:
            zones[marker.name] = chunks
        if marker.params:
            params[marker.name] = marker.params

    return ParsedMarkdown(zones=zones, params=params, auto_zones=auto_zones)


# ── HTML rendering from chunks ────────────────────────────────────────────────


_REVEAL_ID_PREFIX = "inkflow-step-"


def steps_wrap_content(
    html: str, stepper: StepResolver, ids: Iterator[int], spec: _RevealSpec
) -> tuple[str, list[tuple[Animation, int]]]:
    """Wrap each top-level <p>, <li>, and <dt>+<dd> group in a stepped reveal div.

    Each wrapped item gets a unique ``inkflow-step-*`` id and a matching reveal
    ``Animation`` of the block's resolved type (``spec``, default ``FadeIn``),
    paired with the step the shared ``stepper`` assigns it under the block's
    trigger (default ``ON_CLICK`` → one item per click). The caller routes those
    through the annotate pass.
    """

    cls, kwargs = spec
    trigger = _spec_trigger(spec)
    wrapped = f"<div>{html_fragment_to_xml(html)}</div>"
    root = etree.fromstring(wrapped.encode())

    anims: list[tuple[Animation, int]] = []

    def new_wrapper() -> SvgElement:
        step = stepper.resolve(trigger)
        rid = f"{_REVEAL_ID_PREFIX}{next(ids)}"
        wrapper = etree.Element("div")
        wrapper.set("id", rid)
        # kwargs was coerced to each field's type at resolution time, but the
        # class is only known dynamically, so the unpack cannot be proven typed.
        anims.append((cls(element=rid, **kwargs), step))  # pyright: ignore[reportArgumentType]
        return wrapper

    for child in list(root):
        tag = child.tag
        if tag in ("ul", "ol"):
            for li in list(child):
                if li.tag != "li":
                    continue
                wrapper = new_wrapper()
                idx = list(child).index(li)
                child.remove(li)
                wrapper.append(li)
                child.insert(idx, wrapper)
        elif tag == "dl":
            # Group each <dt> with its following <dd> elements as one step unit.
            groups: list[list[SvgElement]] = []
            current: list[SvgElement] = []
            for el in list(child):
                if el.tag == "dt":
                    if current:
                        groups.append(current)
                    current = [el]
                elif el.tag == "dd":
                    current.append(el)
            if current:
                groups.append(current)
            for el in list(child):
                child.remove(el)
            for group in groups:
                wrapper = new_wrapper()
                for el in group:
                    wrapper.append(el)
                child.append(wrapper)
        elif tag == "p":
            wrapper = new_wrapper()
            idx = list(root).index(child)
            root.remove(child)
            wrapper.append(child)
            root.insert(idx, wrapper)

    inner = etree.tostring(root, encoding="unicode")
    inner = inner[len("<div>") : -len("</div>")]
    return inner, anims


def chunks_to_html(
    chunks: Sequence[Chunk], base_step: int, ids: Iterator[int]
) -> tuple[str, int, list[tuple[Animation, int]]]:
    parts: list[str] = []
    stepper = StepResolver(base_step)
    anims: list[tuple[Animation, int]] = []
    pending: _RevealSpec | None = None  # set by a ::step:: marker, used next chunk

    for item in chunks:
        if isinstance(item, _StepMarker):
            pending = _resolve_reveal(item.params)
            stepper.resolve(_spec_trigger(pending))
            continue

        if isinstance(item, _StepsBlock):
            html = markdown_to_html(item.text)
            html, block_anims = steps_wrap_content(
                html, stepper, ids, _resolve_reveal(item.params)
            )
            anims.extend(block_anims)
            parts.append(html)
            pending = None
            continue

        # Regular string chunk: wrap only when an explicit ::step:: preceded it.
        reveal_step = stepper.current
        html, reached = render_md_with_steps(item, reveal_step)
        stepper.bump(reached)  # fold in code-highlight stages
        if pending is not None:
            cls, kwargs = pending
            rid = f"{_REVEAL_ID_PREFIX}{next(ids)}"
            # See steps_wrap_content: dynamic class, kwargs coerced per field.
            anims.append((cls(element=rid, **kwargs), reveal_step))  # pyright: ignore[reportArgumentType]
            parts.append(f'<div id="{rid}">{html}</div>')
        else:
            parts.append(html)
        pending = None

    return "".join(parts), stepper.high, anims


# ── Zone routing ─────────────────────────────────────────────────────────────


def _reroute_zones(
    zones: _ZoneChunks,
    auto_zones: frozenset[str],
    available_zones: set[str],
    default_zone: str,
) -> _ZoneChunks:
    """Reroute auto-extracted zones to the layout's declared default zone.

    Auto-extracted zones ("title", "subtitle", "content") are displaced when
    their corresponding SVG zone (zone-title etc.) is absent from the layout.
    Displaced chunks are prepended to the default zone in order.

    Raises ValueError when displaced or unrouted content exists but no
    inkflow:default-zone was declared on the layout SVG root.
    """
    result = dict(zones)
    displaced: list[Chunk] = []

    for name in ("title", "subtitle", "content"):
        if name in auto_zones and f"zone-{name}" not in available_zones:
            chunks = result.pop(name, None)
            if chunks:
                displaced.extend(chunks)

    if displaced:
        if not default_zone:
            msg = (
                "No inkflow:default-zone declared on this layout. "
                + "Unrouted content has nowhere to go.\n"
                + 'Add inkflow:default-zone="<zone>" to the SVG root element.'
            )
            raise ValueError(msg)
        result[default_zone] = displaced + result.get(default_zone, [])

    return result


# ── Public API ────────────────────────────────────────────────────────────────


def _resolve_zone_value(item: TextBox | Media, source: AssetSource) -> TextBox | Media:
    """Render a deck.py zone value's text and canonicalise its asset references."""
    if isinstance(item, TextBox):
        if item.text is None:
            return item
        return replace(item, text=source.html(markdown_to_html(item.text)))
    resolved = replace(
        item,
        src=source.ref(reference_text(item.src)),
        alt_src=None
        if item.alt_src is None
        else source.ref(reference_text(item.alt_src)),
    )
    if isinstance(resolved, Video) and resolved.poster is not None:
        resolved = replace(resolved, poster=source.ref(reference_text(resolved.poster)))
    return resolved


def build_slide_content(
    parsed: ParsedMarkdown | None,
    extra: dict[str, ZoneContent],
    md_source: AssetSource,
    deck_source: AssetSource,
    available_zones: set[str] | None = None,
    default_zone: str = "",
) -> SlideContent:
    """Assemble per-zone content from a parsed .md file and the deck's own zones.

    The two carry references written in different files, so each gets its own
    ``AssetSource``: this is the last point where which is which is still known.
    """
    zones: _ZoneChunks = {}
    zone_params: _ZoneParams = {}
    auto_zones: frozenset[str] = frozenset()
    if parsed is not None:
        # copy: the notes pop below must not mutate the shared parsed object
        zones = dict(parsed.zones)
        zone_params = parsed.params
        auto_zones = parsed.auto_zones

    notes_chunks = zones.pop("notes", None)
    notes_html = ""
    if notes_chunks:
        # Notes render to static HTML in the presenter panel, never into the slide
        # SVG, so their reveal animations are discarded (own throwaway id space).
        notes_html, _, _ = chunks_to_html(notes_chunks, 0, itertools.count(1))
        notes_html = md_source.html(notes_html)

    if available_zones is not None:
        zones = _reroute_zones(zones, auto_zones, available_zones, default_zone)

    result: dict[str, TextBox | Media] = {}
    animations: list[tuple[Animation, int]] = []
    base_step = 0
    ids = itertools.count(1)

    for zone_name, chunks in zones.items():
        html, base_step, zone_anims = chunks_to_html(chunks, base_step, ids)
        animations.extend(zone_anims)
        settings = _read_zone_params(zone_params.get(zone_name, {})).values
        result[f"zone-{zone_name}"] = TextBox(
            md_source.html(html),
            **settings,  # pyright: ignore[reportArgumentType]
        )

    for key, val in extra.items():
        if isinstance(val, str):
            result[f"zone-{key}"] = TextBox(
                text=deck_source.html(markdown_to_html(val))
            )
        else:
            result[f"zone-{key}"] = _resolve_zone_value(val, deck_source)

    # base_step now holds the running max across all reveal zones (incl.
    # code-highlight stages); the deck animations=[...] list numbers on from here.
    return SlideContent(
        content=result, notes=notes_html, animations=animations, max_step=base_step
    )
