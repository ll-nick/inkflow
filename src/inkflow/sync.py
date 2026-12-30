"""Preview-sync logic shared by ``svg sync``, ``parent set``, ``verify`` and ``init``.

Injecting ancestor layout layers, the overlays a file will actually get at runtime,
and a theme-colored preview ``<style>`` into a slide SVG makes editors (Inkscape)
render the composited background, the chrome on top, and semantic ``inkflow-fill-*``
classes with the right colors. The serve/build pipeline never needs these — it
resolves parent chains and overlays in memory — so this is purely an authoring aid
written to the file on disk.

The mapping is the hard part: ``sync`` works on files while overlays are declared on
slides, so one file can be backed by slides that disagree. ``resolve_overlay_preview``
holds that rule, and ``PreviewRule`` names which branch fired so the command can say so.
"""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from inkflow import colors, loaders
from inkflow.layout import (
    PreviewLayer,
    PreviewLayers,
    chain_layers,
    resolve_chain,
    resolve_parent_path,
    resolve_reference,
)
from inkflow.logging import logger
from inkflow.manifest import Deck, Slide
from inkflow.ns import INKFLOW_PREVIEW, INKFLOW_PREVIEW_OVERLAYS
from inkflow.pipeline import resolve_overlay_chains
from inkflow.references import (
    AssetKind,
    Overlay,
    as_overlays,
    from_attribute,
    reference_text,
)
from inkflow.slides import find_svg
from inkflow.svgio import SvgElement, parse_svg_file

if TYPE_CHECKING:
    from inkflow.themes import Theme


def build_preview_css(
    deck_obj: Deck | None, project_dir: Path | None, dark_mode: bool
) -> str:
    """Build the theme preview ``<style>`` block from a deck's resolved styles."""
    css = loaders.load_deck_styles(deck_obj, project_dir)
    tokens = colors.extract_tokens(css, dark_mode)
    return colors.build_preview_style(tokens)


class PreviewOverlaysError(ValueError):
    """``inkflow:preview-overlays`` in a file names an overlay that cannot be used."""


class PreviewRule(StrEnum):
    """Which rule decided the overlays a file previews. Reported by ``sync``."""

    ATTRIBUTE = "inkflow:preview-overlays"
    SLIDES = "slides agree"
    DECK = "deck default overlays"
    OVERLAY_FILE = "overlay file"
    NO_DECK = "no deck"


@dataclass(frozen=True)
class PreviewContext:
    """Everything needed to plan previews for one sync run, resolved once.

    ``slides_by_file`` and ``overlay_files`` are the inputs to the file → overlays
    rule, and cost a full deck walk, so they are built once per command rather than
    per target.
    """

    deck: Deck | None
    project_dir: Path | None
    theme: Theme | None
    preview_css: str = ""
    slides_by_file: dict[Path, list[Slide]] = field(default_factory=dict)
    overlay_files: frozenset[Path] = frozenset()


def slide_overlays(slide: Slide, deck_obj: Deck) -> Sequence[Overlay]:
    """The overlays one slide ends up with: its own, else the deck's."""
    if slide.overlays is not None:
        return as_overlays(slide.overlays)
    return deck_obj.effective_overlays


def _svg_files(slide: Slide, project_dir: Path, theme: Theme | None) -> list[Path]:
    """The slide's SVG and the layouts it is built on. Raises if one is missing."""
    base = find_svg(slide, project_dir, theme)
    return [base, *resolve_chain(base, project_dir, theme)]


def slides_by_file(
    deck_obj: Deck, project_dir: Path, theme: Theme | None
) -> dict[Path, list[Slide]]:
    """Map each SVG the deck reaches to the slides backed by it.

    A slide backs its own SVG and every layout in that file's ancestor chain,
    which is what makes a shared layout ambiguous: it is backed by every slide
    using it, and those slides may disagree about chrome.

    Slides whose files are missing back nothing: they must not keep a command from
    working on the other files, or from creating the missing one.
    """
    backing: dict[Path, list[Slide]] = {}
    for slide in deck_obj.slides:
        try:
            paths = _svg_files(slide, project_dir, theme)
        except (ValueError, OSError):
            continue
        for path in paths:
            backing.setdefault(path.resolve(), []).append(slide)
    return backing


