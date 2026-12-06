"""Write an evaluated `Deck` as the Python source of ``deck.py``.

Ops edit the evaluated deck, not its source, and the writer regenerates the body of
``main()`` from the result. The body depends only on the deck: every class has one
fixed spelling, and the layout is the one ruff's formatter produces, so writing the
same deck twice gives the same text. Everything outside ``main()`` stays as written,
except the first ``from inkflow import ...``, which the writer keeps in step with
the names the module uses.

A deck is *normalized* when writing it back leaves ``deck.py`` unchanged: ``main()``
is already in the one form the writer produces. Hand edits that keep that form keep
the deck normalized. Writing a deck that is not loses whatever ``main()`` held beyond
the deck (comments, helper calls, loops), which is why ops only write normalized
decks.
"""

from __future__ import annotations

import ast
import dataclasses
import enum
import math
import sys
import types
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias, cast

import inkflow
from inkflow.enums import Easing, Trigger
from inkflow.manifest import Deck, Inline

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

__all__ = [
    "DECK_MODULE",
    "DeckModule",
    "Import",
    "RenderedDeck",
    "WriteError",
    "evaluate",
    "render_return",
    "structure",
]

DECK_MODULE = "_inkflow_deck"
"""The module name ``deck.py`` is evaluated under; its own classes carry it."""

LINE_WIDTH = 88
INDENT = "    "


class WriteError(Exception):
    """The deck cannot be written as source."""


@dataclass(frozen=True, order=True)
class Import:
    """``from module import name``."""

    module: str
    name: str


@dataclass(frozen=True)
class RenderedDeck:
    lines: list[str]
    """The ``return Deck(...)`` statement, without line endings."""
    imports: frozenset[Import]
    """What the statement needs imported."""


def render_return(deck: Deck, indent: str) -> RenderedDeck:
    """``return <deck>`` as source lines starting at ``indent``."""
    renderer = _Renderer()
    lines = _lines(renderer.node(deck), indent, "return ", "")
    return RenderedDeck(lines, frozenset(renderer.imports))


# ── Layout ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Atom:
    text: str


@dataclass(frozen=True)
class _Item:
    prefix: str
    """``name=`` for a keyword argument, ``"key": `` for a dict entry."""
    value: _Node


@dataclass(frozen=True)
class _Bracketed:
    opening: str
    """``Slide(``, ``[`` or ``{``."""
    items: tuple[_Item, ...]
    closing: str


_Node: TypeAlias = "_Atom | _Bracketed"


def _flat(node: _Node) -> str:
    if isinstance(node, _Atom):
        return node.text
    inner = ", ".join(item.prefix + _flat(item.value) for item in node.items)
    return node.opening + inner + node.closing


def _fits(line: str) -> bool:
    return "\n" not in line and len(line) <= LINE_WIDTH


def _hugs(node: _Bracketed) -> bool:
    """A call whose only argument is a multi-line string keeps it inside its parens."""
    if len(node.items) != 1:
        return False
    item = node.items[0]
    return not item.prefix and isinstance(item.value, _Atom) and "\n" in item.value.text


def _lines(node: _Node, indent: str, head: str, tail: str) -> list[str]:
    """Lay ``node`` out the way ruff's formatter does, without adding a trailing comma
    of its own.

    A bracket that does not fit is split: its contents go on one indented line if they
    fit there, a single item is split further inside it, and several items go one per
    line with a trailing comma. A multi-line string never fits on a line.
    """
    flat = indent + head + _flat(node) + tail
    if isinstance(node, _Atom) or not node.items or _fits(flat) or _hugs(node):
        return [flat]
    inner = indent + INDENT
    opening = indent + head + node.opening
    closing = indent + node.closing + tail
    if len(node.items) == 1:
        item = node.items[0]
        return [opening, *_lines(item.value, inner, item.prefix, ""), closing]
    body = inner + ", ".join(item.prefix + _flat(item.value) for item in node.items)
    if _fits(body):
        return [opening, body, closing]
    lines = [opening]
    for item in node.items:
        lines.extend(_lines(item.value, inner, item.prefix, ","))
    lines.append(closing)
    return lines


# ── Values ─────────────────────────────────────────────────────────────────────


def _string(text: str) -> str:
    if "\n" in text:
        return _block_string(text)
    literal = repr(text)
    if literal.startswith("'") and '"' not in text:
        return '"' + literal[1:-1].replace("\\'", "'") + '"'
    return literal


