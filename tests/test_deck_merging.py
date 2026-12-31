from __future__ import annotations

import dataclasses
import logging
import textwrap
from pathlib import Path

import pytest

from inkflow import Slide, animations, edits, transitions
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
        ("edit", "expected"),
        [
            (edits.Remove("b"), 'Slide("a"),\n\n\nSlide("c"),\n'),
            (
                edits.Move("b", before="a"),
                'Slide("b"),\nSlide("a"),\n\n\nSlide("c"),\n',
            ),
            (
                edits.Move("b", after="c"),
                'Slide("a"),\n\n\nSlide("c"),\nSlide("b"),\n',
            ),
        ],
        ids=repr,
    )
    def test_blank_lines_around_a_slide_stay_when_it_goes(
        self, edit: Edit, expected: str, tmp_path: Path
    ) -> None:
        module = _load(
            tmp_path, _in_main('Slide("a"),\n\nSlide("b"),\n\nSlide("c"),\n')
        )

        draft = _draft(module).merged(edit)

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

    def test_an_import_that_only_the_removed_slide_used_stays(
        self, tmp_path: Path
    ) -> None:
        removed = 'Slide("a", svg=Path("a.svg")),\n'
        source = "from pathlib import Path\n\n" + _in_main(f'{removed}Slide("b"),\n')

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.module.source == source.replace(f"            {removed}", "")

    @pytest.mark.parametrize("comment", ["# two", "               # two"])
    def test_a_comment_with_another_indentation_stays(
        self, comment: str, tmp_path: Path
    ) -> None:
        source = _in_main('Slide("a"),  # one\nCOMMENT\nSlide("b"),\nSlide("c"),\n')
        source = source.replace(" " * 12 + "COMMENT", comment)

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("b"))

        assert draft.module.source == source.replace('            Slide("b"),\n', "")
        assert draft.removed_comments == ()

    def test_the_last_entry_can_lack_a_comma(self, tmp_path: Path) -> None:
        source = _in_main('Slide("a"),\n# About b.\nSlide("b")  # beside b\n')
        draft = _draft(_load(tmp_path, source))

        moved = draft.merged(edits.Move("b", before="a"))
        removed = draft.merged(edits.Remove("b"))

        assert moved.module.source == _in_main(
            '# About b.\nSlide("b"),  # beside b\nSlide("a"),\n'
        )
        assert removed.module.source == _in_main('Slide("a"),\n')
        assert removed.removed_comments == ("# About b.", "# beside b")

    def test_the_only_slide_can_go(self, tmp_path: Path) -> None:
        on_one_line = _draft(_load(tmp_path, _one_line('[Slide("a")]')))
        on_its_own = _draft(_load(tmp_path, _in_main('Slide("a"),\n')))

        for draft, expected in (
            (on_one_line, _one_line("[]")),
            (on_its_own, _in_main("")),
        ):
            assert draft.merged(edits.Remove("a")).module.source == expected

    def test_a_one_line_list_without_spaces(self, tmp_path: Path) -> None:
        source = _one_line("[Slide('a'),Slide('b'),Slide('c'),]")

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.module.source == _one_line("[Slide('b'), Slide('c')]")

    def test_a_one_line_list_inside_a_call_that_is_split(self, tmp_path: Path) -> None:
        source = _one_line("[Slide('a'), Slide('b')]").replace(
            "slides=[Slide('a'), Slide('b')]",
            "\n        slides=[Slide('a'), Slide('b')]\n    ",
        )

        draft = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

        assert draft.module.source == source.replace("Slide('a'), ", "")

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


_LONG_LINES = [
    'return Deck(slides=[LIST], title="A talk", **OPTIONS)',
    "return copy(Deck(slides=[LIST]))",
    "return Deck(  # note\n        slides=[LIST]\n    )",
    "return Deck(\n        slides=[LIST],\n    )",
    "return Deck(slides=[LIST])  # note",
    "return Deck(slides=[LIST], )",
    "deck = Deck(slides=[LIST])\n    return deck",
]


