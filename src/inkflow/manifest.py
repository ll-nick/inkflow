from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from typing_extensions import override

from inkflow.animations import Cue
from inkflow.enums import (
    Align,
    ColorMode,
    MediaAlign,
    MediaFit,
    Muted,
    VAlign,
)
from inkflow.provenance import DeckError, SourceTracked
from inkflow.references import (
    AssetKind,
    Layout,
    Overlay,
    as_overlays,
    name_problem,
    overlays_problem,
    reference_problem,
    style_problem,
)
from inkflow.themes import Builtin, Theme
from inkflow.transitions import Transition

# ── Content types ─────────────────────────────────────────────────────────────

Content: TypeAlias = Path | str | None
"""Text for a slide or deck: a ``Path`` is a file to read, relative to ``deck.py``, and
a ``str`` is the text itself. ``None`` means "not set". Used by ``Slide.md``,
``Slide.notes``, ``Slide.extra_style``, and ``Deck.style``.
"""


@dataclass
class TextBox(SourceTracked):
    """Explicit text content and alignment for a named zone in an SVG slide.

    Pass it as a value in a slide's ``zones`` dict to fill that zone with
    text and control its alignment. Each alignment param defaults to ``None``, meaning
    "defer to the layout's CSS variable".

    ```python
    TextBox("**Thank you!**", align=Align.CENTER, valign=VAlign.CENTER)
    ```
    """

    text: str | None = None
    """Inline Markdown, like a plain string in ``zones``."""
    align: Align | None = None
    """Horizontal text alignment. ``None`` defers to the layout CSS variable."""
    valign: VAlign | None = None
    """Vertical alignment of the content block. ``None`` defers to the CSS variable."""
    padding: float | None = None
    """Inner padding in SVG user units. ``None`` defers to the CSS variable."""


@dataclass
class _MediaBase(SourceTracked):
    """Shared geometry/placement fields for `Image` and `Video`.

    Private: this exists only so the two concrete media types don't repeat the
    same fields. It is never used for dispatch (that goes through the ``Media``
    union + ``isinstance``) and is not part of the public API.
    """

    src: Path | str
    """The media file, relative to ``deck.py``, or a URL. A file can be a string or a
    ``Path``."""
    alt_src: Path | str | None = None
    """Alternative source used in the other color mode."""
    fit: MediaFit = MediaFit.CONTAIN
    """CSS ``object-fit`` value."""
    align: MediaAlign = MediaAlign.CENTER
    """CSS ``object-position`` preset (spatial crop/anchor)."""
    x: float = 0.0
    """Horizontal offset in pixels."""
    y: float = 0.0
    """Vertical offset in pixels."""

    def __post_init__(self) -> None:
        self._refuse_empty("src", self.src)
        self._refuse_empty("alt_src", self.alt_src)

    def _refuse_empty(self, field_name: str, value: Path | str | None) -> None:
        if value == "":
            raise DeckError(f"{field_name} is empty. Give a file or a URL", self)


@dataclass
class Image(_MediaBase):
    """An image asset for injection into a zone.

    Pass it as a value in a slide's ``zones`` dict to inject it into that zone.

    ```python
    Slide("bullets", svg="content", zones={"media": Image("photo.jpg")})
    ```
    """


@dataclass
class Video(_MediaBase):
    """A video asset for injection into a zone, with playback control.

    Pass it as a value in a slide's ``zones`` dict to inject it into that zone.
    To start a clip on a step rather than on load, add an
    ``animations.PlayVideo`` cue for its zone.

    ```python
    Slide(
        "feature",
        svg="media-right",
        zones={"media": Video("demo.mp4", autoplay=True, loop=True)},
    )
    ```
    """

    controls: bool = True
    """Show the browser's native playback controls."""
    autoplay: bool = False
    """Start playing when the slide loads."""
    muted: Muted = Muted.AUTO
    """Audio muting policy. ``AUTO`` mutes only when ``autoplay`` is set, so the
    browser never blocks autoplay by default; ``ON`` always mutes; ``OFF`` never
    mutes."""
    loop: bool = False
    """Restart from ``start`` when the clip ends."""
    poster: Path | str | None = None
    """File or URL of a still image shown before playback begins."""
    start: float | None = None
    """Trim-in time in seconds (temporal trim, distinct from the spatial
    ``fit``/``align`` crop)."""
    end: float | None = None
    """Trim-out time in seconds."""

    @override
    def __post_init__(self) -> None:
        super().__post_init__()
        self._refuse_empty("poster", self.poster)


