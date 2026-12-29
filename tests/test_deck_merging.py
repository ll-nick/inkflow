from __future__ import annotations

import logging
import textwrap
from pathlib import Path

import pytest

from inkflow import edits
from inkflow.deck_merging import DeckDraft, MergeError
from inkflow.deck_writer import DeckModule
from inkflow.edits import Edit
from inkflow.logging import collect_logs
from inkflow.manifest import Deck


def _load(tmp_path: Path, source: str) -> DeckModule:
    path = tmp_path / "deck.py"
    _ = path.write_bytes(textwrap.dedent(source).encode())
    return DeckModule.load(path)


def _draft(module: DeckModule) -> DeckDraft:
    return DeckDraft(module, module.edits)


def _names(deck: Deck) -> list[str]:
    return [slide.name for slide in deck.slides]


def _in_main(entries: str, prelude: str = "") -> str:
    """A deck with ``entries`` as the lines of its slides list."""
    return (
        "from inkflow import Deck, Slide\n"
        + prelude
        + "\n\ndef main() -> Deck:\n    return Deck(\n        slides=[\n"
        + textwrap.indent(textwrap.dedent(entries), " " * 12)
        + "        ],\n    )\n"
    )


def _one_line(slides: str) -> str:
    return (
        "from inkflow import Deck, Slide\n\n\ndef main() -> Deck:\n"
        + f"    return Deck(slides={slides})\n"
    )


