# ruff: noqa: E501  (expected source is laid out for the top level, 88 wide)
from __future__ import annotations

import codecs
import dataclasses
import subprocess
import sys
import textwrap
from collections.abc import Sequence
from pathlib import Path
from typing import cast

import pytest

from inkflow import (
    Deck,
    Direction,
    Easing,
    Image,
    Slide,
    Theme,
    Trigger,
    animations,
    edits,
    transitions,
)
from inkflow.deck_writer import (
    DECK_MODULE,
    EDITS_COMMENT,
    DeckModule,
    Import,
    RenderedValue,
    WriteError,
    render_value,
    structure,
)
from inkflow.edits import Edit


@dataclasses.dataclass
class External(transitions.Transition):
    """A transition from another package, imported by its module path."""


def _render(deck: Deck) -> RenderedValue:
    """Render ``deck`` and check that the source evaluates back to it."""
    rendered = render_value(deck, head="return ")
    imports = "".join(f"from {i.module} import {i.name}\n" for i in rendered.imports)
    body = render_value(deck, "    ", "return ").lines
    namespace: dict[str, object] = {}
    exec(imports + "def main():\n" + "\n".join(body), namespace)
    main = namespace["main"]
    assert callable(main)
    assert structure(main()) == structure(deck)
    return rendered


def _source(deck: Deck) -> str:
    """The source of ``return <deck>`` at the top level, checked by `_render`."""
    return "\n".join(_render(deck).lines) + "\n"


class TestLayout:
    def test_a_deck_that_fits_stays_on_one_line(self) -> None:
        assert _source(Deck(slides=[Slide("a")])) == (
            'return Deck(slides=[Slide("a")])\n'
        )

    def test_a_single_item_is_split_inside_its_bracket(self) -> None:
        cue = animations.SlideIn("box", direction=Direction.DOWN, distance=300)

        assert _source(Deck(slides=[Slide("diagram", animations=[cue])])) == (
            textwrap.dedent(
                """\
                return Deck(
                    slides=[
                        Slide(
                            "diagram",
                            animations=[
                                animations.SlideIn("box", direction=Direction.DOWN, distance=300)
                            ],
                        )
                    ]
                )
                """
            )
        )

    def test_several_items_go_one_per_line(self) -> None:
        deck = Deck(
            slides=[Slide("a"), Slide("b")],
            transition=transitions.Crossfade(),
            title="A talk with a title long enough to split the deck",
        )

        assert _source(deck) == textwrap.dedent(
            """\
            return Deck(
                slides=[Slide("a"), Slide("b")],
                transition=transitions.Crossfade(),
                title="A talk with a title long enough to split the deck",
            )
            """
        )

    def test_a_list_that_is_split_has_one_item_per_line(self) -> None:
        cues: list[animations.Cue] = [
            animations.FadeIn("the-first-box"),
            animations.FadeIn("another-box"),
        ]

        assert _source(Deck(slides=[Slide("diagram", animations=cues)])) == (
            textwrap.dedent(
                """\
                return Deck(
                    slides=[
                        Slide(
                            "diagram",
                            animations=[
                                animations.FadeIn("the-first-box"),
                                animations.FadeIn("another-box"),
                            ],
                        )
                    ]
                )
                """
            )
        )

    def test_a_multi_line_string_stays_inside_its_call(self) -> None:
        deck = Deck(slides=[Slide("a", md="# Title\n\nBody\n")])

        assert _source(deck) == (
            "return Deck(\n"
            "    slides=[\n"
            "        Slide(\n"
            '            "a",\n'
            '            md="""\\\n'
            "# Title\n"
            "\n"
            "Body\n"
            '""",\n'
            "        )\n"
            "    ]\n"
            ")\n"
        )


