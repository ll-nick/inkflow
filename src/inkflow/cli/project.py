from __future__ import annotations

import os
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import click

from inkflow import git_setup, init
from inkflow.cli._common import Project, main
from inkflow.logging import console, logger, report
from inkflow.ops import OpContext, svg


def _sync_layout_previews(target: Path) -> None:
    """Inject layout layers + theme preview colors into the scaffolded SVGs.

    Done live, against the resolved deck (so a custom ``--theme`` picks the right
    ``base`` and colors), which keeps the packaged templates lean. Best-effort: the
    injected layers are only an editor aid, so a failure warns and moves on.
    """
    try:
        project = Project.load(target / "deck.py")
        context = OpContext(project.deck, project.dir)
        # Named rather than swept: a sweep skips parentless slides, and the
        # starter title slide is one that still wants the preview colors.
        files = tuple(context.target_files(()))
        svg.sync(svg.SvgSyncRequest(files), context).apply()
    except Exception as exc:
        logger.warning(f"could not inject layout previews: {exc}")
        return
    report("Synced", "layout previews for editing")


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
def clean_compat(ctx: click.Context, files: tuple[Path, ...], to_stdout: bool) -> None:
    """The name older setup-git runs wrote into each clone's hook and git config.

    .git/config is not versioned, so a clone keeps calling this until its owner
    re-runs setup-git; removing it would break `git diff` and every SVG commit.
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


@main.command("init")
@click.argument("directory", default=".", type=click.Path(path_type=Path))
@click.option(
    "--no-git",
    "no_git",
    is_flag=True,
    help="Skip git hook setup even when inside a git repository.",
)
@click.option(
    "--force",
    "force",
    is_flag=True,
    help="Scaffold even into a non-empty directory.",
)
def init_cmd(directory: Path, no_git: bool, force: bool) -> None:
    """Scaffold a new presentation project in DIRECTORY (default: current).

    Writes a starter `deck.py`, slides, and a `pyproject.toml` declaring inkflow.
    For a new project (not already inside a git repository) it also runs `git init`,
    writes a `.gitignore`, and configures the SVG git hooks. Inside an existing
    repository it leaves git alone and points you at `setup-git`. Skip all git steps
    with `--no-git`.

    Refuses to scaffold into a non-empty directory (dotfiles like `.git` are ignored)
    unless `--force` is given.
    """
    target = directory.resolve()
    if (target / "deck.py").exists():
        raise click.ClickException(f"deck.py already exists: {target / 'deck.py'}")
    if target.exists() and not force:
        clutter = [p for p in target.iterdir() if not p.name.startswith(".")]
        if clutter:
            raise click.ClickException(
                f"directory {target} is not empty — run in a new directory "
                + "(inkflow init my-talk) or pass --force"
            )
    init.scaffold(target)
    report("Created", "slides/ (title.svg, diagram.svg, guide.md, diagram.md)")
    report("Created", "notes/ (title.md, guide.md, diagram.md)")
    report("Created", "deck.py")
    report("Created", "pyproject.toml")
    _sync_layout_previews(target)
    if not no_git:
        git_setup.init_project_git(target, verbose=False)
    rel = str(directory) if str(directory) not in (".", "./") else None
    suffix = f"cd {rel} && inkflow serve" if rel else "inkflow serve"
    console.print(f"\nrun:  {suffix}", markup=False)


@main.command("completion")
@click.argument("shell", type=click.Choice(["bash", "zsh", "fish", "carapace"]))
def completion_cmd(shell: str) -> None:
    """Print shell completion script for SHELL.

    Add to your shell config:

    - bash: `eval "$(inkflow completion bash)"`
    - zsh: `eval "$(inkflow completion zsh)"`
    - fish: `inkflow completion fish | source`
    - carapace: `inkflow completion carapace > ~/.config/carapace/specs/inkflow.yaml`
    """
    if shell == "carapace":
        spec = files("inkflow").joinpath("completions/inkflow.yaml")
        click.echo(spec.read_text(encoding="utf-8"), nl=False)
        return

    env = {**os.environ, "_INKFLOW_COMPLETE": f"{shell}_source"}
    result = subprocess.run([sys.argv[0]], env=env, capture_output=True, text=True)
    click.echo(result.stdout, nl=False)


@main.command("setup-git")
def setup_git() -> None:
    """Configure git hooks and the SVG diff driver for the current repository.

    Run once per clone. Installs a pre-commit hook that strips Inkscape editor
    metadata from staged SVGs, and registers a diff driver so `git diff` and
    GitHub show only visual changes for SVGs. Both git-config entries are local to
    the clone (never committed).
    """
    try:
        root = git_setup.git_root()
        git_setup.run_git_setup(root, verbose=True)
    except RuntimeError as exc:
        raise click.ClickException(str(exc)) from exc
