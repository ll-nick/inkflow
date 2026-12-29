from __future__ import annotations

from pathlib import Path

import pytest

from inkflow.loaders import LoadedText, load_style
from inkflow.manifest import Deck, Slide
from inkflow.slides import (
    SlideFileError,
    find_md,
    find_notes,
    find_svg,
    load_md,
    load_notes,
    name_errors,
    uses_layout,
)

_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>\n'


def _write(path: Path, text: str = _SVG) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")
    return path


class TestFindSvg:
    def test_found_by_the_name(self, tmp_path: Path) -> None:
        expected = _write(tmp_path / "slides" / "01-title.svg")
        assert find_svg(Slide("01-title"), tmp_path) == expected

    def test_a_name_never_finds_a_layout(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "layouts" / "wide.svg")
        with pytest.raises(SlideFileError, match=r"slides/wide\.svg not found"):
            _ = find_svg(Slide("wide"), tmp_path)

    def test_a_bare_svg_is_a_layout_even_if_a_slide_has_that_name(
        self, tmp_path: Path
    ) -> None:
        _ = _write(tmp_path / "slides" / "wide.svg")
        layout = _write(tmp_path / "layouts" / "wide.svg")
        assert find_svg(Slide("a", svg="wide"), tmp_path) == layout

    @pytest.mark.parametrize("svg", ["figures/plot.svg", "title.svg"])
    def test_a_path_is_relative_to_the_project(self, tmp_path: Path, svg: str) -> None:
        _ = _write(tmp_path / "layouts" / "title.svg")
        expected = _write(tmp_path / svg)
        assert find_svg(Slide("a", svg=Path(svg)), tmp_path) == expected
        assert find_svg(Slide("a", svg=expected), tmp_path / "other") == expected

    @pytest.mark.parametrize("svg", ["figures/plot.svg", "./plot.svg", "figures/plot"])
    def test_a_path_written_as_a_string_is_explained(
        self, tmp_path: Path, svg: str
    ) -> None:
        _ = _write(tmp_path / svg)
        with pytest.raises(ValueError, match="a string is a name, not a path") as error:
            _ = find_svg(Slide("a", svg=svg), tmp_path)
        assert f'write Path("{svg}")' in str(error.value)

    @pytest.mark.parametrize(
        ("svg", "advice"),
        [
            ("content.svg", 'Write "content"'),
            ("builtin:content.svg", 'Write "builtin:content"'),
            ("drawn.svg", 'write svg=Path("slides/drawn.svg")'),
            (Path("figures/plot"), 'Write Path("figures/plot.svg")'),
        ],
    )
    def test_a_wrong_extension_is_explained(
        self, tmp_path: Path, svg: Path | str, advice: str
    ) -> None:
        _ = _write(tmp_path / "slides" / "drawn.svg")
        _ = _write(tmp_path / "figures" / "plot.svg")
        with pytest.raises(ValueError, match=r"layout|not found") as error:
            _ = find_svg(Slide("a", svg=svg), tmp_path)
        assert advice in str(error.value)

    def test_files_outside_the_project_have_a_plain_path(self, tmp_path: Path) -> None:
        shared = _write(tmp_path / "shared" / "s.svg")
        notes = _write(tmp_path / "shared" / "n.md", "text")
        slide = Slide("a", svg=Path("../shared/s.svg"), notes=Path("../shared/n.md"))
        assert find_svg(slide, tmp_path / "project") == shared
        assert find_notes(slide, tmp_path / "project") == notes

    @pytest.mark.parametrize("svg", [Path("slides/b.svg"), "builtin:nope", "nope"])
    def test_a_written_svg_has_to_exist(self, tmp_path: Path, svg: Path | str) -> None:
        _ = _write(tmp_path / "slides" / "a.svg")
        with pytest.raises(ValueError, match="not found"):
            _ = find_svg(Slide("a", svg=svg), tmp_path)

    def test_a_drawing_named_like_a_layout_is_suggested(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "slides" / "drawing.svg")
        with pytest.raises(SlideFileError) as error:
            _ = find_svg(Slide("a", svg="drawing"), tmp_path)
        assert 'write svg=Path("slides/drawing.svg")' in str(error.value)

    @pytest.mark.parametrize(
        ("slide", "advice"),
        [
            (Slide("content", md="agenda"), 'Slide("agenda", svg="content")'),
            (Slide("content", md="slides/agenda.md"), 'Slide("agenda", svg="content")'),
            (Slide("content", md=Path("text/a.md")), 'Slide("a", svg="content")'),
            (Slide("content", md="hi"), 'Slide("<name>", svg="content")'),
            (Slide("fact"), 'Slide("fact", svg="fact")'),
        ],
        ids=["name-of-a-file", "string-path", "path", "text", "own-markdown"],
    )
    def test_a_name_meant_as_a_layout_is_explained(
        self, tmp_path: Path, slide: Slide, advice: str
    ) -> None:
        _ = _write(tmp_path / "slides" / "agenda.md", "# Agenda")
        _ = _write(tmp_path / "slides" / "fact.md", "# Fact")
        with pytest.raises(SlideFileError) as error:
            _ = find_svg(slide, tmp_path)
        assert f"{slide.name!r} is a layout. Write {advice}" in str(error.value)


