from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import cast

import pytest
from rich.console import Console
from rich.text import Text

from inkflow.deck_writer import DeckModule
from inkflow.manifest import Deck, Slide
from inkflow.outline import (
    ContentKind,
    ContentRef,
    DeckOutline,
    SlideOutline,
    ValueOutline,
    ZonesOutline,
    build_outline,
)

_ZONED_SVG = textwrap.dedent("""\
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080">
      <rect id="zone-title" x="0" y="0" width="1920" height="200"/>
      <rect id="zone-content" x="0" y="200" width="1920" height="700"/>
      <rect id="zone-media" x="0" y="900" width="1920" height="180"/>
      <text id="zone-slide-number" x="1800" y="1050">0</text>
      <rect id="box" x="0" y="0" width="10" height="10"/>
    </svg>
""")

_DECK_PY = textwrap.dedent("""\
    from pathlib import Path

    from inkflow import Deck, Slide, transitions
    from inkflow.animations import FadeIn, Frame

    def main():
        return Deck(
            title="Outline test", font_size=30, embed_fonts=False,
            slides=[
                Slide(
                    "intro",
                    svg=Path("slides/zoned.svg"),
                    md=Path("slides/intro.md"),
                    transition=transitions.Push(),
                    animations=[FadeIn("box"), Frame()],
                ),
                Slide("later", svg="content", visible=False, notes="hi", font_size=20),
                Slide("missing"),
            ],
        )
""")

_DUPLICATE_NAME_DECK_PY = textwrap.dedent("""\
    from inkflow import Deck, Slide

    def main():
        return Deck(slides=[
            Slide("same", svg="content"),
            Slide("other", svg="content"),
            Slide("same", svg="title", visible=False),
        ])
""")


@pytest.fixture
def outline(tmp_path: Path) -> DeckOutline:
    (tmp_path / "slides").mkdir()
    (tmp_path / "slides" / "zoned.svg").write_text(_ZONED_SVG, encoding="utf-8")
    (tmp_path / "slides" / "intro.md").write_text(
        "::title::\n# Hello\n::content::\nBody\n", encoding="utf-8"
    )
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "intro.md").write_text("Say hello.", encoding="utf-8")
    deck_path = tmp_path / "deck.py"
    deck_path.write_text(_DECK_PY, encoding="utf-8")
    return build_outline(DeckModule.load(deck_path).deck, tmp_path, deck_path)


def _slide(outline: DeckOutline, index: int) -> SlideOutline:
    return outline.slides[index]


class TestDeckLevel:
    def test_deck_fields(self, outline: DeckOutline, tmp_path: Path) -> None:
        assert outline.project_dir == tmp_path.resolve().as_posix()
        assert outline.deck_file == "deck.py"
        assert outline.title == "Outline test"
        assert outline.theme == "inkflow"
        assert outline.mode == "dark"
        assert outline.transition is None
        assert outline.overlays is None
        assert outline.font_size == 30
        assert outline.embed_fonts is False

    def test_json_round_trips(self, outline: DeckOutline) -> None:
        document = outline.to_json()

        assert cast("object", json.loads(json.dumps(document))) == document

    def test_table(self, outline: DeckOutline) -> None:
        console = Console(width=200, color_system="standard", force_terminal=True)
        with console.capture() as capture:
            console.print(outline.render())
        styled = capture.get()
        intro, _, missing = (
            [cell.strip() for cell in Text.from_ansi(line).plain.split("│")[1:-1]]
            for line in styled.splitlines()
            if "deck.py:" in line
        )

        zones = "content, media, title"
        assert intro == ["1", "intro", "slides/zoned.svg", zones, "2", "deck.py:10"]
        assert missing[3] == "?"
        # Bold and underlined is the default zone, bold is filled and dim is empty.
        assert "\x1b[1;4mcontent\x1b[0m, \x1b[2mmedia\x1b[0m, \x1b[1mtitle" in styled