class TestValues:
    def test_defaults_are_left_out_and_required_fields_are_positional(self) -> None:
        slide = Slide(
            name="a",
            visible=True,
            animations=[animations.SlideIn(element="x", distance=60)],
            transition=transitions.Cut(duration=0.0),
        )

        assert _source(Deck(slides=[slide])) == textwrap.dedent(
            """\
            return Deck(
                slides=[
                    Slide("a", animations=[animations.SlideIn("x")], transition=transitions.Cut())
                ]
            )
            """
        )

    def test_imports_are_what_the_source_names(self) -> None:
        deck = Deck(
            slides=[
                Slide(
                    "a",
                    zones={"media": Image("photo.jpg")},
                    transition=transitions.Push(direction=Direction.UP),
                )
            ]
        )

        assert _render(deck).imports == {
            Import("inkflow", name)
            for name in ("Deck", "Direction", "Image", "Slide", "transitions")
        }

    @pytest.mark.parametrize(
        "text",
        [
            "plain",
            'with "double" quotes',
            "with 'single' quotes",
            "# Title\n\nBody\n",
            'Ends in a quote "\n',
            "No trailing newline\nhere",
            'Three """ quotes\n',
            'Ends in three\n"""',
            'Ends in five\n"""""',
            'Ends in a backslash and a quote\n\\"',
            "A backslash \\ and a tab\t\n",
        ],
    )
    def test_strings(self, text: str) -> None:
        _ = _render(Deck(slides=[Slide("a", title=text, notes=text)]))

    def test_a_path_is_written_with_its_import(self) -> None:
        deck = Deck(slides=[Slide("a", md=Path("text/a.md"))])

        assert 'Slide("a", md=Path("text/a.md"))' in _source(deck)
        assert Import("pathlib", "Path") in _render(deck).imports
        for other in ("text/a.md", Path("text/b.md")):
            assert structure(deck) != structure(Deck(slides=[Slide("a", md=other)]))

    def test_easings_and_triggers(self) -> None:
        cues: list[animations.Cue] = [
            animations.FadeIn("a", Trigger.WITH_PREVIOUS, easing=Easing.LINEAR),
            animations.FadeIn(
                "b", Trigger.at(3), easing=Easing.cubic_bezier(0, 1, 0, 1)
            ),
            animations.FadeIn("c", easing=Easing.raw("steps(4, end)")),
        ]

        source = _source(Deck(slides=[Slide("s", animations=cues)]))

        assert "trigger=Trigger.WITH_PREVIOUS, easing=Easing.LINEAR" in source
        assert "trigger=Trigger.at(3), easing=Easing.cubic_bezier(0, 1, 0, 1)" in source
        assert 'easing=Easing.raw("steps(4, end)")' in source


class TestSpelling:
    def test_a_class_defined_in_deck_py_is_named_without_an_import(self) -> None:
        @dataclasses.dataclass
        class Flip(transitions.Transition):
            axis: str = "horizontal"

        Flip.__module__ = DECK_MODULE
        Flip.__qualname__ = "Flip"

        rendered = render_value(Deck(transition=Flip(axis="vertical")))

        assert rendered.lines == ['Deck(transition=Flip(axis="vertical"))']
        assert rendered.imports == {Import("inkflow", "Deck")}

    def test_a_class_from_another_package_is_imported_from_its_module(self) -> None:
        rendered = _render(Deck(transition=External()))

        assert Import(__name__, "External") in rendered.imports

    def test_a_class_without_a_name_to_import_is_refused(self) -> None:
        @dataclasses.dataclass
        class Warp(transitions.Transition):
            pass

        with pytest.raises(WriteError, match="Warp"):
            _ = render_value(Deck(transition=Warp()))

    def test_a_number_python_cannot_write_is_refused(self) -> None:
        with pytest.raises(WriteError, match="inf"):
            _ = render_value(Deck(transition=transitions.Fade(float("inf"))))

    def test_a_theme_with_state_is_refused(self) -> None:
        theme = Theme()
        vars(theme)["accent"] = "red"
        with pytest.raises(WriteError, match="in the class body"):
            _ = render_value(Deck(theme=theme))

    def test_a_value_that_cannot_be_compared_is_refused(self) -> None:
        with pytest.raises(WriteError, match="object value"):
            _ = structure(object())


