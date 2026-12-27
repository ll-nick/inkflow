"""Write an evaluated `Deck` as the Python source of ``deck.py``.

The writer regenerates the body of ``main()`` from the evaluated deck. The body
depends only on the deck: every class has one fixed spelling, and the layout is the
one ruff's formatter produces, so writing the same deck twice gives the same text.
Whatever ``main()`` held beyond the deck (comments, helper calls, loops) is lost.
Everything outside ``main()`` stays as written, except for the imports: missing ones
are added, and names the module no longer uses leave the first
``from inkflow import ...``.
"""

from __future__ import annotations

import ast
import codecs
import dataclasses
import enum
import importlib.util
import io
import itertools
import math
import re
import sys
import tokenize
import types
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias, cast

import inkflow
from inkflow.enums import Easing, Trigger
from inkflow.manifest import Deck, Inline
from inkflow.themes import Theme

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

__all__ = [
    "DECK_MODULE",
    "DeckModule",
    "Import",
    "RenderedDeck",
    "WriteError",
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
    # A quote that would end the literal: the third in a row, or the last character.
    body = re.sub(r'(?<="")"|"\Z', r'\\"', "".join(escaped))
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
    ``60.0`` default; an object that defines no ``__eq__`` (a theme) compares by state,
    and a theme also by the values it takes from its class.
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
    if not hasattr(value, "__dict__"):
        raise WriteError(f"cannot write the {cls.__qualname__} value {value!r}")
    state = dict(cast("dict[str, object]", vars(value)))
    if isinstance(value, Theme):
        for name in Theme.__annotations__:
            state[name] = cast("object", getattr(value, name))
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
            raise WriteError(
                f"cannot write {type(value).__qualname__}(...), because only objects "
                + "without attributes of their own can be written; set the values in "
                + "the class body instead"
            )
        return _Atom(self._spell(type(value)) + "()")


# ── Module ─────────────────────────────────────────────────────────────────────


def _execute(source: str | bytes, path: Path) -> types.ModuleType:
    """Run ``source`` as ``path``, leaving the module in ``sys.modules``."""
    spec = importlib.util.spec_from_file_location(DECK_MODULE, path)
    if spec is None:
        raise ImportError(f"cannot load {path} as a Python module")
    module = importlib.util.module_from_spec(spec)
    # dataclasses looks the defining module up in sys.modules. It stays there because
    # a `type=<Name>` marker in Markdown finds a class the deck defines through
    # `__subclasses__()`, which does not keep the class alive.
    sys.modules[DECK_MODULE] = module
    exec(compile(source, str(path), "exec", dont_inherit=True), module.__dict__)
    return module


def _call_main(module: types.ModuleType, path: Path) -> Deck:
    main = cast("Callable[[], object] | None", module.__dict__.get("main"))
    if main is None:
        raise AttributeError(f"{path} must define a main() -> Deck function")
    deck = main()
    if not isinstance(deck, Deck):
        raise TypeError(f"main() in {path} must return a Deck, not {deck!r}")
    return deck


@contextmanager
def _deck_module_restored() -> Generator[None]:
    """Put the loaded ``deck.py`` back into ``sys.modules`` after a trial run."""
    previous = sys.modules.get(DECK_MODULE)
    try:
        yield
    finally:
        if previous is None:
            _ = sys.modules.pop(DECK_MODULE, None)
        else:
            sys.modules[DECK_MODULE] = previous


def _evaluate_rewritten(source: str, path: Path) -> Deck:
    """The deck ``source`` evaluates to, if it calls the rewritten ``def main()``."""
    with _deck_module_restored():
        module = _execute(source, path)
        _check_main_is_called(source, cast("object", module.__dict__.get("main")))
        return _call_main(module, path)


def _main_function(tree: ast.Module) -> ast.FunctionDef:
    # The last definition is the one Python calls.
    for statement in reversed(tree.body):
        if isinstance(statement, ast.FunctionDef) and statement.name == "main":
            return statement
    raise WriteError("deck.py must define main() at the top level")


def _check_main_is_called(source: str, main: object) -> None:
    """Refuse a ``main`` other than the function the writer rewrites.

    Rewriting a function that is not called loses its slides and still evaluates to
    the same deck.
    """
    definition = _main_function(ast.parse(source))
    first_line = min(node.lineno for node in (definition, *definition.decorator_list))
    if (
        not isinstance(main, types.FunctionType)
        or main.__module__ != DECK_MODULE
        or main.__code__.co_firstlineno != first_line
    ):
        raise WriteError(
            "main is not the function that def main() defines; "
            + "it is set again or replaced by a decorator"
        )


def _check_changes_nothing_outside(main: ast.FunctionDef) -> None:
    """Refuse a ``main()`` that sets attributes of something it did not create.

    The rewritten one would not, and comparing the decks misses it when the changed
    class is imported, because both evaluations share that class.
    """
    created = {
        node.id
        for node in ast.walk(main)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }
    for node in ast.walk(main):
        if not isinstance(node, ast.Attribute) or isinstance(node.ctx, ast.Load):
            continue
        root = node.value
        while isinstance(root, (ast.Attribute, ast.Subscript)):
            root = root.value
        if isinstance(root, ast.Name) and root.id not in created:
            raise WriteError(
                f"main() sets {ast.unparse(node)}, which would be lost; "
                + "set it outside main()"
            )


def _is_docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _split_lines(source: str) -> list[str]:
    """Lines as Python counts them: ``str.splitlines`` also breaks at a form feed."""
    return io.StringIO(source).readlines()


def _split_at(line: str, column: int) -> tuple[str, str]:
    """``line`` around ``column``, a UTF-8 byte offset as ``ast`` reports it."""
    encoded = line.encode()
    return encoded[:column].decode(), encoded[column:].decode()


def _kept_head(source: str, main: ast.FunctionDef, indent: str) -> list[str]:
    """The lines before the regenerated body: up to ``def main()`` and its docstring."""
    lines = _split_lines(source)
    first = main.body[0]
    head = lines[: first.lineno - 1]
    before_first, _ = _split_at(lines[first.lineno - 1], first.col_offset)
    if before_first.strip():
        head.append(before_first.rstrip() + "\n")
    if not _is_docstring(first) or len(main.body) == 1:
        return head
    _, after = _split_at(
        lines[cast("int", first.end_lineno) - 1], cast("int", first.end_col_offset)
    )
    comment = f"  {after.strip()}" if after.lstrip().startswith("#") else ""
    docstring = cast("str", ast.get_source_segment(source, first))
    return [*head, f"{indent}{docstring}{comment}\n"]


def _with_body(source: str, deck: Deck) -> tuple[str, frozenset[Import]]:
    """``source`` with ``main()`` returning ``deck``, keeping its docstring."""
    main = _main_function(ast.parse(source))
    indent = " " * main.col_offset + INDENT
    rendered = render_return(deck, indent)
    body = [line + "\n" for line in rendered.lines]
    tail = _split_lines(source)[cast("int", main.end_lineno) :]
    return "".join([*_kept_head(source, main, indent), *body, *tail]), rendered.imports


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
    """The ``from inkflow import ...`` the writer maintains (no aliases, no star)."""
    return (
        isinstance(statement, ast.ImportFrom)
        and statement.module == "inkflow"
        and statement.level == 0
        and all(alias.asname is None and alias.name != "*" for alias in statement.names)
    )


def _names_in_use(tree: ast.Module) -> set[str]:
    """Every name the module mentions, also inside a string outside the body of
    ``main()``, which can be a quoted annotation or an entry of ``__all__``."""
    in_body = {
        id(node)
        for statement in _main_function(tree).body
        for node in ast.walk(statement)
    }
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in in_body
        ):
            used.update(re.findall(r"\w+", node.value))
    return used


