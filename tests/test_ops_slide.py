from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import cast

import pytest
from click.testing import CliRunner, Result

from inkflow.cli import main
from inkflow.deck_writer import DeckModule
from inkflow.ids import slide_ids

_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"/>\n'
_LOOP = """\
from inkflow import Deck, Slide


def main() -> Deck:
    # Built in a loop.
    return Deck(slides=[Slide(name) for name in "abc"])
"""


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for name in "abc":
        _write(f"slides/{name}.svg", _SVG)
    _write("deck.py", _LOOP)
    return tmp_path


def _write(name: str, content: str) -> None:
    path = Path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _deck_with(slides: str, prelude: str = "") -> None:
    _write(
        "deck.py",
        "from inkflow import Deck, Slide\n"
        + f"{prelude}\n\ndef main():\n    return Deck(slides=[{slides}])\n",
    )


def _run(*args: str) -> Result:
    return CliRunner().invoke(main, list(args))


def _run_ok(*args: str) -> Result:
    result = _run(*args)
    assert result.exit_code == 0, result.output
    return result


def _ids() -> list[str]:
    return slide_ids(DeckModule.load(Path("deck.py").resolve()).deck.slides)


class TestMove:
    @pytest.mark.parametrize(
        ("args", "expected"),
        [
            (("a", "--after", "b"), "bac"),
            (("c", "--before", "a"), "cab"),
        ],
    )
    def test_moves_a_slide_of_a_loop(
        self, args: tuple[str, str, str], expected: str
    ) -> None:
        result = _run_ok("slide", "move", *args)

        slide, place, other = args
        assert f"slide {slide} moved {place[2:]} {other}" in result.output
        assert _ids() == list(expected)
        assert "# Built in a loop." in Path("deck.py").read_text(encoding="utf-8")

    def test_edits_add_up(self) -> None:
        _ = _run_ok("slide", "move", "a", "--after", "c")
        _ = _run_ok("slide", "move", "b", "--after", "a")

        assert _ids() == ["c", "a", "b"]

    def test_a_deck_with_windows_line_endings(self) -> None:
        path = Path("deck.py")
        path.write_bytes(_LOOP.replace("\n", "\r\n").encode())

        _ = _run_ok("slide", "move", "a", "--after", "b")

        assert _ids() == ["b", "a", "c"]
        assert b"\n" not in path.read_bytes().replace(b"\r\n", b"")

    def test_an_older_edit_that_is_skipped_stays(self) -> None:
        _ = _run_ok("slide", "move", "a", "--after", "b")
        deck = Path("deck.py").read_text(encoding="utf-8")
        _write("deck.py", deck.replace('"abc"', '"bc"'))

        _ = _run_ok("slide", "move", "c", "--before", "b")

        source = Path("deck.py").read_text(encoding="utf-8")
        assert '    edits.Move("a", after="b"),\n    edits.Move("c"' in source

    def test_a_slide_already_in_place_writes_nothing(self) -> None:
        result = _run_ok("slide", "move", "b", "--after", "a", "--check")

        assert "the deck is like that already" in result.output

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            (("a",), "either before or after"),
            (("a", "--before", "b", "--after", "c"), "either before or after"),
            (("a", "--after", "a"), "next to itself"),
            (("a", "--after", "x"), "the deck has no slide 'x'"),
        ],
    )
    def test_refused_requests(self, args: tuple[str, ...], message: str) -> None:
        result = _run("slide", "move", *args)

        assert result.exit_code == 1
        assert message in result.output
        assert Path("deck.py").read_text(encoding="utf-8") == _LOOP

    def test_a_close_id_is_suggested(self) -> None:
        _write("slides/summary.svg", _SVG)
        _deck_with('Slide("summary"), Slide("a"), Slide("b")')
        _ = _run_ok("slide", "remove", "b")

        assert "did you mean 'summary'?" in _run("slide", "remove", "sumary").output

    def test_duplicate_ids_are_refused(self) -> None:
        _deck_with('Slide("a", id="x"), Slide("b", id="x")')

        result = _run("slide", "remove", "x")

        assert result.exit_code == 1
        assert "duplicate id 'x'" in result.output

    def test_a_main_that_is_not_defined_is_refused(self) -> None:
        _write("deck.py", _LOOP.replace("def main", "def build") + "\n\nmain = build\n")

        result = _run("slide", "remove", "a")

        assert result.exit_code == 1
        assert "cannot edit deck.py: only a main()" in result.output

    def test_a_file_changed_since_it_was_loaded_is_not_overwritten(self) -> None:
        # The deck changes its own file while it loads, like an editor saving.
        _write("deck.py", _LOOP + "\n\nopen(__file__, 'a').write('# saved\\n')\n")

        result = _run("slide", "remove", "a")

        assert result.exit_code == 1
        assert "changed on disk" in result.output

    def test_json_and_diff(self) -> None:
        result = _run_ok("slide", "move", "a", "--after", "b", "--json", "--diff")

        report = cast("dict[str, object]", json.loads(result.stdout))
        assert report["op"] == "slide.move"
        assert report["applied"] is False
        (edit,) = cast("list[dict[str, str]]", report["edits"])
        assert edit["path"] == "deck.py"
        assert '+    edits.Move("a", after="b"),' in edit["diff"]


