"""Load ``deck.py``, and write the list of edits Inkflow keeps in it.

What a command cannot change in the code itself (see `inkflow.deck_merging`) goes into
an ``EDITS`` list above ``main()``, which a decorator applies to the deck that
``main()`` returns (see `inkflow.edits`). Inkflow owns that list, its comment and the
decorator: it adds them with the first edit and removes them with the last. Of
everything else in the file only the imports change, and mixed line endings become
those of the first line.

Values have one fixed spelling per class and the layout ruff's formatter produces, so
writing the same edits twice gives the same text.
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
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias, cast

import inkflow
from inkflow.edits import Edit, applied_by, unedited
from inkflow.enums import Easing, Trigger
from inkflow.logging import logger
from inkflow.manifest import Deck
from inkflow.text import split_at, split_lines
from inkflow.themes import Theme

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

__all__ = [
    "DECK_MODULE",
    "DeckModule",
    "Import",
    "RenderedValue",
    "WriteError",
    "drop_unused_imports",
    "render_value",
    "structure",
]

DECK_MODULE = "_inkflow_deck"
"""The module name ``deck.py`` is evaluated under; its own classes carry it."""

LINE_WIDTH = 88
INDENT = "    "


EDITS_COMMENT = (
    "# Changes made with Inkflow on top of main(). Inkflow rewrites this list."
)


class WriteError(Exception):
    """``deck.py`` cannot be written as requested."""


@dataclass(frozen=True, order=True)
class Import:
    """``from module import name``."""

    module: str
    name: str


@dataclass(frozen=True)
class RenderedValue:
    lines: list[str]
    """Source lines, without line endings."""
    imports: frozenset[Import]
    """What the source needs imported."""


def render_value(
    value: object, indent: str = "", head: str = "", tail: str = ""
) -> RenderedValue:
    """``<head><value><tail>`` as source lines starting at ``indent``."""
    renderer = _Renderer()
    lines = _lines(renderer.node(value), indent, head, tail)
    return RenderedValue(lines, frozenset(renderer.imports))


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
    if isinstance(value, Path):
        return (_type_key(Path), value.as_posix())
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
    """How ``deck.py`` names ``cls``, and the import that makes it valid."""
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
        if isinstance(value, Path):
            return _Atom(f"{self._spell(Path)}({_string(value.as_posix())})")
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
            items.append(_Item(f"{field.name}=", self.node(current)))
        callee = self._spell(type(value)) + "("
        return _Bracketed(callee, tuple(items), ")")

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
def _trial_run() -> Generator[None]:
    """Put the loaded ``deck.py`` back into ``sys.modules`` afterwards.

    What it logs is left out, because loading it has logged that already.
    """
    previous = sys.modules.get(DECK_MODULE)
    was_disabled = logger.disabled
    logger.disabled = True
    try:
        yield
    finally:
        logger.disabled = was_disabled
        if previous is None:
            _ = sys.modules.pop(DECK_MODULE, None)
        else:
            sys.modules[DECK_MODULE] = previous


def _main_function(tree: ast.Module) -> ast.FunctionDef:
    # The last definition is the one Python calls.
    for statement in reversed(tree.body):
        if isinstance(statement, ast.FunctionDef) and statement.name == "main":
            return statement
    raise WriteError("only a main() that deck.py defines itself can be edited")


def _is_docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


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


def _is_rewritable(statement: ast.stmt, module: str, source: str) -> bool:
    """A ``from <module> import ...`` that can be written anew without losing an alias,
    a star or a comment."""
    return (
        isinstance(statement, ast.ImportFrom)
        and statement.module == module
        and statement.level == 0
        and all(alias.asname is None and alias.name != "*" for alias in statement.names)
        and "#" not in cast("str", ast.get_source_segment(source, statement))
    )


def _names_in_use(tree: ast.Module) -> set[str]:
    """Every name the module mentions, also inside a string outside the body of
    ``main()``, which can be a quoted annotation or an entry of ``__all__``."""
    not_names = {
        id(node)
        for statement in _main_function(tree).body
        for node in ast.walk(statement)
    }
    # A docstring only talks about names.
    not_names |= {
        id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)
    }
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in not_names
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
    before, _ = split_at(lines[start], statement.col_offset)
    _, after = split_at(lines[end - 1], cast("int", statement.end_col_offset))
    if not new:
        if before or after.strip():
            return lines
        # Alone between blank lines, it would leave two of them.
        if (not start or not lines[start - 1].strip()) and not "".join(
            lines[end : end + 1]
        ).strip():
            end += 1
        return [*lines[:start], *lines[end:]]
    replaced = split_lines(before + new + after)
    return [*lines[:start], *replaced, *lines[end:]]


def _with_imports(source: str, needed: frozenset[Import], unused: set[str]) -> str:
    """``source`` importing what ``needed`` names, without the names in ``unused``.

    Only names that a slide is written with are taken out: those of inkflow, and `Path`.
    """
    tree = ast.parse(source)
    # The names are used above main(), so an import below it comes too late.
    above_main = tree.body[: tree.body.index(_main_function(tree))]
    lines = split_lines(source)
    extendable = [
        cast("ast.ImportFrom", statement)
        for statement in above_main
        if _is_rewritable(statement, "inkflow", source)
    ]
    path_imports = [
        cast("ast.ImportFrom", statement)
        for statement in above_main
        if _is_rewritable(statement, "pathlib", source)
    ]
    bound: set[str] = set()
    header = itertools.takewhile(lambda line: line.startswith("#"), lines)
    insert_at = sum(1 for _ in header)
    for statement in above_main:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            bound |= _bound_names(statement)
        if isinstance(statement, (ast.Import, ast.ImportFrom)) or (
            statement is tree.body[0] and _is_docstring(statement)
        ):
            insert_at = cast("int", statement.end_lineno)
    # A statement that shares the last import's line can continue below it.
    insert_at = max(
        (
            cast("int", statement.end_lineno)
            for statement in above_main
            if statement.lineno <= insert_at
        ),
        default=insert_at,
    )
    missing = [item for item in sorted(needed) if item.name not in bound]
    missing_names = {item.name for item in missing if item.module == "inkflow"}
    added = [
        line
        for item in missing
        if item.module != "inkflow"
        for line in _import_lines(item.module, {item.name})
    ]
    if missing_names and not extendable:
        added = [*_import_lines("inkflow", missing_names), *added]
    # From the bottom up, so that line numbers above a change stay right.
    lines[insert_at:insert_at] = added
    for statement in sorted(
        [*extendable, *path_imports], key=lambda item: item.lineno, reverse=True
    ):
        module = cast("str", statement.module)
        imported = {alias.name for alias in statement.names}
        names = imported - (unused if module == "inkflow" else unused & {"Path"})
        if extendable and statement is extendable[0]:
            names |= missing_names
        if names != imported:
            new = "".join(_import_lines(module, names)).rstrip("\n") if names else ""
            lines = _replace_statement(lines, statement, new)
    return "".join(lines)


def drop_unused_imports(source: str, previous: str) -> str:
    """``source`` without the imported names that only ``previous`` still used."""
    unused = _names_in_use(ast.parse(previous)) - _names_in_use(ast.parse(source))
    return _with_imports(source, frozenset(), unused) if unused else source


def _render_edits(edits: Sequence[Edit]) -> RenderedValue:
    """The ``EDITS`` statement, with one edit per line for readable diffs."""
    rendered = [render_value(edit, INDENT, tail=",") for edit in edits]
    return RenderedValue(
        ["EDITS = [", *(line for edit in rendered for line in edit.lines), "]"],
        frozenset(needed for edit in rendered for needed in edit.imports),
    )


def _edits_statement(tree: ast.Module) -> ast.stmt:
    found: list[ast.stmt] = []
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement, ast.AnnAssign):
            targets = [statement.target]
        else:
            continue
        names = [node.id for node in targets if isinstance(node, ast.Name)]
        if "EDITS" in names:
            found.append(statement)
        if "EDITS" in names and len(targets) > 1:
            raise WriteError("EDITS must be the only name of its list")
    if len(found) != 1:
        raise WriteError("EDITS must be set once, as a list at the top level")
    return found[0]


def _edits_decorator(main: ast.FunctionDef) -> ast.expr:
    for decorator in main.decorator_list:
        if isinstance(decorator, ast.Call) and any(
            isinstance(node, ast.Name) and node.id == "EDITS" for node in decorator.args
        ):
            return decorator
    raise WriteError("main() must apply the list with @edits.apply(EDITS)")


def _first_line_of(main: ast.FunctionDef) -> int:
    return min(node.lineno for node in (main, *main.decorator_list))


def _blank_lines_after_import(tree: ast.Module, lines: list[str], end: int) -> int:
    """How many blank lines end at ``end``, or 0 if no import stands above them.

    ruff wants one blank line between the imports and ``EDITS``, but two between the
    imports and a function.
    """
    start = end
    while start and not lines[start - 1].strip():
        start -= 1
    follows_import = any(
        isinstance(statement, (ast.Import, ast.ImportFrom))
        and statement.end_lineno == start
        for statement in tree.body
    )
    return end - start if follows_import else 0


def _with_edits_added(source: str, statement: list[str]) -> str:
    tree = ast.parse(source)
    lines = split_lines(source)
    main = _main_function(tree)
    first = _first_line_of(main) - 1
    code_end = max(
        (
            cast("int", statement.end_lineno)
            for statement in tree.body[: tree.body.index(main)]
        ),
        default=0,
    )
    lines.insert(first, "@edits.apply(EDITS)\n")
    # A comment right above main() stays with it, one at the top belongs to the file.
    above = first
    while above > code_end and lines[above - 1].startswith("#"):
        above -= 1
    insert_at = above or first
    block = [EDITS_COMMENT, *statement, "", ""]
    kept = insert_at
    if _blank_lines_after_import(tree, lines, insert_at) == 2:
        kept -= 1
    lines[kept:insert_at] = [line + "\n" for line in block]
    return "".join(lines)


def _with_edits_removed(source: str) -> str:
    tree = ast.parse(source)
    lines = split_lines(source)
    decorator = _edits_decorator(_main_function(tree))
    end = cast("int", decorator.end_lineno)
    _, comment = split_at(lines[end - 1], cast("int", decorator.end_col_offset))
    lines[decorator.lineno - 1 : end] = [comment.lstrip()] if comment.strip() else []
    statement = _edits_statement(tree)
    without = _replace_statement(lines, statement, "")
    if without == lines:
        raise WriteError("EDITS shares its line with other code")
    start = statement.lineno - 1
    end = start
    while end < len(without) and not without[end].strip():
        end += 1
    if start and without[start - 1].rstrip() == EDITS_COMMENT:
        start -= 1
    without[start:end] = (
        ["\n"] if _blank_lines_after_import(tree, without, start) == 1 else []
    )
    return "".join(without)


@dataclass(frozen=True)
class DeckModule:
    """A ``deck.py``: its source and the deck it evaluates to."""

    path: Path
    content: bytes
    """The file as read. `with_edits` keeps its line endings and byte order mark."""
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

    @property
    def edits(self) -> tuple[Edit, ...]:
        """The edits in ``EDITS``, none if Inkflow has not added the list yet."""
        if not self._has_edits:
            return ()
        return tuple(cast("Sequence[Edit]", self.module.__dict__["EDITS"]))

    @property
    def unedited_deck(self) -> Deck:
        """What ``main()`` makes without ``EDITS``.

        It can start from another deck that has edits of its own. Those stay.
        """
        return unedited(self.deck) if self._has_edits else self.deck

    @property
    def _has_edits(self) -> bool:
        if "EDITS" not in self.module.__dict__:
            return False
        applied = applied_by(self.module.__dict__.get("main"))
        if applied is None or applied is not self.module.__dict__["EDITS"]:
            raise WriteError(
                "it uses the name EDITS, but not for a list "
                + "that @edits.apply(EDITS) applies to main()"
            )
        return True

    def rewritten(self, source: str, edits: Sequence[Edit]) -> DeckModule:
        """``deck.py`` as it would be with ``source`` and ``edits``.

        Runs it, including ``main()``, without writing the file. ``source`` keeps the
        ``EDITS`` statement and the decorator as they are. Raises `WriteError` when
        the result does not run.
        """
        changed = dataclasses.replace(self, content=self._file_text(source).encode())
        if tuple(edits) != self.edits:
            content = changed.with_edits(edits).encode()
            changed = dataclasses.replace(self, content=content)
        try:
            with _trial_run():
                module = _execute(changed.content, self.path)
                deck = _call_main(module, self.path)
        except (Exception, SystemExit) as exc:
            raise WriteError(f"the changed deck.py does not run: {exc!r}") from exc
        return dataclasses.replace(changed, module=module, deck=deck)

    def with_edits(self, edits: Sequence[Edit]) -> str:
        """The new text of ``deck.py`` with ``edits`` as its ``EDITS``.

        Raises `WriteError` when running the new source would not apply them.
        """
        if not edits and not self._has_edits:
            return self._file_text(self.source)
        if self.module.__dict__.get("edits", inkflow.edits) is not inkflow.edits:
            raise WriteError("it uses the name edits for something else")
        try:
            written = self._source_with(edits)
        except SyntaxError as exc:
            raise WriteError(f"deck.py cannot be rewritten: {exc}") from exc
        self._check(written, edits)
        return self._file_text(written)

    def _source_with(self, edits: Sequence[Edit]) -> str:
        source = self.source
        rendered = _render_edits(edits)
        needed = rendered.imports | {Import("inkflow", "edits")}
        if not self._has_edits:
            return _with_edits_added(
                _with_imports(source, needed, set()), rendered.lines
            )
        if edits:
            statement = _edits_statement(ast.parse(source))
            text = "\n".join(rendered.lines)
            written = "".join(_replace_statement(split_lines(source), statement, text))
        else:
            written = _with_edits_removed(source)
            needed = frozenset[Import]()
        unused = _names_in_use(ast.parse(source)) - _names_in_use(ast.parse(written))
        return _with_imports(written, needed, unused)

    def _check(self, written: str, edits: Sequence[Edit]) -> None:
        """Refuse a source whose ``main`` does not apply exactly ``edits``.

        ``main()`` is not called: a deck can have side effects, and one that differs
        on every run could not be compared anyway.
        """
        try:
            with _trial_run():
                module = _execute(written, self.path)
        except (Exception, SystemExit) as exc:
            raise WriteError(f"the written deck.py does not run: {exc!r}") from exc
        listed = cast("object", module.__dict__.get("EDITS"))
        if applied_by(module.__dict__.get("main")) is not listed:
            raise WriteError(
                "main is not the function that def main() defines; it is set again"
            )
        applied = cast("Sequence[Edit]", listed or [])
        if structure(list(applied)) != structure(list(edits)):
            raise WriteError("EDITS is changed after it is set")

    @property
    def _text(self) -> str:
        return self.content.decode()

    def _file_text(self, source: str) -> str:
        """``source`` with the byte order mark and the line ending of the file."""
        ending = re.search("\r\n|\r|\n", self._text)
        mark = "\ufeff" if self.content.startswith(codecs.BOM_UTF8) else ""
        return mark + source.replace("\n", ending[0] if ending else "\n")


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