def overlay_files(
    deck_obj: Deck | None, project_dir: Path | None, theme: Theme | None
) -> frozenset[Path]:
    """Every file that is an overlay rather than something overlays land on.

    The union of the ``overlays/`` directory and everything the deck references as
    an overlay. The directory half covers drafts not yet added to ``deck.py``, the
    reference half covers overlays parked outside the convention by a relative path.
    Without both, an overlay file would be previewed with the deck's own chrome
    stamped on top of the chrome being drawn.

    What is missing is left out, for the same reason as in `slides_by_file`.
    """
    files: set[Path] = set()
    if project_dir is not None:
        files.update(p.resolve() for p in (project_dir / "overlays").glob("*.svg"))
    if deck_obj is None or project_dir is None:
        return frozenset(files)

    for overlay in _declared_overlays(deck_obj):
        with contextlib.suppress(ValueError):
            path = resolve_reference(overlay, project_dir, project_dir, theme)
            files.add(path.resolve())
            ancestors = resolve_chain(path, project_dir, theme, AssetKind.OVERLAY)
            files.update(ancestor.resolve() for ancestor in ancestors)
    return frozenset(files)


def _declared_overlays(deck_obj: Deck) -> list[Overlay]:
    declared = [*deck_obj.effective_overlays]
    for slide in deck_obj.slides:
        declared += as_overlays(slide.overlays or [])
    return declared


def project_files(deck_obj: Deck, project_dir: Path, theme: Theme | None) -> list[Path]:
    """Every project-local SVG the deck uses: what a file command sweeps by default.

    Each slide's base SVG and its layout ancestors, then the project's overlay files
    (which no slide *is* backed by, yet still want a backdrop and preview styles).
    Built-in and theme layouts, and anything referenced by a path outside the
    project, are left out: they are not the project's to rewrite unless named.

    Raises if a file of a slide or an overlay is missing, so that a sweep never passes
    for complete.
    """
    _ = resolve_overlay_chains(_declared_overlays(deck_obj), project_dir, theme)
    slide_files = [
        path.resolve()
        for slide in deck_obj.slides
        for path in _svg_files(slide, project_dir, theme)
    ]
    overlays = overlay_files(deck_obj, project_dir, theme)
    found: dict[Path, None] = {}
    for resolved in [*slide_files, *sorted(overlays)]:
        if resolved.is_relative_to(project_dir):
            found[resolved] = None
    return list(found)


def build_context(
    deck_obj: Deck | None,
    project_dir: Path | None,
    theme: Theme | None,
    dark_mode: bool,
) -> PreviewContext:
    """Resolve the per-run data every target's preview plan is derived from."""
    backing: dict[Path, list[Slide]] = {}
    if deck_obj is not None and project_dir is not None:
        backing = slides_by_file(deck_obj, project_dir, theme)
    return PreviewContext(
        deck=deck_obj,
        project_dir=project_dir,
        theme=theme,
        preview_css=build_preview_css(deck_obj, project_dir, dark_mode),
        slides_by_file=backing,
        overlay_files=overlay_files(deck_obj, project_dir, theme),
    )


def is_overlay_file(path: Path, ctx: PreviewContext) -> bool:
    """True when ``path`` is chrome itself rather than something chrome lands on."""
    return path.parent.name == AssetKind.OVERLAY or path.resolve() in ctx.overlay_files


def _overlay_layers(
    overlays: Sequence[Overlay],
    base_dir: Path,
    ctx: PreviewContext,
    attribute: Sequence[str] | None = None,
) -> list[list[PreviewLayer]]:
    """Resolve overlays to layer lists, each ``[*ancestors, overlay]``.

    ``attribute`` holds the overlays as the file itself names them, if it does.
    """
    if not overlays:
        return []
    chains = resolve_overlay_chains(overlays, ctx.project_dir, ctx.theme, base_dir)
    refs = attribute or [reference_text(overlay) for overlay in overlays]
    return [
        [*chain_layers(chain[-1], chain[:-1]), PreviewLayer(chain[-1], ref)]
        for ref, chain in zip(refs, chains, strict=True)
    ]


def _attribute_overlays(root: SvgElement) -> list[str] | None:
    """Rule 1: the ``inkflow:preview-overlays`` attribute, or None when absent."""
    declared = root.get(INKFLOW_PREVIEW_OVERLAYS)
    return declared.split() if declared is not None else None


def _unanimous_overlays(
    slides: list[Slide], deck_obj: Deck, ctx: PreviewContext
) -> Sequence[Overlay] | None:
    """Rule 2: what every slide backed by this file agrees on, else None."""
    if not slides or ctx.project_dir is None:
        return None
    # Compare the resolved chains, not the src strings, so "footer" and
    # "local:footer" naming the same file count as agreement.
    resolved = [
        tuple(
            tuple(chain)
            for chain in resolve_overlay_chains(
                slide_overlays(slide, deck_obj), ctx.project_dir, ctx.theme
            )
        )
        for slide in slides
    ]
    if any(entry != resolved[0] for entry in resolved):
        return None
    return slide_overlays(slides[0], deck_obj)


