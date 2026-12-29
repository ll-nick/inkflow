from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from typing_extensions import override

from inkflow import Deck, Image, Layout, Overlay, Slide, Theme, Video
from inkflow.layout import find_named, resolve_parent_path
from inkflow.provenance import DeckError
from inkflow.references import (
    AssetKind,
    Namespace,
    QualifiedName,
    Url,
    as_layout,
    as_overlays,
    from_attribute,
    media_source,
    reference_text,
)


class TestSlideName:
    @pytest.mark.parametrize(
        ("name", "advice"),
        [
            ("title.svg", 'Slide("title")'),
            ("intro.md", 'Slide("intro")'),
            ("slides/title.svg", 'Slide("title")'),
            ("figures/plot.svg", 'Slide("plot", svg=Path("figures/plot.svg"))'),
            ("builtin:center", 'Slide("<name>", svg="builtin:center")'),
            ("part: one", 'Slide("<name>")'),
            ("a\\b", 'Slide("b", svg=Path("slides/a/b.svg"))'),
            ("./plot.svg", 'Slide("plot", svg=Path("plot.svg"))'),
            ("Title.SVG", 'Slide("Title")'),
            ("slides/part/intro", 'Slide("intro", svg=Path("slides/part/intro.svg"))'),
            ("slides/intro.md", 'Slide("intro")'),
            ("text/intro.md", 'Slide("intro", md=Path("text/intro.md"))'),
        ],
    )
    def test_refused_names(self, name: str, advice: str) -> None:
        with pytest.raises(DeckError) as error:
            _ = Slide(name)
        assert repr(name) in str(error.value)
        assert str(error.value).endswith(f"Write {advice}")

    @pytest.mark.parametrize("name", ["", " "])
    def test_empty_names(self, name: str) -> None:
        with pytest.raises(DeckError, match="needs a name"):
            _ = Slide(name)

    @pytest.mark.parametrize("name", ["v1.2-results", "01-intro", "Zwei Wörter"])
    def test_allowed_names(self, name: str) -> None:
        assert Slide(name).name == name


class TestLayoutAndOverlayNames:
    @pytest.mark.parametrize(
        ("text", "advice"),
        [
            ("figures/plot.svg", 'write Path("figures/plot.svg")'),
            ("./plot.svg", 'write Path("./plot.svg")'),
            ("a\\b.svg", 'write Path("a/b.svg")'),
            ("figures/plot", 'write Path("figures/plot.svg")'),
            ("content.svg", 'Write "content"'),
            ("builtin:content.svg", 'Write "builtin:content"'),
            ("bultin:content", "except after local, theme, builtin"),
            ("theme:a\\b", "a name is not a path"),
            ("theme:../a", "cannot have '.', '..'"),
            ("builtin:/a", "cannot have '.', '..'"),
            ("theme:a//b", "cannot have '.', '..'"),
            ("theme:a/", "cannot have '.', '..'"),
            ("local:sub/foo.svg", 'Write "local:sub/foo"'),
            ("local:../foo", '/../foo.svg")'),
            ("theme:", "the name is empty"),
            ("", "the name is empty"),
        ],
    )
    def test_refused_wherever_a_name_is_given(self, text: str, advice: str) -> None:
        attempts: list[Callable[[], object]] = [
            lambda: Layout(text),
            lambda: Overlay(text),
            lambda: Slide("a", svg=text),
            lambda: Slide("a", overlays=["footer", text]),
            lambda: Deck(overlays=[text]),
        ]
        for attempt in attempts:
            with pytest.raises(DeckError) as error:
                _ = attempt()
            assert advice in str(error.value)

    @pytest.mark.parametrize("reference", [Layout, Overlay])
    def test_a_prefixed_name_can_be_in_a_subfolder(
        self, reference: type[Layout | Overlay], tmp_path: Path
    ) -> None:
        class Branded(Theme):
            @override
            def asset_dir(self) -> Path:
                return tmp_path / "theme"

        for namespace, root in (
            ("local", tmp_path),
            ("theme", tmp_path / "theme"),
        ):
            file = root / reference.kind / "sub" / "foo.svg"
            file.parent.mkdir(parents=True)
            _ = file.write_text("<svg/>", encoding="utf-8")
            text = f"{namespace}:sub/foo"
            assert find_named(reference(text), tmp_path, Branded()) == file
            assert (
                resolve_parent_path(
                    f"{text}.svg", tmp_path, tmp_path, Branded(), reference.kind
                )
                == file
            )

    def test_a_slash_without_a_prefix_suggests_both_meanings(self) -> None:
        with pytest.raises(DeckError) as error:
            _ = Slide("a", svg="sub/foo")
        assert str(error.value).endswith(
            'write Path("sub/foo.svg"), for one in layouts/ "local:sub/foo"'
        )

    @pytest.mark.parametrize("text", ["sub/foo.svg", "./foo", "../foo", "/foo"])
    def test_what_can_only_be_a_file_suggests_only_that(self, text: str) -> None:
        with pytest.raises(DeckError) as error:
            _ = Slide("a", svg=text)
        assert "local:" not in str(error.value)

    def test_a_theme_is_checked_by_the_deck(self) -> None:
        class Branded(Theme):
            overlays: Sequence[Overlay | Path | str] = ("chrome/brand.svg",)

        with pytest.raises(DeckError, match="theme 'Branded': overlay 'chrome"):
            _ = Deck(theme=Branded())

    def test_forgotten_brackets_are_explained(self) -> None:
        for attempt in (
            lambda: Deck(overlays="footer"),
            lambda: Slide("a", overlays="footer"),
        ):
            with pytest.raises(DeckError, match=r'Write overlays=\["footer"\]'):
                _ = attempt()

    def test_the_message_starts_with_the_line(self) -> None:
        with pytest.raises(DeckError, match=r"^test_references\.py:\d+: overlay 'a/b'"):
            _ = Overlay("a/b")

    def test_parts_of_a_name(self) -> None:
        assert Layout("content").qualified_name == QualifiedName(None, "content")
        assert Layout("theme:a").qualified_name == QualifiedName(Namespace.THEME, "a")
        assert Layout(Path("a.svg")).qualified_name is None

    def test_a_name_with_a_dot_is_found(self, tmp_path: Path) -> None:
        layout = tmp_path / "layouts" / "v1.2.svg"
        layout.parent.mkdir()
        layout.write_text("<svg/>", encoding="utf-8")
        assert find_named(Layout("v1.2"), tmp_path, None) == layout