class TestUsesLayout:
    @pytest.mark.parametrize(
        ("svg", "expected"),
        [
            (None, False),
            ("content", True),
            ("builtin:content", True),
            (Path("title.svg"), False),
        ],
    )
    def test_the_type_decides(self, svg: Path | str | None, expected: bool) -> None:
        assert uses_layout(Slide("a", svg=svg)) is expected


class TestFindMdAndNotes:
    def test_found_by_the_name(self, tmp_path: Path) -> None:
        md = _write(tmp_path / "slides" / "a.md", "text")
        notes = _write(tmp_path / "notes" / "a.md", "text")
        assert find_md(Slide("a"), tmp_path) == md
        assert find_notes(Slide("a"), tmp_path) == notes

    def test_missing_by_the_name_is_no_error(self, tmp_path: Path) -> None:
        assert find_md(Slide("a"), tmp_path) is None
        assert find_notes(Slide("a"), tmp_path) is None

    def test_what_is_written_wins(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "slides" / "a.md", "text")
        _ = _write(tmp_path / "notes" / "a.md", "text")
        other = _write(tmp_path / "text" / "other.md", "text")
        slide = Slide("a", md=Path("text/other.md"), notes=Path("text/other.md"))
        assert find_md(slide, tmp_path) == other
        assert find_notes(slide, tmp_path) == other

    def test_a_string_is_text_even_if_a_file_has_that_name(
        self, tmp_path: Path
    ) -> None:
        file = _write(tmp_path / "slides" / "b.md", "from the file")
        name = "slides/b.md"
        assert load_md(Slide("a", md=name), tmp_path) == LoadedText(name, None)
        assert name in load_notes(Slide("a", notes=name), tmp_path).text
        assert load_style(name, tmp_path) == name
        assert load_style(Path(name), tmp_path) == file.read_text(encoding="utf-8")

    def test_an_empty_string_ignores_the_files(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "slides" / "a.md", "text")
        _ = _write(tmp_path / "notes" / "a.md", "text")
        slide = Slide("a", md="", notes="")
        md = load_md(slide, tmp_path)
        assert md is not None
        assert md.text == ""
        assert load_notes(slide, tmp_path).text == ""

    @pytest.mark.parametrize(
        ("written", "advice"),
        [
            ("b", "slides/b.md"),
            ("b.md", "slides/b.md"),
            ("text/c", "text/c.md"),
            ("text/gone.md", None),
        ],
    )
    def test_a_written_file_has_to_exist(
        self, tmp_path: Path, written: str, advice: str | None
    ) -> None:
        _ = _write(tmp_path / "slides" / "a.md", "text")
        _ = _write(tmp_path / "slides" / "b.md", "text")
        _ = _write(tmp_path / "text" / "c.md", "text")
        with pytest.raises(SlideFileError, match="md file not found") as error:
            _ = find_md(Slide("a", md=Path(written)), tmp_path)
        hint = f'Write md=Path("{advice}")' if advice else "Write"
        assert (hint in str(error.value)) is (advice is not None)

    def test_missing_notes_are_suggested_from_the_notes_folder(
        self, tmp_path: Path
    ) -> None:
        _ = _write(tmp_path / "slides" / "b.md", "text")
        _ = _write(tmp_path / "notes" / "b.md", "text")
        with pytest.raises(SlideFileError, match=r'Write notes=Path\("notes/b\.md"\)'):
            _ = find_notes(Slide("a", notes=Path("b")), tmp_path)


