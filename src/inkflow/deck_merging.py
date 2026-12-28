"""Merge edits into the code of ``deck.py`` where it is written out.

A deck made by ``Deck(slides=[...])`` has one entry per slide there, except for starred
ones. `DeckDraft.merged` moves, removes or adds the text of an entry, runs the result
and compares the decks. Whatever else uses that list changes too, as it does when the
author edits it. Any other edit stays in ``EDITS``, which works for every deck, so this
never has to handle every way a deck can be written.
"""

from __future__ import annotations

import ast
import dataclasses
import io
import tokenize
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias, cast

from inkflow.code_layout import (
    Atom,
    Bracketed,
    Item,
    fits,
    lay_out,
    on_one_line,
)
from inkflow.deck_writer import (
    DeckModule,
    Import,
    ValueCode,
    WriteError,
    add_imports,
    drop_unused_imports,
    structure,
    value_code,
)
from inkflow.edits import Add, Edit, Move, Remove, edited, skipped, slide_problem
from inkflow.manifest import Deck, Slide
from inkflow.provenance import source_location
from inkflow.text import split_at, split_lines

__all__ = ["DeckDraft", "MergeError"]


class MergeError(Exception):
    """An edit cannot become part of the code; the message says why."""


@dataclass(frozen=True)
class DeckDraft:
    """A ``deck.py`` that is being changed, not written yet."""

    module: DeckModule
    """The code with every merged edit."""
    pending: tuple[Edit, ...]
    """What ``EDITS`` is going to hold. The list in ``module`` can still differ."""
    removed_comments: tuple[str, ...] = ()
    """The comments that went with a removed slide."""
    copy_problem: str | None = None
    """Why a copied slide does not repeat the code of the original."""

    @property
    def deck(self) -> Deck:
        return edited(self.module.unedited_deck, self.pending)

    @property
    def text(self) -> str:
        """The new content of ``deck.py``. Raises `WriteError` if ``EDITS`` cannot
        be written."""
        return self.module.with_edits(self.pending)

    def recorded(self, edit: Edit) -> DeckDraft:
        """The draft with ``edit`` added to ``EDITS``."""
        return dataclasses.replace(self, pending=(*self.pending, edit))

    def without_undone_additions(self) -> DeckDraft:
        """The draft without each `Add` in ``EDITS`` whose slide is removed there again,
        and without that `Remove`, unless another edit needs the slide."""
        draft = self
        for edit in self.pending:
            if isinstance(edit, Remove):
                draft = draft._without_addition_undone_by(edit)
        return draft

    def _without_addition_undone_by(self, remove: Remove) -> DeckDraft:
        end = next(i for i, edit in enumerate(self.pending) if edit is remove)
        added_at = [
            index
            for index, edit in enumerate(self.pending[:end])
            if isinstance(edit, Add) and edit.changed_slide == remove.slide
        ]
        if not added_at:
            return self
        start = added_at[-1]
        between = (
            edit
            for edit in self.pending[start:end]
            if edit.changed_slide != remove.slide
        )
        kept = (*self.pending[:start], *between, *self.pending[end + 1 :])
        draft = dataclasses.replace(self, pending=kept)
        if _not_applied(draft.deck) != _not_applied(self.deck):
            return self
        try:
            return draft if _are_equal(draft.deck, self.deck) else self
        except MergeError:
            return self

    def merged(self, edit: Edit, copy_of: str | None = None) -> DeckDraft:
        """The draft with ``edit`` made in the code, or a `MergeError`.

        ``copy_of`` names the slide that an added one was copied from. The new entry
        then repeats its code where that is possible.
        """
        expected = edit.apply(self.deck)
        if copy_of is None:
            return self._merged(edit, self.pending, (), expected)
        try:
            return self._merged(edit, self.pending, (), expected, copy_of)
        except MergeError as exc:
            written_anew = self._merged(edit, self.pending, (), expected)
            return dataclasses.replace(written_anew, copy_problem=str(exc))

    def pending_merged(self, edit: Edit) -> DeckDraft:
        """The draft with ``edit``, one of `pending`, moved into the code."""
        for entry in skipped(self.deck):
            if entry.edit is edit:
                raise MergeError(entry.problem.message)
        index = next(i for i, other in enumerate(self.pending) if other is edit)
        return self._merged(
            edit, self.pending[:index], self.pending[index + 1 :], self.deck
        )

    def _merged(
        self,
        edit: Edit,
        earlier: tuple[Edit, ...],
        later: tuple[Edit, ...],
        expected: Deck,
        copy_of: str | None = None,
    ) -> DeckDraft:
        kept = (*(e for e in earlier if not _is_replaced(e, edit)), *later)
        try:
            # Python has shown the syntax warnings of deck.py when it was loaded.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                source = self.module.source
                if type(edit) is Add:
                    change = _Insertion.of(edit, self.module, copy_of)
                else:
                    change = _SlideList.holding(edit, self.module)
                changed = add_imports(change.with_edit(source), change.imports)
                changed = drop_unused_imports(changed, source)
                module = self.module.rewritten(changed, kept)
        except SyntaxError as exc:
            raise MergeError("the changed code is not valid Python") from exc
        except WriteError as exc:
            raise MergeError(str(exc)) from exc
        # Older edits could hide that the code changed in another way than intended.
        code_is_right = _are_equal(
            module.unedited_deck, edit.apply(self.module.unedited_deck)
        )
        if not code_is_right:
            raise MergeError(
                "the changed code gives another deck, or the deck differs on every run"
            )
        if not _are_equal(module.deck, expected):
            raise MergeError(
                "the changed code and the older edits in EDITS give another deck"
            )
        # Where a skipped edit does apply, in another version of the talk, it could
        # undo this one.
        skipped_before = len(skipped(module.unedited_deck))
        if any(not entry.moot for entry in skipped(module.deck)[skipped_before:]):
            raise MergeError("an older edit in EDITS would be skipped")
        comments = change.comments_removed(source)
        comments = (*self.removed_comments, *comments)
        return DeckDraft(module, kept, comments, self.copy_problem)