class TestAdded:
    @pytest.mark.parametrize(
        ("edit", "expected"),
        [
            (edits.Add(Slide("x"), before="b"), "A,\n\nX,\n# About b.\nB,  # b\n"),
            (edits.Add(Slide("x"), after="a"), "A,\nX,\n\n# About b.\nB,  # b\n"),
            (edits.Add(Slide("x")), "A,\n\n# About b.\nB,  # b\nX,\n"),
        ],
        ids=repr,
    )
    def test_the_place(self, edit: Edit, expected: str, tmp_path: Path) -> None:
        def entries(template: str) -> str:
            for name in "ABX":
                template = template.replace(f"{name},", f'Slide("{name.lower()}"),')
            return _in_main(template)

        module = _load(tmp_path, entries("A,\n\n# About b.\nB,  # b\n"))

        assert _draft(module).merged(edit).module.source == entries(expected)

    def test_at_the_end_behind_a_loop(self, tmp_path: Path) -> None:
        loop = '*[Slide(name) for name in "ab"],\n'

        draft = _draft(_load(tmp_path, _in_main(loop))).merged(edits.Add(Slide("x")))

        assert draft.module.source == _in_main(f'{loop}Slide("x"),\n')

    def test_what_the_slide_needs_is_imported(self, tmp_path: Path) -> None:
        slide = Slide("x", transition=transitions.Cut())

        draft = _draft(_load(tmp_path, _in_main('Slide("a"),\n'))).merged(
            edits.Add(slide)
        )

        assert draft.module.source == _in_main(
            'Slide("a"),\nSlide("x", transition=transitions.Cut()),\n'
        ).replace("Deck, Slide", "Deck, Slide, transitions", 1)

    def test_a_list_that_stays_on_one_line(self, tmp_path: Path) -> None:
        draft = _draft(_load(tmp_path, _one_line("[]")))

        for name in "ab":
            draft = draft.merged(edits.Add(Slide(name)))

        assert draft.module.source == _one_line('[Slide("a"), Slide("b")]')

    @pytest.mark.parametrize("copy_of", [None, "a"])
    def test_a_place_in_a_list_on_one_line(
        self, copy_of: str | None, tmp_path: Path
    ) -> None:
        module = _load(tmp_path, _one_line("[Slide('a'), Slide('b')]"))

        draft = _draft(module).merged(edits.Add(Slide("x"), after="a"), copy_of)

        assert draft.copy_problem is None
        expected = """[Slide('a'), Slide("x"), Slide('b')]"""
        assert draft.module.source == _one_line(expected)

    @pytest.mark.parametrize("code", _LONG_LINES)
    def test_only_the_list_is_split_if_its_line_gets_too_long(
        self, code: str, tmp_path: Path
    ) -> None:
        first, last = (
            'Slide("a", title="A long title. # Ü")',
            'Slide("b", svg="center")',
        )
        new = 'Slide("a-new-slide-with-a-name")'
        source = (
            "from copy import copy\n\nfrom inkflow import Deck, Slide\n\n"
            + f"OPTIONS = {{}}\n\n\ndef main() -> Deck:\n    {code}\n"
        )
        module = _load(tmp_path, source.replace("LIST", f"{first}, {last}"))

        draft = _draft(module).merged(edits.Add(Slide("a-new-slide-with-a-name")))

        line = next(line for line in source.split("\n") if "LIST" in line)
        indent = line[: -len(line.lstrip())]
        entries = "".join(f"{indent}    {e},\n" for e in (first, last, new))
        assert draft.module.source == source.replace("LIST", f"\n{entries}{indent}")

    def test_a_long_slide_has_one_argument_per_line(self, tmp_path: Path) -> None:
        title = "A title that is too long for one line with the rest"
        slide = Slide("new", svg="content", title=title)

        draft = _draft(_load(tmp_path, _in_main('Slide("a"),\n'))).merged(
            edits.Add(slide)
        )

        new = f'Slide(\n    "new",\n    svg="content",\n    title="{title}",\n),\n'
        assert draft.module.source == _in_main(f'Slide("a"),\n{new}')

    @pytest.mark.parametrize("entries", ["", "# Nothing yet.\n"])
    def test_an_empty_list_over_several_lines(
        self, entries: str, tmp_path: Path
    ) -> None:
        module = _load(tmp_path, _in_main(entries))

        draft = _draft(module).merged(edits.Add(Slide("a")))

        assert draft.module.source == _in_main(f'{entries}Slide("a"),\n')

    def test_behind_an_entry_without_a_comma(self, tmp_path: Path) -> None:
        module = _load(tmp_path, _in_main('Slide("a")  # beside a\n'))

        draft = _draft(module).merged(edits.Add(Slide("b")))

        assert draft.module.source == _in_main('Slide("a"),  # beside a\nSlide("b"),\n')

    def test_a_slide_that_the_code_already_has(self, tmp_path: Path) -> None:
        source = _in_main('Slide("a"),\nSlide("b"),\n')
        module = _load(tmp_path, source)
        draft = DeckDraft(module, (edits.Remove("a"),))

        with pytest.raises(MergeError, match="the code has another slide 'a'"):
            _ = draft.merged(edits.Add(Slide("a", title="Another")))


