from __future__ import annotations

import sys
from pathlib import Path

import click
from rich.markup import escape

from inkflow import edits
from inkflow.cli._common import Project, deck_option, main
from inkflow.enums import ColorMode
from inkflow.logging import console
from inkflow.manifest import Slide
from inkflow.provenance import written_at
from inkflow.slides import find_svg, name_errors
from inkflow.themes import Theme
from inkflow.verify import (
    check_deck_overlays,
    check_style,
    unused_files,
    verify_slide,
)


@main.command("verify")
@click.argument("files", nargs=-1, type=click.Path(path_type=Path))
@deck_option
@click.option("--all", "include_hidden", is_flag=True, help="Include hidden slides.")
@click.option(
    "--strict", is_flag=True, help="Treat warnings as errors (exit 1 if any warn)."
)
def verify_cmd(
    files: tuple[Path, ...],
    deck_path: Path,
    include_hidden: bool,
    strict: bool,
) -> None:
    """Check slides for authoring errors before presenting or building.

    Runs per-slide checks and prints an `ok` / `error` / `warn` line for each,
    labelled with where the slide is written in deck.py.
    Errors: the SVG, `.md`, notes file, CSS file, overlay or `Media.src` is missing;
    a zone id (from `zones` keys or `::zone::` markers) or an animation element id is
    absent from the composed SVG; two slides have the same name;
    an entry of `EDITS` names a slide that is missing or not unique, unless `EDITS`
    removes it anyway; an
    overlay paints an opaque full-canvas rect, which would hide the slide. Warnings:
    animation steps are not contiguous from 1, a zone id is declared twice after
    composition, a layout gets no content, `Deck(overlays=...)` or
    `inkflow:preview-overlays` names a missing overlay, or layout layers are stale (run
    `inkflow svg sync`).

    Files in `slides/` and `notes/` that no slide uses are listed as well, unless
    FILES are given. They never fail the command, not even with `--strict`.

    Exits 1 on any error, or on any warning when `--strict` is set. Hidden slides
    (`visible=False`) are skipped unless `--all` is passed, except for names and
    `EDITS`. Those, and the CSS file and overlays of the deck itself, are always
    checked.
    """

    project = Project.load(deck_path)
    deck_obj = project.deck
    project_dir = project.dir
    theme = project.theme
    slides = (
        deck_obj.slides if include_hidden else [s for s in deck_obj.slides if s.visible]
    )
    if files:
        resolved_files = {Path(f).resolve() for f in files}
        slides = [
            s for s in slides if _is_built_on(s, resolved_files, project_dir, theme)
        ]

    # effective_mode, not mode: a deck that defers to its theme has mode=None, which
    # would silently build the light preview here and disagree with the dark one
    # `inkflow svg sync` wrote, reporting every slide as stale.
    preview = project.preview_context(deck_obj.effective_mode == ColorMode.DARK)

    style_issues = check_style("style", deck_obj.style, project_dir)
    overlay_issues = check_deck_overlays(deck_obj, project_dir)
    has_error = bool(style_issues)
    has_warn = bool(overlay_issues)
    if style_issues or overlay_issues:
        _print_slide_issues(deck_path.name, [*style_issues, *overlay_issues])
    # Checked on the whole deck, because a shared name stops the build even when its
    # slide is hidden or not among FILES.
    for message in name_errors(deck_obj, project_dir).values():
        has_error = True
        _print_slide_issues(deck_path.name, [("error", message)])
    for edit in edits.skipped(deck_obj):
        if not edit.moot:
            has_error = True
            _print_slide_issues(deck_path.name, [("error", edit.message)])
    for slide in slides:
        issues = verify_slide(slide, project_dir, theme, preview)
        for level, _ in issues:
            if level == "error":
                has_error = True
            else:
                has_warn = True
        _print_slide_issues(slide.name + written_at(slide, project_dir), issues)
    if not files:
        for folder, names in unused_files(deck_obj, project_dir).items():
            # Not in `has_warn`: another deck can use them, or they are drafts.
            message = f"no slide uses {', '.join(names)}"
            _print_slide_issues(f"{folder}/", [("warn", message)])

    if has_error or (strict and has_warn):
        sys.exit(1)


def _is_built_on(
    slide: Slide, files: set[Path], project_dir: Path, theme: Theme
) -> bool:
    try:
        # FILES are resolved too, so a symlink is found by either name.
        return find_svg(slide, project_dir, theme).resolve() in files
    except ValueError:
        return False


def _print_slide_issues(label: str, issues: list[tuple[str, str]]) -> None:
    if not issues:
        console.print(f"[bold green]ok   [/bold green]  [dim]{escape(label)}[/dim]")
        return
    first = True
    for level, msg in issues:
        if level == "error":
            badge = "[bold red]error[/bold red]"
            msg_markup = f"[red]{escape(msg)}[/red]"
        else:
            badge = "[bold yellow]warn [/bold yellow]"
            msg_markup = f"[yellow]{escape(msg)}[/yellow]"
        prefix = escape(label) if first else " " * len(label)
        console.print(f"{badge}  {prefix}  {msg_markup}")
        first = False
