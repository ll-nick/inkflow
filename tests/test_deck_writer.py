# ruff: noqa: E501  (expected source is laid out for the top level, 88 wide)
from __future__ import annotations

import codecs
import dataclasses
import subprocess
import sys
import textwrap
from pathlib import Path
from types import ModuleType

import pytest

from inkflow import (
    Deck,
    Direction,
    Easing,
    Image,
    Inline,
    Overlay,
    Slide,
    Theme,
    Trigger,
    animations,
    transitions,
)
from inkflow.deck_writer import (
    DECK_MODULE,
    DeckModule,
    Import,
    RenderedDeck,
    WriteError,
    render_return,
    structure,
)


@dataclasses.dataclass
class External(transitions.Transition):
    """A transition from another package, imported by its module path."""


def _render(deck: Deck) -> RenderedDeck:
    """Render ``deck`` and check that the source evaluates back to it."""
    rendered = render_return(deck, "    ")
    imports = "".join(f"from {i.module} import {i.name}\n" for i in rendered.imports)
    namespace: dict[str, object] = {}
    exec(imports + "def main():\n" + "\n".join(rendered.lines), namespace)
    main = namespace["main"]
    assert callable(main)
    assert structure(main()) == structure(deck)
    return rendered


def _source(deck: Deck) -> str:
    """The source of ``return <deck>`` at the top level, checked by `_render`."""
    _ = _render(deck)
    return "\n".join(render_return(deck, "").lines) + "\n"


class TestLayout:
    def test_a_deck_that_fits_stays_on_one_line(self) -> None:
        assert _source(Deck(slides=[Slide("a")])) == (
            'return Deck(slides=[Slide("a")])\n'
        )

    def test_a_single_item_is_split_inside_its_bracket(self) -> None:
        cue = animations.SlideIn("box", direction=Direction.DOWN, distance=300)

        assert _source(Deck(slides=[Slide("diagram.svg", animations=[cue])])) == (
            textwrap.dedent(
                """\
                return Deck(
                    slides=[
                        Slide(
                            "diagram.svg",
                            animations=[
                                animations.SlideIn("box", direction=Direction.DOWN, distance=300)
                            ],
                        )
                    ]
                )
                """
            )
        )

    def test_deck_settings_come_before_the_slides(self) -> None:
        deck = Deck(
            slides=[Slide("a"), Slide("b")],
            transition=transitions.Crossfade(),
            overlays=[Overlay("footer")],
            title="A talk with a title long enough to split the deck",
        )

        assert _source(deck) == textwrap.dedent(
            """\
                return Deck(
                    transition=transitions.Crossfade(),
                    overlays=[Overlay("footer")],
                    title="A talk with a title long enough to split the deck",
                    slides=[Slide("a"), Slide("b")],
                )
            """
        )

    def test_a_multi_line_string_stays_inside_its_call(self) -> None:
        deck = Deck(slides=[Slide("a", md=Inline("# Title\n\nBody\n"))])

        assert _source(deck) == (
            "return Deck(\n"
            "    slides=[\n"
            "        Slide(\n"
            '            "a",\n'
            '            md=Inline("""\\\n'
            "# Title\n"
            "\n"
            "Body\n"
            '"""),\n'
            "        )\n"
            "    ]\n"
            ")\n"
        )