def resolve_overlay_preview(
    path: Path, ctx: PreviewContext, root: SvgElement | None = None
) -> tuple[list[list[PreviewLayer]], PreviewRule]:
    """Decide which overlays ``path`` previews, and which rule decided it.

    Rule order is attribute, unanimous slides, deck default. Falling back to the
    deck biases toward *showing* chrome: the question being answered in Inkscape is
    how much room to leave, and a preview showing chrome a slide will not have makes
    you leave extra room, while the opposite causes overlap.
    """
    declared = _attribute_overlays(root if root is not None else parse_svg_file(path))
    if declared is not None:
        try:
            overlays = [from_attribute(text, Overlay) for text in declared]
            layers = _overlay_layers(overlays, path.parent, ctx, declared)
        except ValueError as exc:
            raise PreviewOverlaysError(
                f"{PreviewRule.ATTRIBUTE} in {path.name}: {exc}"
            ) from exc
        return layers, PreviewRule.ATTRIBUTE
    if ctx.deck is None or ctx.project_dir is None:
        return [], PreviewRule.NO_DECK
    if is_overlay_file(path, ctx):
        return [], PreviewRule.OVERLAY_FILE

    slides = ctx.slides_by_file.get(path.resolve(), [])
    agreed = _unanimous_overlays(slides, ctx.deck, ctx)
    if agreed is not None:
        return _overlay_layers(agreed, ctx.project_dir, ctx), PreviewRule.SLIDES
    return (
        _overlay_layers(ctx.deck.effective_overlays, ctx.project_dir, ctx),
        PreviewRule.DECK,
    )


def _backdrop_layers(
    path: Path, ctx: PreviewContext, root: SvgElement
) -> list[PreviewLayer]:
    """What ``inkflow:preview`` names, drawn behind an overlay file being authored.

    Purely a reference so the overlay is not drawn on a checkerboard. Naming a
    backdrop is a preview choice, not a claim about where the overlay lands, so a
    mismatch with the layouts it actually covers is not a contradiction.

    There is deliberately no default. Any guess is one an overlay cannot make for
    itself: a deck of raw SVGs is built on no layout at all, so falling back to the
    theme's ``base`` would preview chrome against a canvas of the wrong size in a
    background colour the deck never paints.
    """
    ref = root.get(INKFLOW_PREVIEW)
    if not ref:
        return []
    try:
        backdrop = resolve_parent_path(
            ref, path.parent, ctx.project_dir, ctx.theme, AssetKind.LAYOUT
        )
    except ValueError as exc:
        logger.warning(f"{path.name}: inkflow:preview backdrop not found ({exc})")
        return []
    chain = resolve_chain(backdrop, ctx.project_dir, ctx.theme)
    return [*chain_layers(backdrop, chain), PreviewLayer(backdrop, ref)]


class PreviewPlan(NamedTuple):
    """What to inject into one file, and enough of the why to report it."""

    layers: PreviewLayers
    rule: PreviewRule
    is_overlay: bool
    backdrop: PreviewLayer | None

    @property
    def is_bare(self) -> bool:
        """True when only the preview style block would be written."""
        return not self.layers.behind and not self.layers.overlays


def plan_preview(
    path: Path, ctx: PreviewContext, root: SvgElement | None = None
) -> PreviewPlan:
    """Resolve everything to inject into one file, and the overlay rule that fired.

    The single answer to "what does this file preview", shared by the ``sync``
    write path, ``sync --check``, ``verify`` and the ops that edit a file's
    attributes, so none of them can disagree about whether a file is up to date.
    ``root`` is the file's content when it differs from disk (an edit not yet
    written); its attributes then decide the plan.
    """
    if root is None:
        root = parse_svg_file(path)
    is_overlay = is_overlay_file(path, ctx)
    kind = AssetKind.OVERLAY if is_overlay else AssetKind.LAYOUT
    chain = resolve_chain(path, ctx.project_dir, ctx.theme, kind, root=root)
    behind = chain_layers(path, chain, root=root)
    backdrop_layers = _backdrop_layers(path, ctx, root) if is_overlay else []
    behind = [*backdrop_layers, *behind]

    overlays, rule = resolve_overlay_preview(path, ctx, root)
    return PreviewPlan(
        layers=PreviewLayers(behind, overlays, ctx.preview_css),
        rule=rule,
        is_overlay=is_overlay,
        backdrop=backdrop_layers[-1] if backdrop_layers else None,
    )