class TestInTheCode:
    def test_written_out_slides_change_in_the_code(self) -> None:
        _deck_with('Slide("a"), Slide("b"), Slide("c")')

        moved = _run_ok("slide", "move", "a", "--after", "b")
        removed = _run_ok("slide", "remove", "c")

        assert "changed in the code" in moved.output
        assert "changed in the code" in removed.output
        source = Path("deck.py").read_text(encoding="utf-8")
        assert 'slides=[Slide("b"), Slide("a")]' in source
        assert "EDITS" not in source

    def test_what_does_not_fit_goes_into_edits(self) -> None:
        _deck_with('Slide("a"), Slide("b"), *[Slide(n) for n in "c"]')

        result = _run_ok("slide", "remove", "c", "a")

        output = " ".join(result.output.split())
        reason = "slide 'c' comes from a starred entry or stands between two of them"
        assert f"changed in the code and in EDITS ({reason})" in output
        source = Path("deck.py").read_text(encoding="utf-8")
        assert 'slides=[Slide("b"), *' in source
        assert 'EDITS = [\n    edits.Remove("c"),\n]\n' in source
        assert _ids() == ["b"]

    def test_a_reason_that_several_edits_share_is_given_once(self) -> None:
        _deck_with('Slide("a"), *[Slide(n) for n in "bc"]')

        output = " ".join(_run_ok("slide", "move", "a", "--after", "c").output.split())
        assert "added to EDITS (slide 'c' comes from a starred entry" in output

        _deck_with("Slide(n) for n in 'abc'")
        output = " ".join(_run_ok("slide", "remove", "a", "b").output.split())
        assert output.count("the deck is not made by") == 1

    def test_removed_comments_are_named(self) -> None:
        _deck_with(
            '\n        # A\n        Slide("a"),\n        # B\n        Slide("b"),'
            + '\n        Slide("c"),\n    '
        )

        result = _run_ok("slide", "remove", "a", "b")

        output = " ".join(result.output.split())
        assert "removed with their slide: # A # B" in output

    def test_a_file_that_is_not_utf_8_is_refused(self) -> None:
        source = (
            "# coding: latin-1\nfrom inkflow import Deck, Slide\n\n\ndef main():\n"
            + '    return Deck(title="é", slides=[Slide("a"), Slide("b")])\n'
        )
        _ = Path("deck.py").write_bytes(source.encode("latin-1"))

        result = _run("slide", "remove", "a")

        assert result.exit_code == 1
        assert "cannot edit deck.py: deck.py is not saved as UTF-8" in " ".join(
            result.output.split()
        )

    def test_a_loop_is_not_run_again(self) -> None:
        _write("deck.py", _LOOP.replace("    # Built", "    print('ran')\n    # Built"))

        assert _run_ok("slide", "remove", "a").output.count("ran") == 1