def _is_replaced(older: Edit, edit: Edit) -> bool:
    """Whether ``edit`` makes ``older`` pointless, as the new place of a slide does."""
    if older.changed_slide != edit.changed_slide or isinstance(edit, Add):
        return False
    return isinstance(edit, Remove) or not isinstance(older, Add)


def _not_applied(deck: Deck) -> list[int]:
    return [id(entry.edit) for entry in skipped(deck) if not entry.moot]


def _are_equal(deck: Deck, other: Deck) -> bool:
    try:
        return structure(deck) == structure(other)
    except WriteError as exc:
        raise MergeError(f"the changed deck cannot be checked: {exc}") from exc


_Span: TypeAlias = "tuple[int, int | None, int | None, int | None]"


def _span_of(node: ast.expr) -> _Span:
    return (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset)


def _constructor_span(value: object, module: DeckModule) -> _Span | None:
    """Where the code of ``module`` constructs ``value``."""
    location = source_location(value)
    if location is None or location.path != module.path:
        return None
    return (location.line, location.column, location.end_line, location.end_column)


@dataclass(frozen=True)
class _DeckCall:
    """The ``Deck(slides=[...])`` that made the deck."""

    call: ast.Call
    slides: ast.List
    statement: ast.stmt | None
    """The statement that returns or assigns the deck, if it does only that."""

    @classmethod
    def in_module(cls, module: DeckModule) -> _DeckCall:
        span = _constructor_span(module.unedited_deck, module)
        nodes = list(ast.walk(ast.parse(module.source)))
        for call in nodes:
            if not isinstance(call, ast.Call) or _span_of(call) != span:
                continue
            for keyword in call.keywords:
                if keyword.arg == "slides" and isinstance(keyword.value, ast.List):
                    statements = (
                        node
                        for node in nodes
                        if isinstance(node, (ast.Return, ast.Assign, ast.AnnAssign))
                        and node.value is call
                    )
                    return cls(call, keyword.value, next(statements, None))
        raise MergeError("the deck is not made by a `Deck(slides=[...])` in deck.py")


