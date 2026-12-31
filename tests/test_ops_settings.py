"""`inkflow slide set` and `inkflow deck set`."""

from __future__ import annotations

import dataclasses
import json
from enum import StrEnum
from pathlib import Path
from typing import cast

import pytest
from click.testing import CliRunner

from inkflow import ColorMode, Direction, Easing, edits, transitions
from inkflow.cli import main
from inkflow.deck_writer import DeckModule
from inkflow.manifest import Deck, Slide
from inkflow.ops import OpContext, OpError
from inkflow.ops.deck import DeckSetRequest, DeckSetting, DeckShowRequest, show
from inkflow.ops.slide import SlideSetRequest, SlideSetting
from inkflow.ops.slide import set as set_slide
from inkflow.outline import JsonValue, ValueOutline

_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"/>\n'
_DECK = """\
from dataclasses import dataclass, field

from inkflow import Deck, Slide, transitions


@dataclass
class Spin(transitions.Transition):
    turns: int = 1
    clockwise: bool = True
    pull: float | int = 1

    def __post_init__(self) -> None:
        if not self.turns:
            raise ValueError("it has to turn")


@dataclass
class Need(transitions.Transition):
    turns: int = field(kw_only=True)


@dataclass
class Fade(transitions.Fade):
    steps: int = 1


def main() -> Deck:
    return Deck(
        slides=[
            Slide("a"),
            Slide("b", title="B", visible=False),
            *[Slide(name) for name in "c"],
        ],
    )
"""


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for file in ("slides/a.svg", "slides/b.svg", "slides/c.svg", "plot.svg"):
        _write(file, _SVG)
    _write("overlays/footer.svg", _SVG)
    _write("chrome/logo.svg", _SVG)
    _write("text/a.md", "# A\n")
    _write("deck.py", _DECK)
    return tmp_path


def _write(name: str, content: str) -> None:
    path = Path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(content, encoding="utf-8")