class TestMerged:
    @pytest.mark.parametrize(
        ("edit", "expected"),
        [
            (
                edits.Move("b", after="c"),
                """\
                # A heading.

                # About a.
                Slide("a"),
                Slide("c"),
                # About b,
                # in two lines.
                Slide("b"),  # beside b
                """,
            ),
            (
                edits.Move("c", before="a"),
                """\
                # A heading.

                Slide("c"),
                # About a.
                Slide("a"),
                # About b,
                # in two lines.
                Slide("b"),  # beside b
                """,
            ),
            (
                edits.Remove("b"),
                """\
                # A heading.

                # About a.
                Slide("a"),
                Slide("c"),
                """,
            ),
        ],
        ids=repr,
    )
    def test_comments_right_above_a_slide_go_with_it(
        self, edit: Edit, expected: str, tmp_path: Path
    ) -> None:
        entries = """\
            # A heading.

            # About a.
            Slide("a"),
            # About b,
            # in two lines.
            Slide("b"),  # beside b
            Slide("c"),
            """

        draft = _draft(_load(tmp_path, _in_main(entries))).merged(edit)

        assert draft.module.source == _in_main(expected)
        removed = ("# About b,", "# in two lines.", "# beside b")
        assert draft.removed_comments == (
            removed if isinstance(edit, edits.Remove) else ()
        )

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("a", 'Slide("b"),\n\nSlide("c"),\n'),
            ("b", 'Slide("a"),\n\nSlide("c"),\n'),
            ("c", 'Slide("a"),\n\nSlide("b"),\n'),
        ],
    )
    def test_blank_lines_around_a_removed_slide_do_not_add_up(
        self, name: str, expected: str, tmp_path: Path
    ) -> None:
        entries = 'Slide("a"),\n\nSlide("b"),\n\nSlide("c"),\n'
        module = _load(tmp_path, _in_main(entries))

        draft = _draft(module).merged(edits.Remove(name))

        assert draft.module.source == _in_main(expected)

    def test_a_list_on_one_line_with_wide_characters(self, tmp_path: Path) -> None:
        source = (
            "from inkflow import Deck, Slide\n\n\ndef main() -> Deck:\n"
            + '    return Deck(title="é", slides=[{}])\n'
        )
        before = 'Slide("a", title="ü"), Slide("b"), Slide("c")'
        draft = _draft(_load(tmp_path, source.format(before)))

        draft = draft.merged(edits.Move("a", after="b"))
        assert draft.module.source == source.format(
            'Slide("b"), Slide("a", title="ü"), Slide("c")'
        )
        draft = draft.merged(edits.Remove("b"))
        assert draft.module.source == source.format('Slide("a", title="ü"), Slide("c")')

    def test_a_comment_beside_the_opening_bracket(self, tmp_path: Path) -> None:
        source = _in_main('Slide("a"),\nSlide("b"),\n')
        source = source.replace("slides=[\n", "slides=[  # in order\n")

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.module.source == source.replace('            Slide("a"),\n', "")

    def test_a_section_after_the_removed_slide_keeps_its_distance(
        self, tmp_path: Path
    ) -> None:
        rest = '\n# Part 2\nSlide("c"),\n'
        module = _load(tmp_path, _in_main(f'Slide("a"),\nSlide("b"),\n{rest}'))

        draft = _draft(module).merged(edits.Remove("b"))

        assert draft.module.source == _in_main(f'Slide("a"),\n{rest}')

    def test_syntax_warnings_are_not_repeated(
        self, tmp_path: Path, recwarn: pytest.WarningsRecorder
    ) -> None:
        source = _in_main('Slide("a"),\nSlide("b"),\n', "\nODD = 1 is 1\n")
        draft = _draft(_load(tmp_path, source))
        assert [warning.category for warning in recwarn] == [SyntaxWarning]

        _ = draft.merged(edits.Remove("a"))

        assert len(recwarn) == 1

    def test_a_heading_that_ends_a_string_is_no_comment(self, tmp_path: Path) -> None:
        first = 'Slide("a", title="""\\\nIntro\n# Heading"""),\n'
        source = _in_main("").replace(
            "slides=[\n", f"slides=[\n{first}            Slide('b'),\n"
        )

        draft = _draft(_load(tmp_path, source)).merged(edits.Move("b", before="a"))

        assert f"            Slide('b'),\n{first}" in draft.module.source

    def test_a_one_line_list_before_a_comma_and_a_comment(self, tmp_path: Path) -> None:
        source = (
            "from inkflow import Deck, Slide\n\n\ndef main() -> Deck:\n"
            + "    return Deck(\n"
            + '        slides=[Slide("a"), Slide("b")],  # note\n    )\n'
        )

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.module.source == source.replace('Slide("a"), ', "")

    @pytest.mark.parametrize("newline", ["\n", "\r\n"])
    def test_the_form_of_the_file_is_kept(self, newline: str, tmp_path: Path) -> None:
        source = _in_main('Slide("a"),\nSlide("b"),\n').replace("\n", newline)
        path = tmp_path / "deck.py"
        path.write_bytes(b"\xef\xbb\xbf" + source.encode())

        draft = _draft(DeckModule.load(path)).merged(edits.Remove("a"))

        expected = _in_main('Slide("b"),\n').replace("\n", newline)
        assert draft.text == "\ufeff" + expected

    def test_an_import_that_only_the_removed_slide_used_goes(
        self, tmp_path: Path
    ) -> None:
        source = _in_main(
            'Slide("a", svg=Path("a.svg"), transition=transitions.Cut()),\n'
            + 'Slide("b"),\n'
        ).replace("Deck, Slide", "Deck, Slide, transitions", 1)
        source = "from pathlib import Path\n\n" + source

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.module.source == _in_main('Slide("b"),\n')

    def test_a_deck_that_imports_the_whole_package(self, tmp_path: Path) -> None:
        def source(slides: str, path_import: str = "") -> str:
            return (
                path_import
                + "import inkflow\n\n\n"
                + "def main() -> inkflow.Deck:\n"
                + "    return inkflow.Deck(\n        slides=[\n"
                + textwrap.indent(slides, " " * 12)
                + "        ],\n    )\n"
            )

        before = source(
            'inkflow.Slide("a", svg=Path("a.svg")),\ninkflow.Slide("b"),\n',
            "from pathlib import Path\n\n",
        )
        draft = _draft(_load(tmp_path, before)).merged(edits.Remove("a"))

        assert draft.module.source == source('inkflow.Slide("b"),\n')

    def test_a_move_stays_above_the_next_heading(self, tmp_path: Path) -> None:
        source = _in_main('Slide("a"),\n\n# Part 2\n\nSlide("b"),\nSlide("c"),\n')

        after = _draft(_load(tmp_path, source)).merged(edits.Move("c", after="a"))
        before = _draft(_load(tmp_path, source)).merged(edits.Move("c", before="b"))

        assert after.module.source == _in_main(
            'Slide("a"),\nSlide("c"),\n\n# Part 2\n\nSlide("b"),\n'
        )
        assert before.module.source == _in_main(
            'Slide("a"),\n\n# Part 2\n\nSlide("c"),\nSlide("b"),\n'
        )