def _check_code_has_slides(edit: Edit, unedited_deck: Deck) -> None:
    problem = slide_problem(edit, unedited_deck)
    if problem is None:
        return
    if problem.is_new:
        raise MergeError(f"the code has another slide {problem.name!r}")
    if not problem.count:
        raise MergeError(f"slide {problem.name!r} is not in the code itself")
    raise MergeError(problem.message)


def _index_of(name: str, deck: Deck, display: ast.List) -> int:
    """Which entry of ``display`` is the slide called ``name``.

    An entry without a star is exactly one slide, whatever its code looks like. So the
    entries before the first star count from the front of the deck, and those after the
    last one from its end.
    """
    entries = display.elts
    position = [slide.name for slide in deck.slides].index(name)
    stars = [i for i, entry in enumerate(entries) if isinstance(entry, ast.Starred)]
    if position < (stars[0] if stars else len(entries)):
        return position
    from_end = len(entries) - (len(deck.slides) - position)
    if stars and from_end > stars[-1]:
        return from_end
    raise MergeError(
        f"slide {name!r} comes from a starred entry or stands between two of them"
        if stars
        else f"slide {name!r} is not in the list in `Deck(slides=[...])`"
    )


def _blocks(display: ast.List, lines: list[str]) -> list[range]:
    """The lines of each entry, with the comment lines right above it."""
    blocks: list[range] = []
    previous_end = display.lineno
    for element in display.elts:
        start, end = element.lineno - 1, cast("int", element.end_lineno)
        before, _ = split_at(lines[start], element.col_offset)
        _, after = split_at(lines[end - 1], cast("int", element.end_col_offset))
        has_own_lines = not before.strip() and after.split("#")[0].strip() == ","
        if not has_own_lines:
            raise MergeError(
                "its list does not have one entry per line as `ruff format` does"
            )
        while start > previous_end and lines[start - 1].lstrip().startswith("#"):
            start -= 1
            if lines[start][: len(before)] != before or (
                lines[start][len(before)] != "#"
            ):
                raise MergeError("a comment in its list is indented differently")
        blocks.append(range(start, end))
        previous_end = end
    return blocks


@dataclass(frozen=True)
class _ListLine:
    """The line of a list that is written on a single one."""

    before: str
    entries: tuple[str, ...]
    after: str

    @classmethod
    def of(cls, display: ast.List, lines: list[str]) -> _ListLine:
        line = lines[display.lineno - 1]
        before, _ = split_at(line, display.col_offset)
        _, after = split_at(line, cast("int", display.end_col_offset))
        entries = tuple(
            line.encode()[e.col_offset : e.end_col_offset].decode()
            for e in display.elts
        )
        result = cls(before, entries, after)
        if result.with_entries(entries) != line:
            raise MergeError("its list is not formatted as `ruff format` does")
        return result

    def with_entries(self, entries: Sequence[str]) -> str:
        return f"{self.before}[{', '.join(entries)}]{self.after}"