Media = Image | Video
"""A media asset of either kind — the union of `Image` and `Video`."""


ZoneContent = str | Media | TextBox
"""A value accepted in ``Slide.zones``.

A ``str`` is rendered as inline Markdown; a ``TextBox`` gives explicit
alignment and padding control; an ``Image`` or ``Video`` injects media.
"""


# ── Slide / Deck ──────────────────────────────────────────────────────────────


@dataclass
class Slide(SourceTracked):
    """A single slide.

    Every slide has a unique ``name``, and its files are found by it:
    ``slides/<name>.svg``, ``slides/<name>.md`` and ``notes/<name>.md``. Set ``svg``,
    ``md`` or ``notes`` to use something else. In every field a ``Path`` is a file,
    relative to ``deck.py``, while a string is a layout's name or the text itself.

    Any SVG can define named zones, and if it does, ``md``/``zones`` inject content
    into them — whether that SVG is the slide's own drawing in ``slides/`` or a
    reusable layout in ``layouts/`` shared across many slides.

    Markdown content can link to another slide by name with the ``slide:`` scheme
    (``[overview](slide:overview)``); clicking it jumps to that slide with a cut
    transition. Links to a name that no slide has are silently ignored.

    ```python
    # slides/title.svg, and slides/title.md and notes/title.md if they exist
    Slide("title", animations=[animations.FadeIn("headline")])

    # A layout, filled with slides/agenda.md
    Slide("agenda", svg="content", zones={"media": Image("photo.jpg")})

    # Other files, and text written right here
    Slide("results", svg=Path("figures/plot.svg"), notes="Explain the axes.")
    ```
    """

    name: str
    """The slide's name, unique in the deck, hidden slides included. It finds the
    slide's files and is the target of ``slide:`` links. It cannot contain ``/``,
    ``\\`` or ``:``, or end in ``.svg`` or ``.md``."""
    svg: Layout | Path | str | None = None
    """The SVG the slide is built on. ``None`` means ``slides/<name>.svg``, which has
    to exist. A string (``"content"``) is the name of a layout, searched in the
    project, then the theme, then the built-in ones; prefix it with ``local:``,
    ``theme:``, or ``builtin:`` to pin it to one of those. A ``Path`` is an SVG file,
    relative to ``deck.py``."""
    md: Content = None
    """The slide's Markdown, routed into the zones of its SVG. ``None`` means
    ``slides/<name>.md``, if it exists. A ``Path`` is another file, relative to
    ``deck.py``; a string is the Markdown itself, and ``""`` ignores the file."""
    zones: dict[str, ZoneContent] = field(default_factory=dict)
    """Per-zone overrides. Keys are zone names without the ``zone-`` prefix; values
    are ``ZoneContent`` (inline Markdown ``str``, ``TextBox``, or
    ``Media``)."""
    animations: list[Cue] = field(default_factory=list)
    """Animations and `PlayVideo` cues for this slide. They run after any markdown
    reveals in the content."""
    transition: Transition | None = None
    """Transition into this slide. ``None`` inherits the deck default."""
    overlays: Sequence[Overlay | Path | str] | None = None
    """Chrome composited on top of this slide, in paint order, each given as for
    ``Overlay``. ``None`` inherits the deck's overlays; ``[]`` opts this slide out of
    all chrome."""
    extra_style: Content = None
    """CSS appended to the deck style for this slide. A ``Path`` is a file, relative to
    ``deck.py``; a string is the CSS itself."""
    title: str | None = None
    """Optional slide title. Inferred from a leading ``# heading`` or the slide's
    name when unset."""
    notes: Content = None
    """Speaker notes rendered as Markdown. ``None`` means ``notes/<name>.md``, if it
    exists. A ``Path`` is another file, relative to ``deck.py``; a string is the text
    itself, and ``""`` ignores the file. Concatenated with any
    ``::notes::`` marker in the slide's Markdown."""
    visible: bool = True
    """When ``False``, the slide is excluded from the presentation entirely."""
    font_size: int | None = None
    """Per-slide base font size in px. ``None`` inherits ``Deck.font_size``."""

    def __post_init__(self) -> None:
        problem = (
            name_problem(self.name)
            or reference_problem(self.svg, AssetKind.LAYOUT)
            or overlays_problem(self.overlays)
            or style_problem("extra_style", self.extra_style)
        )
        if problem is not None:
            raise DeckError(problem, self)


