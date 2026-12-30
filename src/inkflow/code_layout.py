"""Lay Python code out the way ruff's formatter does."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import TypeAlias

__all__ = [
    "INDENT",
    "LINE_WIDTH",
    "Atom",
    "Bracketed",
    "Item",
    "Node",
    "fits",
    "lay_out",
    "on_one_line",
]

LINE_WIDTH = 88
INDENT = "    "


@dataclass(frozen=True)
class Atom:
    text: str


@dataclass(frozen=True)
class Item:
    prefix: str
    """``name=`` for a keyword argument, ``"key": `` for a dict entry."""
    value: Node


@dataclass(frozen=True)
class Bracketed:
    opening: str
    """``Slide(``, ``[`` or ``{``."""
    items: tuple[Item, ...]
    closing: str


Node: TypeAlias = "Atom | Bracketed"


def on_one_line(node: Node) -> str:
    """The code of ``node``, however long it gets."""
    if isinstance(node, Atom):
        return node.text
    inner = ", ".join(item.prefix + on_one_line(item.value) for item in node.items)
    return node.opening + inner + node.closing


def fits(line: str) -> bool:
    """Whether ruff leaves ``line`` on one line. It counts wide characters twice."""
    width = sum(
        2 if unicodedata.east_asian_width(character) in "WF" else 1
        for character in line
    )
    return "\n" not in line and width <= LINE_WIDTH


def _hugs(node: Bracketed) -> bool:
    """A call whose only argument is a multi-line string keeps it inside its parens."""
    if len(node.items) != 1:
        return False
    item = node.items[0]
    return not item.prefix and isinstance(item.value, Atom) and "\n" in item.value.text


def lay_out(node: Node, indent: str, head: str, tail: str) -> list[str]:
    """Lay ``node`` out the way ruff's formatter does, without adding a trailing comma
    of its own.

    A bracket that does not fit is split: the arguments of a call go on one indented
    line if they fit there, a single item is split further inside it, and several items
    go one per line with a trailing comma. A multi-line string never fits on a line.
    """
    flat = indent + head + on_one_line(node) + tail
    if isinstance(node, Atom) or not node.items or fits(flat) or _hugs(node):
        return [flat]
    inner = indent + INDENT
    opening = indent + head + node.opening
    closing = indent + node.closing + tail
    if len(node.items) == 1:
        item = node.items[0]
        return [opening, *lay_out(item.value, inner, item.prefix, ""), closing]
    body = inner + on_one_line(Bracketed("", node.items, ""))
    is_call = node.opening not in ("(", "[", "{")
    if is_call and fits(body):
        return [opening, body, closing]
    lines = [opening]
    for item in node.items:
        lines.extend(lay_out(item.value, inner, item.prefix, ","))
    lines.append(closing)
    return lines