class TestNotMerged:
    def test_a_comment_without_indentation(self, tmp_path: Path) -> None:
        source = _in_main('Slide("a"),\n# x\nSlide("b"),\n')
        source = source.replace(" " * 12 + "# x", "# x")

        with pytest.raises(MergeError, match="indented differently"):
            _ = _draft(_load(tmp_path, source)).merged(edits.Remove("b"))

    @pytest.mark.parametrize(
        ("entries", "prelude", "reason"),
        [
            ('*[Slide(n) for n in "ab"],\n', "", "from a starred entry"),
            ('Slide("a"),  # one\n   # two\nSlide("b"),\n', "", "indented"),
            ('*[Slide("a"), Slide("b")],\n', "", "from a starred entry"),
            ("*pair(),\n", '\ndef pair():\n    return [Slide("a")]\n', "starred entry"),
            ('*[],\nSlide("a"),\n*[Slide("b")],\n', "", "starred entry"),
            ('Slide("a"),\n', "", "the only entry"),
            ('Slide("a"), Slide("b")\n', "", "one entry per line"),
            ('(Slide("a")),\nSlide("b"),\n', "", "one entry per line"),
            ('Slide("a"),\nSlide("b")\n', "", "one entry per line"),
            (
                'Slide("a"),\nSlide("b", title=str(uuid4())),\n',
                "from uuid import uuid4\n",
                "differs on every run",
            ),
        ],
    )
    def test_code_it_leaves_alone(
        self, entries: str, prelude: str, reason: str, tmp_path: Path
    ) -> None:
        name = "b" if entries.endswith('Slide("b")\n') else "a"
        module = _load(tmp_path, _in_main(entries, prelude))

        with pytest.raises(MergeError, match=reason):
            _ = _draft(module).merged(edits.Remove(name))

    @pytest.mark.parametrize("stop", ["raise ValueError", "raise SystemExit"])
    def test_a_deck_that_refuses_the_change(self, stop: str, tmp_path: Path) -> None:
        source = _in_main('Slide("a"),\nSlide("b"),\n')
        source += f"\n\nif len(main().slides) != 2:\n    {stop}\n"

        with pytest.raises(MergeError, match="does not run"):
            _ = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

    def test_a_one_line_list_without_spaces(self, tmp_path: Path) -> None:
        source = _one_line("[Slide('a'),Slide('b')]")

        with pytest.raises(MergeError, match="ruff format"):
            _ = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

    def test_an_anchor_outside_the_list(self, tmp_path: Path) -> None:
        entries = 'Slide("a"),\n*[\n    Slide("b"),\n],\n'

        with pytest.raises(MergeError, match="'b' comes from a starred entry"):
            _ = _draft(_load(tmp_path, _in_main(entries))).merged(
                edits.Move("a", after="b")
            )

    def test_a_line_that_ruff_would_join_with_others(self, tmp_path: Path) -> None:
        source = (
            "from inkflow import Deck, Slide\n\n\ndef main() -> Deck:\n"
            + "    return Deck(\n        slides=[Slide('a'), Slide('b')]\n    )\n"
        )
        draft = _draft(_load(tmp_path, source))

        with pytest.raises(MergeError, match="new layout"):
            _ = draft.merged(edits.Remove("a"))
        assert "[Slide('b'), Slide('a')]" in (
            draft.merged(edits.Move("a", after="b")).module.source
        )

    def test_an_edit_class_of_the_author(self, tmp_path: Path) -> None:
        class Drop(edits.Remove): ...

        module = _load(tmp_path, _in_main('Slide("a"),\nSlide("b"),\n'))

        with pytest.raises(MergeError, match="Drop is never merged"):
            _ = _draft(module).merged(Drop("a"))