def _bound_names(statement: ast.Import | ast.ImportFrom) -> set[str]:
    if (
        isinstance(statement, ast.ImportFrom)
        and statement.module == "inkflow"
        and statement.names[0].name == "*"
    ):
        return set(inkflow.__all__)
    return {(alias.asname or alias.name).split(".")[0] for alias in statement.names}


def _replace_statement(lines: list[str], statement: ast.stmt, new: str) -> list[str]:
    """``lines`` with ``statement`` replaced by ``new``, or removed if that is empty.

    What shares a line with the statement stays. If something does, the statement is
    not removed, because its separator would be left behind.
    """
    start, end = statement.lineno - 1, cast("int", statement.end_lineno)
    before, _ = _split_at(lines[start], statement.col_offset)
    _, after = _split_at(lines[end - 1], cast("int", statement.end_col_offset))
    if not new:
        return lines if before or after.strip() else [*lines[:start], *lines[end:]]
    replaced = _split_lines(before + new + after)
    return [*lines[:start], *replaced, *lines[end:]]


def _with_imports(source: str, needed: frozenset[Import]) -> str:
    """``source`` importing what ``needed`` names, without inkflow names it no longer
    uses."""
    tree = ast.parse(source)
    lines = _split_lines(source)
    owned: ast.ImportFrom | None = None
    bound: set[str] = set()
    header = itertools.takewhile(lambda line: line.startswith("#"), lines)
    insert_at = sum(1 for _ in header)
    for statement in tree.body:
        if owned is None and _is_owned(statement):
            owned = cast("ast.ImportFrom", statement)
        elif isinstance(statement, (ast.Import, ast.ImportFrom)):
            bound |= _bound_names(statement)
        if isinstance(statement, (ast.Import, ast.ImportFrom)) or (
            statement is tree.body[0] and _is_docstring(statement)
        ):
            insert_at = cast("int", statement.end_lineno)
    # A statement that shares the last import's line can continue below it.
    insert_at = max(
        (
            cast("int", statement.end_lineno)
            for statement in tree.body
            if statement.lineno <= insert_at
        ),
        default=insert_at,
    )
    added = [
        line
        for item in sorted(needed)
        if item.module != "inkflow" and item.name not in bound
        for line in _import_lines(item.module, {item.name})
    ]
    names = {item.name for item in needed if item.module == "inkflow"} - bound
    if owned is not None:
        imported = {alias.name for alias in owned.names}
        names |= imported & _names_in_use(tree)
        if names != imported:
            new = "".join(_import_lines("inkflow", names)).rstrip("\n") if names else ""
            line_count = len(lines)
            lines = _replace_statement(lines, owned, new)
            insert_at += len(lines) - line_count
    elif names:
        added = [*_import_lines("inkflow", names), *added]
    if added and insert_at and not lines[insert_at - 1].endswith("\n"):
        lines[insert_at - 1] += "\n"
    lines[insert_at:insert_at] = added
    return "".join(lines)


