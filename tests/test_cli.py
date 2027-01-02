from __future__ import annotations

import json
import re
import textwrap
from importlib.resources import files
from pathlib import Path
from typing import TypedDict, cast

import click
import pytest
import yaml
from click.testing import CliRunner

from inkflow import transitions
from inkflow.cli import main

ROOT = "<root>"
FlagsByCommand = dict[str, dict[str, bool]]
"""Long option -> whether it takes a value, per command path."""


class _NamedNode(TypedDict):
    name: str


class SpecNode(_NamedNode, total=False):
    """One command in the carapace spec — the shape `yaml.safe_load` hands back."""

    flags: dict[str, str]
    commands: list[SpecNode]
    completion: dict[str, dict[str, list[str]]]


_DECK_PY = textwrap.dedent("""\
    from inkflow import Deck, Slide

    def main():
        return Deck(slides=[Slide("01")])
""")

_SLIDE_SVG = textwrap.dedent("""\
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080">
      <rect id="my-rect" x="0" y="0" width="10" height="10"/>
    </svg>
""")

_OVERLAY_DECK = textwrap.dedent("""\
    from inkflow import Deck, Overlay, Slide

    def main():
        return Deck(
            slides=[Slide("01")],
            overlays=[Overlay("footer")],
        )
""")

_OVERLAY_SVG = textwrap.dedent("""\
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080">
      <text id="footer" x="80" y="1050">chrome</text>
    </svg>
""")

# An SVG carrying Inkscape editor metadata that `clean` strips.
_DIRTY_SVG = textwrap.dedent("""\
    <svg xmlns="http://www.w3.org/2000/svg"
         xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
         xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
         inkscape:version="1.3.2" viewBox="0 0 1920 1080">
      <sodipodi:namedview id="namedview1" inkscape:zoom="1.0"/>
      <rect id="box" x="0" y="0" width="10" height="10"/>
    </svg>
""")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A minimal deck.py + one slide, inside an isolated cwd."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "deck.py").write_text(_DECK_PY, encoding="utf-8")
    slides = tmp_path / "slides"
    slides.mkdir()
    (slides / "01.svg").write_text(_SLIDE_SVG, encoding="utf-8")
    return tmp_path


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


class TestDeckOption:
    @pytest.mark.parametrize("cmd", ["serve", "build", "export"])
    def test_missing_deck_exits_1(self, runner: CliRunner, cmd: str) -> None:
        result = runner.invoke(main, [cmd, "--deck", "nope.py"])
        assert result.exit_code == 1
        assert "deck not found" in result.output

    @pytest.mark.parametrize("cmd", ["serve", "build", "export"])
    def test_positional_deck_rejected(self, runner: CliRunner, cmd: str) -> None:
        result = runner.invoke(main, [cmd, "mydeck.py"])
        assert result.exit_code == 2

    def test_short_flag_missing_deck(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["build", "-d", "nope.py"])
        assert result.exit_code == 1
        assert "deck not found" in result.output

    @pytest.mark.usefixtures("project")
    def test_export_bad_size_exits_1(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["export", "--size", "huge"])
        assert result.exit_code == 1
        assert "--size must be WxH" in result.output


class TestMissingFile:
    @pytest.mark.usefixtures("project")
    def test_clean_missing_file(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["svg", "clean", "ghost.svg"])
        assert result.exit_code == 1
        assert "file not found" in result.output

    @pytest.mark.usefixtures("project")
    def test_colorize_missing_file(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["svg", "colorize", "ghost.svg"])
        assert result.exit_code == 1
        assert "file not found" in result.output

    @pytest.mark.usefixtures("project")
    def test_parent_get_missing_file(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["parent", "get", "ghost.svg"])
        assert result.exit_code == 1
        assert "file not found" in result.output

    @pytest.mark.usefixtures("project")
    def test_parent_set_missing_file(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["parent", "set", "ghost.svg", "builtin:base"])
        assert result.exit_code == 1
        assert "file not found" in result.output

    @pytest.mark.usefixtures("project")
    def test_sync_missing_file(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["svg", "sync", "ghost.svg"])
        assert result.exit_code == 1
        assert "file not found" in result.output

    @pytest.mark.usefixtures("project")
    def test_clean_validates_before_writing(self, runner: CliRunner) -> None:
        # A dirty file listed alongside a missing one must be left untouched
        # because validation happens up front.
        Path("dirty.svg").write_text(_DIRTY_SVG, encoding="utf-8")
        before = Path("dirty.svg").read_text(encoding="utf-8")
        result = runner.invoke(main, ["svg", "clean", "dirty.svg", "ghost.svg"])
        assert result.exit_code == 1
        assert Path("dirty.svg").read_text(encoding="utf-8") == before