class TestShorthand:
    def test_fields_keep_what_was_written(self) -> None:
        slide = Slide("a", svg="content", overlays=["footer"])
        assert slide.svg == "content"
        assert slide.overlays == ["footer"]

    def test_strings_and_paths_become_what_they_stand_for(self) -> None:
        file = Path("chrome/logo.svg")
        assert as_layout("content") == Layout("content")
        assert as_layout(file) == file
        assert as_overlays(["footer", file, Overlay("logo")]) == [
            Overlay("footer"),
            Overlay(file),
            Overlay("logo"),
        ]

    def test_deck_and_theme_overlays(self) -> None:
        class Branded(Theme):
            overlays: Sequence[Overlay | Path | str] = ("theme:brand",)

        assert Deck(theme=Branded()).effective_overlays == [Overlay("theme:brand")]
        assert Deck(theme=Branded(), overlays=["a"]).effective_overlays == [
            Overlay("a")
        ]

    def test_text(self) -> None:
        assert reference_text(Layout("content")) == "content"
        assert reference_text(Overlay(Path("chrome/logo.svg"))) == "chrome/logo.svg"


class TestFromAttribute:
    @pytest.mark.parametrize(
        ("text", "src"),
        [
            ("content", "content"),
            ("content.svg", "content"),
            ("Content.SVG", "Content"),
            ("builtin:content.svg", "builtin:content"),
            ("local:sub/foo", "local:sub/foo"),
            ("../layouts/main", Path("../layouts/main.svg")),
            ("./main.svg", Path("main.svg")),
        ],
    )
    def test_a_slash_marks_a_path(self, text: str, src: Path | str) -> None:
        assert from_attribute(text, Overlay) == Overlay(src)

    @pytest.mark.parametrize("text", ["local:../foo", "", "builtin:", "a.svg.svg"])
    def test_refused_without_a_line_of_deck_py(self, text: str) -> None:
        with pytest.raises(ValueError, match=f"^{AssetKind.LAYOUT.singular} ") as error:
            _ = from_attribute(text, Layout)
        assert not isinstance(error.value, DeckError)


class TestStyle:
    @pytest.mark.parametrize(
        ("css", "path"),
        [
            ("styles/deck.css", "styles/deck.css"),
            (" Deck.CSS\n", "Deck.CSS"),
            ("styles\\deck.css", "styles/deck.css"),
        ],
    )
    def test_a_forgotten_path_is_explained(self, css: str, path: str) -> None:
        attempts: list[tuple[str, Callable[[], object]]] = [
            ("style", lambda: Deck(style=css)),
            ("extra_style", lambda: Slide("a", extra_style=css)),
        ]
        for field, attempt in attempts:
            with pytest.raises(DeckError, match=rf"\d+: {field} ") as error:
                _ = attempt()
            assert str(error.value).endswith(f'write Path("{path}")')

    @pytest.mark.parametrize(
        "css", [None, "", Path("deck.css"), "a { b: c }", '@import "deck.css";']
    )
    def test_css_and_files_are_accepted(self, css: Path | str | None) -> None:
        assert Deck(style=css).style == css
        assert Slide("a", extra_style=css).extra_style == css


class TestMedia:
    @pytest.mark.parametrize(
        "url", ["https://a.b/c.png", "http://a.b", "//a.b/c.png", "data:image/png,x"]
    )
    def test_urls_are_told_by_how_they_start(self, url: str) -> None:
        assert isinstance(media_source(url), Url)

    def test_everything_else_is_a_file(self) -> None:
        assert media_source("assets/a.png") == Path("assets/a.png")
        assert media_source(Path("a.png")) == Path("a.png")

    def test_empty_sources_are_refused(self) -> None:
        for attempt, field in (
            (lambda: Image(""), "src"),
            (lambda: Image("a.png", alt_src=""), "alt_src"),
            (lambda: Video("a.mp4", poster=""), "poster"),
        ):
            with pytest.raises(DeckError, match=f"{field} is empty"):
                _ = attempt()