@dataclass(frozen=True)
class DeckModule:
    """A ``deck.py``: its source and the deck it evaluates to."""

    path: Path
    content: bytes
    """The file as read. `write` keeps its line endings and byte order mark."""
    module: types.ModuleType
    deck: Deck

    @classmethod
    def load(cls, path: Path) -> DeckModule:
        content = path.read_bytes()
        module = _execute(content, path)
        return cls(path, content, module, _call_main(module, path))

    @property
    def source(self) -> str:
        """``content`` as Python sees it, with ``\\n`` line endings."""
        return _decode(self.path, self.content)

    def write(self, deck: Deck) -> str:
        """The new text of ``deck.py`` with ``main()`` returning ``deck``.

        Raises `WriteError` when the new source would not evaluate to ``deck``.
        """
        written = self._source_for(deck)
        _check_changes_nothing_outside(_main_function(ast.parse(self.source)))
        try:
            evaluated = _evaluate_rewritten(written, self.path)
        except WriteError:
            raise
        except Exception as exc:
            raise WriteError(f"the written deck.py does not run: {exc!r}") from exc
        if structure(evaluated) != structure(deck):
            raise WriteError("the written deck.py does not evaluate to the same deck")
        return self._file_text(written)

    @property
    def _text(self) -> str:
        return self.content.decode()

    def _file_text(self, source: str) -> str:
        """``source`` with the byte order mark and the line ending of the file."""
        ending = re.search("\r\n|\r|\n", self._text)
        mark = "\ufeff" if self.content.startswith(codecs.BOM_UTF8) else ""
        return mark + source.replace("\n", ending[0] if ending else "\n")

    def _source_for(self, deck: Deck) -> str:
        try:
            with_body, needed = _with_body(self.source, deck)
            return _with_imports(with_body, needed)
        except SyntaxError as exc:
            raise WriteError(f"main() cannot be rewritten: {exc}") from exc


def _decode(path: Path, content: bytes) -> str:
    try:
        # A coding line counts even if the bytes are valid UTF-8, because Python
        # would read the text written back in the declared encoding.
        encoding, _ = tokenize.detect_encoding(io.BytesIO(content).readline)
        text = content.decode("utf-8-sig")
    except (SyntaxError, UnicodeDecodeError) as exc:
        raise WriteError(f"{path.name} is not saved as UTF-8") from exc
    if encoding not in ("utf-8", "utf-8-sig"):
        raise WriteError(f"{path.name} declares the encoding {encoding}, not UTF-8")
    return text.replace("\r\n", "\n").replace("\r", "\n")
