"""Lay out new Python code so that it can be read without a formatter."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import TypeAlias

__all__ = [
    "INDENT",
    "LINE_WIDTH",
    "Bracketed",
    "Node",
    "lay_out",
    "on_one_line",
    "one_item_per_line",
    "prefixed",
]

LINE_WIDTH = 88
INDENT = "    "


@dataclass(frozen=True)
class Bracketed:
    opening: str
    """``Slide(``, ``animations=[`` or ``{``."""
    items: tuple[Node, ...]
    closing: str


Node: TypeAlias = "str | Bracketed"


def prefixed(prefix: str, node: Node) -> Node:
    """``node`` behind ``name=`` or the key of a dict entry."""
    if isinstance(node, str):
        return prefix + node
    return dataclasses.replace(node, opening=prefix + node.opening)


def on_one_line(node: Node) -> str:
    """The code of ``node``, however long it gets."""
    if isinstance(node, str):
        return node
    return node.opening + ", ".join(map(on_one_line, node.items)) + node.closing


def lay_out(node: Node, indent: str, tail: str = "") -> list[str]:
    """``node`` on one line if that is short, otherwise with one item per line."""
    flat = indent + on_one_line(node) + tail
    is_short = "\n" not in flat and len(flat) <= LINE_WIDTH
    if isinstance(node, str) or not node.items or is_short:
        return [flat]
    return one_item_per_line(node, indent, tail)


def one_item_per_line(node: Bracketed, indent: str, tail: str = "") -> list[str]:
    lines = [indent + node.opening]
    for item in node.items:
        lines.extend(lay_out(item, indent + INDENT, ","))
    return [*lines, indent + node.closing + tail]
