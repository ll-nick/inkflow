"""``slide add`` and ``slide duplicate``: the deck, and the files of a slide."""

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

    @pytest.mark.parametrize("has_edits", [False, True])
    def test_what_an_entry_in_edits_needs_is_imported(self, has_edits: bool) -> None:
        _in_a_loop()
        if has_edits:
            _ = _run("move", "outro", "--before", "intro")
        assert "Path" not in _source()

        _ = _run("add", "new", "--svg", "content", "--md", "slides/summary.md")

        assert "from pathlib import Path\n" in _source()
        assert _names()[-1] == "new"

    def test_removing_it_again_leaves_no_edits(self) -> None:
        _in_a_loop()
        _ = _run("add", "summary", "--svg", "content")
        _ = _run("move", "summary", "--after", "intro")

        output = _run("remove", "summary")

        assert "deck.py: taken out of EDITS" in output
        assert "added to EDITS" not in output
        assert "EDITS" not in _source()
        assert _names() == ["intro", "outro"]

    @pytest.mark.parametrize("names", [("one", "two"), ("two", "one")])
    def test_removing_slides_that_need_each_other(self, names: tuple[str, str]) -> None:
        _in_a_loop()
        _ = _run("add", "one", "--svg", "frame", "--after", "intro")
        _ = _run("add", "two", "--svg", "frame", "--after", "one")

        _ = _run("remove", *names)

        assert _names() == ["intro", "outro"]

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


def _deck_with(entry: str) -> str:
    return (
        "from pathlib import Path\n\nfrom inkflow import Deck, Layout, Slide\n\n\n"
        + f"def main():\n    return Deck(\n        slides=[\n            {entry},\n"
        + "        ],\n    )\n"
    )