class TestWhichList:
    """The list that is changed is the one in the call that made the deck."""

    @pytest.mark.parametrize(
        "code",
        [
            "def main():\n    return Deck(slides=[LIST])",
            "def main():\n    return inkflow.Deck(\n        slides=[LIST],\n    )",
            "def main():\n    deck = Deck(overlays=[], slides=[LIST])\n    return deck",
            "def talk(title):\n    return Deck(title=title, slides=[LIST])\n\n\n"
            + "def main():\n    return talk('A')\n\n\nHANDOUT = talk('B')",
            "def main():\n    if SHORT:\n        return Deck(slides=[Slide('a')])\n"
            + "    return Deck(slides=[LIST])",
            "class Talk(Deck): ...\n\n\ndef main():\n    return Talk(slides=[LIST])",
            "def same(main):\n    return lambda: main()\n\n\n"
            + "@same\ndef main():\n    return Deck(slides=[LIST])",
        ],
    )
    def test_the_list_that_made_the_deck(self, code: str, tmp_path: Path) -> None:
        source = self._source(code)

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.module.source == source.replace('Slide("a"), ', "")

    @pytest.mark.parametrize(
        "code",
        [
            "SLIDES = [LIST]\ndef main():\n    return Deck(slides=SLIDES)",
            "def main():\n    return Deck(slides=[] + [LIST])",
            "def main():\n    return Deck(slides=[] if SHORT else [LIST])",
            "def pick(slides):\n    return Deck(slides=slides)\n"
            + "def main():\n    return pick(slides=[LIST])",
            "def main():\n"
            + "    return dataclasses.replace(Deck(slides=[]), slides=[LIST])",
        ],
    )
    def test_a_list_that_is_not_written_out_there(
        self, code: str, tmp_path: Path
    ) -> None:
        module = _load(tmp_path, self._source(code))
        assert _names(module.deck) == ["a", "b"]

        with pytest.raises(MergeError, match="not made by a"):
            _ = _draft(module).merged(edits.Remove("a"))

    def test_a_deck_that_changes_its_slides_afterwards(self, tmp_path: Path) -> None:
        code = (
            "def main():\n    deck = Deck(slides=[LIST])\n    deck.slides.reverse()\n"
        )
        module = _load(tmp_path, self._source(code + "    return deck"))
        assert _names(module.deck) == ["b", "a"]

        with pytest.raises(MergeError, match="gives another deck"):
            _ = _draft(module).merged(edits.Remove("a"))

    @staticmethod
    def _source(code: str) -> str:
        code = code.replace("LIST", 'Slide("a"), Slide("b")')
        imports = (
            "import dataclasses\n\nimport inkflow\nfrom inkflow import Deck, Slide"
        )
        return f"{imports}\n\nSHORT = False\n\n\n{code}\n"

    def test_a_deck_that_starts_from_another_edited_one(self, tmp_path: Path) -> None:
        code = (
            "@edits.apply([edits.Remove('a'), edits.Move('gone', after='b')])\n"
            + "def long():\n    return Deck(slides=[LIST])\n\n\ndef main():\n"
            + "    return Deck(slides=[Slide('x'), Slide('y'), *long().slides])"
        )
        source = self._source(code).replace("Deck, Slide\n", "Deck, Slide, edits\n")
        draft = _draft(_load(tmp_path, source))

        assert _names(draft.merged(edits.Remove("x")).deck) == ["y", "b"]

        source = source.replace(
            "    return Deck(slides=[Slide('x'), Slide('y'), *long().slides])",
            "    deck = long()\n    deck.slides.append(Slide('x'))\n    return deck",
        )
        draft = _draft(_load(tmp_path, source))

        with pytest.raises(MergeError):
            _ = draft.merged(edits.Remove("x"))
        assert _names(draft.recorded(edits.Remove("x")).deck) == ["b"]

    def test_an_edit_skipped_in_the_other_deck_does_not_matter(
        self, tmp_path: Path
    ) -> None:
        source = self._source(
            "@edits.apply([edits.Move('gone', after='b')])\ndef long():\n"
            + "    return Deck(slides=[LIST])\n\n\ndef main():\n    return long()"
        ).replace("Deck, Slide\n", "Deck, Slide, edits\n")

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.module.source == source.replace('Slide("a"), ', "")

    def test_a_deck_that_uses_the_name_edits(self, tmp_path: Path) -> None:
        source = self._source(
            "edits = 3\n\n\ndef main():\n    return Deck(slides=[LIST])"
        )

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.text == source.replace('Slide("a"), ', "")

    def test_a_deck_that_cannot_be_compared(self, tmp_path: Path) -> None:
        source = self._source(
            "@dataclasses.dataclass\nclass Talk(Deck):\n    room: object = None\n\n\n"
            + "def main():\n    return Talk(room=object(), slides=[LIST])"
        )

        with pytest.raises(MergeError, match="cannot be checked"):
            _ = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))