@dataclass(frozen=True)
class _SlideList:
    """A list display in the code, and what an edit does to its entries."""

    display: ast.List
    index: int
    """The entry that the edit moves or removes."""
    target: int | None
    """The entry's index after the move, or None to remove it."""
    is_after: bool = False
    """Whether it moves right behind the entry before ``target``, and not right in
    front of the one after it. Blank lines and comments can lie between them."""

    @property
    def imports(self) -> frozenset[Import]:
        return frozenset()

    @classmethod
    def holding(cls, edit: Edit, module: DeckModule) -> _SlideList:
        """The list that ``edit`` changes."""
        if type(edit) not in (Move, Remove):
            raise MergeError(f"edits.{type(edit).__name__} is never merged")
        deck = module.unedited_deck
        _check_code_has_slides(edit, deck)
        display = _DeckCall.in_module(module).slides
        index = _index_of(edit.changed_slide, deck, display)
        if not isinstance(edit, Move):
            return cls(display, index, None)
        (other_name,) = edit.slides_needed[1:]
        others = list(range(len(display.elts)))
        others.remove(index)
        is_after = edit.after is not None
        place = others.index(_index_of(other_name, deck, display)) + is_after
        return cls(display, index, place, is_after)

    def with_edit(self, source: str) -> str:
        if self.target is None and len(self.display.elts) == 1:
            raise MergeError("it is the only entry of its list")
        lines = split_lines(source)
        if self.display.lineno == self.display.end_lineno:
            return "".join(self._changed_line(lines))
        return "".join(self._changed_lines(lines))

    def _rearranged(self, entries: Sequence[str]) -> list[str]:
        result = list(entries)
        entry = result.pop(self.index)
        if self.target is not None:
            result.insert(self.target, entry)
        return result

    # ── All on one line ──

    def _changed_line(self, lines: list[str]) -> list[str]:
        number = self.display.lineno - 1
        line = _ListLine.of(self.display, lines)
        if self.target is None and not self._keeps_layout(lines, line.after):
            raise MergeError("the code around its list would need a new layout")
        changed = line.with_entries(self._rearranged(line.entries))
        return [*lines[:number], changed, *lines[number + 1 :]]

    def _keeps_layout(self, lines: list[str], after: str) -> bool:
        """Whether ruff would leave the shorter line alone.

        It joins a bracket that was split because it was too long, unless a comma
        ends its last line.
        """
        tree = ast.parse("".join(lines))
        around = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.expr, ast.keyword))
            and node.lineno <= self.display.lineno <= cast("int", node.end_lineno)
        ]
        is_alone = all(node.lineno == node.end_lineno for node in around)
        return is_alone or after.split("#")[0].strip() == ","

    # ── One entry per line ──

    def _changed_lines(self, lines: list[str]) -> list[str]:
        blocks = _blocks(self.display, lines)
        cut = blocks[self.index]
        moved = lines[cut.start : cut.stop]
        others = [block for block in blocks if block is not cut]
        # Blank lines that the entry separated from the bracket or from each other.
        start, stop = cut.start, cut.stop
        first, last = self.display.lineno, cast("int", self.display.end_lineno) - 1
        while (
            stop < last
            and not lines[stop].strip()
            and (start == first or not lines[start - 1].strip())
        ):
            stop += 1
        while stop == last and start > first and not lines[start - 1].strip():
            start -= 1
        if self.target is None:
            return [*lines[:start], *lines[stop:]]
        if self.is_after:
            at = others[self.target - 1].stop
        else:
            at = others[self.target].start
        if at <= start:
            return [*lines[:at], *moved, *lines[at:start], *lines[stop:]]
        return [*lines[:start], *lines[stop:at], *moved, *lines[at:]]

    def comments_removed(self, source: str) -> list[str]:
        """The comments that go with the removed entry, none for a move."""
        if self.target is not None or self.display.lineno == self.display.end_lineno:
            return []
        block = _blocks(self.display, split_lines(source))[self.index]
        return [text for row, text in _comments(source) if row in block]


