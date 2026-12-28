"""``slide add``: the deck, and the files of a slide."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from inkflow.cli import main
from inkflow.deck_writer import DeckModule

_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"/>\n'
_DECK = """\
from inkflow import Deck, Image, Slide

LOGO = Image("assets/logo.png")


def main() -> Deck:
    return Deck(
        slides=[
            # The opening.
            Slide("intro"),
            Slide("agenda", svg="content", zones={"media": LOGO}),
            Slide("closing", svg="frame"),
        ],
    )
"""


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    _write("slides/intro.svg", _SVG)
    _write("slides/agenda.md", "# Agenda\n")
    _write("slides/summary.md", "# Summary\n")
    _write("notes/intro.md", "Welcome\n")
    _write("layouts/frame.svg", _SVG)
    _write("figures/plot.svg", _SVG)
    _write("figures/broken.svg", "<svg")
    _write("plot.svg", _SVG)
    _write("deck.py", _DECK)
    return tmp_path


def _write(name: str, content: str) -> None:
    path = Path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode())


def _run(*args: str) -> str:
    result = CliRunner().invoke(main, ["slide", *args])
    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


def _refused(*args: str) -> str:
    before = _files()
    result = CliRunner().invoke(main, ["slide", *args])
    assert result.exit_code == 1, result.output
    assert _files() == before
    return " ".join(result.output.split())


def _files() -> dict[str, bytes]:
    return {
        path.as_posix(): path.read_bytes()
        for path in Path().rglob("*")
        if path.is_file()
    }


def _names() -> list[str]:
    deck = DeckModule.load(Path("deck.py").resolve()).deck
    return [slide.name for slide in deck.slides]


def _source() -> str:
    return Path("deck.py").read_text(encoding="utf-8")


def _in_a_loop() -> None:
    _write(
        "deck.py",
        "from inkflow import Deck, Slide\n\n\ndef main() -> Deck:\n"
        + '    names = ["intro", "outro"]\n'
        + '    return Deck(slides=[Slide(name, svg="frame") for name in names])\n',
    )


class TestAdd:
    @pytest.mark.parametrize(
        ("place", "expected"),
        [
            ((), ["intro", "agenda", "closing", "summary"]),
            (("--before", "intro"), ["summary", "intro", "agenda", "closing"]),
            (("--after", "intro"), ["intro", "summary", "agenda", "closing"]),
        ],
    )
    def test_the_place(self, place: tuple[str, ...], expected: list[str]) -> None:
        output = _run("add", "summary", "--svg", "content", *place)

        assert _names() == expected
        assert "changed in the code" in output
        assert "at the end" in output or place

    def test_files_found_by_the_name_are_not_written(self) -> None:
        _write("slides/new.svg", _SVG)

        _ = _run("add", "new")

        assert '            Slide("new"),\n' in _source()

    def test_every_option_is_written(self) -> None:
        _ = _run(
            *("add", "again", "--svg", "figures/plot.svg"),
            *("--md", "slides/summary.md", "--notes", "notes/intro.md"),
            *("--title", "Once more"),
        )

        assert """\
            Slide(
                "again",
                svg=Path("figures/plot.svg"),
                md=Path("slides/summary.md"),
                title="Once more",
                notes=Path("notes/intro.md"),
            ),