class TestDuplicate:
    def test_own_files_are_copied(self) -> None:
        before = _files()

        report = _run("duplicate", "intro", "--dry-run", "--json")
        # A running server must not see the deck before the files.
        paths = [part.split('"')[0] for part in report.split('"path": "')[1:]]
        assert paths == ["slides/intro-2.svg", "notes/intro-2.md", "deck.py"]
        output = _run("duplicate", "intro")

        assert "slide intro copied as intro-2 after intro" in output
        assert "shared" not in output
        new = {k: v for k, v in _files().items() if k not in before}
        assert new == {
            "slides/intro-2.svg": before["slides/intro.svg"],
            "notes/intro-2.md": before["notes/intro.md"],
        }
        original = '            Slide("intro"),\n'
        assert _source() == _DECK.replace(
            original, original + original.replace("intro", "intro-2")
        )

    def test_a_layout_stays_shared_and_code_stays_as_written(self) -> None:
        before = _files()

        _ = _run("duplicate", "agenda", "--before", "intro")
        _ = _run("duplicate", "closing", "--name", "end", "--after", "intro")

        assert _files().keys() - before.keys() == {"slides/agenda-2.md"}
        source = _source()
        assert 'Slide("agenda-2", svg="content", zones={"media": LOGO})' in source
        assert 'Slide("end", svg="frame")' in source
        assert _names() == ["agenda-2", "intro", "end", "agenda", "closing"]

    def test_files_that_are_written_are_copied_next_to_the_original(self) -> None:
        entry = (
            'Slide("a", svg=Path("layouts/frame.svg"), md=Path("./slides/summary.md"))'
        )
        _write("deck.py", _deck_with(entry))
        before = _files()

        _ = _run("duplicate", "a", "--name", "b")

        assert _files().keys() - before.keys() == {"layouts/b.svg", "slides/b.md"}
        new = 'Slide("b", svg=Path("layouts/b.svg"), md=Path("slides/b.md"))'
        assert _source() == _deck_with(f"{entry},\n            {new}")

    def test_text_and_a_layout_file_are_repeated(self) -> None:
        entry = 'Slide("a", svg=Layout(Path("figures/plot.svg")), md="# A", notes="N")'
        _write("deck.py", _deck_with(entry))
        # The copy has its own text and does not pick this up.
        _write("slides/a-2.md", "Unrelated\n")
        before = _files()

        _ = _run("duplicate", "a")

        assert _files().keys() == before.keys()
        assert entry.replace('"a"', '"a-2"') in _source()

    def test_one_file_for_two_fields_is_copied_once(self) -> None:
        text = 'Path("notes/intro.md")'
        _write(
            "deck.py", _deck_with(f'Slide("a", svg="frame", md={text}, notes={text})')
        )

        _ = _run("duplicate", "a")

        assert _source().count('Path("notes/a-2.md")') == 2
        assert Path("notes/a-2.md").is_file()

    def test_a_copy_that_cannot_repeat_the_code_says_why(self) -> None:
        _write(
            "deck.py", _deck_with('Slide(__name__ and "a", Path("figures/plot.svg"))')
        )

        output = _run("duplicate", "a")

        reason = "the code computes name or takes it from elsewhere"
        assert f"with its values written out, because {reason}" in output
        assert 'Slide("a-2", svg=Path("figures/a-2.svg"))' in _source()

    def test_an_absolute_path_is_written_relative(self, project: Path) -> None:
        here = "Path(__file__).parent"
        source = _deck_with(f'Slide("a", svg={here} / "figures/plot.svg")')
        _write("deck.py", f'{source}\n\nROOT = Path("{project.as_posix()}")\n')

        output = _run("duplicate", "a")

        assert 'Slide("a-2", svg=Path("figures/a-2.svg"))' in _source()
        assert "absolute" not in output

    def test_an_absolute_path_that_stays_is_reported(self) -> None:
        media = 'Image(Path(__file__).parent / "logo.png")'
        source = _deck_with(f'Slide(*["a", "frame"], zones={{"media": {media}}})')
        _write("deck.py", source.replace("Layout", "Image"))

        assert "it now has an absolute path, which is wrong" in _run("duplicate", "a")

    def test_an_absolute_path_outside_the_project_is_reported(
        self, tmp_path: Path
    ) -> None:
        svg = 'Path(__file__).parent.parent / "figures/plot.svg"'
        _write("talk/deck.py", _deck_with(f'Slide(__name__ and "a", svg={svg})'))

        output = _run("duplicate", "a", "--deck", str(tmp_path / "talk/deck.py"))

        assert "it now has an absolute path, which is wrong" in output

    def test_a_slide_that_only_edits_adds(self) -> None:
        _in_a_loop()
        _write(
            "deck.py", _source().replace("[Slide(", "[*[Slide(").replace("])", "]])")
        )
        _ = _run("add", "summary", "--svg", "content", "--after", "intro")

        output = _run("duplicate", "summary")

        assert "added to EDITS (slide 'summary' is not in the code itself)" in output
        assert _names() == ["intro", "summary", "summary-2", "outro"]

    def test_a_slide_from_a_loop(self) -> None:
        _in_a_loop()

        _ = _run("duplicate", "intro")

        assert 'Slide("intro-2", svg="frame"), after="intro"' in _source()
        assert Path("notes/intro-2.md").is_file()
        assert _names() == ["intro", "intro-2", "outro"]

    def test_the_number_is_free_as_a_name(self) -> None:
        hidden = 'Slide("intro-2", svg="frame", visible=False)'
        _write("deck.py", _DECK.replace('Slide("closing", svg="frame")', hidden))

        assert "copied as intro-3" in _run("duplicate", "intro")

    def test_a_symlink_is_copied_where_it_lies(self, tmp_path: Path) -> None:
        for name in ("slides/linked.svg", "slides/linked.md", "notes/linked.md"):
            target = "figures/plot.svg" if name.endswith("svg") else "slides/summary.md"
            Path("talk", name).parent.mkdir(parents=True, exist_ok=True)
            Path("talk", name).symlink_to(Path("../..", target))
        _write("talk/deck.py", _deck_with('Slide("linked")'))

        _ = _run("duplicate", "linked", "--deck", str(tmp_path / "talk/deck.py"))

        for name in ("slides/linked-2.svg", "slides/linked-2.md", "notes/linked-2.md"):
            copied = Path("talk", name)
            assert copied.is_file()
            assert not copied.is_symlink()

    def test_files_outside_the_project_stay_shared(self, tmp_path: Path) -> None:
        entry = (
            'Slide("a", svg=Path("../figures/plot.svg"), notes=Path("x/../../n.md"))'
        )
        _write("talk/deck.py", _deck_with(entry))
        _write("talk/slides/a.md", "# A\n")
        _write("n.md", "Notes\n")
        before = _files()

        output = _run("duplicate", "a", "--deck", str(tmp_path / "talk/deck.py"))

        assert _files().keys() - before.keys() == {"talk/slides/a-2.md"}
        shared = "../figures/plot.svg, x/../../n.md"
        assert f"still shared because outside the project: {shared}" in output
        assert entry.replace('"a"', '"a-2"') in Path("talk/deck.py").read_text("utf-8")

    def test_a_linked_folder_is_outside_the_project(self, tmp_path: Path) -> None:
        _write("talk/deck.py", _deck_with('Slide("intro")'))
        Path("talk/slides").symlink_to(Path("../slides"), target_is_directory=True)

        output = _refused(
            "duplicate", "intro", "--deck", str(tmp_path / "talk/deck.py")
        )

        assert "slides/intro.svg cannot be copied, because its folder lies" in output

    @pytest.mark.parametrize(
        ("slide", "occupied"),
        [
            ("intro", "slides/intro-2.svg"),
            ("intro", "notes/intro-2.md"),
            # Nothing would be overwritten, but the copy would get this content.
            ("intro", "slides/intro-2.md"),
            ("closing", "notes/closing-2.md"),
        ],
    )
    def test_an_occupied_file_name_is_refused(self, slide: str, occupied: str) -> None:
        _write(occupied, _SVG)

        assert f"{occupied} exists already. Pass --name" in _refused("duplicate", slide)
        assert "copied as x" in _run("duplicate", slide, "--name", "x")

    def test_a_broken_link_is_not_free(self) -> None:
        Path("slides/intro-2.svg").symlink_to("gone.svg")

        assert "slides/intro-2.svg exists already" in _refused("duplicate", "intro")

    def test_copies_with_the_same_name_are_refused(self) -> None:
        _write("slides/a-notes.md", "Notes\n")
        _write("slides/a.md", "# A\n")
        _write(
            "deck.py",
            _deck_with('Slide("a", svg="frame", notes=Path("slides/a-notes.md"))'),
        )

        output = _refused("duplicate", "a")

        both = "slides/a.md and slides/a-notes.md"
        assert f"the copies of {both} would both be called slides/a-2.md" in output

    def test_line_endings_and_marks_are_copied(self) -> None:
        content = b"\xef\xbb\xbf# Agenda\r\n\r\nItem\n"
        _ = Path("slides/agenda.md").write_bytes(content)

        _ = _run("duplicate", "agenda")

        assert Path("slides/agenda-2.md").read_bytes() == content

    def test_a_dry_run_writes_nothing(self) -> None:
        before = _files()

        output = _run("duplicate", "intro", "--diff")

        assert "+++ b/slides/intro-2.svg" in output
        assert "copy of slides/intro.svg" in output
        assert _files() == before

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            (("x",), "the deck has no slide 'x'"),
            (("intor",), "did you mean 'intro'?"),
            (("intro", "--name", "agenda"), "already has a slide 'agenda'"),
            (("intro", "--name", "a/b"), "slide name 'a/b' cannot be a path"),
            (("intro", "--name", "a" * 300), "Error: "),
            # Free, but too long for the file that is written first and then renamed.
            (("intro", "--name", "a" * 240), "Error: "),
            (("intro", "--before", "agenda", "--after", "agenda"), "not both"),
        ],
    )
    def test_refused_requests(self, args: tuple[str, ...], message: str) -> None:
        assert message in _refused("duplicate", *args)

    def test_files_that_cannot_be_copied(self) -> None:
        _ = Path("notes/intro.md").write_bytes(b"\xe9t\xe9")
        assert "notes/intro.md is not saved as UTF-8" in _refused("duplicate", "intro")

        Path("slides/intro.svg").unlink()
        assert "slides/intro.svg not found" in _refused("duplicate", "intro")

    def test_a_loop_over_the_files_finds_the_copy_itself(self) -> None:
        _write(
            "deck.py",
            "from pathlib import Path\n\nfrom inkflow import Deck, Slide\n\n\n"
            + "def main() -> Deck:\n"
            + '    files = sorted(Path(__file__).parent.glob("slides/*.svg"))\n'
            + "    return Deck(slides=[Slide(file.stem) for file in files])\n",
        )

        _ = _run("duplicate", "intro")

        assert sorted(_names()) == ["intro", "intro-2"]
        result = CliRunner().invoke(main, ["verify"])
        assert result.exit_code == 1
        assert "already has a slide 'intro-2'" in " ".join(result.output.split())