class TestValues:
    def test_defaults_are_left_out_and_required_fields_are_positional(self) -> None:
        slide = Slide(
            src="a",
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
        _ = _render(Deck(slides=[Slide("a", title=text, notes=Inline(text))]))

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

        rendered = render_return(Deck(transition=Flip(axis="vertical")), "")

        assert rendered.lines == ['return Deck(transition=Flip(axis="vertical"))']
        assert rendered.imports == {Import("inkflow", "Deck")}

    def test_a_class_from_another_package_is_imported_from_its_module(self) -> None:
        rendered = _render(Deck(transition=External()))

        assert Import(__name__, "External") in rendered.imports

    def test_a_class_without_a_name_to_import_is_refused(self) -> None:
        @dataclasses.dataclass
        class Warp(transitions.Transition):
            pass

        with pytest.raises(WriteError, match="Warp"):
            _ = render_return(Deck(transition=Warp()), "")

    def test_a_number_python_cannot_write_is_refused(self) -> None:
        with pytest.raises(WriteError, match="inf"):
            _ = render_return(Deck(transition=transitions.Fade(float("inf"))), "")


_REPO = Path(__file__).resolve().parent.parent
_DECKS = [_REPO / "demo" / "deck.py", *sorted((_REPO / "tests" / "decks").glob("*.py"))]


def _module(tmp_path: Path, source: str) -> DeckModule:
    path = tmp_path / "deck.py"
    # Bytes, because text mode would write CRLF on Windows.
    _ = path.write_bytes(textwrap.dedent(source).encode())
    return DeckModule.load(path)


def _ruff_format(source: str) -> str:
    command = [sys.executable, "-m", "ruff", "format", "--stdin-filename", "deck.py"]
    # Bytes, not text=True: text mode would encode in the locale's codec on Windows.
    result = subprocess.run(
        [*command, "-"], input=source.encode("utf-8"), capture_output=True, check=True
    )
    return result.stdout.decode("utf-8")


_WRITTEN = '''\
    """A deck in the form the writer produces."""

    from dataclasses import dataclass

    from inkflow import Deck, Slide, Transition, transitions


    # Comments outside main() are the author's and stay.
    @dataclass
    class Flip(Transition):
        axis: str = "horizontal"


    def main() -> Deck:
        return Deck(
            title="Talk",
            slides=[
                Slide("cover", title="Hello"),
                Slide("content", md="intro.md", transition=transitions.Crossfade()),
                Slide("end", transition=Flip()),
            ],
        )
    '''


class TestModule:
    @pytest.mark.parametrize("path", _DECKS, ids=[path.stem for path in _DECKS])
    def test_every_deck_writes_as_an_equal_deck(
        self, path: Path, tmp_path: Path
    ) -> None:
        original = DeckModule.load(path)
        written = original.write(original.deck)
        _ = (tmp_path / "deck.py").write_bytes(written.encode())

        module = DeckModule.load(tmp_path / "deck.py")

        assert structure(module.deck) == structure(original.deck)
        assert module.write(module.deck) == written
        assert _ruff_format(written) == written

    def test_a_deck_in_written_form_comes_back_byte_for_byte(
        self, tmp_path: Path
    ) -> None:
        module = _module(tmp_path, _WRITTEN)

        assert module.write(module.deck) == module.source

    def test_a_computed_main_is_written_out(self, tmp_path: Path) -> None:
        module = _module(
            tmp_path,
            """\
            from inkflow import Deck, Slide


            def main() -> Deck:
                \"\"\"The talk.\"\"\"
                # Built in a loop.
                names = ("a", "b")
                return Deck(slides=[Slide(name) for name in names])
            """,
        )

        assert module.write(module.deck).endswith(
            '    """The talk."""\n    return Deck(slides=[Slide("a"), Slide("b")])\n'
        )

    def test_edits_rewrite_only_main(self, tmp_path: Path) -> None:
        module = _module(tmp_path, _WRITTEN)
        cover, content, end = module.deck.slides
        moved = dataclasses.replace(
            content, transition=transitions.Push(direction=Direction.UP)
        )
        deck = dataclasses.replace(module.deck, slides=[moved, cover, end], title=None)

        written = module.write(deck)

        prelude, main = written.split("def main", 1)
        assert prelude == textwrap.dedent(_WRITTEN).split("def main", 1)[0].replace(
            "from inkflow import Deck, Slide, Transition, transitions",
            "from inkflow import Deck, Direction, Slide, Transition, transitions",
        )
        assert "def main" + main == textwrap.dedent(
            """\
            def main() -> Deck:
                return Deck(
                    slides=[
                        Slide(
                            "content",
                            md="intro.md",
                            transition=transitions.Push(direction=Direction.UP),
                        ),
                        Slide("cover", title="Hello"),
                        Slide("end", transition=Flip()),
                    ]
                )
            """
        )

    def test_a_write_that_does_not_evaluate_back_is_refused(
        self, tmp_path: Path
    ) -> None:
        module = _module(
            tmp_path,
            """\
            from dataclasses import dataclass

            from inkflow import Deck, Transition


            @dataclass
            class Slower(Transition):
                def __post_init__(self) -> None:
                    self.duration *= 2


            def main() -> Deck:
                return Deck(transition=Slower())
            """,
        )

        with pytest.raises(WriteError, match="does not evaluate to the same deck"):
            _ = module.write(module.deck)


class TestLoad:
    def test_a_deck_in_another_encoding_loads(self, tmp_path: Path) -> None:
        path = tmp_path / "deck.py"
        source = '# coding: latin-1\nfrom inkflow import Deck\ndef main(): return Deck(title="é")\n'
        path.write_bytes(source.encode("latin-1"))

        assert DeckModule.load(path).deck.title == "é"

    def test_the_module_stays_loaded_through_a_write(self, tmp_path: Path) -> None:
        module = _module(tmp_path, _WRITTEN)

        _ = module.write(module.deck)

        assert sys.modules[DECK_MODULE] is module.module

    def test_a_main_that_returns_something_else_is_refused(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(TypeError, match="must return a Deck"):
            _ = _module(tmp_path, "def main(): return 1\n")

    def test_a_deck_without_main_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(AttributeError, match="must define a main"):
            _ = _module(tmp_path, "x = 1\n")


class TestFileForms:
    @pytest.mark.parametrize(
        "content",
        [
            textwrap.dedent(_WRITTEN).replace("\n", "\r\n").encode(),
            textwrap.dedent(_WRITTEN).replace("\n", "\r").encode(),
            codecs.BOM_UTF8 + textwrap.dedent(_WRITTEN).encode(),
        ],
        ids=["crlf", "cr", "byte-order-mark"],
    )
    def test_line_endings_and_byte_order_mark_are_kept(
        self, tmp_path: Path, content: bytes
    ) -> None:
        path = tmp_path / "deck.py"
        path.write_bytes(content)
        module = DeckModule.load(path)

        assert module.write(module.deck).encode() == content

    @pytest.mark.parametrize(
        ("head", "expected"),
        [
            ("def main(): ", "def main():\n"),
            ("def main(ä=1): ", "def main(ä=1):\n"),
            ('def main():\n\t"Ü."\n\t', 'def main():\n    "Ü."\n'),
            ('def main():\n  "Ü." \\\n  ; ', 'def main():\n    "Ü."\n'),
            ('def main(): "Ü."; ', 'def main():\n    "Ü."\n'),
            ('def main():\n    "Ü."; ', 'def main():\n    "Ü."\n'),
            ('def main():\n    "Ü."  # why\n    ', 'def main():\n    "Ü."  # why\n'),
        ],
    )
    def test_unusual_layouts_of_main(
        self, tmp_path: Path, head: str, expected: str
    ) -> None:
        prelude = "from inkflow import Deck, Slide\n"
        statement = 'return Deck(slides=[Slide("a")])\n'
        module = _module(tmp_path, prelude + head + statement)

        written = module.write(module.deck)

        assert written == prelude + expected + "    " + statement
        rewritten = _module(tmp_path, written)
        assert rewritten.write(rewritten.deck) == written

    @pytest.mark.parametrize("separator", ["\f", "\u2028"])
    def test_only_python_line_breaks_count(
        self, tmp_path: Path, separator: str
    ) -> None:
        source = (
            f"from inkflow import Deck\n# {separator}\n\n\n"
            + "def main():\n    return Deck()\n"
        )
        module = _module(tmp_path, source)

        assert module.write(module.deck) == source

    def test_mixed_line_endings_become_those_of_the_first_line(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "deck.py"
        text = textwrap.dedent(_WRITTEN)
        path.write_bytes(text.replace("\n", "\r\n", 1).encode())
        module = DeckModule.load(path)

        assert module.write(module.deck) == text.replace("\n", "\r\n")

    def test_the_last_main_is_the_one_rewritten(self, tmp_path: Path) -> None:
        old = (
            "from inkflow import Deck, Slide\n\n\ndef main():\n    return Deck()\n\n\n"
        )
        module = _module(
            tmp_path,
            old + 'def main():\n    return Deck(slides=[Slide(n) for n in "ab"])\n',
        )

        assert module.write(module.deck) == (
            old + 'def main():\n    return Deck(slides=[Slide("a"), Slide("b")])\n'
        )

    @pytest.mark.parametrize(
        "rebinding",
        [
            "main = short",
            "if True:\n    main = short",
            "if True:\n    def main():\n        return Deck()",
            "def choose():\n    global main\n    main = short\n\n\nchoose()",
            "match short:\n    case main:\n        pass",
            "async def main():\n    return Deck()",
            "class main(Deck): ...",
            "main = (lambda main: lambda: main())(main)",
        ],
    )
    def test_a_main_that_is_set_again_is_refused(
        self, tmp_path: Path, rebinding: str
    ) -> None:
        source = (
            'from inkflow import Deck\n\n\ndef main():\n    return Deck(title="Full")\n'
            + f"\n\ndef short():\n    return Deck()\n\n\n{rebinding}\n"
        )
        module = DeckModule(
            tmp_path / "deck.py", source.encode(), ModuleType("deck"), Deck()
        )

        with pytest.raises(WriteError, match="main is not the function"):
            _ = module.write(Deck())

    def test_a_decorator_that_returns_main_stays(self, tmp_path: Path) -> None:
        source = (
            "from inkflow import Deck\n\n\ndef keep(main):\n    return main\n\n\n"
            + "@keep\ndef main():\n    return Deck()\n"
        )
        module = _module(tmp_path, source)

        assert module.write(module.deck) == source

    def test_a_decorator_that_replaces_main_is_refused(self, tmp_path: Path) -> None:
        module = _module(
            tmp_path,
            "from inkflow import Deck\n\n\ndef wrap(main):\n    return lambda: main()\n"
            + "\n\n@wrap\ndef main():\n    return Deck()\n",
        )

        with pytest.raises(WriteError, match="main is not the function"):
            _ = module.write(module.deck)

    def test_code_after_main_stays(self, tmp_path: Path) -> None:
        prelude = "from inkflow import Deck\n\n\ndef main():\n    return "
        tail = "\n\n# Used by hand.\ndef helper():\n    main = 1\n    return main\n"
        module = _module(tmp_path, prelude + "Deck()\n" + tail)

        assert module.write(Deck(title="T")) == prelude + 'Deck(title="T")\n' + tail

    @pytest.mark.parametrize(
        "after_main",
        [
            'if __name__ == "__main__":\n    print(main())\n',
            "class Tool:\n    main = 1\n",
            'NAMES = [main for main in "ab"]\n',
        ],
    )
    def test_other_uses_of_the_name_main_are_accepted(
        self, tmp_path: Path, after_main: str
    ) -> None:
        source = f"from inkflow import Deck\n\n\ndef main():\n    return Deck()\n\n\n{after_main}"
        module = _module(tmp_path, source)

        assert module.write(module.deck) == source

    @pytest.mark.parametrize(
        ("setup", "match"),
        [
            ("Mine.dark = Palette(accent='#f00')", "main\\(\\) sets Mine.dark"),
            (
                "themes.Builtin.font_size = 36",
                "main\\(\\) sets themes.Builtin.font_size",
            ),
            ("tune()", "does not evaluate to the same deck"),
        ],
    )
    def test_a_theme_class_changed_in_main_is_refused(
        self, tmp_path: Path, setup: str, match: str
    ) -> None:
        module = _module(
            tmp_path,
            f"""\
            from inkflow import Deck, Theme, themes
            from inkflow.themes import Palette


            class Mine(Theme): ...


            def tune():
                Mine.font_size = 50


            def main():
                {setup}
                return Deck(theme=Mine())
            """,
        )

        with pytest.raises(WriteError, match=match):
            _ = module.write(module.deck)

    def test_attributes_of_an_object_main_created_can_be_set(
        self, tmp_path: Path
    ) -> None:
        prelude = "from inkflow import Deck\n\n\ndef main():\n    "
        module = _module(
            tmp_path, prelude + 'deck = Deck()\n    deck.title = "T"\n    return deck\n'
        )

        assert module.write(module.deck) == prelude + 'return Deck(title="T")\n'

    def test_a_layout_that_cannot_be_rewritten_is_refused(self, tmp_path: Path) -> None:
        module = _module(
            tmp_path,
            'from inkflow import Deck\ndef main(): \\\n  "doc"; return Deck()\n',
        )

        with pytest.raises(WriteError, match="cannot be rewritten"):
            _ = module.write(module.deck)

    def test_a_theme_with_state_is_refused(self) -> None:
        theme = Theme()
        vars(theme)["accent"] = "red"
        with pytest.raises(WriteError, match="in the class body"):
            _ = render_return(Deck(theme=theme), "")

    def test_a_value_that_cannot_be_compared_is_refused(self) -> None:
        with pytest.raises(WriteError, match="object value"):
            _ = structure(object())

    def test_a_file_that_is_not_utf_8_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "deck.py"
        path.write_bytes(
            "# coding: latin-1\n# é\nfrom inkflow import Deck\ndef main(): return Deck()\n".encode(
                "latin-1"
            )
        )

        with pytest.raises(WriteError, match="UTF-8"):
            _ = DeckModule.load(path).source

    def test_a_file_that_declares_another_encoding_is_refused(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "deck.py"
        path.write_bytes(
            b"# coding: cp1252\nfrom inkflow import Deck\ndef main(): return Deck()\n"
        )

        with pytest.raises(WriteError, match="declares the encoding cp1252"):
            _ = DeckModule.load(path).source

    def test_a_written_deck_that_does_not_run_is_refused(self, tmp_path: Path) -> None:
        module = _module(
            tmp_path,
            """\
            import sys

            from inkflow import Deck

            if hasattr(sys, "_inkflow_test_ran"):
                raise RuntimeError("only runs once")
            sys._inkflow_test_ran = True


            def main():
                return Deck()
            """,
        )
        try:
            with pytest.raises(WriteError, match="only runs once"):
                _ = module.write(module.deck)
        finally:
            del sys._inkflow_test_ran  # pyright: ignore[reportAttributeAccessIssue]


class TestImports:
    @pytest.mark.parametrize(
        "imports",
        [
            "from inkflow import *\n",
            "from inkflow import (  # noqa: I001\n    Slide,\n    Deck,  # both\n)\n",
        ],
    )
    def test_an_import_with_the_right_names_stays_as_written(
        self, tmp_path: Path, imports: str
    ) -> None:
        source = imports + '\n\ndef main():\n    return Deck(slides=[Slide("a")])\n'
        module = _module(tmp_path, source)

        assert module.write(module.deck) == source

    @pytest.mark.parametrize(
        ("before", "after"),
        [
            (
                "from inkflow import Deck, Slide; import os  # ü",
                "from inkflow import Deck; import os  # ü",
            ),
            (
                "import os; from inkflow import Deck, Slide",
                "import os; from inkflow import Deck",
            ),
            (
                "from inkflow import Deck, Slide, Theme\n__all__ = ['Theme']",
                "from inkflow import Deck, Theme\n__all__ = ['Theme']",
            ),
            (
                "from inkflow import Deck, Slide\ndef f(s: 'list[Slide]'): ...",
                "from inkflow import Deck, Slide\ndef f(s: 'list[Slide]'): ...",
            ),
            (
                "from inkflow import Deck as D\nfrom inkflow import Deck, Slide\nX = D()",
                "from inkflow import Deck as D\nfrom inkflow import Deck\nX = D()",
            ),
            (
                "from inkflow import Slide; import os\nfrom inkflow import *",
                "from inkflow import Slide; import os\nfrom inkflow import *",
            ),
            (
                "import os; from inkflow import Slide\nfrom inkflow import *",
                "import os; from inkflow import Slide\nfrom inkflow import *",
            ),
            (
                "from inkflow import Deck, Slide, Theme\nX = 1",
                "from inkflow import Deck\nX = 1",
            ),
            (
                "from inkflow import Slide\nfrom inkflow import *",
                "from inkflow import *",
            ),
        ],
    )
    def test_code_outside_main_keeps_what_it_needs(
        self, tmp_path: Path, before: str, after: str
    ) -> None:
        body = '\n\n\ndef main():\n    return Deck(slides=[Slide("a")])\n'
        module = _module(tmp_path, before + body)

        assert module.write(Deck()) == (
            after + "\n\n\ndef main():\n    return Deck()\n"
        )

    @pytest.mark.parametrize(
        "imports",
        [
            "from inkflow import Deck as D\n",
            "from inkflow import Deck as D\nfrom math import *\n",
        ],
    )
    def test_an_alias_or_another_star_import_does_not_bind_deck(
        self, tmp_path: Path, imports: str
    ) -> None:
        main = "\n\ndef main():\n    return "
        module = _module(tmp_path, imports + main + "D()\n")

        assert module.write(module.deck) == (
            imports + "from inkflow import Deck\n" + main + "Deck()\n"
        )

    def test_unused_inkflow_names_go_and_needed_ones_come(self, tmp_path: Path) -> None:
        module = _module(
            tmp_path,
            """\
            from inkflow import Deck, Inline, Slide, animations


            # Used outside main(), so it stays imported.
            CUES = animations


            def main() -> Deck:
                return Deck(slides=[Slide("a", md=Inline("x"))])
            """,
        )
        deck = Deck(slides=[Slide("a", transition=transitions.Cut())])

        written = module.write(deck)

        assert written.startswith(
            "from inkflow import Deck, Slide, animations, transitions\n"
        )

    def test_slide_text_does_not_count_as_using_a_name(self, tmp_path: Path) -> None:
        main = '\n\ndef main():\n    return Deck(title="My Theme")\n'
        module = _module(tmp_path, "from inkflow import Deck, Theme\n" + main)

        assert module.write(module.deck) == "from inkflow import Deck\n" + main

    def test_an_import_is_added_below_a_lone_docstring(self, tmp_path: Path) -> None:
        main = "\n\ndef main():\n    "
        module = _module(
            tmp_path,
            '"""My talk."""\n'
            + main
            + "from inkflow import Deck\n\n    return Deck()\n",
        )

        assert module.write(module.deck) == (
            '"""My talk."""\nfrom inkflow import Deck\n' + main + "return Deck()\n"
        )

    def test_an_import_is_added_after_a_last_line_without_newline(
        self, tmp_path: Path
    ) -> None:
        main = "from inkflow import Deck\n\n\ndef main():\n    return Deck()\n\n\nimport os"
        module = _module(tmp_path, main)

        assert module.write(Deck(transition=External())).endswith(
            f"import os\nfrom {__name__} import External\n"
        )

    def test_an_import_is_added_below_a_statement_on_the_last_import_line(
        self, tmp_path: Path
    ) -> None:
        head = 'import inkflow; X = """\na"""\n'
        main = "\n\ndef main():\n    return "
        module = _module(tmp_path, head + main + "inkflow.Deck()\n")

        assert module.write(module.deck) == (
            head + "from inkflow import Deck\n" + main + "Deck()\n"
        )

    def test_an_import_is_added_below_the_header_comment(self, tmp_path: Path) -> None:
        header = "#!/usr/bin/env python3\n# My talk, CC-BY\n"
        main = "\n\ndef main():\n    "
        local = "from inkflow import Deck\n\n    "
        module = _module(tmp_path, header + main + local + "return Deck()\n")

        assert module.write(module.deck) == (
            header + "from inkflow import Deck\n" + main + "return Deck()\n"
        )

    @pytest.mark.parametrize("already_imported", [True, False])
    def test_an_import_is_added_below_one_that_shrinks(
        self, tmp_path: Path, already_imported: bool
    ) -> None:
        external = f"from {__name__} import External\n"
        existing = external if already_imported else ""
        after_imports = "\n\ndef helper():\n    return 1\n\n\ndef main():\n    return "
        module = _module(
            tmp_path,
            existing
            + "from inkflow import (\n    Deck,\n    Slide,\n)\n"
            + after_imports
            + 'Deck(slides=[Slide("a")])\n',
        )

        written = module.write(Deck(transition=External()))

        assert written == (
            existing
            + "from inkflow import Deck\n"
            + ("" if already_imported else external)
            + after_imports
            + "Deck(transition=External())\n"
        )

    def test_an_import_is_added_when_inkflow_is_not_imported_by_name(
        self, tmp_path: Path
    ) -> None:
        module = _module(
            tmp_path,
            """\
            \"\"\"Docstring.\"\"\"

            import inkflow


            def main() -> inkflow.Deck:
                return inkflow.Deck()
            """,
        )

        assert module.write(Deck(slides=[Slide("a")])) == textwrap.dedent(
            """\
            \"\"\"Docstring.\"\"\"

            import inkflow
            from inkflow import Deck, Slide


            def main() -> inkflow.Deck:
                return Deck(slides=[Slide("a")])
            """
        )

    def test_a_class_from_another_package_is_imported(self, tmp_path: Path) -> None:
        module = _module(
            tmp_path,
            """\
            from inkflow import Deck


            def main() -> Deck:
                return Deck()
            """,
        )

        written = module.write(Deck(transition=External()))

        assert f"from {__name__} import External\n" in written
