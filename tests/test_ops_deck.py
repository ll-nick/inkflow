from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from inkflow.cli import main
from inkflow.deck_writer import DeckModule

_CODE = """\
from inkflow import Deck, Slide


def main() -> Deck:
    return Deck(
        slides=[
            Slide("a"),
            # About b.
            Slide("b"),
            Slide("c"),
            *[Slide(name) for name in "xy"],
        ],
    )
"""

_IMPORTING_EDITS = _CODE.replace("Deck, Slide\n", "Deck, Slide, edits\n", 1)


@pytest.fixture(autouse=True)
def deck_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path / "deck.py"


def _write(deck_file: Path, *entries: str, code: str = _CODE) -> None:
    listed = "".join(f"    {entry},\n" for entry in entries)
    source = code.replace("Deck, Slide\n", "Deck, Slide, edits\n", 1).replace(
        "\n\ndef main", f"\n\nEDITS = [\n{listed}]\n\n\n@edits.apply(EDITS)\ndef main"
    )
    _ = deck_file.write_text(source, encoding="utf-8")


def _merge(*args: str) -> str:
    result = CliRunner().invoke(main, ["deck", "merge-edits", *args])
    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


def _ids(deck_file: Path) -> list[str]:
    return [slide.name for slide in DeckModule.load(deck_file).deck.slides]


def test_the_list_goes_when_every_edit_merges(deck_file: Path) -> None:
    _write(deck_file, 'edits.Move("a", after="b")', 'edits.Remove("c")')

    output = _merge()

    assert "2 of 2 edits merged into the code" in output
    assert deck_file.read_text(encoding="utf-8") == _IMPORTING_EDITS.replace(
        '            Slide("a"),\n            # About b.\n            Slide("b"),\n'
        + '            Slide("c"),\n',
        '            # About b.\n            Slide("b"),\n            Slide("a"),\n',
    )


def test_edits_that_do_not_fit_stay_with_a_reason(deck_file: Path) -> None:
    _write(deck_file, 'edits.Remove("x")', 'edits.Move("a", after="c")')

    output = _merge()

    assert "1 of 2 edits merged into the code" in output
    reason = "slide 'x' comes from a starred entry or stands between two of them"
    assert f'edits.Remove("x") stays: {reason}' in output
    source = deck_file.read_text(encoding="utf-8")
    assert 'EDITS = [\n    edits.Remove("x"),\n]' in source
    assert _ids(deck_file) == ["b", "c", "a", "y"]


def test_an_edit_is_shown_with_the_exact_name(deck_file: Path) -> None:
    _write(deck_file, 'edits.Remove("x  y")', code=_CODE.replace('"xy"', '["x  y"]'))

    result = CliRunner().invoke(main, ["deck", "merge-edits"])

    assert 'edits.Remove("x  y")' in result.output


def test_removed_comments_and_reasons_are_named(deck_file: Path) -> None:
    _write(deck_file, 'edits.Remove("x")', 'edits.Remove("b")')

    output = _merge()

    assert 'edits.Remove("x") stays: slide' in output
    assert "removed with their slide: # About b." in output


def test_nothing_is_written_when_no_edit_merges(deck_file: Path) -> None:
    _write(deck_file, 'edits.Remove("x")')
    before = deck_file.read_text(encoding="utf-8")

    output = _merge("--check")

    assert "0 of 1 edit merged into the code" in output
    assert deck_file.read_text(encoding="utf-8") == before


def test_an_edit_that_a_merged_one_replaces_is_gone(deck_file: Path) -> None:
    _write(deck_file, 'edits.Move("a", after="x")', 'edits.Move("a", after="c")')

    output = _merge()

    assert "2 of 2 edits merged" in output
    assert "stays" not in output
    assert _ids(deck_file) == ["b", "c", "a", "x", "y"]


def test_edits_of_a_slide_that_is_gone_are_dropped(deck_file: Path) -> None:
    _write(deck_file, 'edits.Remove("gone")')

    output = _merge()

    assert "older edits dropped because the slide is gone: gone" in output
    assert deck_file.read_text(encoding="utf-8") == _IMPORTING_EDITS


def test_a_deck_without_edits(deck_file: Path) -> None:
    _ = deck_file.write_text(_CODE, encoding="utf-8")

    assert "there are no edits to merge" in _merge("--check")


def test_an_entry_whose_slide_is_missing_is_named(deck_file: Path) -> None:
    _write(deck_file, 'edits.Move("a", after="gone")', 'edits.Remove("b")')

    output = _merge()

    assert "0 of 2 edits merged" in output
    assert "stays: the deck has no slide 'gone'" in output
    assert "stays: an older edit in EDITS would be skipped" in output