def _run(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


def _refused(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 1, result.output
    assert _source() == _DECK
    return " ".join(result.output.split())


def _source() -> str:
    return Path("deck.py").read_text(encoding="utf-8")


def _deck() -> Deck:
    return DeckModule.load(Path("deck.py").resolve()).deck


def _slide(name: str) -> Slide:
    return next(slide for slide in _deck().slides if slide.name == name)


@pytest.mark.parametrize(
    ("change", "request_type", "setting"),
    [
        (edits.ChangeSlide, SlideSetRequest, SlideSetting),
        (edits.ChangeDeck, DeckSetRequest, DeckSetting),
    ],
)
def test_the_command_covers_every_setting_of_the_edit(
    change: type[edits.Change],
    request_type: type[SlideSetRequest | DeckSetRequest],
    setting: type[StrEnum],
) -> None:
    settings = {f.name for f in dataclasses.fields(change) if f.kw_only}
    options = {f.name for f in dataclasses.fields(request_type)}

    assert options - {"slide", "reset"} == settings
    assert {str(member) for member in setting} == settings


class TestSlide:
    def test_every_setting(self) -> None:
        output = _run(
            *("slide", "set", "a", "--svg", "content", "--md", "text/a.md"),
            *("--notes", "text/a.md", "--title", "It's A", "--no-visible"),
            *("--transition", "Cut", "--overlays", "footer chrome/logo.svg"),
            *("--font-size", "20"),
        )

        assert "of slide a changed. `inkflow svg sync` updates" in output
        assert "deck.py: changed in the code" in output
        assert _slide("a") == Slide(
            "a",
            svg="content",
            md=Path("text/a.md"),
            notes=Path("text/a.md"),
            title="It's A",
            visible=False,
            transition=transitions.Cut(),
            overlays=["footer", Path("chrome/logo.svg")],
            font_size=20,
        )
        assert "EDITS" not in _source()

    def test_a_reset(self) -> None:
        resets = ("--reset", "title", "--reset", "visible", "--reset", "title")
        output = _run("slide", "set", "b", *resets)

        assert "title, visible of slide b changed" in output
        assert "svg sync" not in output
        assert 'Slide("b"),\n' in _source()

    def test_no_overlays_are_not_the_default(self) -> None:
        _ = _run("slide", "set", "a", "--overlays", "")
        assert _slide("a").overlays == []

        _ = _run("slide", "set", "a", "--reset", "overlays")
        assert _source() == _DECK

    def test_a_slide_of_a_loop_changes_in_edits(self) -> None:
        output = _run("slide", "set", "c", "--title", "C", "--font-size", "20")
        assert "deck.py: added to EDITS (slide 'c' comes from a starred" in output
        assert 'edits.ChangeSlide("c", title="C", font_size=20),' in _source()

        _ = _run("slide", "set", "c", "--reset", "title", "--font-size", "30")
        assert _source().count("ChangeSlide") == 1
        assert _slide("c") == Slide("c", font_size=30)

        output = _run("slide", "set", "c", "--reset", "title", "--reset", "font-size")
        assert "deck.py: taken out of EDITS" in output
        assert "ChangeSlide" not in _source()

    def test_only_what_the_code_computes_goes_into_edits(self) -> None:
        source = _DECK.replace('title="B"', "title=__name__")
        _write("deck.py", source)

        output = _run(
            *("slide", "set", "b", "--title", "New", "--font-size", "20"),
            "--no-visible",
        )

        assert "changed in the code and in EDITS (the code computes title" in output
        assert "nothing to change" not in output
        assert 'Slide("b", title=__name__, visible=False, font_size=20),' in _source()
        assert 'edits.ChangeSlide("b", title="New"),' in _source()

    def test_one_setting_of_two_goes_into_edits(self) -> None:
        _write("deck.py", _DECK.replace('title="B"', "title=__name__"))

        _ = _run("slide", "set", "b", "--title", "New", "--font-size", "20")

        assert "font_size=20),\n            *[" in _source()
        assert 'edits.ChangeSlide("b", title="New"),' in _source()

    def test_what_the_slide_has_already_stays_out_of_edits(self) -> None:
        loop = '[Slide(name, title="T") for name in "cd"]'
        _write("deck.py", _DECK.replace('[Slide(name) for name in "c"]', loop))
        _write("slides/d.svg", _SVG)
        _ = _run("slide", "set", "d", "--title", "D")

        _ = _run("slide", "set", "c", "--title", "T", "--font-size", "20")

        assert 'edits.ChangeSlide("c", font_size=20),' in _source()
        assert 'edits.ChangeSlide("d", title="D"),' in _source()

    def test_paths_start_at_the_folder_of_the_deck(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (project / "elsewhere").mkdir()
        monkeypatch.chdir(project / "elsewhere")
        deck = ("--deck", str(project / "deck.py"), "--overlays", "chrome/logo.svg")

        _ = _run("slide", "set", "a", "--svg", "./plot.svg", "--md", "text/a.md", *deck)
        _ = _run("deck", "set", *deck)

        source = (project / "deck.py").read_text(encoding="utf-8")
        assert source.count('overlays=[Path("chrome/logo.svg")]') == 2

    def test_missing_files_of_other_settings_do_not_matter(self) -> None:
        _write(
            "deck.py",
            _DECK.replace('title="B"', 'notes=Path("gone.md")').replace(
                "from inkflow", "from pathlib import Path\n\nfrom inkflow", 1
            ),
        )
        Path("slides/b.svg").unlink()

        _ = _run("slide", "set", "b", "--md", "text/a.md", "--title", "B")

        assert _slide("b").md == Path("text/a.md")

    def test_overlays_of_the_theme_and_with_backslashes(self) -> None:
        theme = "class Own(Theme):\n    asset_root = 'themed'\n\n\n"
        _write("themed/overlays/badge.svg", _SVG)
        source = _DECK.replace("def main()", f"{theme}def main()")
        source = source.replace("import Deck, Slide", "import Deck, Slide, Theme")
        source = source.replace("slides=[", "theme=Own(),\n        slides=[")
        _write("deck.py", "from pathlib import Path\n" + source)

        _ = _run("slide", "set", "a", "--overlays", r"badge chrome\logo.svg")
        assert _slide("a").overlays == ["badge", Path("chrome/logo.svg")]

        again = _run("slide", "set", "a", "--overlays", "badge chrome/logo.svg")
        assert "the deck is like that already" in again
        assert "svg sync" not in again

    def test_a_setting_that_stays_the_same_writes_nothing(self) -> None:
        output = _run("slide", "set", "b", "--title", "B", "--no-visible", "--check")

        assert "the deck is like that already" in output

    def test_merge_edits_moves_a_setting_into_the_code(self) -> None:
        _ = _run("slide", "set", "c", "--title", "C")
        _write(
            "deck.py", _source().replace('*[Slide(name) for name in "c"]', 'Slide("c")')
        )

        output = _run("deck", "merge-edits")

        assert "1 of 1 edit merged" in output
        assert 'Slide("c", title="C"),' in _source()

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            ((), "nothing to change"),
            (("--title", ""), "title is empty"),
            (("--md", ""), "md is empty"),
            (("--title", "x", "--reset", "title"), "both given and reset"),
            (("--font-size", "0"), "above 0"),
            (("--svg", "plot.svg"), "no layout 'plot'"),
            (("--svg", "x/plot.svg"), "file not found: x/plot.svg"),
            (("--md", "text/a"), "did you mean text/a.md?"),
            (("--notes", "x.md"), "file not found: x.md"),
            (("--overlays", "footer nope"), "'nope' not found"),
            (("--overlays", "./nope.svg"), "nope.svg"),
            (("--overlays", "'x"), "No closing quotation"),
        ],
    )
    def test_refused_values(self, args: tuple[str, ...], message: str) -> None:
        assert message in _refused("slide", "set", "a", *args)

    def test_a_reset_that_leaves_no_drawing(self) -> None:
        _ = _run("slide", "set", "a", "--svg", "./plot.svg")
        assert _slide("a").svg == Path("plot.svg")
        Path("slides/a.svg").unlink()

        result = CliRunner().invoke(main, ["slide", "set", "a", "--reset", "svg"])

        assert result.exit_code == 1
        assert "file not found: slides/a.svg" in result.output

    def test_an_unknown_slide(self) -> None:
        assert "no slide 'x'" in _refused("slide", "set", "x", "--title", "X")


class TestDeck:
    def test_every_setting(self) -> None:
        output = _run(
            *("deck", "set", "--title", "Talk", "--transition", "Zoom amount=0.2"),
            *("--overlays", "footer", "--mode", "light", "--font-size", "30"),
            "--no-embed-fonts",
        )

        assert "font size, embed fonts of the deck changed. `inkflow svg" in output
        deck = _deck()
        assert deck == Deck(
            deck.slides,
            theme=deck.theme,
            title="Talk",
            transition=transitions.Zoom(amount=0.2),
            overlays=["footer"],
            mode=ColorMode.LIGHT,
            font_size=30,
            embed_fonts=False,
        )
        assert "EDITS" not in _source()

        resets = [part for setting in DeckSetting for part in ("--reset", setting)]
        _ = _run("deck", "set", *(part.replace("_", "-") for part in resets))
        deck = _deck()
        assert deck == Deck(deck.slides, theme=deck.theme)

    def test_a_deck_that_is_changed_afterwards(self) -> None:
        source = _DECK.replace("dataclass, field\n", "dataclass, field, replace\n")
        source = source.replace("main() -> Deck", "build() -> Deck")
        main_function = '\n\ndef main():\n    return replace(build(), title="T")\n'
        _write("deck.py", source + main_function)

        output = _run("deck", "set", "--mode", "light")

        assert "`inkflow svg sync` updates" in output
        assert "added to EDITS (the deck is not made by a `Deck(...)`" in output
        assert "edits.ChangeDeck(mode=ColorMode.LIGHT)," in _source()
        assert _deck().mode is ColorMode.LIGHT


class TestTransition:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Cover", transitions.Cover()),
            (
                "Push direction=right duration=0.8 easing=ease-in",
                transitions.Push(0.8, Direction.RIGHT, easing=Easing.EASE_IN),
            ),
            (
                "Cut easing=cubic-bezier(.10,0,1.0,1)",
                transitions.Cut(easing=Easing.cubic_bezier(0.1, 0, 1, 1)),
            ),
            ("type=Push direction=up", transitions.Push(direction=Direction.UP)),
            (
                "Cut easing='cubic-bezier(0.1, 0, 1, 1)'",
                transitions.Cut(easing=Easing.cubic_bezier(0.1, 0, 1, 1)),
            ),
            (
                "Cut 'easing=cubic-bezier(0.1, 0, 1, 1)'",
                transitions.Cut(easing=Easing.cubic_bezier(0.1, 0, 1, 1)),
            ),
        ],
    )
    def test_values(self, text: str, expected: transitions.Transition) -> None:
        _ = _run("deck", "set", "--transition", text)

        assert _deck().transition == expected

    def test_a_transition_of_the_deck(self) -> None:
        _ = _run("slide", "set", "a", "--transition", "Spin turns=2 clockwise=off")

        assert 'Slide("a", transition=Spin(turns=2, clockwise=False)),' in _source()

    def test_one_of_the_deck_hides_a_built_in_one(self) -> None:
        _ = _run("slide", "set", "a", "--transition", "Fade steps=3")

        assert 'Slide("a", transition=Fade(steps=3)),' in _source()

    def test_text_is_never_run(self) -> None:
        call = 'Cut \'easing=cubic-bezier(open("ran", "w").close(), 0, 0, 1)\''

        assert "easing cannot be" in _refused("deck", "set", "--transition", call)
        assert not Path("ran").exists()

    def test_a_type_that_only_a_type_checker_knows(self) -> None:
        source = "from __future__ import annotations\n" + _DECK
        _write("deck.py", source.replace("turns: int", "turns: Unknown"))

        result = CliRunner().invoke(main, ["deck", "set", "--transition", "Spin"])

        assert "Error: the types of Spin cannot be read" in result.output

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("", "no transition ''"),
            ("Transition", "no transition 'Transition'"),
            (
                "Pus",
                "only Cover, Crossfade, Cut, Fade, Morph, Need, Push, Spin,",
            ),
            ("Push right", "'right' is not written as key=value"),
            ("Push speed=1", "Push has no 'speed', only duration, easing, direction"),
            ("Push direction=in", "cannot be 'in', only left, right, up, down"),
            ("Push duration=fast", "duration cannot be 'fast'"),
            ("Push easing=slow", "easing cannot be 'slow', only ease,"),
            ("Push easing=cubic-bezier(1,2)", "or cubic-bezier(x1,y1,x2,y2)"),
            ("Push easing=cubic-bezier(1,2,3,inf)", "easing cannot be"),
            ("Push easing=cubic-bezier(0,0,1,15", "easing cannot be"),
            ("Push easing=cubic-bezier(0, 0, 1, 1)", "spaces needs quotes around it"),
            ("type=Push easing=cubic-bezier(0, 0, 1, 1)", "needs quotes around it"),
            ("Push easing=foo(0,0,1,1)", "easing cannot be"),
            ("Spin clockwise=maybe", "clockwise cannot be 'maybe'"),
            ("Spin pull=2", "pull can only be set in deck.py"),
            ("Spin turns=0", "Spin: it has to turn"),
            ("Need", "missing 1 required keyword-only argument: 'turns'"),
            ("Push 'x", '"\'x" is not written as key=value'),
            ("Push type=Cut", "'Push' is not written as key=value"),
            ("Push speed=1 duration=fast", "; duration cannot be 'fast'"),
        ],
    )
    def test_refused_texts(self, text: str, message: str) -> None:
        assert message in _refused("deck", "set", "--transition", text)


