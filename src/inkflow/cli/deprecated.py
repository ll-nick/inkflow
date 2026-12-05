"""Commands kept only to point old callers at their replacements.

Everything here goes in `REMOVE_IN`: delete this module, its entry in the
submodule list in ``cli/__init__.py``, and its tests. A test fails once the
package version reaches it.
"""

from __future__ import annotations

from pathlib import Path
from typing import final

import click

from inkflow.cli._common import main
from inkflow.logging import logger

__all__ = ["REMOVE_IN", "RENAMED_COMMANDS"]

REMOVE_IN = (0, 11, 0)

RENAMED_COMMANDS = {
    "add": "svg new",
    "colorize": "svg colorize",
    "label2id": "svg label2id",
    "layouts": "layout list",
    "palette": "theme palette",
    "sync": "svg sync",
}
"""Removed top-level commands and the command that replaced each."""


@final
class _RenamedCommandError(click.ClickException):
    """Exits like click's own unknown command, without this stub's usage line."""

    exit_code = 2


def _renamed(old: str, new: str) -> click.Command:
    def callback() -> None:
        raise _RenamedCommandError(
            f"No such command {old!r}: it is now 'inkflow {new}'."
        )

    # Swallows any arguments and --help, so every old invocation gets the message.
    return click.Command(
        old,
        callback=callback,
        hidden=True,
        add_help_option=False,
        context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
    )


for _old, _new in RENAMED_COMMANDS.items():
    main.add_command(_renamed(_old, _new))


def _svg_command(ctx: click.Context, verb: str) -> click.Command:
    group = main.get_command(ctx, "svg")
    command = group.get_command(ctx, verb) if isinstance(group, click.Group) else None
    if command is None:
        raise RuntimeError(f"inkflow svg {verb} is not registered")
    return command


@main.command("clean", hidden=True)
@click.argument("files", nargs=-1, required=True, type=click.Path(path_type=Path))
@click.option("--stdout", "to_stdout", is_flag=True)
@click.pass_context
def clean(ctx: click.Context, files: tuple[Path, ...], to_stdout: bool) -> None:
    """The name older setup-git runs wrote into each clone's hook and git config.

    .git/config is not versioned, so a clone keeps calling this until its owner
    re-runs setup-git; without it, `git diff` and every SVG commit would fail.
    """
    if to_stdout:
        # The diff driver: a warning here would land in every diff's pager.
        for file in files:
            ctx.invoke(_svg_command(ctx, "cleaned"), file=file)
        return
    logger.warning(
        "inkflow clean is deprecated: run `inkflow setup-git` to update "
        + "this clone's git hooks"
    )
    ctx.invoke(_svg_command(ctx, "clean"), files=files)