_REPO = Path(__file__).resolve().parent.parent
_DECKS = [_REPO / "demo" / "deck.py", *sorted((_REPO / "tests" / "decks").glob("*.py"))]
_EDITS = [edits.Move("a", after="b"), edits.Remove("c")]


def _module(tmp_path: Path, source: str) -> DeckModule:
    path = tmp_path / "deck.py"
    # Bytes, because text mode would write CRLF on Windows.
    _ = path.write_bytes(textwrap.dedent(source).encode())
    return DeckModule.load(path)


def _rewrite(module: DeckModule, changes: Sequence[Edit]) -> DeckModule:
    _ = module.path.write_bytes(module.with_edits(changes).encode())
    return DeckModule.load(module.path)


def _ruff(command: list[str], source: str) -> str:
    # Bytes, not text=True: text mode would encode in the locale's codec on Windows.
    result = subprocess.run(
        [sys.executable, "-m", "ruff", *command, "--stdin-filename", "deck.py", "-"],
        input=source.encode("utf-8"),
        capture_output=True,
        check=True,
    )
    return result.stdout.decode("utf-8")


_PLAIN = '''\
    """My talk."""

    from inkflow import Deck, Slide

    SLIDES = "abc"


    # The whole talk.
    def main() -> Deck:
        # Built in a loop.
        return Deck(slides=[Slide(name) for name in SLIDES])


    # Used by hand.
    def helper() -> None: ...
    '''

_EDITED = '''\
    """My talk."""

    from inkflow import Deck, Slide, edits

    SLIDES = "abc"


    # Changes made with Inkflow on top of main(). Inkflow rewrites this list.
    EDITS = [
        edits.Move("a", after="b"),
        edits.Remove("c"),
    ]


    # The whole talk.
    @edits.apply(EDITS)
    def main() -> Deck:
        # Built in a loop.
        return Deck(slides=[Slide(name) for name in SLIDES])


    # Used by hand.
    def helper() -> None: ...
    '''