def test_the_deck_can_have_no_overlays() -> None:
    _ = _run("deck", "set", "--overlays", "footer")
    _ = _run("deck", "set", "--overlays", "")
    assert _deck().overlays == []


class TestRequests:
    """What only a request can say, not the text on the command line."""

    @pytest.mark.parametrize(
        "code",
        [
            "Push(0.8, Direction.RIGHT, easing=Easing.EASE_IN)",
            "Cut(easing=Easing.cubic_bezier(0.1, 0, 1, 1))",
            "Zoom(amount=0.2)",
            """Fade(color="it's \\"red\\"")""",
            "Glow(label=None, turns=2, is_soft=False, side=Side.RIGHT)",
        ],
    )
    def test_deck_show_prints_what_the_ops_take(self, code: str, project: Path) -> None:
        _write("chrome/logo.svg", _SVG)
        _write("logo.svg", _SVG)
        _write(
            "deck.py",
            f"""\
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from inkflow import Deck, Direction, Easing, Overlay, Slide
from inkflow.transitions import Cut, Fade, Push, Transition, Zoom


class Side(Enum):
    LEFT = "left"
    RIGHT = "right"


@dataclass
class Glow(Transition):
    label: str | None = "x"
    turns: int = 1
    is_soft: bool = True
    side: Side = Side.LEFT
    computed: int = field(init=False, default=3)


def main():
    paths = [Path("chrome/logo.svg"), Path("logo.svg")]
    a = Slide("a", Path("logo.svg"), transition={code}, overlays=["footer", *paths])
    wrapped = Slide("c", "content", overlays=[Overlay(Path("logo.svg"))])
    return Deck([a, Slide("b"), wrapped])
""",
        )
        module = DeckModule.load(project / "deck.py")
        context = OpContext(module.deck, project, module)
        outline = cast(
            "dict[str, list[dict[str, object]]]",
            json.loads(json.dumps(show(DeckShowRequest(), context).to_json())),
        )
        shown, _, wrapped = outline["slides"]
        assert wrapped["overlays"] == ["./logo.svg"]
        transition = cast("dict[str, object]", shown["transition"])

        request = SlideSetRequest(
            "b",
            svg=cast("str", shown["svg"]),
            transition=ValueOutline(
                cast("str", transition["type"]),
                cast("dict[str, JsonValue]", transition["fields"]),
            ),
            overlays=tuple(cast("list[str]", shown["overlays"])),
        )
        set_slide(request, context).apply()

        a, b, _ = _deck().slides
        assert b == dataclasses.replace(a, name="b")

    def test_values_of_json_types(self, project: Path) -> None:
        self._set_spin(project, {"turns": 2, "clockwise": False})
        assert 'Slide("a", transition=Spin(turns=2, clockwise=False)),' in _source()

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("turns", None),
            ("turns", True),
            ("turns", 1.5),
            ("clockwise", 1),
            ("easing", 1),
            ("duration", ["1"]),
        ],
    )
    def test_values_of_wrong_json_types(
        self, name: str, value: object, project: Path
    ) -> None:
        with pytest.raises(OpError, match=f"^{name} cannot be "):
            self._set_spin(project, {name: cast("JsonValue", value)})
        assert _source() == _DECK

    def _set_spin(self, project: Path, fields: dict[str, JsonValue]) -> None:
        module = DeckModule.load(project / "deck.py")
        request = SlideSetRequest("a", transition=ValueOutline("Spin", fields))
        set_slide(request, OpContext(module.deck, project, module)).apply()