""" in _source()
        assert "from pathlib import Path\n" in _source()

    @pytest.mark.parametrize(
        ("svg", "written"),
        [
            ("frame", '"frame"'),
            ("frame.svg", '"frame"'),
            ("builtin:content", '"builtin:content"'),
            ("./plot.svg", 'Path("plot.svg")'),
            ("figures/plot", 'Path("figures/plot.svg")'),
            ("figures\\plot.svg", 'Path("figures/plot.svg")'),
        ],
    )
    def test_the_svg(self, svg: str, written: str) -> None:
        _ = _run("add", "new", "--svg", svg)

        assert f'Slide("new", svg={written}),' in _source()

    @pytest.mark.parametrize("svg", ["hero", "theme:hero"])
    def test_a_layout_of_the_theme(self, svg: str) -> None:
        _write("brand/layouts/hero.svg", _SVG)
        _write(
            "deck.py",
            "from pathlib import Path\n\nfrom inkflow import Deck, Theme\n\n\n"
            + "class Brand(Theme):\n    def asset_dir(self) -> Path:\n"
            + '        return Path(__file__).parent / "brand"\n\n\ndef main():\n'
            + "    return Deck(theme=Brand(), slides=[])\n",
        )

        _ = _run("add", "new", "--svg", svg)

        assert f'slides=[Slide("new", svg="{svg}")]' in _source()

    def test_empty_options_count_as_not_given(self) -> None:
        _write("slides/new.svg", _SVG)
        empty = [f"--{name}=" for name in ("svg", "md", "notes", "title")]

        _ = _run("add", "new", *empty)

        assert '            Slide("new"),\n' in _source()

    def test_a_deck_built_by_a_loop(self) -> None:
        _in_a_loop()

        output = _run("add", "summary", "--svg", "content", "--after", "intro")

        assert "added to EDITS (the deck is not made by" in output
        assert _names() == ["intro", "summary", "outro"]
        entry = 'edits.Add(Slide("summary", svg="content"), after="intro"),'
        assert f"EDITS = [\n    {entry}\n]" in _source()

    def test_removing_it_again_leaves_no_edits(self) -> None:
        _in_a_loop()
        before = _source()
        _ = _run("add", "summary", "--svg", "content")

        output = _run("remove", "summary")

        assert "deck.py: taken out of EDITS" in output
        assert _source() == before

    @pytest.mark.parametrize("names", [("one", "two"), ("two", "one")])
    def test_removing_slides_that_need_each_other(self, names: tuple[str, str]) -> None:
        _in_a_loop()
        before = _source()
        _ = _run("add", "one", "--svg", "frame", "--after", "intro")
        _ = _run("add", "two", "--svg", "frame", "--after", "one")

        _ = _run("remove", *names)

        assert _source() == before

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            (("new",), "file not found: slides/new.svg. Create it, or pass --svg"),
            (("new", "--svg", "contnt"), "there is no layout 'contnt'"),
            (("new", "--svg", "local:frme"), "local:frme not found"),
            (("new", "--svg", "a:b"), "a name cannot contain ':'"),
            (("new", "--svg", "x/plot.svg"), "file not found: x/plot.svg"),
            (("new", "--svg", "slides/summary.md"), "summary.md is not an SVG"),
            (("new", "--svg", "figures/broken.svg"), "invalid SVG"),
            (("new", "--svg", "./"), "./ is a folder, not an SVG"),
            (("new", "--svg", "frame", "--md", "."), "file not found: ."),
            (("n" * 300,), "Error: "),
            (("new", "--svg", "frame", "--md", "summary"), "file not found: summary"),
            (
                ("new", "--svg", "frame", "--md", "slides/summary"),
                "file not found: slides/summary, did you mean slides/summary.md?",
            ),
            (("new", "--svg", "frame", "--notes", "x.md"), "file not found: x.md"),
            (("a/b", "--svg", "frame"), "slide name 'a/b' cannot be a path"),
            (("a:b", "--svg", "frame"), "slide name 'a:b' cannot contain ':'"),
            (("", "--svg", "frame"), "a slide needs a name"),
            (("new.svg",), "slide name 'new.svg' cannot have a file extension"),
            (("intro",), "already has a slide 'intro'. A free name is 'intro-2'"),
            (("new", "--svg", "frame", "--after", "x"), "the deck has no slide 'x'"),
            (
                (*("new", "--svg", "frame"), *("--after", "intro", "--before", "x")),
                "not both",
            ),
        ],
    )
    def test_refused_requests(self, args: tuple[str, ...], message: str) -> None:
        output = _refused("add", *args)

        assert message in output
        assert "Slide(" not in output
        assert ("did you mean" in output) == ("did you mean" in message)