class TestWhichEntry:
    @pytest.mark.parametrize(
        "entry",
        [
            "make('b')",
            "B",
            "Slide('b') if B else Slide('c')",
            "Slide('b', title=str(date.today()))",
        ],
    )
    def test_any_code_that_makes_one_slide_moves_as_it_is(
        self, entry: str, tmp_path: Path
    ) -> None:
        prelude = (
            "from datetime import date\n\n\ndef make(name):\n    return Slide(name)\n"
            + "\n\nB = Slide('b')\n"
        )
        source = _in_main(f"Slide('a'),\n{entry},\n", prelude)

        draft = _draft(_load(tmp_path, source)).merged(edits.Move("b", before="a"))

        assert draft.module.source == _in_main(f"{entry},\nSlide('a'),\n", prelude)

    def test_entries_before_and_after_a_loop(self, tmp_path: Path) -> None:
        loop = "*[Slide(name) for name in 'xyz'],\n"
        source = _in_main(f"Slide('a'),\nSlide('b'),\n{loop}Slide('c'),\n")

        draft = _draft(_load(tmp_path, source)).merged(edits.Move("b", after="c"))

        assert draft.module.source == _in_main(
            f"Slide('a'),\n{loop}Slide('c'),\nSlide('b'),\n"
        )


_MIXED = _in_main('Slide("a"),\nSlide("b"),\nSlide("c"),\n*[Slide(n) for n in "xy"],\n')


