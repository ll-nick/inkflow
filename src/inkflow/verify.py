from __future__ import annotations

import contextlib
import re
from pathlib import Path
from typing import TYPE_CHECKING

from inkflow.animations import Animation, Frame, PlayVideo
from inkflow.assets import AssetRoots, AssetSource
from inkflow.clean import clean_inkscape_tree
from inkflow.enums import FrameTarget
from inkflow.layout import (
    SLIDE_NUMBER_ZONE_IDS,
    are_preview_layers_current,
    resolve_chain,
    resolve_default_zone,
)
from inkflow.loaders import load_style
from inkflow.manifest import Content, Deck, Media, Slide, Video
from inkflow.pipeline import resolve_overlay_chains
from inkflow.provenance import written_at
from inkflow.references import as_overlays, media_source, reference_text
from inkflow.slides import (
    NOTES_FOLDER,
    SLIDES_FOLDER,
    SlideFileError,
    find_md,
    find_notes,
    find_svg,
    load_md,
    uses_layout,
)
from inkflow.svg import (
    compose_overlays,
    compose_with_ancestors,
    duplicate_zone_ids,
    is_full_canvas_fill,
)
from inkflow.svgio import SvgElement
from inkflow.sync import (
    PreviewContext,
    PreviewOverlaysError,
    plan_preview,
    slide_overlays,
)
from inkflow.zones import build_slide_content, marker_problems, parse_markdown_zones

if TYPE_CHECKING:
    from inkflow.themes import Theme

Issue = tuple[str, str]  # (level, message) — level is "error" or "warn"


def composed_svg_ids(
    src: Path, project_dir: Path | None, theme: Theme | None
) -> set[str]:
    """Return all element IDs from an SVG after compositing its ancestor chain."""
    root = clean_inkscape_tree(src)
    chain = resolve_chain(src, project_dir, theme)
    if chain:
        root = compose_with_ancestors(
            root, [clean_inkscape_tree(path) for path in chain]
        )
    ids: set[str] = set()
    for el in root.iter():
        eid = el.get("id")
        if eid:
            ids.add(eid)
    return ids


def check_style(field: str, css: Content, project_dir: Path) -> list[Issue]:
    try:
        _ = load_style(field, css, project_dir)
    except ValueError as exc:
        return [("error", str(exc))]
    return []


def check_deck_overlays(deck: Deck, project_dir: Path) -> list[Issue]:
    """Only warnings, because the slides that show a missing overlay report an error."""
    try:
        _ = resolve_overlay_chains(deck.effective_overlays, project_dir, deck.theme)
    except ValueError as exc:
        return [("warn", f"overlays of the deck: {exc}")]
    return []


def _check_files(slide: Slide, project_dir: Path) -> list[Issue]:
    issues = check_style("extra_style", slide.extra_style, project_dir)
    for find in (find_md, find_notes):
        try:
            path = find(slide, project_dir)
        except SlideFileError as exc:
            issues.append(("error", str(exc)))
            continue
        try:
            _ = path.read_text(encoding="utf-8") if path is not None else None
        except (OSError, UnicodeError) as exc:
            issues.append(("error", f"cannot read {path}: {exc}"))
    return issues


def _check_media(slide: Slide, project_dir: Path) -> list[Issue]:
    issues: list[Issue] = []
    for _key, content in slide.zones.items():
        if isinstance(content, Media):
            refs = [content.src, content.alt_src]
            if isinstance(content, Video):
                refs.append(content.poster)
            for ref in refs:
                source = media_source(ref) if ref is not None else None
                if isinstance(source, Path) and not (project_dir / source).is_file():
                    issues.append(("error", f"media not found: {source.as_posix()}"))
    return issues


def _check_zones(slide: Slide, project_dir: Path, zone_ids: set[str]) -> list[Issue]:
    issues: list[Issue] = []
    for zone_key in slide.zones:
        zone_full = f"zone-{zone_key}"
        if zone_full not in zone_ids:
            issues.append(("error", f"zone #{zone_full} not found in layout"))
    try:
        md = load_md(slide, project_dir)
    except (OSError, ValueError):
        md = None
    if md is not None:
        parsed = parse_markdown_zones(md.text)
        issues += [("warn", problem) for problem in marker_problems(parsed)]
        for zone_name in parsed.zones:
            if zone_name == "notes":
                continue
            zone_full = f"zone-{zone_name}"
            if zone_full not in zone_ids:
                if zone_name in parsed.auto_zones:
                    continue
                issues.append(
                    ("error", f"zone #{zone_full} (from markdown) not in layout")
                )
    return issues


