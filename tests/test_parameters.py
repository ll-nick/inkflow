from __future__ import annotations

import time
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING, ClassVar

import pytest

from inkflow.parameters import coerce_value, read_parameters, split_parameters
from inkflow.zones import parse_markdown_zones

if TYPE_CHECKING:
    from decimal import Decimal


@dataclass
class Lamp:
    kind: ClassVar[str] = "lamp"
    _: KW_ONLY
    watts: int | None = None
    is_on: bool = False
    note: str = ""
    made: int = field(default=0, init=False)


@dataclass
class Priced:
    price: Decimal


@pytest.mark.parametrize(
    ("text", "named", "bare"),
    [
        ("", {}, []),
        ("Push a=1  b=x=y", {"a": "1", "b": "x=y"}, ["Push"]),
        ('a="1 2" b=\'3 "4"\' c=""', {"a": "1 2", "b": '3 "4"', "c": ""}, []),
        ("'a=1 2' \"b c\"", {"a": "1 2"}, ["b c"]),
        # Quotes that do not enclose a whole value are text, and so are backslashes.
        ("a=it's b=that's", {"a": "it's", "b": "that's"}, []),
        ('a=\'1 b="2"3', {"a": "'1", "b": '"2"3'}, []),
        (r"a=b\c", {"a": r"b\c"}, []),
    ],
)
def test_text_is_split(text: str, named: dict[str, str], bare: list[str]) -> None:
    words = split_parameters(text)

    assert (words.named, words.bare) == (named, bare)
    if named and not bare and "'a=" not in text:
        parsed = parse_markdown_zones(f"::content {text}::\n\nText\n")
        assert parsed.params == {"content": named}


def test_quotes_do_not_reach_the_next_line() -> None:
    parsed = parse_markdown_zones('::content a="b::\nText "\n::right c=1::\nMore')

    assert parsed.params == {"content": {"a": '"b'}, "right": {"c": "1"}}


@pytest.mark.parametrize("value", ['"b"', '"b', "'b c=d'", '"b c="'])
def test_a_long_line_that_is_no_marker_is_read_fast(value: str) -> None:
    line = "::content" + f" a={value}" * 25 + " end"

    start = time.perf_counter()
    parsed = parse_markdown_zones(line)

    assert parsed.params == {}
    assert time.perf_counter() - start < 1


def test_values_get_the_type_of_their_field() -> None:
    texts = {"watts": "40", "is_on": "ON", "note": "40"}
    read = read_parameters(Lamp, texts, coerce_value)

    assert read.values == {"watts": 40, "is_on": True, "note": "40"}
    assert read.problems == []


def test_problems_leave_the_other_values() -> None:
    texts = {"kind": "x", "made": "1", "watts": "x", "is_on": "maybe", "note": "n"}

    read = read_parameters(Lamp, texts, coerce_value)

    assert read.values == {"note": "n"}
    assert read.problems == [
        "Lamp has no 'kind', only watts, is_on, note",
        "Lamp has no 'made', only watts, is_on, note",
        "watts cannot be 'x'",
        "is_on cannot be 'maybe'",
    ]


def test_types_that_only_a_type_checker_knows() -> None:
    read = read_parameters(Priced, {"price": "1"}, coerce_value)

    assert read.values == {}
    assert "the types of Priced cannot be read" in read.problems[0]