class TestNameErrors:
    @pytest.mark.parametrize(
        ("name", "advice"),
        [
            ("title.svg", 'Slide("title")'),
            ("intro.md", 'Slide("intro")'),
            ("slides/title.svg", 'Slide("title")'),
            ("figures/plot.svg", 'Slide("plot", svg=Path("figures/plot.svg"))'),
            ("builtin:center", 'Slide("<name>", svg="builtin:center")'),
            ("part: one", 'Slide("<name>")'),
            ("a\\b", 'Slide("b", svg=Path("a/b"))'),
            ("./plot.svg", 'Slide("plot", svg=Path("plot.svg"))'),
            ("Title.SVG", 'Slide("Title")'),
        ],
    )
    def test_refused_names(self, tmp_path: Path, name: str, advice: str) -> None:
        errors = name_errors(Deck(slides=[Slide(name)]), tmp_path)
        assert list(errors) == [name]
        assert errors[name].endswith(f"Write {advice}")

    @pytest.mark.parametrize("name", ["", " "])
    def test_empty_names(self, tmp_path: Path, name: str) -> None:
        assert name in name_errors(Deck(slides=[Slide(name)]), tmp_path)

    @pytest.mark.parametrize("name", ["v1.2-results", "01-intro", "Zwei Wörter"])
    def test_allowed_names(self, tmp_path: Path, name: str) -> None:
        assert name_errors(Deck(slides=[Slide(name)]), tmp_path) == {}

    def test_shared_names_count_hidden_slides(self, tmp_path: Path) -> None:
        deck = Deck(slides=[Slide("a"), Slide("b"), Slide("a", visible=False)])
        errors = name_errors(deck, tmp_path)
        assert list(errors) == ["a"]
        assert errors["a"].startswith("2 slides are called 'a' (")
        assert ", hidden " in errors["a"]

    def test_slides_that_shared_a_layout_are_explained(self, tmp_path: Path) -> None:
        _ = _write(tmp_path / "slides" / "a.md", "text")
        deck = Deck(slides=[Slide("content", md="a"), Slide("content", md="b")])
        assert name_errors(deck, tmp_path)["content"].endswith(
            '. \'content\' is a layout. Write Slide("a", svg="content")'
        )

    def test_no_layout_hint_if_the_name_is_not_meant_as_one(
        self, tmp_path: Path
    ) -> None:
        with_svg = Deck(slides=[Slide("content", svg="base")] * 2)
        assert "is a layout" not in name_errors(with_svg, tmp_path)["content"]
        _ = _write(tmp_path / "slides" / "content.svg")
        own_drawing = Deck(slides=[Slide("content"), Slide("content")])
        assert "is a layout" not in name_errors(own_drawing, tmp_path)["content"]


class TestLoadNotes:
    def test_none_returns_empty(self, tmp_path: Path) -> None:
        assert load_notes(Slide("a"), tmp_path).text == ""

    def test_inline_rendered_as_markdown(self, tmp_path: Path) -> None:
        result = load_notes(
            Slide("a", notes="First paragraph.\n\nSecond paragraph."), tmp_path
        ).text
        assert "<p>First paragraph.</p>" in result
        assert "<p>Second paragraph.</p>" in result

    def test_inline_markdown_formatting_applied(self, tmp_path: Path) -> None:
        result = load_notes(Slide("a", notes="Remember **this**."), tmp_path).text
        assert "<strong>this</strong>" in result

    def test_file_path_rendered_as_markdown(self, tmp_path: Path) -> None:
        (tmp_path / "notes.md").write_text("Remember **this**.\n", encoding="utf-8")
        result = load_notes(Slide("a", notes=Path("notes.md")), tmp_path).text
        assert "<strong>this</strong>" in result

    def test_any_file_rendered_as_markdown(self, tmp_path: Path) -> None:
        (tmp_path / "notes.html").write_text("# Heading\n", encoding="utf-8")
        result = load_notes(Slide("a", notes=Path("notes.html")), tmp_path).text
        assert "Heading" in result

    def test_relative_path_resolved_from_project_dir(self, tmp_path: Path) -> None:
        sub = tmp_path / "notes"
        sub.mkdir()
        (sub / "slide1.md").write_text("A note.\n", encoding="utf-8")
        result = load_notes(Slide("a", notes=Path("notes/slide1.md")), tmp_path).text
        assert "A note." in result

    def test_absolute_path_used_directly(self, tmp_path: Path) -> None:
        f = tmp_path / "abs.md"
        f.write_text("Absolute.\n", encoding="utf-8")
        result = load_notes(Slide("a", notes=f), tmp_path / "other").text
        assert "Absolute." in result