class TestAssetWarnings:
    @pytest.mark.parametrize("command", [["verify"], ["deck", "show"]])
    def test_markdown_paths_are_relative_to_the_markdown_file(
        self, runner: CliRunner, project: Path, command: list[str]
    ) -> None:
        (project / "deck.py").write_text(
            "from inkflow import Deck, Slide\n\n\n"
            + "def main() -> Deck:\n"
            + '    return Deck(slides=[Slide("photo", svg="content")])\n',
            encoding="utf-8",
        )
        (project / "slides").mkdir(exist_ok=True)
        (project / "slides" / "photo.md").write_text(
            "![](../assets/inside.png)\n\n![](../../outside.png)\n", encoding="utf-8"
        )
        result = runner.invoke(main, command)
        assert result.exit_code == 0
        output = " ".join(result.output.split())
        assert "slides/photo.md: asset lives outside the project" in output
        assert "outside.png" in output
        assert "inside.png" not in output


class TestDeckFallback:
    @pytest.mark.usefixtures("project")
    def test_clean_no_files_uses_deck(self, runner: CliRunner) -> None:
        Path("slides/01.svg").write_text(_DIRTY_SVG, encoding="utf-8")
        result = runner.invoke(main, ["svg", "clean"])
        assert result.exit_code == 0
        assert "Wrote  slides/01.svg" in result.output
        # The deck slide was rewritten clean (no inkscape metadata left).
        assert "inkscape:" not in Path("slides/01.svg").read_text(encoding="utf-8")

    @pytest.mark.usefixtures("project")
    def test_clean_check_no_files_clean_deck_exits_0(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["svg", "clean", "--check"])
        assert result.exit_code == 0

    @pytest.mark.usefixtures("project")
    def test_colorize_no_files_uses_deck(self, runner: CliRunner) -> None:
        # No hex to remap, so it reports the deck slide with no changes.
        result = runner.invoke(main, ["svg", "colorize"])
        assert result.exit_code == 0
        assert "in 1 file(s)" in result.output

    @pytest.mark.usefixtures("project")
    def test_colorize_no_deck_no_files_errors(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["svg", "colorize", "--no-deck"])
        assert result.exit_code == 1
        assert "name the files" in result.output

    def test_sweep_includes_local_layout_once(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # An md slide has no content SVG of its own; its base is a local layout.
        # The sweep must reach that layout (once, even when referenced by several
        # slides) but leave its built-in ancestor alone.
        deck_py = textwrap.dedent("""\
            from inkflow import Deck, Slide
            def main():
                return Deck(slides=[
                    Slide("a", svg="card"),
                    Slide("b", svg="card"),
                ])
        """)
        monkeypatch.chdir(tmp_path)
        Path("deck.py").write_text(deck_py, encoding="utf-8")
        Path("slides").mkdir()
        for name in ("a.md", "b.md"):
            (Path("slides") / name).write_text("# hi", encoding="utf-8")
        layouts = Path("layouts")
        layouts.mkdir()
        (layouts / "card.svg").write_text(_PARENTED_SVG, encoding="utf-8")

        result = runner.invoke(main, ["parent", "get"])
        assert result.exit_code == 0
        # The reused local layout appears exactly once in the sweep.
        assert result.output.count("layouts/card.svg") == 1
        # The built-in ancestor (builtin:base) is never touched.
        assert "base.svg" not in result.output


class TestAdd:
    @pytest.mark.usefixtures("project")
    def test_parented_slide(self, runner: CliRunner) -> None:
        result = runner.invoke(
            main, ["svg", "new", "slides/new.svg", "--parent", "builtin:base"]
        )
        assert result.exit_code == 0
        assert "`inkflow slide add new`" in result.output
        svg = Path("slides/new.svg").read_text(encoding="utf-8")
        assert 'inkflow:parent="builtin:base"' in svg

    @pytest.mark.usefixtures("project")
    def test_blank_slide_has_no_parent(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["svg", "new", "slides/blank.svg"])
        assert result.exit_code == 0
        svg = Path("slides/blank.svg").read_text(encoding="utf-8")
        assert "inkflow:parent" not in svg

    @pytest.mark.usefixtures("project")
    def test_existing_output_rejected(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["svg", "new", "slides/01.svg"])
        assert result.exit_code == 1
        assert "already exists" in result.output

    def test_no_deck_parented_without_deck_py(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(
            main, ["svg", "new", "wired.svg", "--parent", "builtin:base", "--no-deck"]
        )
        assert result.exit_code == 0
        svg = Path("wired.svg").read_text(encoding="utf-8")
        assert 'inkflow:parent="builtin:base"' in svg


class TestParentGet:
    @pytest.mark.usefixtures("project")
    def test_single_file_bare_value(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["parent", "get", "slides/01.svg"])
        assert result.exit_code == 0
        assert result.output.strip() == "slides/01.svg: (no parent)"

    @pytest.mark.usefixtures("project")
    def test_multiple_files_prefixed(self, runner: CliRunner) -> None:
        Path("slides/02.svg").write_text(_SLIDE_SVG, encoding="utf-8")
        result = runner.invoke(
            main, ["parent", "get", "slides/01.svg", "slides/02.svg"]
        )
        assert result.exit_code == 0
        assert "slides/01.svg: (no parent)" in result.output
        assert "slides/02.svg: (no parent)" in result.output

    @pytest.mark.usefixtures("project")
    def test_no_files_lists_deck_slides(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["parent", "get"])
        assert result.exit_code == 0
        # The deck's single slide is listed in the aligned overview.
        assert "slides/01.svg" in result.output
        assert "(no parent)" in result.output

    def test_list_command_removed(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["parent", "list"])
        assert result.exit_code == 2


_PARENTED_SVG = textwrap.dedent("""\
    <svg xmlns="http://www.w3.org/2000/svg"
         xmlns:inkflow="urn:inkflow"
         inkflow:parent="builtin:base"
         viewBox="0 0 1920 1080" width="1920" height="1080">
    </svg>
""")

_DUPLICATE_HIDDEN_NAME_DECK = """\
from inkflow import Deck, Slide


def main() -> Deck:
    return Deck(
        slides=[
            Slide("01"),
            Slide("[same]", visible=False),
            Slide("[same]", visible=False),
        ],
    )
"""

_MISSING_SRC_DECK = textwrap.dedent("""\
    from inkflow import Deck, Slide
    def main():
        return Deck(slides=[Slide('missing')])
""")

_AUTOPLAY_CONFLICT_DECK = textwrap.dedent("""\
    from inkflow import Deck, Slide, Video, animations
    def main():
        return Deck(slides=[Slide('01',
            zones={'media': Video('clip.mp4', autoplay=True)},
            animations=[animations.PlayVideo('media')])])
""")

_MEDIA_ZONE_SVG = textwrap.dedent("""\
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080">
      <rect id="zone-media" x="0" y="0" width="100" height="100"/>
    </svg>
""")


class TestCleanModes:
    @pytest.mark.usefixtures("project")
    def test_check_dirty_exits_1_untouched(self, runner: CliRunner) -> None:
        Path("dirty.svg").write_text(_DIRTY_SVG, encoding="utf-8")
        result = runner.invoke(main, ["svg", "clean", "--check", "dirty.svg"])
        assert result.exit_code == 1
        assert Path("dirty.svg").read_text(encoding="utf-8") == _DIRTY_SVG

    @pytest.mark.usefixtures("project")
    def test_check_clean_exits_0(self, runner: CliRunner) -> None:
        Path("clean.svg").write_text(_SLIDE_SVG, encoding="utf-8")
        result = runner.invoke(main, ["svg", "clean", "--check", "clean.svg"])
        assert result.exit_code == 0

    @pytest.mark.usefixtures("project")
    def test_cleaned_prints_without_writing(self, runner: CliRunner) -> None:
        Path("dirty.svg").write_text(_DIRTY_SVG, encoding="utf-8")
        result = runner.invoke(main, ["svg", "cleaned", "dirty.svg"])
        assert result.exit_code == 0
        assert "inkscape:" not in result.stdout
        assert '<rect id="box"' in result.stdout
        assert Path("dirty.svg").read_text(encoding="utf-8") == _DIRTY_SVG

    def test_cleaned_reserializes_a_clean_file(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Both sides of a git diff must come out formatted alike. `svg clean`
        # leaves a file that holds no metadata as it is, single quotes and all,
        # so the diff driver cannot just print the file.
        # Outside any project: git runs the diff driver from the repo root.
        monkeypatch.chdir(tmp_path)
        quoted = "<svg xmlns='http://www.w3.org/2000/svg'><rect id='box'/></svg>"
        Path("quoted.svg").write_text(quoted, encoding="utf-8")
        assert runner.invoke(main, ["svg", "clean", "quoted.svg"]).exit_code == 0
        assert Path("quoted.svg").read_text(encoding="utf-8") == quoted
        dirty = quoted.replace(
            "<svg ",
            '<svg xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
            + 'inkscape:version="1.3" ',
        )
        Path("dirty.svg").write_text(dirty, encoding="utf-8")
        printed = [
            runner.invoke(main, ["svg", "cleaned", name]).stdout
            for name in ("quoted.svg", "dirty.svg")
        ]
        assert printed[0] == printed[1]
        assert '<rect id="box"/>' in printed[0]


class TestSyncCheck:
    def test_check_stale_then_write(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("s.svg").write_text(_PARENTED_SVG, encoding="utf-8")
        stale = runner.invoke(main, ["svg", "sync", "--check", "--no-deck", "s.svg"])
        assert stale.exit_code == 1
        written = runner.invoke(main, ["svg", "sync", "--no-deck", "s.svg"])
        assert written.exit_code == 0
        fresh = runner.invoke(main, ["svg", "sync", "--check", "--no-deck", "s.svg"])
        assert fresh.exit_code == 0


class TestSyncOverlays:
    def _overlay_project(self) -> None:
        Path("deck.py").write_text(_OVERLAY_DECK, encoding="utf-8")
        Path("overlays").mkdir()
        Path("overlays/footer.svg").write_text(_OVERLAY_SVG, encoding="utf-8")

    @pytest.mark.usefixtures("project")
    def test_sweep_covers_overlays_and_reports_the_rule(
        self, runner: CliRunner
    ) -> None:
        self._overlay_project()
        result = runner.invoke(main, ["svg", "sync"])
        assert result.exit_code == 0
        assert "overlays/footer.svg" in result.output
        assert "overlay file, no backdrop" in result.output
        assert "slides agree" in result.output
        assert "overlay-src" in Path("slides/01.svg").read_text(encoding="utf-8")
        # Named no backdrop, so it gets the preview styles and nothing else.
        footer = Path("overlays/footer.svg").read_text(encoding="utf-8")
        assert 'id="inkflow-preview"' in footer
        assert "layout-src" not in footer
        assert "overlay-src" not in footer

    @pytest.mark.usefixtures("project")
    def test_overlay_backdrop_is_reported_when_named(self, runner: CliRunner) -> None:
        self._overlay_project()
        backdrop = 'xmlns:inkflow="urn:inkflow" inkflow:preview="../slides/01.svg"'
        Path("overlays/footer.svg").write_text(
            _OVERLAY_SVG.replace(
                'xmlns="http://www.w3.org/2000/svg"',
                f'xmlns="http://www.w3.org/2000/svg" {backdrop}',
            ),
            encoding="utf-8",
        )
        result = runner.invoke(main, ["svg", "sync"])
        assert "backdrop: ../slides/01.svg" in result.output
        assert "layout-src" in Path("overlays/footer.svg").read_text(encoding="utf-8")

    @pytest.mark.usefixtures("project")
    def test_check_is_clean_right_after_sync(self, runner: CliRunner) -> None:
        self._overlay_project()
        assert runner.invoke(main, ["svg", "sync"]).exit_code == 0
        assert runner.invoke(main, ["svg", "sync", "--check"]).exit_code == 0
        assert runner.invoke(main, ["verify"]).exit_code == 0
        Path("overlays/footer.svg").write_text(
            _OVERLAY_SVG.replace("footer", "footer2"), encoding="utf-8"
        )
        assert runner.invoke(main, ["svg", "sync", "--check"]).exit_code == 1


class TestDeckShow:
    @pytest.mark.usefixtures("project")
    def test_table_lists_each_slide(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["deck", "show"])
        assert result.exit_code == 0
        assert "slides/01.svg" in result.stdout
        assert "theme inkflow · dark" in result.stdout

    @pytest.mark.usefixtures("project")
    def test_brackets_and_errors_are_shown_as_written(self, runner: CliRunner) -> None:
        Path("deck.py").write_text(
            "from inkflow import Deck, Slide\n"
            + "def main():\n"
            + "    slides = [Slide('gone'), Slide('01', visible=False)]\n"
            + "    return Deck(slides, title='[bold]Talk')\n",
            encoding="utf-8",
        )
        result = runner.invoke(main, ["deck", "show"])
        assert result.exit_code == 0
        assert "[bold]Talk" in result.stdout
        assert "hidden" in result.stdout
        assert "error  gone  " in result.stdout

    @pytest.mark.usefixtures("project")
    def test_json_goes_to_stdout(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["deck", "show", "--json"])
        assert result.exit_code == 0
        document = cast("dict[str, object]", json.loads(result.stdout))
        assert (document["api"], document["op"]) == ("v0", "deck.show")
        slides = cast("list[dict[str, object]]", document["slides"])
        assert [(slide["name"], slide["svg"]) for slide in slides] == [("01", None)]


class TestVerify:
    def test_missing_src_exits_1(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("deck.py").write_text(_MISSING_SRC_DECK, encoding="utf-8")
        result = runner.invoke(main, ["verify"])
        assert result.exit_code == 1

    @pytest.mark.usefixtures("project")
    @pytest.mark.parametrize("command", ["verify", "build", "deck show", "svg sync"])
    def test_a_mistake_in_deck_py_is_one_line(
        self, runner: CliRunner, command: str
    ) -> None:
        Path("deck.py").write_text(
            "from inkflow import Deck, Slide\n"
            + "def main():\n"
            + "    return Deck(slides=[Slide('title.svg')])\n",
            encoding="utf-8",
        )
        result = runner.invoke(main, command.split())
        assert result.exit_code == 1
        assert result.output == (
            "Error: deck.py:3: slide name 'title.svg' cannot have a file extension. "
            + 'Write Slide("title")\n'
        )

    @pytest.mark.usefixtures("project")
    def test_every_slide_without_its_svg_is_listed(self, runner: CliRunner) -> None:
        Path("deck.py").write_text(
            "from inkflow import Deck, Slide\n"
            + "def main():\n"
            + "    slides = [Slide('a', svg='no-layout'), Slide('no-file')]\n"
            + "    return Deck(slides=slides)\n",
            encoding="utf-8",
        )
        result = runner.invoke(main, ["verify"])
        assert result.exit_code == 1
        assert "layout 'no-layout' not found" in result.output
        assert "no-file.svg" in result.output

    @pytest.mark.usefixtures("project")
    @pytest.mark.parametrize("command", ["verify", "verify slides/01.svg", "build"])
    @pytest.mark.parametrize(
        ("css", "message"),
        [
            ("missing.css", " {field} file not found: missing.css"),
            ("slides", " {field} file not found: slides"),
            ("latin.css", "cannot read {field} file latin.css"),
        ],
    )
    @pytest.mark.parametrize(
        ("field", "deck"),
        [
            ("style", "Deck([Slide('01')], style={css})"),
            ("extra_style", "Deck([Slide('01', extra_style={css})])"),
        ],
    )
    def test_an_unreadable_css_file_is_an_error(
        self,
        runner: CliRunner,
        command: str,
        css: str,
        message: str,
        field: str,
        deck: str,
    ) -> None:
        Path("latin.css").write_bytes("/* ä */".encode("latin-1"))
        Path("deck.py").write_text(
            "from pathlib import Path\nfrom inkflow import Deck, Slide\n"
            + f"def main():\n    return {deck.format(css=f'Path({css!r})')}\n",
            encoding="utf-8",
        )
        result = runner.invoke(main, command.split())
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        output = " ".join(result.output.split())
        assert message.format(field=field) in output

    @pytest.mark.usefixtures("project")
    @pytest.mark.parametrize(
        ("overlay", "message"),
        [
            ("missing", "Overlay 'missing' not found"),
            ("orphan", "Overlay 'gone' not found"),
            ("orphan-of-path", "cannot read SVG"),
            ("broken", "invalid SVG"),
        ],
    )
    def test_an_unusable_overlay_is_an_error_of_its_slides(
        self, runner: CliRunner, overlay: str, message: str
    ) -> None:
        Path("overlays").mkdir()
        for name, parent in (("orphan", "gone"), ("orphan-of-path", "./gone.svg")):
            orphan = _PARENTED_SVG.replace("builtin:base", parent)
            Path(f"overlays/{name}.svg").write_text(orphan, encoding="utf-8")
        Path("overlays/broken.svg").write_text("<svg", encoding="utf-8")
        Path("deck.py").write_text(
            "from pathlib import Path\nfrom inkflow import Deck, Slide\n"
            + "def main():\n"
            + "    shared = Path('slides/01.svg')\n"
            + f"    slides = [Slide('bad', svg=shared, overlays=[{overlay!r}]),\n"
            + "              Slide('good', svg=shared), Slide('no-file')]\n"
            + "    return Deck(slides=slides)\n",
            encoding="utf-8",
        )
        result = runner.invoke(main, ["verify"])
        assert isinstance(result.exception, SystemExit)
        found = re.findall(r"^(ok|warn|error) +([\w-]+) ", result.output, re.M)
        assert found == [("error", "bad"), ("ok", "good"), ("error", "no-file")]
        assert message in " ".join(result.output.split())
        built = runner.invoke(main, ["build"])
        assert isinstance(built.exception, SystemExit)
        assert message in built.output

    @pytest.mark.usefixtures("project")
    def test_a_missing_deck_overlay_that_no_slide_shows(
        self, runner: CliRunner
    ) -> None:
        Path("deck.py").write_text(
            "from inkflow import Deck, Slide\n"
            + "def main():\n"
            + "    return Deck([Slide('01', overlays=[])], overlays=['gone'])\n",
            encoding="utf-8",
        )
        for args, exit_code in ((["verify"], 0), (["svg", "sync"], 1)):
            result = runner.invoke(main, args)
            assert result.exit_code == exit_code, result.output
            assert "Overlay 'gone' not found" in result.output
        assert runner.invoke(main, ["verify", "--strict"]).exit_code == 1

    @pytest.mark.usefixtures("project")
    def test_sync_skips_a_missing_overlay_only_for_named_files(
        self, runner: CliRunner
    ) -> None:
        Path("slides/other.svg").write_text(_PARENTED_SVG, encoding="utf-8")
        Path("deck.py").write_text(
            "from inkflow import Deck, Slide\n"
            + "def main():\n"
            + "    slides = [Slide('01', overlays=['gone']), Slide('other')]\n"
            + "    return Deck(slides=slides)\n",
            encoding="utf-8",
        )
        named = runner.invoke(main, ["svg", "sync", "slides/other.svg"])
        assert named.exit_code == 0, named.output
        for names in ([], ["slides/01.svg"]):
            result = runner.invoke(main, ["svg", "sync", *names])
            assert result.exit_code == 1
            assert "Overlay 'gone' not found" in result.output

    @pytest.mark.usefixtures("project")
    def test_named_file_is_checked_although_another_slide_has_none(
        self, runner: CliRunner
    ) -> None:
        Path("deck.py").write_text(
            "from inkflow import Deck, Slide\n"
            + "def main():\n"
            + "    return Deck(slides=[Slide('no-file'), Slide('01')])\n",
            encoding="utf-8",
        )
        result = runner.invoke(main, ["verify", "slides/01.svg"])
        assert result.exit_code == 0, result.output
        assert "01" in result.output

    @pytest.mark.usefixtures("project")
    @pytest.mark.parametrize("name", ["slides/linked.svg", "slides/01.svg"])
    def test_named_file_can_be_a_symlink(self, runner: CliRunner, name: str) -> None:
        Path("slides/linked.svg").symlink_to("01.svg")
        Path("deck.py").write_text(
            "from inkflow import Deck, Slide\n"
            + "def main():\n"
            + "    return Deck(slides=[Slide('linked', zones={'gone': 'x'})])\n",
            encoding="utf-8",
        )
        result = runner.invoke(main, ["verify", name])
        assert result.exit_code == 1
        assert "linked" in result.output

    @pytest.mark.usefixtures("project")
    def test_named_file_with_a_missing_layout_is_an_error(
        self, runner: CliRunner
    ) -> None:
        Path("slides/01.svg").write_text(
            _PARENTED_SVG.replace("builtin:base", "gone"), encoding="utf-8"
        )
        result = runner.invoke(main, ["verify", "slides/01.svg"])
        assert result.exit_code == 1
        assert "gone" in result.output

    @pytest.mark.usefixtures("project")
    @pytest.mark.parametrize("files", [[], ["slides/01.svg"]])
    def test_duplicate_name_is_found_outside_the_checked_slides(
        self, runner: CliRunner, files: list[str]
    ) -> None:
        Path("deck.py").write_text(_DUPLICATE_HIDDEN_NAME_DECK, encoding="utf-8")
        result = runner.invoke(main, ["verify", *files])
        assert result.exit_code == 1
        assert "2 slides are called '[same]'" in result.output

    @pytest.mark.usefixtures("project")
    def test_unused_files_are_listed_but_never_fail(self, runner: CliRunner) -> None:
        assert runner.invoke(main, ["svg", "sync", "slides/01.svg"]).exit_code == 0
        Path("slides/draft.md").write_text("# Draft", encoding="utf-8")
        result = runner.invoke(main, ["verify", "--strict"])
        assert "no slide uses draft.md" in result.output
        assert result.exit_code == 0
        named = runner.invoke(main, ["verify", "slides/01.svg"])
        assert "draft.md" not in named.output

    @pytest.mark.usefixtures("project")
    def test_warning_fails_only_with_strict(self, runner: CliRunner) -> None:
        # An autoplaying video also targeted by a PlayVideo cue is a warning
        # (the cue wins). Warnings pass by default and fail under --strict.
        Path("slides/01.svg").write_text(_MEDIA_ZONE_SVG, encoding="utf-8")
        Path("clip.mp4").write_bytes(b"")
        Path("deck.py").write_text(_AUTOPLAY_CONFLICT_DECK, encoding="utf-8")
        lenient = runner.invoke(main, ["verify"])
        assert lenient.exit_code == 0
        strict = runner.invoke(main, ["verify", "--strict"])
        assert strict.exit_code == 1


class TestParentMutation:
    def test_set_writes_parent(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("s.svg").write_text(_SLIDE_SVG, encoding="utf-8")
        result = runner.invoke(
            main, ["parent", "set", "s.svg", "builtin:base", "--no-deck"]
        )
        assert result.exit_code == 0
        assert 'inkflow:parent="builtin:base"' in Path("s.svg").read_text(
            encoding="utf-8"
        )

    def test_strip_removes_parent(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("s.svg").write_text(_PARENTED_SVG, encoding="utf-8")
        result = runner.invoke(main, ["parent", "strip", "s.svg"])
        assert result.exit_code == 0
        assert "inkflow:parent" not in Path("s.svg").read_text(encoding="utf-8")


class TestPalette:
    def test_no_deck_writes_gpl_to_stdout(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["theme", "palette", "--no-deck"])
        assert result.exit_code == 0
        assert result.output.startswith("GIMP Palette")

    @pytest.mark.parametrize("flag", ["--install", "--output"])
    def test_removed_flags_rejected(self, runner: CliRunner, flag: str) -> None:
        result = runner.invoke(main, ["theme", "palette", "--no-deck", flag])
        assert result.exit_code == 2


class TestLayouts:
    def test_no_deck_lists_builtin(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["layout", "list", "--no-deck"])
        assert result.exit_code == 0
        assert "base" in result.output


class TestInitGit:
    """Git bootstrap on `inkflow init`. Asserts only on git artifacts + deck.py,
    never on scaffold file names, so it stays decoupled from the scaffold layout."""

    def test_fresh_project_inits_repo(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, ["init", "my-talk"])
        assert result.exit_code == 0, result.output
        root = Path("my-talk")
        assert (root / "deck.py").exists()
        assert (root / ".git").is_dir()
        gitignore = (root / ".gitignore").read_text(encoding="utf-8")
        assert ".venv/" in gitignore
        assert "*.pdf" in gitignore
        assert (root / ".githooks" / "pre-commit").exists()

    def test_no_git_skips_bootstrap(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, ["init", "my-talk", "--no-git"])
        assert result.exit_code == 0, result.output
        root = Path("my-talk")
        assert (root / "deck.py").exists()
        assert not (root / ".git").exists()
        assert not (root / ".gitignore").exists()

    def test_existing_repo_left_untouched(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import subprocess

        monkeypatch.chdir(tmp_path)
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        result = runner.invoke(main, ["init", "."])
        assert result.exit_code == 0, result.output
        assert Path("deck.py").exists()
        # Inside an existing repo, init must not drop a .gitignore or take over
        # the repo's hook config.
        assert not Path(".gitignore").exists()
        assert "setup-git" in result.output


class TestInitScaffold:
    def test_creates_starter_files(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, ["init", "my-talk", "--no-git"])
        assert result.exit_code == 0, result.output
        root = Path("my-talk")
        for rel in (
            "deck.py",
            "slides/title.svg",
            "slides/diagram.svg",
            "slides/guide.md",
            "slides/diagram.md",
            "notes/title.md",
            "notes/guide.md",
            "notes/diagram.md",
        ):
            assert (root / rel).exists(), rel

    def test_sync_injects_layout_live(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The parented diagram SVG gets its base layer + preview style injected
        into the project copy, while the packaged template stays lean."""
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, ["init", "my-talk", "--no-git"])
        assert result.exit_code == 0, result.output
        diagram = Path("my-talk/slides/diagram.svg").read_text(encoding="utf-8")
        assert "inkflow:layout-src" in diagram
        assert "inkflow-preview" in diagram
        # Parentless, but painted with theme classes Inkscape cannot resolve.
        title = Path("my-talk/slides/title.svg").read_text(encoding="utf-8")
        assert "inkflow-preview" in title

    def test_scaffolded_deck_builds(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from inkflow.export import build_static_html

        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, ["init", "my-talk", "--no-git"])
        assert result.exit_code == 0, result.output
        out = tmp_path / "build"
        build_static_html(Path("my-talk/deck.py").resolve(), out)
        assert (out / "index.html").exists()
        # A misnamed file is no error, so the build alone would not notice one.
        verified = runner.invoke(main, ["verify", "--strict", "-d", "my-talk/deck.py"])
        assert verified.exit_code == 0, verified.output
        assert "no slide uses" not in verified.output

    def test_writes_pyproject_with_inkflow_dependency(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(main, ["init", "my-talk", "--no-git"])
        assert result.exit_code == 0, result.output
        pyproject = Path("my-talk/pyproject.toml").read_text(encoding="utf-8")
        assert 'name = "my-talk"' in pyproject
        assert "inkflow~=" in pyproject


class TestInitEmptyDirGuard:
    def test_refuses_non_empty_directory(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("keep.txt").write_text("mine", encoding="utf-8")
        result = runner.invoke(main, ["init", ".", "--no-git"])
        assert result.exit_code != 0
        assert "not empty" in result.output
        assert not Path("deck.py").exists()

    def test_force_scaffolds_into_non_empty_directory(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("keep.txt").write_text("mine", encoding="utf-8")
        result = runner.invoke(main, ["init", ".", "--no-git", "--force"])
        assert result.exit_code == 0, result.output
        assert Path("deck.py").exists()
        assert Path("keep.txt").exists()

    def test_dotfiles_do_not_count_as_non_empty(
        self, runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path(".hidden").write_text("x", encoding="utf-8")
        result = runner.invoke(main, ["init", ".", "--no-git"])
        assert result.exit_code == 0, result.output
        assert Path("deck.py").exists()


class TestCarapaceSpec:
    """The carapace spec is written by hand, so this test is here to prevent drift."""

    @staticmethod
    def _click_flags(cmd: click.Command, path: tuple[str, ...] = ()) -> FlagsByCommand:
        # --help is carapace `persistentflags`, so it is not a per-command flag.
        flags = {
            opt: not param.is_flag
            for param in cmd.params
            if isinstance(param, click.Option)
            for opt in param.opts + param.secondary_opts
            if opt.startswith("--") and opt != "--help"
        }
        found = {" ".join(path) or ROOT: flags}
        if isinstance(cmd, click.Group):
            for name, sub in cmd.commands.items():
                if not sub.hidden:
                    found.update(TestCarapaceSpec._click_flags(sub, (*path, name)))
        return found

    @staticmethod
    def _spec_flags(node: SpecNode, path: tuple[str, ...] = ()) -> FlagsByCommand:
        # A carapace flag key is "-d, --deck=": aliases comma-joined, "=" meaning
        # it takes a value.
        flags: dict[str, bool] = {}
        for key in node.get("flags") or {}:
            for alias in (part.strip() for part in key.split(",")):
                if alias.startswith("--"):
                    flags[alias.rstrip("=")] = alias.endswith("=")
        found = {" ".join(path) or ROOT: flags}
        for sub in node.get("commands") or []:
            found.update(TestCarapaceSpec._spec_flags(sub, (*path, sub["name"])))
        return found

    @pytest.mark.parametrize("group_name", ["slide", "deck"])
    def test_the_values_of_the_settings_are_complete(self, group_name: str) -> None:
        text = files("inkflow").joinpath("completions/inkflow.yaml").read_text()
        node = cast("SpecNode", yaml.safe_load(text))
        for name in (group_name, "set"):
            node = next(n for n in node.get("commands") or [] if n["name"] == name)
        values = node.get("completion", {})["flag"]

        command = cast("click.Group", main.commands[group_name]).commands["set"]
        for param in command.params:
            if isinstance(param.type, click.Choice):
                assert values[param.opts[0][2:]] == list(param.type.choices)
        assert set(values["transition"]) == {*transitions.__all__} - {"Transition"}

    def test_spec_matches_the_click_command_tree(self) -> None:
        spec = cast(
            SpecNode,
            yaml.safe_load(
                files("inkflow").joinpath("completions/inkflow.yaml").read_text()
            ),
        )
        assert self._spec_flags(spec) == self._click_flags(main)