class TestLoad:
    def test_a_deck_in_another_encoding_loads(self, tmp_path: Path) -> None:
        path = tmp_path / "deck.py"
        source = '# coding: latin-1\nfrom inkflow import Deck\ndef main(): return Deck(title="é")\n'
        path.write_bytes(source.encode("latin-1"))

        assert DeckModule.load(path).deck.title == "é"

    def test_annotations_are_not_postponed_for_the_author(self, tmp_path: Path) -> None:
        source = (
            "from inkflow import Deck\n\n\ndef f(x: int): ...\n\n\n"
            + 'assert f.__annotations__["x"] is int\n\n\n'
            + "def main():\n    return Deck()\n"
        )

        assert _module(tmp_path, source).deck.slides == []

    def test_the_module_stays_loaded_through_a_write(self, tmp_path: Path) -> None:
        module = _module(tmp_path, _PLAIN)

        _ = module.with_edits(_EDITS)

        assert sys.modules[DECK_MODULE] is module.module

    def test_a_main_that_returns_something_else_is_refused(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(TypeError, match="must return a Deck"):
            _ = _module(tmp_path, "def main(): return 1\n")

    def test_a_deck_without_main_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(AttributeError, match="must define a main"):
            _ = _module(tmp_path, "x = 1\n")


class TestWithEdits:
    def test_the_first_edit_adds_the_list_and_the_decorator(
        self, tmp_path: Path
    ) -> None:
        module = _module(tmp_path, _PLAIN)
        assert module.edits == ()

        edited = _rewrite(module, _EDITS)

        assert edited.source == textwrap.dedent(_EDITED)
        assert edited.edits == tuple(_EDITS)
        assert [slide.name for slide in edited.deck.slides] == ["b", "a"]

    def test_later_edits_replace_only_the_list(self, tmp_path: Path) -> None:
        module = _module(tmp_path, _EDITED)

        written = module.with_edits([edits.Remove("a")])

        assert written == textwrap.dedent(_EDITED).replace(
            '    edits.Move("a", after="b"),\n    edits.Remove("c"),\n',
            '    edits.Remove("a"),\n',
        )

    def test_without_edits_the_list_and_the_decorator_go(self, tmp_path: Path) -> None:
        module = _module(tmp_path, _EDITED)

        assert module.with_edits([]) == textwrap.dedent(_PLAIN)

    def test_a_deck_without_edits_stays_as_it_is(self, tmp_path: Path) -> None:
        assert _module(tmp_path, _PLAIN).with_edits([]) == textwrap.dedent(_PLAIN)

    @pytest.mark.parametrize("path", _DECKS, ids=[path.stem for path in _DECKS])
    def test_edits_of_every_deck_come_and_go_without_a_trace(
        self, path: Path, tmp_path: Path
    ) -> None:
        original = path.read_text(encoding="utf-8")
        module = _module(tmp_path, original)
        names = [slide.name for slide in module.deck.slides]
        first, *others = [name for name in names if names.count(name) == 1]
        changes = [edits.Move(first, after=name) for name in others]

        edited = _rewrite(module, [*changes, edits.Remove(first)])

        names.remove(first)
        assert [slide.name for slide in edited.deck.slides] == names
        assert _ruff(["format"], edited.source) == edited.source
        _ = _ruff(["check", "--select", "E,F,I"], edited.source)
        assert _rewrite(edited, []).source == original

    def test_a_long_edit_is_split_like_ruff_does(self, tmp_path: Path) -> None:
        name = "a-slide-with-a-rather-long-name-to-fill-the-line"
        source = _PLAIN.replace(
            "return Deck(slides=[Slide(name) for name in SLIDES])", "return Deck()"
        )
        edited = _rewrite(
            _module(tmp_path, source), [edits.Move(name, after=f"{name}-2")]
        )

        assert _ruff(["format"], edited.source) == edited.source

    def test_an_edit_class_of_the_author_can_be_written(self, tmp_path: Path) -> None:
        source = """\
            from inkflow import Deck, Slide, edits


            class Drop(edits.Remove): ...


            def main():
                return Deck(slides=[Slide("a"), Slide("b")])
            """
        module = _module(tmp_path, source)
        drop = cast("type[edits.Remove]", module.module.__dict__["Drop"])

        edited = _rewrite(module, [drop("a")])

        assert '\n    Drop("a"),\n' in edited.source
        assert [slide.name for slide in edited.deck.slides] == ["b"]

    def test_main_is_not_called(self, tmp_path: Path) -> None:
        source = """\
            from inkflow import Deck

            CALLS = []


            def main():
                open(__file__ + ".calls", "a").write("x")
                return Deck()
            """
        module = _module(tmp_path, source)

        _ = module.with_edits(_EDITS)

        assert (tmp_path / "deck.py.calls").read_text() == "x"

    def test_a_string_that_looks_like_a_comment_above_main(
        self, tmp_path: Path
    ) -> None:
        source = (
            'from inkflow import Deck\n\nTEXT = """\n# heading"""\n'
            + "def main():\n    return Deck()\n"
        )

        edited = _rewrite(_module(tmp_path, source), _EDITS)

        assert edited.module.__dict__["TEXT"] == "\n# heading"
        assert _rewrite(edited, []).source == source

    def test_a_comment_of_the_author_above_the_list_stays(self, tmp_path: Path) -> None:
        source = textwrap.dedent(_EDITED).replace(EDITS_COMMENT, "# My own words.")

        assert "# My own words.\n" in _module(tmp_path, source).with_edits([])

    def test_the_decorator_goes_outside_the_ones_of_the_author(
        self, tmp_path: Path
    ) -> None:
        source = """\
            from inkflow import Deck, Slide


            def with_end(main):
                return lambda: Deck(slides=[*main().slides, Slide("end")])


            @with_end
            def main():
                return Deck(slides=[Slide("a")])
            """

        edited = _rewrite(_module(tmp_path, source), [edits.Move("end", before="a")])

        assert "@edits.apply(EDITS)\n@with_end\ndef main" in edited.source
        assert [slide.name for slide in edited.deck.slides] == ["end", "a"]
        assert _rewrite(edited, []).source == textwrap.dedent(source)

    def test_a_list_with_a_type_annotation_is_found(self, tmp_path: Path) -> None:
        source = textwrap.dedent(_EDITED).replace(
            "EDITS = [", "EDITS: list[edits.Edit] = ["
        )

        written = _module(tmp_path, source).with_edits([edits.Remove("a")])

        assert 'EDITS = [\n    edits.Remove("a"),\n]\n' in written

    def test_an_added_decorator_of_the_author_is_kept(self, tmp_path: Path) -> None:
        source = textwrap.dedent(_EDITED).replace(
            "def main", "@functools.cache\ndef main"
        )
        module = _module(tmp_path, "import functools\n" + source)

        assert "@functools.cache\ndef main" in module.with_edits([])
        assert "@edits" not in module.with_edits([])


class TestRefusals:
    @pytest.mark.parametrize(
        "rebinding",
        [
            "main = short",
            "if True:\n    main = short",
            "if True:\n    def main():\n        return Deck()",
            "def choose():\n    global main\n    main = short\n\n\nchoose()",
            "match short:\n    case main:\n        pass",
            "main = (lambda main: lambda: main())(main)",
        ],
    )
    def test_a_main_that_is_set_again(self, tmp_path: Path, rebinding: str) -> None:
        source = (
            'from inkflow import Deck\n\n\ndef main():\n    return Deck(title="Full")\n'
            + f"\n\ndef short():\n    return Deck()\n\n\n{rebinding}\n"
        )
        module = _module(tmp_path, source)

        with pytest.raises(WriteError, match="main is not the function"):
            _ = module.with_edits(_EDITS)

    def test_a_main_that_is_not_defined_in_deck_py(self, tmp_path: Path) -> None:
        module = _module(
            tmp_path,
            "from inkflow import Deck\n\nmain = Deck\n",
        )

        with pytest.raises(WriteError, match="defines itself can be edited"):
            _ = module.with_edits(_EDITS)

    @pytest.mark.parametrize(
        ("line", "match"),
        [
            ('EDITS = "mine"', "uses the name EDITS"),
            ("EDITS = None", "uses the name EDITS"),
            ("edits = 1", "uses the name edits"),
        ],
    )
    def test_a_name_the_author_uses(
        self, tmp_path: Path, line: str, match: str
    ) -> None:
        module = _module(
            tmp_path,
            f"from inkflow import Deck\n\n{line}\n\n\ndef main():\n    return Deck()\n",
        )

        with pytest.raises(WriteError, match=match):
            _ = module.with_edits(_EDITS)

    def test_a_list_that_is_changed_later(self, tmp_path: Path) -> None:
        source = textwrap.dedent(_EDITED) + '\n\nEDITS.append(edits.Remove("b"))\n'

        with pytest.raises(WriteError, match="EDITS is changed"):
            _ = _module(tmp_path, source).with_edits(_EDITS)

    def test_a_list_with_a_second_name(self, tmp_path: Path) -> None:
        source = textwrap.dedent(_EDITED).replace("EDITS = [", "EDITS = MINE = [")

        with pytest.raises(WriteError, match="the only name"):
            _ = _module(tmp_path, source).with_edits(_EDITS)

    def test_a_list_that_is_set_twice(self, tmp_path: Path) -> None:
        source = textwrap.dedent(_EDITED).replace("# Changes", "EDITS = []\n# Changes")

        with pytest.raises(WriteError, match="set once"):
            _ = _module(tmp_path, source).with_edits(_EDITS)

    def test_a_list_that_shares_its_line_cannot_go(self, tmp_path: Path) -> None:
        source = textwrap.dedent(_EDITED).replace("\n]\n", "\n]; X = 1\n")

        with pytest.raises(WriteError, match="shares its line"):
            _ = _module(tmp_path, source).with_edits([])

    @pytest.mark.parametrize("error", ["RuntimeError", "SystemExit"])
    def test_a_source_that_does_not_run_again(self, error: str, tmp_path: Path) -> None:
        module = _module(
            tmp_path,
            """\
            import sys

            from inkflow import Deck

            if hasattr(sys, "_inkflow_test_ran"):
                raise ERROR("only runs once")
            sys._inkflow_test_ran = True


            def main():
                return Deck()
            """.replace("ERROR", error),
        )
        try:
            with pytest.raises(WriteError, match="only runs once"):
                _ = module.with_edits(_EDITS)
        finally:
            del sys._inkflow_test_ran  # pyright: ignore[reportAttributeAccessIssue]

    def test_a_file_that_is_not_utf_8(self, tmp_path: Path) -> None:
        path = tmp_path / "deck.py"
        source = "# coding: latin-1\n# é\nfrom inkflow import Deck\ndef main(): return Deck()\n"
        path.write_bytes(source.encode("latin-1"))

        with pytest.raises(WriteError, match="UTF-8"):
            _ = DeckModule.load(path).with_edits(_EDITS)

    def test_a_file_that_declares_another_encoding(self, tmp_path: Path) -> None:
        source = (
            "# coding: cp1252\nfrom inkflow import Deck\ndef main(): return Deck()\n"
        )

        with pytest.raises(WriteError, match="declares the encoding cp1252"):
            _ = _module(tmp_path, source).with_edits(_EDITS)


class TestFileForms:
    @pytest.mark.parametrize(
        ("mark", "ending"),
        [(b"", "\r\n"), (b"", "\r"), (codecs.BOM_UTF8, "\n")],
        ids=["crlf", "cr", "byte-order-mark"],
    )
    def test_line_endings_and_byte_order_mark_are_kept(
        self, tmp_path: Path, mark: bytes, ending: str
    ) -> None:
        def as_file(source: str) -> bytes:
            return mark + textwrap.dedent(source).replace("\n", ending).encode()

        path = tmp_path / "deck.py"
        path.write_bytes(as_file(_PLAIN))

        edited = _rewrite(DeckModule.load(path), _EDITS)

        assert edited.content == as_file(_EDITED)
        assert edited.with_edits([]).encode() == as_file(_PLAIN)

    def test_mixed_line_endings_become_those_of_the_first_line(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "deck.py"
        path.write_bytes(textwrap.dedent(_PLAIN).replace("\n", "\r\n", 1).encode())

        written = DeckModule.load(path).with_edits(_EDITS)

        assert written == textwrap.dedent(_EDITED).replace("\n", "\r\n")

    @pytest.mark.parametrize("separator", ["\f", "\u2028"])
    def test_only_python_line_breaks_count(
        self, tmp_path: Path, separator: str
    ) -> None:
        mark = f"# {separator}\nSLIDES"
        plain = textwrap.dedent(_PLAIN).replace("SLIDES", mark, 1)

        assert _module(tmp_path, plain).with_edits(_EDITS) == textwrap.dedent(
            _EDITED
        ).replace("SLIDES", mark, 1)

    def test_the_last_main_is_the_one_decorated(self, tmp_path: Path) -> None:
        first = "from inkflow import Deck\n\n\ndef main():\n    return None\n\n\n"
        module = _module(tmp_path, first + "def main():\n    return Deck()\n")

        written = module.with_edits(_EDITS)

        assert written.count("@edits.apply(EDITS)") == 1
        assert written.endswith("@edits.apply(EDITS)\ndef main():\n    return Deck()\n")

    def test_a_comment_at_the_top_of_the_file_stays_there(self, tmp_path: Path) -> None:
        header = "#!/usr/bin/env python3\n# My talk, CC-BY\n"
        main = "def main():\n    from inkflow import Deck\n\n    return Deck()\n"

        edited = _rewrite(_module(tmp_path, header + main), _EDITS)

        assert edited.source.startswith(header + "from inkflow import edits\n")
        assert _rewrite(edited, []).source == header + main


class TestImports:
    @pytest.mark.parametrize(
        ("before", "after"),
        [
            ("from inkflow import *", "from inkflow import *"),
            (
                "from inkflow import (\n    Slide,\n    Deck,  # both\n)",
                "from inkflow import (\n    Slide,\n    Deck,  # both\n)\n"
                + "from inkflow import edits",
            ),
            (
                "import os; from inkflow import Deck, Slide  # ü",
                "import os; from inkflow import Deck, Slide, edits  # ü",
            ),
            (
                "from inkflow import Deck as D\nfrom inkflow import Deck, Slide",
                "from inkflow import Deck as D\nfrom inkflow import Deck, Slide, edits",
            ),
            (
                "from inkflow import Deck, Slide, Theme",
                "from inkflow import Deck, Slide, Theme, edits",
            ),
            (
                "import inkflow\nfrom inkflow.manifest import Deck, Slide",
                "import inkflow\nfrom inkflow.manifest import Deck, Slide\n"
                + "from inkflow import edits",
            ),
            (
                'from inkflow.manifest import Deck, Slide; X = """\na"""',
                'from inkflow.manifest import Deck, Slide; X = """\na"""\n'
                + "from inkflow import edits",
            ),
            (
                "from inkflow import Deck, Slide, edits",
                "from inkflow import Deck, Slide, edits",
            ),
            (
                "from inkflow.manifest import Deck, Slide\nfrom inkflow import edits as e",
                "from inkflow.manifest import Deck, Slide\nfrom inkflow import edits as e\n"
                + "from inkflow import edits",
            ),
        ],
    )
    def test_edits_is_imported_and_other_names_stay(
        self, tmp_path: Path, before: str, after: str
    ) -> None:
        main = 'def main():\n    return Deck(slides=[Slide("a")])\n'
        module = _module(tmp_path, f"{before}\n\n\n{main}")

        edited = _rewrite(module, _EDITS)

        head, _, _ = edited.source.partition("\n\n# Changes")
        assert head == after
        if "edits" not in before:
            assert _rewrite(edited, []).source == module.source

    @pytest.mark.parametrize("late", ["import os", "from inkflow import Theme"])
    def test_an_import_below_main_is_left_alone(
        self, tmp_path: Path, late: str
    ) -> None:
        source = (
            "import inkflow\n\n\ndef main():\n    return inkflow.Deck()\n\n\n"
            + f"{late}\n"
        )

        edited = _rewrite(_module(tmp_path, source), _EDITS)

        assert edited.source.startswith("import inkflow\nfrom inkflow import edits\n")
        assert edited.source.endswith(f"\n{late}\n")

    def test_an_import_is_added_below_a_lone_docstring(self, tmp_path: Path) -> None:
        source = (
            '"""My talk."""\n\n\ndef main():\n'
            + "    from inkflow import Deck\n\n    return Deck()\n"
        )

        edited = _rewrite(_module(tmp_path, source), _EDITS)

        assert edited.module.__doc__ == "My talk."
        assert edited.source.startswith('"""My talk."""\nfrom inkflow import edits\n')

    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            ("def f(e: 'edits.Edit'): ...", "from inkflow import Deck, edits\n"),
            ("X = 1", "from inkflow import Deck\n"),
        ],
    )
    def test_a_name_in_a_string_counts_only_outside_main(
        self, tmp_path: Path, line: str, expected: str
    ) -> None:
        source = (
            f"from inkflow import Deck\n\n{line}\n\n\n"
            + 'def main():\n    return Deck(title="My edits")\n'
        )
        edited = _rewrite(_module(tmp_path, source), _EDITS)

        assert edited.with_edits([]).startswith(expected)

    def test_edits_stays_imported_where_the_author_uses_it(
        self, tmp_path: Path
    ) -> None:
        source = textwrap.dedent(_EDITED).replace(
            'SLIDES = "abc"', 'SLIDES = "abc"\nMINE = edits.Move'
        )

        written = _module(tmp_path, source).with_edits([])

        assert "from inkflow import Deck, Slide, edits\n" in written