@dataclass(frozen=True)
class _Insertion:
    """A new entry for the list in the code."""

    deck_call: _DeckCall
    at: int
    """The index of the new entry."""
    is_after: bool
    """Whether it goes right behind the entry before it, and not right in front of the
    one after it. Blank lines and comments can lie between them."""
    entry: ValueCode
    is_copy: bool
    """Whether ``entry`` is the text of another one."""

    @classmethod
    def of(cls, edit: Add, module: DeckModule, copy_of: str | None) -> _Insertion:
        deck = module.unedited_deck
        _check_code_has_slides(edit, deck)
        deck_call = _DeckCall.in_module(module)
        at, is_after = len(deck_call.slides.elts), True
        for anchor in edit.slides_needed:
            is_after = edit.after is not None
            at = _index_of(anchor, deck, deck_call.slides) + is_after
        if copy_of is None:
            entry = value_code(edit.slide)
        else:
            text = _copied_entry(copy_of, edit.slide, module, deck_call.slides)
            entry = ValueCode(Atom(text), frozenset())
        return cls(deck_call, at, is_after, entry, copy_of is not None)

    @property
    def imports(self) -> frozenset[Import]:
        return self.entry.imports

    def with_edit(self, source: str) -> str:
        lines = split_lines(source)
        display = self.deck_call.slides
        if display.lineno == display.end_lineno:
            replaced, new = self._widened(source, lines)
        else:
            replaced, new = self._own_lines(lines)
        new_lines = "\n".join(new).split("\n")
        # Code written anew has no shorter layout, but the text of a copy can have one.
        if self.is_copy and any(
            not fits(line) and f"{line}\n" not in lines for line in new_lines
        ):
            raise MergeError("the copied code would need a new layout")
        added = [f"{line}\n" for line in new_lines]
        return "".join([*lines[: replaced.start], *added, *lines[replaced.stop :]])

    def comments_removed(self, _source: str) -> list[str]:
        return []

    def _own_lines(self, lines: list[str]) -> tuple[range, list[str]]:
        """Where the entry goes into a list with one entry per line, and its lines."""
        display = self.deck_call.slides
        blocks = _blocks(display, lines)
        if not blocks:
            raise MergeError("its list is empty, but not written as `[]`")
        row = blocks[self.at - 1].stop if self.is_after else blocks[self.at].start
        first = display.elts[0]
        indent, _ = split_at(lines[first.lineno - 1], first.col_offset)
        return range(row, row), lay_out(self.entry.node, indent, "", ",")

    def _widened(self, source: str, lines: list[str]) -> tuple[range, list[str]]:
        """The lines to replace for a list on one line, and the new ones."""
        display = self.deck_call.slides
        line = _ListLine.of(display, lines)
        texts = list(line.entries)
        texts.insert(self.at, on_one_line(self.entry.node))
        widened = line.with_entries(texts).rstrip("\n")
        row = display.lineno - 1
        if fits(widened):
            return range(row, row + 1), [widened]

        entries = [Item("", Atom(text)) for text in line.entries]
        old_list = Bracketed("[", tuple(entries), "]")
        entries.insert(self.at, Item("", self.entry.node))
        new_list = Bracketed("[", tuple(entries), "]")
        name = line.before.lstrip()
        if name == "slides=" and line.after.rstrip() == ",":
            indent = line.before.removesuffix(name)
            return range(row, row + 1), lay_out(new_list, indent, name, ",")
        return self._call_laid_out(source, lines, old_list, new_list)

    def _call_laid_out(
        self, source: str, lines: list[str], old_list: Bracketed, new_list: Bracketed
    ) -> tuple[range, list[str]]:
        call, statement = self.deck_call.call, self.deck_call.statement
        refusal = MergeError("the code around its list would need a new layout")
        if statement is None or statement.lineno != call.lineno:
            raise refusal
        rows = range(call.lineno - 1, cast("int", call.end_lineno))
        before, _ = split_at(lines[rows.start], call.col_offset)
        _, after = split_at(lines[rows.stop - 1], cast("int", call.end_col_offset))
        head = before.lstrip()
        if after.strip() or any(row in rows for row, _ in _comments(source)):
            raise refusal

        def text_of(node: ast.expr) -> str:
            return cast("str", ast.get_source_segment(source, node))

        def laid_out(slides: Bracketed) -> list[str]:
            items = [Item("", Atom(text_of(argument))) for argument in call.args]
            for keyword in call.keywords:
                is_list = keyword.value is self.deck_call.slides
                value = slides if is_list else Atom(text_of(keyword.value))
                prefix = "**" if keyword.arg is None else f"{keyword.arg}="
                items.append(Item(prefix, value))
            node = Bracketed(f"{text_of(call.func)}(", tuple(items), ")")
            return lay_out(node, before.removesuffix(head), head, "")

        written = [line.rstrip("\n") for line in lines[rows.start : rows.stop]]
        if laid_out(old_list) != written:
            raise refusal
        return rows, laid_out(new_list)


