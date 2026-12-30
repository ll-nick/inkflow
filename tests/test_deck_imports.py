"""``deck.py`` imports the modules next to it, as any Python script can."""

from __future__ import annotations

import os
import sys
from collections.abc import Generator
from contextlib import suppress
from importlib.util import cache_from_source
from pathlib import Path

import pytest
from click.testing import CliRunner

from inkflow.cli import main
from inkflow.deck_writer import DECK_MODULE, DeckModule, WriteError

_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"/>\n'
_TITLED_BY_HELPER = """\
from helper import TITLE
from inkflow import Deck


def main() -> Deck:
    return Deck(title=TITLE)
"""


@pytest.fixture(autouse=True)
def _clean_imports(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    modules, search_path = sys.modules.copy(), sys.path.copy()
    yield
    for name in sys.modules.keys() - modules.keys():
        del sys.modules[name]
    sys.modules.update(modules)
    sys.path[:] = search_path


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(content, encoding="utf-8")
    return path


def _titled(folder: Path, *, deck: str = _TITLED_BY_HELPER) -> str | None:
    return DeckModule.load(_write(folder / "deck.py", deck)).deck.title


class TestLoad:
    def test_a_module_next_to_the_deck(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "helper.py", 'TITLE = "local"\n')

        assert _titled(tmp_path) == "local"

    def test_an_import_after_main_has_returned(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "helper.py", 'CSS = "late"\n')
        deck = (
            "from inkflow import Deck, Theme\n\n\nclass Late(Theme):\n"
            + "    def styles_css(self):\n        from helper import CSS\n"
            + "        return CSS\n\n\ndef main():\n    return Deck(theme=Late())\n"
        )
        module = DeckModule.load(_write(tmp_path / "deck.py", deck))

        assert module.deck.theme.styles_css() == "late"

    def test_the_folder_of_the_deck_comes_first(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "installed" / "helper.py", 'TITLE = "installed"\n')
        _ = _write(tmp_path / "talk" / "helper.py", 'TITLE = "local"\n')
        sys.path.insert(0, str(tmp_path / "installed"))

        assert _titled(tmp_path / "talk") == "local"

    def test_a_theme_finds_its_files_next_to_its_module(self, tmp_path: Path) -> None:
        theme = "from inkflow import Theme\n\n\nclass Mine(Theme): ...\n"
        _ = _write(tmp_path / "mine" / "__init__.py", theme)
        _ = _write(tmp_path / "mine" / "theme" / "styles.css", "text {}")
        deck = (
            "from inkflow import Deck\nfrom mine import Mine\n\n\n"
            + "def main():\n    return Deck(theme=Mine())\n"
        )
        module = DeckModule.load(_write(tmp_path / "deck.py", deck))

        assert module.deck.theme.styles_css() == "text {}"


class TestReload:
    def test_a_changed_module(self, tmp_path: Path) -> None:
        helper = _write(tmp_path / "helper.py", 'TITLE = "before"\n')
        assert _titled(tmp_path) == "before"

        _ = _write(helper, 'TITLE = "changed"\n')

        assert _titled(tmp_path) == "changed"

    @pytest.mark.parametrize("has_init", [True, False])
    @pytest.mark.parametrize(
        "imported",
        [
            "from parts.helper import TITLE",
            "from parts import helper; TITLE = helper.TITLE",
            "from parts.deeper.helper import TITLE",
        ],
    )
    def test_a_changed_module_in_a_package(
        self, tmp_path: Path, imported: str, has_init: bool
    ) -> None:
        parts = tmp_path / "parts"
        helpers = [parts / "helper.py", parts / "deeper" / "helper.py"]
        if has_init:
            _ = _write(parts / "__init__.py", "")
            _ = _write(parts / "deeper" / "__init__.py", "")
        deck = _TITLED_BY_HELPER.replace("from helper import TITLE", imported)

        for title in ("first", "second one", "the third"):
            for helper in helpers:
                _ = _write(helper, f'TITLE = "{title}"\n')
            assert _titled(tmp_path, deck=deck) == title

    @pytest.mark.parametrize("first", ['"aaa"', "1 / 0"])
    def test_a_second_save_of_the_same_size_and_time(
        self, tmp_path: Path, first: str
    ) -> None:
        path = _write(tmp_path / "helper.py", "TITLE = None\n")
        assert _titled(tmp_path) is None

        saved = _write(path, f"TITLE = {first}\n").stat()
        with suppress(ZeroDivisionError):
            _ = _titled(tmp_path)
        _ = _write(path, 'TITLE = "bbb"\n')
        os.utime(path, ns=(saved.st_atime_ns, saved.st_mtime_ns))

        assert _titled(tmp_path) == "bbb"

    def test_a_package_that_failed_half_way(self, tmp_path: Path) -> None:
        init = "from .deeper.title import TITLE\n"
        _ = _write(tmp_path / "helper" / "__init__.py", init)
        title = _write(tmp_path / "helper" / "deeper" / "title.py", "")
        with pytest.raises(ImportError):
            _ = _titled(tmp_path)

        _ = _write(title, 'TITLE = "corrected"\n')

        assert _titled(tmp_path) == "corrected"

    def test_the_first_run_caches_installed_packages(self, tmp_path: Path) -> None:
        installed = _write(tmp_path / "installed" / "installed.py", "")
        sys.path.insert(0, str(installed.parent))
        deck = "import installed\nfrom inkflow import Deck\n\n\ndef main():\n"

        _ = _titled(tmp_path / "talk", deck=deck + "    return Deck()\n")

        assert Path(cache_from_source(str(installed))).exists()

    def test_a_module_created_after_the_import_failed(self, tmp_path: Path) -> None:
        with pytest.raises(ModuleNotFoundError):
            _ = _titled(tmp_path)
        listed = tmp_path.stat()

        _ = _write(tmp_path / "helper.py", 'TITLE = "new"\n')
        # As on a file system that cannot tell the two moments apart.
        os.utime(tmp_path, ns=(listed.st_atime_ns, listed.st_mtime_ns))

        assert _titled(tmp_path) == "new"

    def test_the_search_path_does_not_grow(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "helper.py", 'TITLE = "local"\n')
        _ = _titled(tmp_path)
        search_path = sys.path.copy()

        _ = _titled(tmp_path)

        assert sys.path == search_path

    def test_installed_packages_stay_loaded(self, tmp_path: Path) -> None:
        site_packages = tmp_path / ".venv" / "site-packages"
        _ = _write(site_packages / "installed.py", "")
        sys.path.insert(0, str(site_packages))
        _ = _write(tmp_path / "helper.py", 'import installed\nTITLE = "local"\n')
        _ = _titled(tmp_path)
        installed = sys.modules["installed"]

        _ = _titled(tmp_path)

        assert sys.modules["installed"] is installed

    def test_inkflow_stays_loaded(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "inkflow" / "notes.txt", "")
        _ = _write(tmp_path / "helper.py", 'TITLE = "local"\n')
        inkflow = sys.modules["inkflow"]

        _ = _titled(tmp_path)

        assert sys.modules["inkflow"] is inkflow


class TestTrialRun:
    def test_the_loaded_modules_stay_after_an_error(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "helper.py", 'TITLE = "local"\n')
        loaded = DeckModule.load(_write(tmp_path / "deck.py", _TITLED_BY_HELPER))
        helper = sys.modules["helper"]

        with pytest.raises(WriteError, match="does not run"):
            _ = loaded.rewritten(loaded.source + "\n1 / 0\n", [])

        assert sys.modules[DECK_MODULE] is loaded.module
        assert sys.modules["helper"] is helper

    def test_edits_with_classes_of_a_module_merge(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        helper = (
            "from dataclasses import dataclass\nfrom inkflow import Transition\n\n\n"
            + "@dataclass\nclass Wobble(Transition):\n    amount: float = 1.0\n"
        )
        _ = _write(tmp_path / "helper.py", helper)
        deck = """\
from helper import Wobble
from inkflow import Deck, Slide, edits

EDITS = [
    edits.Add(Slide("b", transition=Wobble(amount=2.0)), after="a"),
    edits.Add(Slide("c", transition=Wobble(amount=3.0)), after="b"),
]


@edits.apply(EDITS)
def main() -> Deck:
    return Deck(
        slides=[
            Slide("a"),
        ],
    )
"""
        path = _write(tmp_path / "deck.py", deck)
        for name in "abc":
            _ = _write(tmp_path / "slides" / f"{name}.svg", _SVG)

        result = CliRunner().invoke(main, ["deck", "merge-edits"])

        assert result.exit_code == 0, result.output
        written = path.read_text(encoding="utf-8")
        assert "EDITS" not in written
        assert 'Slide("b", transition=Wobble(amount=2.0)),' in written
        assert 'Slide("c", transition=Wobble(amount=3.0)),' in written