class TestRemove:
    def test_removes_several_slides_and_keeps_their_files(self) -> None:
        _ = _run_ok("slide", "remove", "a", "c", "a")

        assert _ids() == ["b"]
        assert len(list(Path("slides").glob("*.svg"))) == 3

    def test_one_unknown_id_removes_nothing(self) -> None:
        assert _run("slide", "remove", "a", "x").exit_code == 1
        assert Path("deck.py").read_text(encoding="utf-8") == _LOOP

    def test_a_slide_that_edits_removes_is_explained(self) -> None:
        _ = _run_ok("slide", "remove", "a")

        output = " ".join(_run("slide", "move", "a", "--after", "b").output.split())

        assert "no slide 'a', because EDITS in deck.py removes it" in output

    @pytest.mark.parametrize("name", ["a", "a-2"])
    def test_slides_that_share_a_name_need_an_id(self, name: str) -> None:
        _deck_with('Slide("a"), Slide("a"), Slide("b")')
        before = Path("deck.py").read_text(encoding="utf-8")

        result = _run("slide", "remove", name)

        assert result.exit_code == 1
        output = " ".join(result.output.split())
        assert "2 slides are called 'a'. Give them an id in deck.py" in output
        assert Path("deck.py").read_text(encoding="utf-8") == before

    def test_a_deck_that_differs_on_every_run_can_be_edited(self) -> None:
        _deck_with('Slide("a", title=str(uuid.uuid4())), Slide("b")', "import uuid\n")

        _ = _run_ok("slide", "remove", "b")

        assert _ids() == ["a"]

    def test_edits_of_a_slide_that_is_gone_are_dropped(self) -> None:
        _write(
            "deck.py",
            textwrap.dedent(
                """\
                from pathlib import Path

                from inkflow import Deck, Slide


                def main() -> Deck:
                    files = sorted(Path(__file__).parent.glob("slides/*.svg"))
                    return Deck(slides=[Slide(file.stem) for file in files])
                """
            ),
        )
        _ = _run_ok("slide", "move", "a", "--after", "c")
        _ = _run_ok("slide", "remove", "a")
        Path("slides/a.svg").unlink()

        result = _run_ok("slide", "remove", "b")

        assert "skipped" not in result.output
        output = " ".join(result.output.split())
        assert "older edits dropped because the slide is gone: a" in output
        source = Path("deck.py").read_text(encoding="utf-8")
        assert 'EDITS = [\n    edits.Remove("b"),\n]\n' in source


class TestVerify:
    def test_a_skipped_edit_is_an_error(self) -> None:
        _ = _run_ok("slide", "move", "a", "--after", "b")
        deck = Path("deck.py").read_text(encoding="utf-8")
        _write("deck.py", deck.replace('"abc"', '"bc"'))

        result = _run("verify")

        assert result.exit_code == 1
        output = " ".join(result.output.split())
        assert "error deck.py edits.Move of slide 'a' (deck.py:5) is skipped" in output

    def test_edits_that_are_moot_are_no_error(self) -> None:
        _ = _run_ok("slide", "remove", "a")
        deck = Path("deck.py").read_text(encoding="utf-8")
        _write("deck.py", deck.replace('"abc"', '"bc"'))

        assert _run("verify").exit_code == 0

    def test_a_name_that_became_shared_is_an_error(self) -> None:
        _ = _run_ok("slide", "remove", "a")
        deck = Path("deck.py").read_text(encoding="utf-8")
        _write("deck.py", deck.replace('"abc"', '"abca"'))

        result = _run("verify")

        assert result.exit_code == 1
        assert "2 slides are called 'a'" in " ".join(result.output.split())
        assert _ids() == ["a", "b", "c", "a-2"]