def _comments(source: str) -> list[tuple[int, str]]:
    """The comments with the index of their line."""
    return [
        (token.start[0] - 1, token.string)
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT
    ]


# ── The code of a copied slide ──


def _copied_entry(
    original_name: str, copied: Slide, module: DeckModule, display: ast.List
) -> str:
    """The code of the entry of ``original_name``, changed to make ``copied``."""
    deck = module.unedited_deck
    originals = [slide for slide in deck.slides if slide.name == original_name]
    if len(originals) != 1:
        raise MergeError("the original is not in the code")
    (original,) = originals
    entry = display.elts[_index_of(original_name, deck, display)]
    if not isinstance(entry, ast.Call) or (
        _span_of(entry) != _constructor_span(original, module)
    ):
        raise MergeError("the original is not written as `Slide(...)`")

    lines = split_lines(module.source)
    changes = [
        _changed_argument(entry, field.name, old, new, lines)
        for field in dataclasses.fields(original)
        if (old := cast("object", getattr(original, field.name)))
        != (new := cast("object", getattr(copied, field.name)))
    ]
    first_row, last_row = entry.lineno - 1, cast("int", entry.end_lineno) - 1
    can_be_joined = first_row != last_row and not _ends_in_comma(entry, lines)
    if can_be_joined and any(change.shortens for change in changes):
        raise MergeError("the copied code would need a new layout")
    lines[last_row], _ = split_at(lines[last_row], cast("int", entry.end_col_offset))
    for change in sorted(changes, key=lambda c: (c.row, c.start), reverse=True):
        before, _ = split_at(lines[change.row], change.start)
        _, after = split_at(lines[change.row], change.end)
        lines[change.row] = before + change.text + after
    _, lines[first_row] = split_at(lines[first_row], entry.col_offset)
    return "".join(lines[first_row : last_row + 1])


def _ends_in_comma(call: ast.Call, lines: list[str]) -> bool:
    """Whether a comma behind the last argument keeps ruff from joining the lines."""
    arguments = [*call.args, *(keyword.value for keyword in call.keywords)]
    last = max(arguments, key=lambda node: (node.end_lineno, node.end_col_offset))
    row, end = cast("int", last.end_lineno) - 1, cast("int", last.end_col_offset)
    _, after = split_at(lines[row], end)
    return after.split("#")[0].strip() == ","


@dataclass(frozen=True)
class _TextChange:
    """New text for a part of a line, given in UTF-8 byte offsets as in ``ast``."""

    row: int
    start: int
    end: int
    text: str

    @property
    def shortens(self) -> bool:
        return len(self.text.encode()) < self.end - self.start


def _changed_argument(
    call: ast.Call, name: str, old: object, new: object, lines: list[str]
) -> _TextChange:
    """What gives the argument ``name`` of a ``Slide(...)`` another string or path."""
    names = [field.name for field in dataclasses.fields(Slide)]
    arguments = dict(zip(names, call.args, strict=False))
    arguments |= {word.arg: word.value for word in call.keywords if word.arg}
    node, kind, text = arguments.get(name), "string", new
    if isinstance(old, Path) and isinstance(new, Path):
        # The change replaces the string in `Path("...")`.
        is_call = isinstance(node, ast.Call) and len(node.args) == 1
        node = cast("ast.Call", node).args[0] if is_call else None
        kind, text = "path", new.as_posix()
    if type(text) is not str or not text.isprintable() or set(text) & set("\"'\\"):
        raise MergeError(f"{name} cannot be changed in the copied code")
    refusal = MergeError(f"{name} is not a plain {kind} in the copied code")
    if not isinstance(node, ast.Constant) or node.lineno != node.end_lineno:
        raise refusal
    row, end = node.lineno - 1, cast("int", node.end_col_offset)
    written = lines[row].encode()[node.col_offset : end].decode()
    if written not in (f'"{node.value}"', f"'{node.value}'"):
        raise refusal
    return _TextChange(row, node.col_offset, end, written[0] + text + written[0])