def test_a_second_run_finds_nothing_more(deck_file: Path) -> None:
    code = _CODE.replace('Slide("c"),\n', 'Slide("c"),\n            Slide("d"),\n')
    _write(
        deck_file,
        'edits.Move("a", before="d")',
        'edits.Remove("d")',
        'edits.Move("a", after="c")',
        'edits.Move("c", after="y")',
        code=code,
    )

    _ = _merge()

    assert "0 of 1 edit merged" in _merge("--check")


def test_a_file_that_is_not_utf_8(deck_file: Path) -> None:
    _write(deck_file, 'edits.Remove("a")')
    source = "# coding: latin-1\n# é\n" + deck_file.read_text(encoding="utf-8")
    _ = deck_file.write_bytes(source.encode("latin-1"))

    assert "stays: deck.py is not saved as UTF-8" in _merge("--check")


def test_an_edit_that_cannot_be_written_out(deck_file: Path) -> None:
    _write(
        deck_file,
        'type("Drop", (edits.Remove,), {})("a")',
    )

    assert "Drop(slide='a') stays: edits.Drop is never merged" in _merge("--check")


def test_a_comment_beside_the_decorator_stays(deck_file: Path) -> None:
    _write(deck_file, 'edits.Remove("b")')
    source = deck_file.read_text(encoding="utf-8")
    source = source.replace("@edits.apply(EDITS)", "@edits.apply(EDITS)  # mine")
    _ = deck_file.write_text(source, encoding="utf-8")

    _ = _merge()

    assert "\n# mine\ndef main()" in deck_file.read_text(encoding="utf-8")


def test_edits_that_stay_for_the_same_reason_are_named_together(
    deck_file: Path,
) -> None:
    _write(deck_file, 'edits.Move("a", after="x")', 'edits.Move("b", after="x")')

    output = _merge("--check")

    both = 'edits.Move("a", after="x"), edits.Move("b", after="x")'
    assert f"{both} stay: slide 'x'" in output
    assert output.count("starred entry") == 1


def test_an_edit_that_a_merged_one_makes_pointless_is_gone(deck_file: Path) -> None:
    _write(
        deck_file,
        'edits.Move("x", before="c")',
        'edits.Remove("c")',
        'edits.Remove("x")',
    )

    _ = _merge()

    source = deck_file.read_text(encoding="utf-8")
    assert "Move" not in source
    assert "0 of 1 edit merged" in _merge("--check")


def test_an_edit_that_is_skipped_does_not_change_the_code(deck_file: Path) -> None:
    _write(deck_file, 'edits.Remove("c")', 'edits.Move("a", after="c")')
    before = deck_file.read_text(encoding="utf-8")

    output = _merge("--check")

    assert "0 of 2 edits merged" in output
    assert 'edits.Move("a", after="c") stays: the deck has no slide \'c\'' in output
    assert deck_file.read_text(encoding="utf-8") == before


def test_an_added_slide_that_stays_is_named_briefly(deck_file: Path) -> None:
    _write(deck_file, 'edits.Add(Slide("new", title="New"), after="x")')

    output = _merge()

    assert "0 of 1 edit merged into the code" in output
    assert "edits.Add of slide 'new' stays: slide 'x' comes from a starred" in output


@pytest.mark.parametrize(
    ("pending", "args"),
    [
        # The skipped entry stays.
        ('edits.Add(Slide("a", title="Another"))', ("move", "c", "--before", "b")),
        # It goes, but is no new slide.
        ('edits.Move("c", after="gone")', ("remove", "c")),
        # It has a message of its own.
        (
            'edits.Add(Slide("z"), after="gone"),\n    edits.Remove("z")',
            ("move", "c", "--before", "b"),
        ),
    ],
)
def test_no_other_edit_is_called_a_skipped_add(
    pending: str, args: tuple[str, ...], deck_file: Path
) -> None:
    _write(deck_file, pending)

    result = CliRunner().invoke(main, ["slide", *args])

    assert result.exit_code == 0, result.output
    assert "skipped edits.Add" not in " ".join(result.output.split())


def test_removing_a_slide_names_the_skipped_add_that_goes_too(deck_file: Path) -> None:
    _write(deck_file, 'edits.Add(Slide("a", title="Another"))')

    result = CliRunner().invoke(main, ["slide", "remove", "a"])

    output = " ".join(result.output.split())
    assert "slide a removed, and with it the skipped edits.Add of slide 'a'" in output
    assert "edits.Add" not in deck_file.read_text(encoding="utf-8")