class TestCopied:
    def _copied(self, tmp_path: Path, entry: str, copied: Slide, rest: str = "") -> str:
        """The entry that a copy of the slide ``a`` gets."""
        prelude = (
            '\nTITLE = "A"\nA = "a"\n\n\ndef make(name):\n    return Slide(name)\n'
        )
        source = _in_main(f"{entry},\n{rest}", prelude).replace(
            "from inkflow",
            "import pathlib\nfrom pathlib import Path\n\nfrom inkflow",
            1,
        )
        module = _load(tmp_path, source)
        draft = _draft(module).merged(edits.Add(copied, after="a"), copy_of="a")
        lines = draft.module.source.split("\n")
        for line in source.split("\n"):
            if line in lines:
                lines.remove(line)
        return textwrap.dedent("\n".join(lines))

    @pytest.mark.parametrize(
        ("entry", "copied", "expected"),
        [
            (
                'Slide("a", title=TITLE)',
                Slide("b", title="A"),
                'Slide("b", title=TITLE),',
            ),
            ("Slide('a')", Slide("b"), 'Slide("b"),'),
            ('Slide("a", )', Slide("b"), 'Slide("b", ),'),
            ('Slide(title="ü", name="a")', Slide("b", title="ü"), None),
            (
                'Slide("a", md=Path("x/ü.md"), title=TITLE)',
                Slide("b", md=Path("x/b.md"), title="A"),
                'Slide("b", md=Path("x/b.md"), title=TITLE),',
            ),
            (
                'Slide("a", svg=Path("a.svg"), md=Path("a.md"), title=TITLE)',
                Slide("a-2", svg=Path("a-2.svg"), md=Path("a-2.md"), title="A"),
                'Slide("a-2", svg=Path("a-2.svg"), md=Path("a-2.md"), title=TITLE),',
            ),
            (
                "Slide('a', Path('./x/a.svg'))",
                Slide("b", Path("x/b.svg")),
                'Slide("b", Path("x/b.svg")),',
            ),
            (
                'Slide("a", notes=pathlib.Path("a.md"))',
                Slide("b", notes=Path("b.md")),
                'Slide("b", notes=Path("b.md")),',
            ),
            ('Slide("" "a")', Slide("b"), 'Slide("b"),'),
            (
                'Slide(\n    name=("a"\n    ""), title=TITLE,\n)',
                Slide("b", title="A"),
                'Slide(\n    name=("b"), title=TITLE,\n),',
            ),
            # Written anew, because the text cannot be changed safely.
            ("Slide(A)", Slide("b"), 'Slide("b"),'),
            ("make('a')", Slide("b"), 'Slide("b"),'),
            ("Slide('a')", Slide("'"), 'Slide("\'"),'),
            (
                'Slide("a", md=Path("x") / "a.md")',
                Slide("b", md=Path("x/b.md")),
                'Slide("b", md=Path("x/b.md")),',
            ),
            (
                'Slide("a", md=Path("x", "a.md"))',
                Slide("b", md=Path("x/b.md")),
                'Slide("b", md=Path("x/b.md")),',
            ),
            (
                'Slide(("a" if A else "x"), title="A")',
                Slide("b", title="A"),
                'Slide("b", title="A"),',
            ),
        ],
    )
    def test_the_code_of_the_original(
        self, entry: str, copied: Slide, expected: str | None, tmp_path: Path
    ) -> None:
        if expected is None:
            expected = entry.replace('"a"', '"b"') + ","
        assert self._copied(tmp_path, entry, copied) == expected

    def test_one_argument_per_line(self, tmp_path: Path) -> None:
        entry = """\
Slide(
    "a",  # the drawing
    # Slowly.
    animations=[animations.FadeIn("x", duration=2)],
)"""
        source = _in_main(f"# About a.\n{entry},  # beside a\n").replace(
            "Deck, Slide", "Deck, Slide, animations", 1
        )
        copied = Slide("b", animations=[animations.FadeIn("x", duration=2)])

        draft = _draft(_load(tmp_path, source)).merged(
            edits.Add(copied, after="a"), copy_of="a"
        )

        new = entry.replace('"a"', '"b"')
        expected = _in_main(f"# About a.\n{entry},  # beside a\n{new},\n")
        assert draft.module.source == expected.replace(
            "Deck, Slide", "Deck, Slide, animations", 1
        )

    def test_a_shorter_name_with_one_argument_per_line(self, tmp_path: Path) -> None:
        entry = 'Slide(\n    "long-name",  # note\n    title=TITLE,  # x\n)'
        source = _in_main(f"{entry},\n", '\nTITLE = "A"\n')

        draft = _draft(_load(tmp_path, source)).merged(
            edits.Add(Slide("b", title="A"), after="long-name"),
            copy_of="long-name",
        )

        copied = entry.replace("long-name", "b")
        assert draft.copy_problem is None
        assert draft.module.source == _in_main(
            f"{entry},\n{copied},\n", '\nTITLE = "A"\n'
        )

    def test_a_line_that_was_too_long_before(self, tmp_path: Path) -> None:
        title = "A title " * 10
        entry = f'Slide(\n    "a",\n    title=TITLE\n    + "{title}",\n)'
        prelude = '\nTITLE = "A"\n'
        module = _load(tmp_path, _in_main(f"{entry},\n", prelude))
        copied = Slide("b", title=f"A{title}")

        draft = _draft(module).merged(edits.Add(copied, after="a"), copy_of="a")

        assert draft.copy_problem is None
        assert draft.module.source.count(title) == 2

    @pytest.mark.parametrize("name", ["b", "a-much-longer-name-than-the-old-one"])
    def test_the_line_breaks_of_the_original_stay(
        self, name: str, tmp_path: Path
    ) -> None:
        title = "A title that fills a line."
        entry = f'Slide(\n    "aa", svg="content", title="{title}", font_size=20\n)'
        copied = Slide(name, svg="content", title=title, font_size=20)

        draft = _draft(_load(tmp_path, _in_main(f"{entry},\n"))).merged(
            edits.Add(copied, after="aa"), copy_of="aa"
        )

        assert draft.copy_problem is None
        assert draft.module.source == _in_main(
            f"{entry},\n{entry.replace('aa', name)},\n"
        )