@dataclass
class Deck(SourceTracked):
    """The top-level presentation container.

    Define a ``main() -> Deck`` function in ``deck.py``; inkflow calls it at serve
    time.

    **Deck → Slide inheritance:**

    - ``transition``, ``font_size``, ``overlays`` — *override*: a slide value replaces
      the deck default; ``None`` on the slide inherits. If both are ``None``,
      the theme default is used.
    - ``style`` / ``extra_style`` — *additive*: ``Deck.style`` is emitted first,
      then ``Slide.extra_style``; the slide CSS wins on equal-specificity rules via
      cascade order.
    - ``theme``, ``mode``, ``embed_fonts``, ``title`` — deck-only; no per-slide
      override.

    ```python
    def main() -> Deck:
        return Deck(
            transition=transitions.Crossfade(),
            mode=ColorMode.DARK,
            slides=[...],
        )
    ```
    """

    slides: list[Slide] = field(default_factory=list)
    """The ordered slide list."""
    transition: Transition | None = None
    """Default transition for all slides. ``None`` defers to the theme's default."""
    overlays: Sequence[Overlay | Path | str] | None = None
    """Chrome composited on top of every slide, in paint order, each given as for
    ``Overlay``. ``None`` defers to the theme's overlays; ``[]`` means none."""
    theme: Theme = field(default_factory=Builtin)
    """The deck's theme. Defaults to the built-in Catppuccin theme. Subclass
    ``Theme`` (or ``Builtin``) and pass an instance to restyle the deck."""
    mode: ColorMode | None = None
    """Dark or light color mode. ``None`` defers to the theme's ``mode``."""
    style: Content = None
    """CSS injected into every slide. A ``Path`` is a file, relative to ``deck.py``;
    a string is the CSS itself."""
    font_size: int | None = None
    """Base font size for zone content, in px. ``None`` defers to the theme."""
    embed_fonts: bool = True
    """Auto-discover and embed the fonts used in slides. Set ``False`` to opt out."""
    title: str | None = None
    """Presentation title, used for the browser tab, static build page, and PDF
    metadata. ``None`` infers a title from the project directory name."""

    def __post_init__(self) -> None:
        problem = overlays_problem(self.overlays) or style_problem("style", self.style)
        if problem is not None:
            raise DeckError(problem, self)
        problem = overlays_problem(self.theme.overlays)
        if problem is not None:
            raise DeckError(f"theme {self.theme.name!r}: {problem}", self)

    @property
    def effective_mode(self) -> ColorMode:
        """Resolved color mode: the deck value, else the theme's default."""
        return self.mode if self.mode is not None else self.theme.mode

    @property
    def effective_font_size(self) -> int:
        """Resolved base font size: the deck value, else the theme's default."""
        return self.font_size if self.font_size is not None else self.theme.font_size

    @property
    def effective_transition(self) -> Transition:
        """Resolved default transition: the deck value, else the theme's default."""
        return self.transition if self.transition is not None else self.theme.transition

    @property
    def effective_overlays(self) -> Sequence[Overlay]:
        """Resolved default overlays: the deck value, else the theme's."""
        return as_overlays(
            self.overlays if self.overlays is not None else self.theme.overlays
        )
