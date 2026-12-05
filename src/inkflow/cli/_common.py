from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import click
from rich.console import Console
from typing_extensions import override

from inkflow import logging as inkflow_logging
from inkflow import sync
from inkflow.manifest import Deck
from inkflow.server import load_deck
from inkflow.themes import Theme

_level_choice = click.Choice(inkflow_logging.LEVEL_NAMES)

# What a command exists to produce (a read op's rendering), tables included, so it
# can be piped and redirected; status lines and diagnostics use the stderr console.
output_console = Console()

RENAMED_COMMANDS = {
    "add": "svg new",
    "colorize": "svg colorize",
    "label2id": "svg label2id",
    "layouts": "layout list",
    "palette": "theme palette",
    "sync": "svg sync",
}
"""Removed top-level commands and the command that replaced each."""


class _InkflowGroup(click.Group):
    """Names a removed command's replacement, where click would guess a near match."""

    @override
    def resolve_command(
        self, ctx: click.Context, args: list[str]
    ) -> tuple[str | None, click.Command | None, list[str]]:
        try:
            return super().resolve_command(ctx, args)
        except click.exceptions.NoSuchCommand as error:
            replacement = RENAMED_COMMANDS.get(error.command_name)
            if replacement is None:
                raise
            message = (
                f"No such command {error.command_name!r}: "
                + f"it is now 'inkflow {replacement}'."
            )
            raise click.exceptions.NoSuchCommand(
                error.command_name, message, ctx=ctx
            ) from None


@click.group(cls=_InkflowGroup)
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

    deck: Deck
    dir: Path

    @classmethod
    def load(cls, deck_path: Path) -> Project:
        resolved = resolve_deck_path(deck_path)
        return cls(load_deck(resolved), resolved.parent)

    @property
    def theme(self) -> Theme:
        return self.deck.theme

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
