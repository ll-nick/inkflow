# ruff: noqa: E501  (expected source is laid out for the top level, 88 wide)
from __future__ import annotations

import dataclasses
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from inkflow import (
    Deck,
    Direction,
    Easing,
    Image,
    Inline,
    Overlay,
    Slide,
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
    _ = path.write_text(textwrap.dedent(source), encoding="utf-8")
    return DeckModule.load(path)


def _ruff_format(source: str) -> str:
    command = [sys.executable, "-m", "ruff", "format", "--stdin-filename", "deck.py"]
    # Bytes, not text=True: text mode would encode in the locale's codec on Windows.
    result = subprocess.run(
        [*command, "-"], input=source.encode("utf-8"), capture_output=True, check=True
    )
    return result.stdout.decode("utf-8")


_NORMALIZED = '''\
    """A normalized deck."""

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
    def test_every_deck_writes_as_an_equal_normalized_deck(
        self, path: Path, tmp_path: Path
    ) -> None:
        original = DeckModule.load(path)
        written = original.write(original.deck)
        _ = (tmp_path / "deck.py").write_text(written, encoding="utf-8")

        module = DeckModule.load(tmp_path / "deck.py")

        assert structure(module.deck) == structure(original.deck)
        assert module.is_normalized
        assert _ruff_format(written) == written

    def test_a_normalized_deck_comes_back_byte_for_byte(self, tmp_path: Path) -> None:
        module = _module(tmp_path, _NORMALIZED)

        assert module.is_normalized
        assert module.write(module.deck) == module.source

    def test_a_computed_main_is_written_out_and_not_normalized(
        self, tmp_path: Path
    ) -> None:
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

        assert not module.is_normalized
        assert module.write(module.deck).endswith(
            '    """The talk."""\n    return Deck(slides=[Slide("a"), Slide("b")])\n'
        )

    def test_edits_rewrite_only_main(self, tmp_path: Path) -> None:
        module = _module(tmp_path, _NORMALIZED)
        cover, content, end = module.deck.slides
        moved = dataclasses.replace(
            content, transition=transitions.Push(direction=Direction.UP)
        )
        deck = dataclasses.replace(module.deck, slides=[moved, cover, end], title=None)

        written = module.write(deck)

        prelude, main = written.split("def main", 1)
        assert prelude == textwrap.dedent(_NORMALIZED).split("def main", 1)[0].replace(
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


class TestImports:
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