class TestVisibleSlide:
    def test_identity_and_position(self, outline: DeckOutline) -> None:
        slide = _slide(outline, 0)

        assert (slide.index, slide.number, slide.name) == (0, 1, "intro")
        assert slide.title == "Hello"
        assert slide.path == "slides/zoned.svg"
        assert slide.parents == []
        assert slide.errors == []

    def test_font_size_is_none_when_inherited(self, outline: DeckOutline) -> None:
        assert _slide(outline, 0).font_size is None
        assert _slide(outline, 1).font_size == 20

    def test_zones_exclude_numbering_and_report_fill(
        self, outline: DeckOutline
    ) -> None:
        assert _slide(outline, 0).zones == ZonesOutline(
            available=["content", "media", "title"],
            filled=["content", "title"],
            default="content",
            numbered=True,
        )

    def test_content_transition_and_cues(self, outline: DeckOutline) -> None:
        slide = _slide(outline, 0)

        assert slide.md == ContentRef(ContentKind.FILE, "slides/intro.md")
        assert slide.notes == ContentRef(ContentKind.FILE, "notes/intro.md")
        assert slide.transition == ValueOutline(
            type="Push",
            fields={"duration": 0.5, "easing": "ease-in-out", "direction": "left"},
        )
        fade, frame = slide.cues
        assert (fade.type, fade.element, fade.trigger) == ("FadeIn", "box", "on-click")
        assert frame.element is None
        assert fade.defined_at is not None
        assert (fade.defined_at.path, fade.defined_at.line) == ("deck.py", 15)

    def test_location(self, outline: DeckOutline) -> None:
        slide = _slide(outline, 0)

        assert slide.defined_at is not None
        assert (slide.defined_at.line, slide.defined_at.end_line) == (10, 16)


class TestHiddenAndBrokenSlides:
    def test_hidden_slide_has_no_number(self, outline: DeckOutline) -> None:
        slide = _slide(outline, 1)

        assert (slide.index, slide.number, slide.name) == (1, None, "later")
        assert slide.visible is False
        assert slide.notes == ContentRef(ContentKind.INLINE, None)

    def test_duplicate_name_is_an_error_on_each_slide_that_has_it(
        self, tmp_path: Path
    ) -> None:
        deck_path = tmp_path / "deck.py"
        deck_path.write_text(_DUPLICATE_NAME_DECK_PY, encoding="utf-8")
        outline = build_outline(DeckModule.load(deck_path).deck, tmp_path, deck_path)

        message = "2 slides are called 'same' (deck.py:5, hidden deck.py:7)"
        assert [slide.name for slide in outline.slides] == ["same", "other", "same"]
        assert [slide.errors for slide in outline.slides] == [[message], [], [message]]

    def test_layout_outside_the_project_is_named_by_reference(
        self, outline: DeckOutline
    ) -> None:
        slide = _slide(outline, 1)

        assert slide.path == "builtin:content"
        assert slide.parents == ["builtin:base", "builtin:numbered", "builtin:title"]

    def test_unresolvable_slide_reports_an_error_instead_of_failing(
        self, outline: DeckOutline
    ) -> None:
        slide = _slide(outline, 2)

        assert slide.zones is None
        assert len(slide.errors) == 1
        assert slide.number == 2

    def test_missing_md_and_notes_are_errors(self, tmp_path: Path) -> None:
        deck = Deck(
            slides=[
                Slide("a", svg="content", md=Path("gone.md"), notes=Path("lost.md"))
            ]
        )
        slide = build_outline(deck, tmp_path, tmp_path / "deck.py").slides[0]

        assert slide.md == ContentRef(ContentKind.FILE, "gone.md")
        assert slide.notes == ContentRef(ContentKind.FILE, "lost.md")
        assert slide.errors == [
            "md file not found: gone.md",
            "notes file not found: lost.md",
        ]