class TestNotMerged:
    @pytest.mark.parametrize(
        ("entries", "prelude", "reason"),
        [
            ('*[Slide(n) for n in "ab"],\n', "", "from a starred entry"),
            ('*[Slide("a"), Slide("b")],\n', "", "from a starred entry"),
            ("*pair(),\n", '\ndef pair():\n    return [Slide("a")]\n', "starred entry"),
            ('*[],\nSlide("a"),\n*[Slide("b")],\n', "", "starred entry"),
            ('Slide("a"), Slide("b")\n', "", "shares a line"),
            ('(Slide("a")),\nSlide("b"),\n', "", "shares a line"),
            ('Slide("a"),\nSlide("b")\n,\n', "", "shares a line"),
            ('Slide("a"),\n(\n    Slide("b")\n)\n', "", "has parentheses"),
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
        module = _load(tmp_path, _in_main(entries, prelude))

        with pytest.raises(MergeError, match=reason):
            _ = _draft(module).merged(edits.Remove("a"))

    @pytest.mark.parametrize("stop", ["raise ValueError", "raise SystemExit"])
    def test_a_deck_that_refuses_the_change(self, stop: str, tmp_path: Path) -> None:
        source = _in_main('Slide("a"),\nSlide("b"),\n')
        source += f"\n\nif len(main().slides) != 2:\n    {stop}\n"

        with pytest.raises(MergeError, match="does not run"):
            _ = _draft(_load(tmp_path, source)).merged(edits.Remove("a"))

    def test_an_anchor_outside_the_list(self, tmp_path: Path) -> None:
        entries = 'Slide("a"),\n*[\n    Slide("b"),\n],\n'

        with pytest.raises(MergeError, match="'b' comes from a starred entry"):
            _ = _draft(_load(tmp_path, _in_main(entries))).merged(
                edits.Move("a", after="b")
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

    def test_an_added_slide_moves_into_the_code(self, tmp_path: Path) -> None:
        draft = self._with_edits(
            tmp_path, edits.Add(Slide("new")), edits.Move("new", after="a")
        )
        names = _names(draft.deck)

        for edit in draft.pending:
            draft = draft.pending_merged(edit)

        assert draft.pending == ()
        assert _names(draft.module.deck) == names == ["a", "new", *"bcxy"]
        assert draft.text == _MIXED.replace(
            'Slide("a"),\n', 'Slide("a"),\n            Slide("new"),\n'
        ).replace("Deck, Slide", "Deck, Slide, edits", 1)

    @pytest.mark.parametrize(
        "pending",
        [
            (edits.Add(Slide("new"), after="x"), edits.Move("y", before="new")),
            (edits.Add(Slide("new")), edits.Add(Slide("z"), after="new")),
        ],
        ids=repr,
    )
    def test_an_added_slide_that_another_edit_needs_stays(
        self, pending: tuple[Edit, ...], tmp_path: Path
    ) -> None:
        draft = self._with_edits(tmp_path, *pending)
        names = _names(draft.deck)

        draft = draft.recorded(edits.Remove("new"))

        assert draft.pending[-1] == edits.Remove("new")
        assert _names(draft.deck) == [name for name in names if name != "new"]

    def test_removing_a_slide_of_the_code_is_recorded(self, tmp_path: Path) -> None:
        # The list also has an entry for a new slide with that name, which is skipped.
        draft = self._with_edits(tmp_path, edits.Add(Slide("x", title="Skipped")))

        draft = draft.recorded(edits.Remove("x"))

        assert draft.pending[-1] == edits.Remove("x")
        assert "x" not in _names(draft.deck)

    def test_a_skipped_new_slide_is_not_lost_by_a_move(self, tmp_path: Path) -> None:
        draft = self._with_edits(tmp_path, edits.Add(Slide("a", svg="content")))

        with pytest.raises(MergeError, match="would be skipped"):
            _ = draft.merged(edits.Move("a", after="b"))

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


class TestChanged:
    def _changed(self, tmp_path: Path, entries: str, *new_edits: Edit) -> str:
        draft = _draft(_load(tmp_path, _in_main(entries, 'TITLE = "T"\n')))
        for edit in new_edits:
            draft = draft.merged(edit)
        assert draft.pending == ()
        return draft.module.source

    def test_a_long_line_gets_one_argument_per_line(self, tmp_path: Path) -> None:
        title = "A title that needs a lot of space on its line."

        source = self._changed(
            tmp_path,
            'Slide("a", svg="content"),  # beside a\n',
            edits.ChangeSlide("a", title=title),
        )

        entry = f'Slide(\n    "a",\n    svg="content",\n    title="{title}",\n)'
        assert f"{textwrap.indent(entry, ' ' * 12)},  # beside a\n" in source

    def test_a_long_list_on_one_line_is_split_before_its_slides(
        self, tmp_path: Path
    ) -> None:
        title = "A title that needs a lot of space."
        source = _one_line('[Slide("a"), Slide("b", svg="content"), Slide("c")]')

        draft = _draft(_load(tmp_path, source)).merged(
            edits.ChangeSlide("b", title=title)
        )

        entry = f'Slide("b", svg="content", title="{title}")'
        assert f"\n        {entry},\n" in draft.module.source
        assert draft.merged(edits.Move("c", before="a")).pending == ()

    def test_a_default_is_not_written(self, tmp_path: Path) -> None:
        source = self._changed(
            tmp_path,
            'Slide("a", title="A", visible=False),\n',
            edits.ChangeSlide("a", title=None, visible=True),
        )

        assert source == _in_main('Slide("a"),\n', 'TITLE = "T"\n')

    def test_what_a_value_needs_is_imported(self, tmp_path: Path) -> None:
        push = transitions.Push(duration=0.8)

        source = self._changed(
            tmp_path,
            'Slide("a"),\n',
            edits.ChangeSlide("a", svg=Path("a.svg"), transition=push),
        )

        assert "from inkflow import Deck, Slide, transitions\n" in source
        assert "from pathlib import Path\n" in source
        assert "transition=transitions.Push(duration=0.8))" in source

    def test_settings_of_the_deck_stand_above_the_slides(self, tmp_path: Path) -> None:
        source = self._changed(
            tmp_path, 'Slide("a"),\n', edits.ChangeDeck(title="Talk", font_size=30)
        )

        settings = '        title="Talk",\n        font_size=30,\n'
        assert f"return Deck(\n{settings}        slides=[\n" in source

    def test_the_deck_changes_even_if_its_slides_are_computed(
        self, tmp_path: Path
    ) -> None:
        module = _load(tmp_path, _one_line('[Slide(n) for n in "ab"]'))

        draft = _draft(module).merged(edits.ChangeDeck(font_size=30))

        assert "Deck(font_size=30, slides=[Slide(n) for" in draft.module.source

    @pytest.mark.parametrize(
        ("entry", "reason"),
        [
            ('Slide("a", title=TITLE)', "computes title"),
            ('*[Slide(name) for name in "a"]', "starred entry"),
            ('dict(a=Slide("a"))["a"]', "not written as `Slide"),
            ('Slide("a", **{"title": "x"})', "does not run"),
            ('Slide("a", title="New")', "nothing to change in the code"),
        ],
    )
    def test_code_it_leaves_alone(
        self, entry: str, reason: str, tmp_path: Path
    ) -> None:
        module = _load(tmp_path, _in_main(f"{entry},\n", 'TITLE = "T"\n'))

        with pytest.raises(MergeError, match=reason):
            _ = _draft(module).merged(edits.ChangeSlide("a", title="New"))


class TestChangesInTheList:
    """The slides come from a loop, so every change goes into ``EDITS``."""

    @pytest.mark.parametrize(
        ("older", "newer", "expected"),
        [
            # A change of the same settings replaces the older one.
            (
                [edits.ChangeSlide("a", title="A")],
                edits.ChangeSlide("a", title="B", font_size=2),
                [edits.ChangeSlide("a", title="B", font_size=2)],
            ),
            (
                [edits.ChangeSlide("a", title="A", font_size=2)],
                edits.ChangeSlide("a", title="B"),
                [
                    edits.ChangeSlide("a", title="A", font_size=2),
                    edits.ChangeSlide("a", title="B"),
                ],
            ),
            (
                [edits.ChangeSlide("b", title="A"), edits.Move("a", after="b")],
                edits.ChangeSlide("a", title="B"),
                [
                    edits.ChangeSlide("b", title="A"),
                    edits.Move("a", after="b"),
                    edits.ChangeSlide("a", title="B"),
                ],
            ),
            # Back to what the code says.
            (
                [edits.ChangeSlide("a", title="A")],
                edits.ChangeSlide("a", title=None),
                [],
            ),
            # An added slide takes its settings along.
            (
                [edits.Add(Slide("x")), edits.ChangeSlide("x", title="A")],
                edits.Remove("x"),
                [],
            ),
        ],
    )
    def test_what_stays(
        self, older: list[Edit], newer: Edit, expected: list[Edit], tmp_path: Path
    ) -> None:
        draft = _draft(_load(tmp_path, _one_line('[Slide(n) for n in "ab"]')))
        for edit in older:
            draft = draft.recorded(edit)

        assert draft.recorded(newer).pending == tuple(expected)

    def test_a_move_in_the_code_keeps_the_changed_settings(
        self, tmp_path: Path
    ) -> None:
        draft = _draft(_load(tmp_path, _one_line('[Slide("a"), Slide("b")]')))
        change = edits.ChangeSlide("a", title="A")

        moved = draft.recorded(change).merged(edits.Move("a", after="b"))

        assert moved.pending == (change,)
        assert _names(moved.deck) == ["b", "a"]

    def test_a_change_in_the_code_replaces_one_in_the_list(
        self, tmp_path: Path
    ) -> None:
        draft = _draft(_load(tmp_path, _one_line('[Slide("a")]')))

        changed = draft.recorded(edits.ChangeSlide("a", title="A")).merged(
            edits.ChangeSlide("a", title="B")
        )

        assert changed.pending == ()
        assert 'Slide("a", title="B")' in changed.module.source

    def test_a_change_that_the_code_has_by_now_goes(self, tmp_path: Path) -> None:
        change = edits.ChangeSlide("a", title="A")
        draft = _draft(_load(tmp_path, _one_line('[Slide("a", title="A")]')))

        listed = dataclasses.replace(draft, pending=(change,))

        assert listed.pending_merged(change).pending == ()

    def test_a_change_stays_out_of_the_code_if_an_older_one_hides_it(
        self, tmp_path: Path
    ) -> None:
        draft = _draft(_load(tmp_path, _one_line('[Slide("a")]')))
        older = edits.ChangeSlide("a", title="A", font_size=2)

        with pytest.raises(MergeError, match="older edits in EDITS"):
            _ = draft.recorded(older).merged(edits.ChangeSlide("a", title="B"))
