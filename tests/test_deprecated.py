from __future__ import annotations

import re
import textwrap
from importlib.metadata import version
from pathlib import Path

import pytest
from click.testing import CliRunner

from inkflow.cli import main
from inkflow.cli.deprecated import REMOVE_IN, RENAMED_COMMANDS

_DIRTY_SVG = textwrap.dedent("""\
    <svg xmlns="http://www.w3.org/2000/svg"
         xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
         inkscape:version="1.3.2" viewBox="0 0 1920 1080">
      <rect id="box" x="0" y="0" width="10" height="10"/>
    </svg>
""")


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_removed_by_its_scheduled_version() -> None:
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", version("inkflow"))
    assert match is not None
    installed = tuple(int(part) for part in match.groups())
    scheduled = ".".join(map(str, REMOVE_IN))
    assert installed < REMOVE_IN, (
        f"inkflow.cli.deprecated is scheduled for removal in {scheduled}"
    )


class TestRenamedCommands:
    @pytest.mark.parametrize(
        "arguments",
        [[], ["--check", "x.svg"], ["--help"]],
        ids=["bare", "args", "help"],
    )
    @pytest.mark.parametrize(("old", "new"), RENAMED_COMMANDS.items())
    def test_names_the_replacement(
        self, runner: CliRunner, old: str, new: str, arguments: list[str]
    ) -> None:
        result = runner.invoke(main, [old, *arguments])
        assert result.exit_code == 2
        assert f"it is now 'inkflow {new}'" in result.output
        assert "Usage:" not in result.output

    @pytest.mark.parametrize("new", RENAMED_COMMANDS.values())
    def test_replacement_exists(self, runner: CliRunner, new: str) -> None:
        assert runner.invoke(main, [*new.split(), "--help"]).exit_code == 0

    def test_hidden_from_help(self, runner: CliRunner) -> None:
        commands = runner.invoke(main, ["--help"]).output.split("Commands:")[1]
        listed = {line.split()[0] for line in commands.splitlines() if line.strip()}
        assert not {*RENAMED_COMMANDS, "clean"} & listed


class TestClean:
    """What clones set up by an older setup-git still call."""

    def test_hook_form_cleans_and_points_at_setup_git(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("dirty.svg").write_text(_DIRTY_SVG, encoding="utf-8")
        result = runner.invoke(main, ["clean", "dirty.svg"])
        assert result.exit_code == 0
        assert "inkscape:" not in Path("dirty.svg").read_text(encoding="utf-8")
        assert "setup-git" in result.stderr

    def test_diff_driver_form_prints_quietly(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("dirty.svg").write_text(_DIRTY_SVG, encoding="utf-8")
        result = runner.invoke(main, ["clean", "--stdout", "dirty.svg"])
        assert result.exit_code == 0
        cleaned = runner.invoke(main, ["svg", "cleaned", "dirty.svg"]).stdout
        assert result.stdout == cleaned
        assert result.stderr == ""
        assert Path("dirty.svg").read_text(encoding="utf-8") == _DIRTY_SVG