class TestPending:
    """Merging into a deck that has ``EDITS`` already."""

    def _with_edits(self, tmp_path: Path, *pending: Edit) -> DeckDraft:
        module = _load(tmp_path, _MIXED)
        _ = module.path.write_bytes(module.with_edits(pending).encode())
        return _draft(DeckModule.load(module.path))

    def test_the_new_place_of_a_slide_replaces_the_older_one(
        self, tmp_path: Path
    ) -> None:
        draft = self._with_edits(tmp_path, edits.Move("a", after="x"))

        draft = draft.merged(edits.Move("a", after="b"))

        assert draft.pending == ()
        assert _names(DeckModule.load(tmp_path / "deck.py").deck) == list("bcxay")
        assert _names(draft.module.deck) == list("bacxy")
        assert "EDITS" not in draft.text

    def test_removing_a_slide_that_an_older_edit_moved(self, tmp_path: Path) -> None:
        draft = self._with_edits(tmp_path, edits.Move("a", after="x"))

        draft = draft.merged(edits.Remove("a"))

        assert draft.pending == ()
        assert _names(draft.module.deck) == list("bcxy")

    def test_a_slide_that_an_older_edit_needs_stays(self, tmp_path: Path) -> None:
        # The move changes nothing, so the decks are equal, but it would be skipped.
        draft = self._with_edits(tmp_path, edits.Move("x", after="c"))

        with pytest.raises(MergeError, match="would be skipped"):
            _ = draft.merged(edits.Remove("c"))

    def test_a_pending_edit_moves_into_the_code(self, tmp_path: Path) -> None:
        in_loop = edits.Move("y", before="x")
        draft = self._with_edits(tmp_path, in_loop, edits.Remove("b"))
        names = _names(draft.deck)

        draft = draft.pending_merged(draft.pending[1])

        assert draft.pending == (in_loop,)
        assert _names(draft.module.deck) == names
        assert 'Slide("b")' not in draft.text
        assert 'edits.Move("y", before="x")' in draft.text

    def test_an_anchor_that_a_later_edit_removes(self, tmp_path: Path) -> None:
        move, remove = edits.Move("a", after="c"), edits.Remove("c")
        draft = self._with_edits(tmp_path, move, remove)

        draft = draft.pending_merged(draft.pending[0])
        draft = draft.pending_merged(draft.pending[0])

        assert draft.pending == ()
        assert _names(draft.module.deck) == list("baxy")

    def test_an_older_edit_that_does_not_matter_any_more(self, tmp_path: Path) -> None:
        draft = self._with_edits(
            tmp_path, edits.Move("x", after="b"), edits.Remove("x")
        )

        draft = draft.merged(edits.Remove("b"))

        assert _names(draft.module.deck) == list("acy")

    def test_an_older_edit_does_not_hide_a_wrong_change(self, tmp_path: Path) -> None:
        source = _one_line('[Slide("a"), Slide("b"), Slide("c")]').replace(
            "    return Deck", "    deck = Deck"
        )
        source += '    deck.slides.insert(0, Slide("z"))\n    return deck\n'
        module = _load(tmp_path, source)
        pending = edits.Move("a", after="b"), edits.Move("b", after="c")
        _ = module.path.write_bytes(module.with_edits(pending).encode())
        draft = _draft(DeckModule.load(module.path))

        with pytest.raises(MergeError, match="the changed code gives another deck"):
            _ = draft.pending_merged(draft.pending[0])

    def test_an_older_edit_that_would_move_along(self, tmp_path: Path) -> None:
        draft = self._with_edits(tmp_path, edits.Move("x", after="a"))

        with pytest.raises(MergeError, match="the older edits in EDITS"):
            _ = draft.merged(edits.Move("a", after="b"))

    def test_an_edit_that_is_skipped_warns_only_once(self, tmp_path: Path) -> None:
        with collect_logs(logging.WARNING) as entries:
            draft = self._with_edits(tmp_path, edits.Move("gone", after="a"))
            assert len(entries) == 1
            with pytest.raises(MergeError):
                _ = draft.merged(edits.Remove("b"))

        assert len(entries) == 1

    def test_an_edit_that_only_another_version_applies(self, tmp_path: Path) -> None:
        # With `gone` in the deck, it would also move whatever is changed around `a`.
        draft = self._with_edits(tmp_path, edits.Move("gone", after="a"))

        with pytest.raises(MergeError, match="would be skipped"):
            _ = draft.merged(edits.Move("b", after="a"))
