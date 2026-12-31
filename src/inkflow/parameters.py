"""Values written as ``key=value`` text, in Markdown markers and on the command line.

What is wrong with a text is returned, not raised: a marker with a typo still shows
its content, while a command refuses to write one into the deck.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Collection, Mapping
from enum import Enum
from types import UnionType
from typing import TYPE_CHECKING, TypeVar, cast, get_args, get_origin, get_type_hints

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

__all__ = [
    "NAME",
    "VALUE",
    "ParameterText",
    "ReadParameters",
    "coerce_value",
    "read_parameters",
    "split_parameters",
    "strip_optional",
]

ValueT = TypeVar("ValueT")

NAME = r"[\w-]+"
_QUOTED = r"""(?:"[^"\n]*"|'[^'\n]*')"""
# Quotes count only around a whole value, so that an apostrophe is plain text. The
# lookaheads keep the two forms apart, else a long marker could match in many ways.
_IS_QUOTED = rf"(?={_QUOTED}(?:\s|::\s*$|$))"
VALUE = rf"(?:{_IS_QUOTED}{_QUOTED}|(?!{_IS_QUOTED})\S+)"

_WORD = re.compile(rf"(?:(?P<name>{NAME})=)?(?P<quoted>{_IS_QUOTED}{_QUOTED})|\S+")


@dataclasses.dataclass(frozen=True)
class ParameterText:
    """A text taken apart, with nothing known yet about what the names mean."""

    named: dict[str, str]
    bare: list[str]
    """The words that are not written as ``key=value``."""


def split_parameters(text: str) -> ParameterText:
    """Split ``text`` at spaces, except in quotes: ``a=1 b="2 3"``."""
    named: dict[str, str] = {}
    bare: list[str] = []
    for match in _WORD.finditer(text):
        word, name, quoted = match[0], match["name"], match["quoted"]
        if quoted is not None:
            word = quoted[1:-1] if name is None else f"{name}={quoted[1:-1]}"
        key, equals, value = word.partition("=")
        if equals:
            named[key] = value
        else:
            bare.append(word)
    return ParameterText(named, bare)


@dataclasses.dataclass(frozen=True)
class ReadParameters:
    """Arguments for a constructor, without those that ``problems`` is about."""

    values: dict[str, object]
    problems: list[str]


def strip_optional(annotation: object) -> object:
    """``X | None`` → ``X``; other types unchanged."""
    if get_origin(annotation) is UnionType:
        # Contain get_args's Any at the boundary.
        args: tuple[object, ...] = get_args(annotation)
        non_none = [arg for arg in args if arg is not type(None)]
        if len(non_none) == 1:
            return non_none[0]
    return annotation


_BOOLEANS = {
    **dict.fromkeys(("true", "1", "yes", "on"), True),
    **dict.fromkeys(("false", "0", "no", "off"), False),
}


def coerce_value(annotation: object, text: str) -> object:
    """``text`` as the annotated type, or unchanged if that is not a simple one.
    The message of the `ValueError` continues a sentence that starts with the name."""
    expected = strip_optional(annotation)
    if not isinstance(expected, type):
        return text
    try:
        if issubclass(expected, bool):  # before int: bool is a subclass of int
            return _BOOLEANS[text.strip().lower()]
        if issubclass(expected, (Enum, str, int, float)):
            return expected(text)
    except (KeyError, TypeError, ValueError) as exc:
        choices = ""
        if issubclass(expected, Enum):
            values = cast("list[object]", [member.value for member in expected])
            choices = f", only {', '.join(map(str, values))}"
        raise ValueError(f"cannot be {text!r}{choices}") from exc
    return text


def read_parameters(
    owner: type[DataclassInstance],
    named: Mapping[str, ValueT],
    read_value: Callable[[object, ValueT], object],
    *,
    bound: Collection[str] = (),
) -> ReadParameters:
    """The arguments for ``owner`` that ``named`` means. ``read_value`` gets the type
    and the value of each one, and raises a `ValueError` like `coerce_value`.
    The fields in ``bound`` are not for the author to set."""
    try:
        hints = _settable_fields(owner)
        for name in bound:
            _ = hints.pop(name, None)
    except NameError as exc:
        problem = f"the types of {owner.__name__} cannot be read: {exc}"
        return ReadParameters({}, [problem])
    values: dict[str, object] = {}
    problems: list[str] = []
    for name, text in named.items():
        if name not in hints:
            problems.append(
                f"{owner.__name__} has no {name!r}, only {', '.join(hints)}"
            )
            continue
        try:
            values[name] = read_value(hints[name], text)
        except ValueError as exc:
            problems.append(f"{name} {exc}")
    return ReadParameters(values, problems)


def _settable_fields(owner: type[DataclassInstance]) -> dict[str, object]:
    """The type of every field the constructor of ``owner`` takes."""
    hints: dict[str, object] = get_type_hints(owner)
    return {
        field.name: hints[field.name]
        for field in dataclasses.fields(owner)
        if field.init
    }
