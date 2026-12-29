from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import click
from rich.console import Console

from inkflow import logging as inkflow_logging
from inkflow import sync
from inkflow.deck_writer import DeckModule
from inkflow.manifest import Deck
from inkflow.ops import OpContext
from inkflow.provenance import DeckError
from inkflow.themes import Theme

_level_choice = click.Choice(inkflow_logging.LEVEL_NAMES)

# What a command exists to produce (a read op's rendering), tables included, so it
# can be piped and redirected; status lines and diagnostics use the stderr console.
output_console = Console()


@click.group()
@click.version_option()
@click.option(
    "--log-level",
    type=_level_choice,
    default=None,
    help="Baseline level for every sink (console, file, browser).",
)
@click.option(
    "--log-level-console",
    type=_level_choice,
    default=None,
    help="Console/TUI level [default: warning]. Overrides --log-level.",
)
@click.option(
    "--log-level-file",
    type=_level_choice,
    default=None,
    help="File level [default: off]. Overrides --log-level.",
)
@click.option(
    "--log-level-browser",
    type=_level_choice,
    default=None,
    help="Presenter banner level [default: warning]. Overrides --log-level.",
)
@click.option(
    "--log-file",
    type=click.Path(dir_okay=False),
    default=None,
    metavar="PATH",
    help="File-sink destination (default: per-user log dir). Does not enable the sink.",
)
@click.pass_context
def main(
    ctx: click.Context,
    log_level: str | None,
    log_level_console: str | None,
    log_level_file: str | None,
    log_level_browser: str | None,
    log_file: str | None,
) -> None:
    """Beautiful slides from SVG. Your editor, your style."""
    # `serve` owns the terminal with a Rich Live display, so it surfaces records
    # itself (collected per rebuild, shown in the TUI and browser); every other
    # command renders through the shared stderr console. Each sink resolves its own
    # level (flags + INKFLOW_LOG_LEVEL* env, per-sink beating the --log-level baseline).
    levels = inkflow_logging.resolve_levels(
        log_level=log_level,
        console=log_level_console,
        file=log_level_file,
        browser=log_level_browser,
        log_file=log_file,
    )
    inkflow_logging.configure(levels, attach_console=ctx.invoked_subcommand != "serve")
    # `serve` reads the resolved levels back to filter its per-rebuild log collection
    # for the TUI and browser sinks.
    ctx.obj = levels


def resolve_deck_path(deck_path: Path) -> Path:
    resolved = deck_path.resolve()
    if not resolved.exists():
        raise click.ClickException(f"deck not found: {resolved}")
    return resolved


@dataclass(frozen=True)
class Project:
    """A loaded deck together with the directory paths resolve against."""

    module: DeckModule

    @property
    def deck(self) -> Deck:
        return self.module.deck

    @property
    def deck_file(self) -> Path:
        return self.module.path

    @property
    def dir(self) -> Path:
        return self.deck_file.parent

    @classmethod
    def load(cls, deck_path: Path) -> Project:
        resolved = resolve_deck_path(deck_path)
        try:
            return cls(DeckModule.load(resolved))
        except DeckError as exc:
            raise click.ClickException(str(exc)) from exc

    @property
    def theme(self) -> Theme:
        return self.deck.theme

    @property
    def op_context(self) -> OpContext:
        return OpContext(self.deck, self.dir, self.module)

    def preview_context(self, dark_mode: bool) -> sync.PreviewContext:
        """The per-run data every preview plan for this project derives from."""
        try:
            return sync.build_context(self.deck, self.dir, self.theme, dark_mode)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc


deck_option = click.option(
    "-d",
    "--deck",
    "deck_path",
    default="deck.py",
    type=click.Path(path_type=Path),
    help="Path to deck.py (default: deck.py in cwd)",
)

no_deck_option = click.option(
    "--no-deck",
    "no_deck",
    is_flag=True,
    help=(
        "Operate without a deck.py (for theme authoring). "
        "Only builtin: and relative-path parents are allowed."
    ),
)
