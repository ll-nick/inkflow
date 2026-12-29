from __future__ import annotations

from pathlib import Path

from inkflow.manifest import Inline, Slide
from inkflow.slides import find_svg, load_notes

_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>\n'


class TestFindSvg:
    def _make_slide(self, tmp_path: Path, name: str) -> Path:
        p = tmp_path / "slides" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_SVG, encoding="utf-8")
        return p

    def test_bare_name_finds_slides_svg(self, tmp_path: Path) -> None:
        expected = self._make_slide(tmp_path, "title.svg")
        assert find_svg(Slide("title"), tmp_path) == expected

    def test_svg_filename_finds_slides_svg(self, tmp_path: Path) -> None:
        expected = self._make_slide(tmp_path, "01-title.svg")
        assert find_svg(Slide("01-title.svg"), tmp_path) == expected

    def test_explicit_slides_prefix_still_works(self, tmp_path: Path) -> None:
        expected = self._make_slide(tmp_path, "01-title.svg")
        assert find_svg(Slide("slides/01-title.svg"), tmp_path) == expected

    def test_bare_name_not_in_slides_falls_through_to_layout(
        self, tmp_path: Path
    ) -> None:
        layout = tmp_path / "layouts" / "content.svg"
        layout.parent.mkdir(parents=True, exist_ok=True)
        layout.write_text(_SVG, encoding="utf-8")
        assert find_svg(Slide("content"), tmp_path) == layout


class TestLoadNotes:
    def test_none_returns_empty(self, tmp_path: Path) -> None:
        assert load_notes(Slide("a"), tmp_path).text == ""

    def test_inline_rendered_as_markdown(self, tmp_path: Path) -> None:
        result = load_notes(
            Slide("a", notes=Inline("First paragraph.\n\nSecond paragraph.")), tmp_path
        ).text
        assert "<p>First paragraph.</p>" in result
        assert "<p>Second paragraph.</p>" in result

    def test_inline_markdown_formatting_applied(self, tmp_path: Path) -> None:
        result = load_notes(
            Slide("a", notes=Inline("Remember **this**.")), tmp_path
        ).text
        assert "<strong>this</strong>" in result

    def test_file_path_rendered_as_markdown(self, tmp_path: Path) -> None:
        (tmp_path / "notes.md").write_text("Remember **this**.\n", encoding="utf-8")
        result = load_notes(Slide("a", notes="notes.md"), tmp_path).text
        assert "<strong>this</strong>" in result

    def test_any_file_rendered_as_markdown(self, tmp_path: Path) -> None:
        (tmp_path / "notes.html").write_text("# Heading\n", encoding="utf-8")
        result = load_notes(Slide("a", notes="notes.html"), tmp_path).text
        assert "Heading" in result

    def test_relative_path_resolved_from_project_dir(self, tmp_path: Path) -> None:
        sub = tmp_path / "notes"
        sub.mkdir()
        (sub / "slide1.md").write_text("A note.\n", encoding="utf-8")
        result = load_notes(Slide("a", notes="notes/slide1.md"), tmp_path).text
        assert "A note." in result

    def test_absolute_path_used_directly(self, tmp_path: Path) -> None:
        f = tmp_path / "abs.md"
        f.write_text("Absolute.\n", encoding="utf-8")
        result = load_notes(Slide("a", notes=str(f)), tmp_path / "other").text
        assert "Absolute." in result