def _check_animations(
    slide: Slide, all_ids: set[str], project_dir: Path
) -> list[Issue]:
    issues: list[Issue] = []
    for cue in slide.animations:
        at = written_at(cue, project_dir)
        if isinstance(cue, PlayVideo):
            zone_id = f"zone-{cue.element}"
            if zone_id not in all_ids:
                issues.append(
                    ("error", f"PlayVideo target #{zone_id} not found in SVG{at}")
                )
            target = slide.zones.get(cue.element)
            if isinstance(target, Video) and target.autoplay:
                msg = (
                    f"video in zone {cue.element}: "
                    + f"autoplay overridden by PlayVideo cue{at}"
                )
                issues.append(("warn", msg))
        elif isinstance(cue, Frame):
            if cue.element != FrameTarget.FULL_SLIDE and cue.element not in all_ids:
                issues.append(
                    ("error", f"frame target #{cue.element} not found in SVG{at}")
                )
        elif isinstance(cue, Animation) and cue.element not in all_ids:
            issues.append(
                ("error", f"animation element #{cue.element} not found in SVG{at}")
            )
    return issues


def _check_default_zone(
    slide: Slide,
    project_dir: Path,
    zone_ids: set[str],
    default_zone: str,
) -> list[Issue]:
    try:
        md = load_md(slide, project_dir)
    except (OSError, ValueError):
        return []
    if md is None:
        return []
    # verify only reads the zone structure, so the asset sources are the plain
    # project-rooted ones: nothing it returns depends on how a reference resolves.
    source = AssetSource.for_deck(AssetRoots(project_dir))
    try:
        build_slide_content(
            parse_markdown_zones(md.text),
            slide.zones,
            source,
            source,
            available_zones=zone_ids,
            default_zone=default_zone,
        )
    except ValueError as exc:
        return [("error", str(exc))]
    return []


def _check_overlays(overlay_chains: list[list[Path]]) -> list[Issue]:
    """Flag overlays that would blank the deck, and report their composition.

    The failure this catches is an overlay whose `inkflow:parent` points at a
    layout instead of another overlay: layouts paint a full-bleed background, and
    on top of a slide that hides everything. The symptom (a blank deck) is two
    files removed from the cause, so name the file.
    """
    issues: list[Issue] = []
    for chain in overlay_chains:
        for path in chain:
            if is_full_canvas_fill(clean_inkscape_tree(path)):
                issues.append(
                    (
                        "error",
                        f"overlay {path.name} paints an opaque full-canvas rect, "
                        + "which would hide the slide beneath it — overlays inherit "
                        + "from overlays, not from layouts",
                    )
                )
    return issues


def _check_sync(src: Path, preview: PreviewContext) -> list[Issue]:
    """Staleness through the same plan ``sync`` writes, so the two agree.

    Deriving the expected layers here instead would disagree the moment a file is
    backed by slides that want different chrome, reporting a correctly synced file
    as stale forever.
    """
    # Only files `inkflow svg sync` would actually write: a slide built straight on a
    # built-in or theme layout resolves outside the project, and nothing may edit
    # those, so reporting them as stale would be advice no one can follow.
    if preview.project_dir is None or not src.is_relative_to(preview.project_dir):
        return []
    try:
        plan = plan_preview(src, preview)
    except PreviewOverlaysError as exc:
        return [("warn", str(exc))]
    except ValueError:
        # This slide's own overlays are fine, so the problem is one of the deck or of
        # another slide with this file, and is reported there.
        return []
    if not are_preview_layers_current(src, plan.layers):
        return [("warn", "preview layers stale — run inkflow svg sync")]
    return []


def _check_layout_content(
    slide: Slide, project_dir: Path, layout_zones: set[str]
) -> list[Issue]:
    """A layout that stays empty is usually a misnamed Markdown file."""
    if slide.svg is None or not uses_layout(slide):
        return []
    if slide.md is not None or slide.zones:
        return []
    if not layout_zones - SLIDE_NUMBER_ZONE_IDS:
        return []
    if find_md(slide, project_dir) is not None:
        return []
    message = (
        f"layout {reference_text(slide.svg)!r} gets no content: "
        + f"no zones are set and there is no {SLIDES_FOLDER}/{slide.name}.md"
    )
    return [("warn", message)]


