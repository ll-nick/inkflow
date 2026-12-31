from __future__ import annotations

import textwrap
import types
from pathlib import Path

import pytest

from inkflow import Direction, Easing, Slide, transitions
from inkflow.call_text import CallText, MergeError
from inkflow.code_layout import on_one_line

_PARAMETERS = ("name", "svg", "title", "font_size")


class Style:
    TITLE: str = "a constant of a class"

    @staticmethod
    def title() -> str:
        return "a value"


_COMMON = types.ModuleType("common")
vars(_COMMON).update(TITLE="a constant", SLOW=2, make=lambda: "a value")


def _call(text: str) -> CallText:
    namespace = {
        "Slide": Slide,
        "Path": Path,
        "transitions": transitions,
        "Direction": Direction,
        "Easing": Easing,
        "common": _COMMON,
        "Style": Style,
        "TITLE": "a constant",
        "make": lambda: "a value",
    }
    return CallText(textwrap.dedent(text).strip("\n"), _PARAMETERS, namespace)


_SPLIT = """
    Slide(
        "ü",  # beside the name
        # About the title.
        title="Old",
        font_size=20,
    )
    """


class TestWithArgument:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ('Slide("a")', 'Slide("a", title=NEW)'),
            ('Slide("a", )', 'Slide("a", title=NEW, )'),
            ("Slide()", "Slide(title=NEW)"),
            (
                'Slide("ü", title="ö", font_size=2)',
                'Slide("ü", title=NEW, font_size=2)',
            ),
            ('Slide("a", None, "b")', 'Slide("a", None, NEW)'),
            ('Slide("a", title=("b" "c"))', 'Slide("a", title=(NEW))'),
            ('Slide("a", title="b" + "c")', 'Slide("a", title=NEW)'),
            ('Slide("a", title=-1)', 'Slide("a", title=NEW)'),
            ('Slide("a", title=Path("b") / "c")', 'Slide("a", title=NEW)'),
            ('Slide("a", title=["b", Path("c")])', 'Slide("a", title=NEW)'),
            ('Slide("a", title=("b",))', 'Slide("a", title=NEW)'),
            (
                'Slide("a", title=transitions.Push(0.5, Direction.UP, '
                + "easing=Easing.EASE))",
                'Slide("a", title=NEW)',
            ),
            (
                'Slide("a", title=transitions.Cut(easing=Easing.raw("x")))',
                'Slide("a", title=NEW)',
            ),
            (
                'Slide("a", animations=[\n    1,\n])',
                'Slide("a", animations=[\n    1,\n], title=NEW)',
            ),
            (
                'Slide(\n    "a", svg="b"\n)',
                'Slide(\n    "a", svg="b", title=NEW\n)',
            ),
            (
                'Slide(\n    "a",\n    svg="b"\n)',
                'Slide(\n    "a",\n    svg="b",\n    title=NEW\n)',
            ),
            (
                'Slide(\n    "a",\n    svg="b",  # beside b\n)',
                'Slide(\n    "a",\n    svg="b",  # beside b\n    title=NEW,\n)',
            ),
        ],
    )
    def test_only_the_argument_changes(self, text: str, expected: str) -> None:
        assert _call(text).with_argument("title", "NEW").text == expected

    def test_comments_around_the_argument_stay(self) -> None:
        call = _call(_SPLIT)

        changed = call.with_argument("title", "NEW")

        assert changed.text == call.text.replace('"Old"', "NEW")

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Slide(svg=[])", "Slide(title=NEW, svg=[])"),
            (
                "Slide(\n    # About it.\n    svg=[],\n)",
                "Slide(\n    title=NEW,\n    # About it.\n    svg=[],\n)",
            ),
            ("Slide(name=1)", "Slide(name=1, title=NEW)"),
        ],
    )
    def test_a_new_one_in_front_of_another(self, text: str, expected: str) -> None:
        changed = _call(text).with_argument("title", "NEW", in_front_of="svg")

        assert changed.text == expected

    @pytest.mark.parametrize(
        ("text", "reason"),
        [
            ('Slide("a", title=TITLE)', "computes title"),
            ('Slide("a", title=make())', "computes title"),
            ('Slide("a", title=f"{TITLE}!")', "computes title"),
            ('Slide("a", title=unknown)', "computes title"),
            ('Slide("a", title=common.TITLE)', "computes title"),
            ('Slide("a", title=common.make())', "computes title"),
            ('Slide("a", title=Style.TITLE)', "computes title"),
            ('Slide("a", title=Style.title())', "computes title"),
            ('Slide("a", title="b" + common.TITLE)', "computes title"),
            ('Slide("a", title=transitions.Cut(common.SLOW))', "computes title"),
            ('Slide("a", title=transitions.Cut(easing=TITLE))', "computes title"),
            ('Slide("a", title=transitions.Cut(**TITLE))', "computes title"),
            ('Slide("a", title=(\n    "b"  # why\n    "c"\n))', "a comment"),
            ('Slide(\n    "a"  # why\n)', "a comment"),
        ],
    )
    def test_what_it_leaves_alone(self, text: str, reason: str) -> None:
        with pytest.raises(MergeError, match=reason):
            _ = _call(text).with_argument("title", "NEW")


class TestWithoutArgument:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ('Slide("a")', 'Slide("a")'),
            ('Slide("a", title="b")', 'Slide("a")'),
            ('Slide("a", title="b", svg="c")', 'Slide("a", svg="c")'),
            ('Slide(title="b", svg="c")', 'Slide(svg="c")'),
            ('Slide(title="b")', "Slide()"),
            ('Slide("a", None, "b")', 'Slide("a", None, None)'),
            ('Slide(\n    "a",\n    title="b"\n)', 'Slide(\n    "a"\n)'),
            ('Slide("a", title=("b"))', 'Slide("a")'),
        ],
    )
    def test_only_the_argument_goes(self, text: str, expected: str) -> None:
        assert _call(text).without_argument("title", "None").text == expected

    def test_comments_around_the_argument_stay(self) -> None:
        call = _call(_SPLIT)

        changed = call.without_argument("font_size", "None")

        assert changed.text == call.text.replace("    font_size=20,\n", "")

    @pytest.mark.parametrize(
        "text",
        [
            'Slide("a", title=TITLE)',
            'Slide(\n    "a",\n    # why\n    title="b",\n)',
            'Slide(\n    "a",\n    title="b",  # why\n)',
            'Slide(\n    "a",  # why\n    title="b"\n)',
        ],
    )
    def test_what_it_leaves_alone(self, text: str) -> None:
        with pytest.raises(MergeError):
            _ = _call(text).without_argument("title", "None")


@pytest.mark.parametrize("text", ['Slide("a", title="b")', "Slide()"])
def test_splitting_changes_nothing(text: str) -> None:
    assert on_one_line(_call(text).split) == text