def _block_string(text: str) -> str:
    """``text`` as a triple-quoted literal, one source line per line of text."""
    escaped: list[str] = []
    for character in text:
        if character == "\n":
            escaped.append(character)
        elif character == "\\":
            escaped.append("\\\\")
        elif character.isprintable():
            escaped.append(character)
        else:
            escaped.append(repr(character)[1:-1])
    body = "".join(escaped).replace('"""', '""\\"')
    if body.endswith('"'):
        body = body[:-1] + '\\"'
    return '"""\\\n' + body + '"""'


def _default_of(field: dataclasses.Field[object]) -> object:
    if field.default is not dataclasses.MISSING:
        return field.default
    if field.default_factory is not dataclasses.MISSING:
        return field.default_factory()
    return dataclasses.MISSING


def _preset_name(value: str, cls: type) -> str | None:
    for name, member in cast("Mapping[str, object]", vars(cls)).items():
        if name.isupper() and isinstance(member, cls) and member == value:
            return name
    return None


def _type_key(cls: type) -> tuple[str, str]:
    return (cls.__module__, cls.__qualname__)


def structure(value: object) -> object:
    """A comparable form of a deck value: equal for decks that write the same.

    Classes compare by module and qualified name, so a class defined in ``deck.py``
    matches itself across two evaluations; numbers compare by value, so ``60`` equals a
    ``60.0`` default; an object that defines no ``__eq__`` (a theme) compares by state.
    """
    cls = type(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        state = tuple(
            (field.name, structure(cast("object", getattr(value, field.name))))
            for field in dataclasses.fields(value)
            if field.init
        )
        return (_type_key(cls), state)
    if isinstance(value, (list, tuple)):
        items = cast("list[object] | tuple[object, ...]", value)
        return (_type_key(cls), tuple(structure(item) for item in items))
    if isinstance(value, dict):
        entries = cast("dict[object, object]", value)
        return (
            _type_key(cls),
            tuple((structure(key), structure(item)) for key, item in entries.items()),
        )
    if isinstance(value, enum.Enum):
        return (_type_key(cls), value.name)
    if isinstance(value, str):
        return (_type_key(cls), str(value))
    if value is None or isinstance(value, bool):
        return (_type_key(cls), value)
    if isinstance(value, (int, float)):
        return ("number", float(value))
    state = cast("dict[str, object]", vars(value))
    return (
        _type_key(cls),
        tuple(sorted((name, structure(item)) for name, item in state.items())),
    )


def _namespaces() -> list[types.ModuleType]:
    """The namespaces inkflow exports as modules, such as ``animations``."""
    exported = (cast("object", getattr(inkflow, name)) for name in inkflow.__all__)
    return [module for module in exported if isinstance(module, types.ModuleType)]


def _spelling(cls: type) -> tuple[str, Import | None]:
    """How the body of ``main()`` names ``cls``, and the import that makes it valid."""
    name = cls.__name__
    if cls.__module__ == DECK_MODULE:
        if cls.__qualname__ != name:
            raise WriteError(f"{cls.__qualname__} is not defined at the top of deck.py")
        return name, None
    if name in inkflow.__all__ and getattr(inkflow, name, None) is cls:
        return name, Import("inkflow", name)
    for namespace in _namespaces():
        exported = cast("list[str]", getattr(namespace, "__all__", []))
        if name in exported and getattr(namespace, name, None) is cls:
            short = namespace.__name__.rpartition(".")[2]
            return f"{short}.{name}", Import("inkflow", short)
    if cls.__module__.split(".")[0] != "inkflow":
        parts = cls.__module__.split(".")
        for end in range(1, len(parts) + 1):
            module = sys.modules.get(".".join(parts[:end]))
            if module is not None and getattr(module, name, None) is cls:
                return name, Import(module.__name__, name)
    raise WriteError(f"{cls.__module__}.{cls.__qualname__} cannot be imported by name")


class _Renderer:
    def __init__(self) -> None:
        self.imports: set[Import] = set()

    def _spell(self, cls: type) -> str:
        spelling, needed = _spelling(cls)
        if needed is not None:
            self.imports.add(needed)
        return spelling

    def node(self, value: object) -> _Node:
        if value is None or isinstance(value, bool):
            return _Atom(repr(value))
        if isinstance(value, enum.Enum):
            return _Atom(f"{self._spell(type(value))}.{value.name}")
        if isinstance(value, int):
            return _Atom(repr(value))
        if isinstance(value, float):
            if not math.isfinite(value):
                raise WriteError(f"cannot write the number {value}")
            return _Atom(repr(value))
        if isinstance(value, str):
            return self._string_node(value)
        if isinstance(value, list):
            items = cast("list[object]", value)
            return _Bracketed("[", tuple(_Item("", self.node(i)) for i in items), "]")
        if isinstance(value, tuple):
            items = cast("tuple[object, ...]", value)
            if len(items) == 1:
                return _Atom("(" + _flat(self.node(items[0])) + ",)")
            return _Bracketed("(", tuple(_Item("", self.node(i)) for i in items), ")")
        if isinstance(value, dict):
            entries = cast("dict[object, object]", value)
            return _Bracketed(
                "{",
                tuple(
                    _Item(_flat(self.node(key)) + ": ", self.node(item))
                    for key, item in entries.items()
                ),
                "}",
            )
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return self._dataclass_node(value)
        return self._stateless_node(value)

    def _string_node(self, value: str) -> _Node:
        cls = type(value)
        if cls is str:
            return _Atom(_string(value))
        spelling = self._spell(cls)
        if cls is Inline:
            content = self.node(str(value))
            return _Bracketed(f"{spelling}(", (_Item("", content),), ")")
        if isinstance(value, Easing):
            preset = _preset_name(value, Easing)
            if preset is not None:
                return _Atom(f"{spelling}.{preset}")
            prefix = "cubic-bezier("
            if value.startswith(prefix) and value.endswith(")"):
                return _Atom(f"{spelling}.cubic_bezier({value[len(prefix) :]}")
            return _Atom(f"{spelling}.raw({_string(value)})")
        if isinstance(value, Trigger):
            preset = _preset_name(value, Trigger)
            if preset is not None:
                return _Atom(f"{spelling}.{preset}")
            if value.explicit_step is not None:
                return _Atom(f"{spelling}.at({value.explicit_step})")
        raise WriteError(f"cannot write the {cls.__qualname__} value {value!r}")

    def _dataclass_node(self, value: DataclassInstance) -> _Node:
        items: list[_Item] = []
        last: list[_Item] = []
        positional = True
        for field in dataclasses.fields(value):
            if not field.init:
                continue
            current = cast("object", getattr(value, field.name))
            default = _default_of(cast("dataclasses.Field[object]", field))
            required = default is dataclasses.MISSING
            if required and positional and not field.kw_only:
                items.append(_Item("", self.node(current)))
                continue
            positional = False
            if not required and structure(current) == structure(default):
                continue
            item = _Item(f"{field.name}=", self.node(current))
            # The slide list runs for pages; the deck's settings belong above it.
            if isinstance(value, Deck) and field.name == "slides":
                last.append(item)
            else:
                items.append(item)
        callee = self._spell(type(value)) + "("
        return _Bracketed(callee, (*items, *last), ")")

    def _stateless_node(self, value: object) -> _Node:
        """An object without fields, such as a theme, is written as a bare call."""
        if cast("dict[str, object]", getattr(value, "__dict__", {})):
            raise WriteError(f"cannot write the {type(value).__qualname__} instance")
        return _Atom(self._spell(type(value)) + "()")


# ── Module ─────────────────────────────────────────────────────────────────────


def evaluate(source: str, path: Path) -> Deck:
    """The deck ``source`` evaluates to, run as ``path`` under `DECK_MODULE`."""
    module = types.ModuleType(DECK_MODULE)
    module.__file__ = str(path)
    previous = sys.modules.get(DECK_MODULE)
    # dataclasses looks the defining module up in sys.modules.
    sys.modules[DECK_MODULE] = module
    try:
        exec(compile(source, str(path), "exec"), module.__dict__)
        main = cast("Callable[[], object] | None", module.__dict__.get("main"))
        if main is None:
            raise WriteError(f"{path.name} must define a main() -> Deck function")
        deck = main()
    finally:
        if previous is None:
            del sys.modules[DECK_MODULE]
        else:
            sys.modules[DECK_MODULE] = previous
    if not isinstance(deck, Deck):
        raise WriteError("main() must return a Deck")
    return deck


def _main_function(tree: ast.Module) -> ast.FunctionDef:
    for statement in tree.body:
        if isinstance(statement, ast.FunctionDef) and statement.name == "main":
            return statement
    raise WriteError("deck.py must define main() at the top level")


def _is_docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _with_body(source: str, deck: Deck) -> tuple[str, frozenset[Import]]:
    """``source`` with ``main()`` returning ``deck``, keeping its docstring."""
    main = _main_function(ast.parse(source))
    lines = source.splitlines(keepends=True)
    first = main.body[0]
    if _is_docstring(first) and len(main.body) > 1:
        start = cast("int", first.end_lineno)
    else:
        start = first.lineno - 1
    end = cast("int", main.end_lineno)
    rendered = render_return(deck, " " * main.col_offset + INDENT)
    body = [line + "\n" for line in rendered.lines]
    return "".join([*lines[:start], *body, *lines[end:]]), rendered.imports


def _import_order(name: str) -> tuple[int, str]:
    """Constants, then classes, then the rest, as ruff's import sorting orders them."""
    if name.isupper() and len(name) > 1:
        return (0, name)
    return (1 if name[0].isupper() else 2, name)


def _import_lines(module: str, names: set[str]) -> list[str]:
    ordered = sorted(names, key=_import_order)
    flat = f"from {module} import " + ", ".join(ordered)
    if len(flat) <= LINE_WIDTH:
        return [flat + "\n"]
    return [
        f"from {module} import (\n",
        *(f"{INDENT}{name},\n" for name in ordered),
        ")\n",
    ]


def _is_owned(statement: ast.stmt) -> bool:
    """The ``from inkflow import ...`` the writer maintains (no aliases)."""
    return (
        isinstance(statement, ast.ImportFrom)
        and statement.module == "inkflow"
        and statement.level == 0
        and all(alias.asname is None for alias in statement.names)
    )


def _with_imports(source: str, needed: frozenset[Import]) -> str:
    """``source`` importing what ``needed`` names, without inkflow names it no longer
    uses."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    owned: ast.ImportFrom | None = None
    bound: set[str] = set()
    insert_at = 0
    for statement in tree.body:
        if owned is None and _is_owned(statement):
            owned = cast("ast.ImportFrom", statement)
        elif isinstance(statement, (ast.Import, ast.ImportFrom)):
            bound.update(
                (alias.asname or alias.name).split(".")[0] for alias in statement.names
            )
        if isinstance(statement, (ast.Import, ast.ImportFrom)) or (
            statement is tree.body[0] and _is_docstring(statement)
        ):
            insert_at = cast("int", statement.end_lineno)
    added = [
        line
        for item in sorted(needed)
        if item.module != "inkflow" and item.name not in bound
        for line in _import_lines(item.module, {item.name})
    ]
    names = {item.name for item in needed if item.module == "inkflow"} - bound
    if owned is not None:
        names |= {alias.name for alias in owned.names if alias.name in used}
        start, end = owned.lineno - 1, cast("int", owned.end_lineno)
        replacement = _import_lines("inkflow", names) if names else []
        lines[start:end] = replacement
        if start < insert_at:
            insert_at += len(replacement) - (end - start)
    elif names:
        added = [*_import_lines("inkflow", names), *added]
    lines[insert_at:insert_at] = added
    return "".join(lines)


@dataclass(frozen=True)
class DeckModule:
    """A ``deck.py``: its source and the deck it evaluates to."""

    path: Path
    source: str
    deck: Deck

    @classmethod
    def load(cls, path: Path) -> DeckModule:
        source = path.read_text(encoding="utf-8")
        return cls(path, source, evaluate(source, path))

    @property
    def is_normalized(self) -> bool:
        """Whether writing the deck back leaves ``deck.py`` unchanged."""
        try:
            return self._source_for(self.deck) == self.source
        except WriteError:
            return False

    def write(self, deck: Deck) -> str:
        """The source of ``deck.py`` with ``main()`` returning ``deck``.

        Raises `WriteError` when the new source would not evaluate to ``deck``.
        """
        written = self._source_for(deck)
        if structure(evaluate(written, self.path)) != structure(deck):
            raise WriteError("the written deck.py does not evaluate to the same deck")
        return written

    def _source_for(self, deck: Deck) -> str:
        with_body, needed = _with_body(self.source, deck)
        return _with_imports(with_body, needed)