def unused_files(deck: Deck, project_dir: Path) -> dict[str, list[str]]:
    """The names of the files in ``slides/`` and ``notes/`` that no slide uses.

    A file whose name is mentioned in the deck or in a file that a slide uses counts as
    used, because it can be an image there.
    """
    used: set[Path] = set()
    for slide in deck.slides:
        used |= _files_of(slide, deck, project_dir)
    texts = [repr(slide) for slide in deck.slides]
    texts += [
        path.read_text(encoding="utf-8", errors="replace")
        for path in used
        if path.is_relative_to(project_dir)
    ]
    unused: dict[str, list[str]] = {}
    for folder, extensions in (
        (SLIDES_FOLDER, (".svg", ".md")),
        (NOTES_FOLDER, (".md",)),
    ):
        for path in sorted((project_dir / folder).glob("*")):
            if path.suffix not in extensions or path.resolve() in used:
                continue
            mention = re.compile(rf"(?<![\w.-]){re.escape(path.name)}")
            # The regex alone takes seconds on SVGs with embedded images.
            if not any(path.name in text and mention.search(text) for text in texts):
                unused.setdefault(folder, []).append(path.name)
    return unused


def _files_of(slide: Slide, deck: Deck, project_dir: Path) -> set[Path]:
    """The files that make up the slide, without those that are missing."""
    files: set[Path] = set()
    for find in (find_md, find_notes):
        with contextlib.suppress(ValueError):
            file = find(slide, project_dir)
            if file is not None:
                files.add(file.resolve())
    with contextlib.suppress(ValueError, OSError):
        svg = find_svg(slide, project_dir, deck.theme)
        files.add(svg.resolve())
        chain = resolve_chain(svg, project_dir, deck.theme)
        files.update(path.resolve() for path in chain)
    with contextlib.suppress(ValueError, OSError):
        chains = resolve_overlay_chains(
            slide_overlays(slide, deck), project_dir, deck.theme
        )
        files.update(path.resolve() for chain in chains for path in chain)
    return files


def _ids(root: SvgElement) -> set[str]:
    return {eid for el in root.iter() if (eid := el.get("id")) is not None}


def verify_slide(
    slide: Slide,
    project_dir: Path,
    theme: Theme | None,
    preview: PreviewContext,
) -> list[Issue]:
    """Return all (level, message) issues for one slide. Empty list means clean.

    ``preview`` carries the deck (whose overlays the slide may override) and the
    preview styles the sync check compares against. Overlays are composed into the
    tree before the id checks run, since a zone or animation target may legitimately
    live in the chrome.
    """
    try:
        src = find_svg(slide, project_dir, theme)
    except ValueError as exc:
        return [("error", str(exc))]

    issues = _check_files(slide, project_dir)

    overlays = (
        slide_overlays(slide, preview.deck)
        if preview.deck is not None
        else as_overlays(slide.overlays or [])
    )
    try:
        root = clean_inkscape_tree(src)
        chain = resolve_chain(src, project_dir, theme)
        if chain:
            root = compose_with_ancestors(
                root, [clean_inkscape_tree(path) for path in chain]
            )
        own_zones = {eid for eid in _ids(root) if eid.startswith("zone-")}
        overlay_chains = resolve_overlay_chains(overlays, project_dir, theme)
        root = compose_overlays(
            root,
            [[clean_inkscape_tree(path) for path in chain] for chain in overlay_chains],
        )
    except (ValueError, OSError) as exc:
        return [*issues, ("error", f"could not compose SVG: {exc}")]
    except Exception as exc:
        return [*issues, ("error", f"could not parse SVG: {exc}")]

    all_ids = _ids(root)
    zone_ids = {eid for eid in all_ids if eid.startswith("zone-")}
    default_zone = resolve_default_zone(root, zone_ids)

    issues += _check_media(slide, project_dir)
    issues += _check_zones(slide, project_dir, zone_ids)
    issues += _check_animations(slide, all_ids, project_dir)
    issues += _check_default_zone(slide, project_dir, zone_ids, default_zone)
    issues += _check_layout_content(slide, project_dir, own_zones)
    issues += _check_overlays(overlay_chains)
    issues += [
        (
            "warn",
            f"{zone_id} is declared more than once — "
            + "zone ids must be unique across a slide and its overlays",
        )
        for zone_id in duplicate_zone_ids(root)
    ]
    issues += _check_sync(src, preview)
    return issues
