"""Merge edits into the code of ``deck.py`` where it is written out.

A deck made by ``Deck(slides=[...])`` has one entry per slide there, except for starred
ones. `DeckDraft.merged` moves, removes or adds the text of an entry, or changes the
arguments of a call. Then it runs the result and compares the decks. Whatever else uses
that code changes too, as it does when the author edits it. Any other edit stays in
``EDITS``, which works for every deck, so this never has to handle every way a deck can
be written.
"""

from __future__ import annotations

import ast
import dataclasses
import io
import tokenize
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TypeAlias, cast

from inkflow.call_text import CallText, MergeError
from inkflow.code_layout import (
    INDENT,
    LINE_WIDTH,
    Bracketed,
    Node,
    lay_out,
    on_one_line,
)
from inkflow.deck_writer import (
    DeckModule,
    Import,
    ValueCode,
    WriteError,
    add_imports,
    default_of,
    structure,
    value_code,
)
from inkflow.edits import (
    Add,
    Change,
    ChangeDeck,
    ChangeSlide,
    Edit,
    Move,
    Remove,
    edited,
    skipped,
    slide_problem,
)
from inkflow.manifest import Deck, Slide
from inkflow.provenance import source_location
from inkflow.text import split_at, split_lines

__all__ = ["DeckDraft", "MergeError"]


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
        """The draft with ``edit`` added to ``EDITS``, and without what it makes
        pointless there."""
        if isinstance(edit, Remove):
            return self._with_removal(edit)
        if not isinstance(edit, Change):
            return dataclasses.replace(self, pending=(*self.pending, edit))
        kept = tuple(older for older in self.pending if not _is_replaced(older, edit))
        without = dataclasses.replace(self, pending=kept)
        # A reset can take back all that the older ones changed.
        if without.deck == edit.apply(self.deck):
            return without
        return dataclasses.replace(self, pending=(*kept, edit))

    def _with_removal(self, remove: Remove) -> DeckDraft:
        """The draft with ``remove`` added to ``EDITS``.

        Removing a slide that only ``EDITS`` adds takes out its entries instead, unless
        another one needs it. A `Remove` left behind would hide a slide that the author
        gives the same name later.
        """
        name = remove.slide
        others = tuple(other for other in self.pending if other.changed_slide != name)
        is_in_code = name in {slide.name for slide in self.module.unedited_deck.slides}
        is_needed = any(name in other.slides_needed for other in others)
        if not is_in_code and not is_needed:
            return dataclasses.replace(self, pending=others)
        return dataclasses.replace(self, pending=(*self.pending, remove))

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
        if isinstance(edit, Change):
            others = (*self.pending[:index], *self.pending[index + 1 :])
            without = dataclasses.replace(self, pending=others)
            # The author can have made the change in the code since.
            if without.deck == self.deck:
                return without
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
                elif isinstance(edit, Change):
                    change = _ChangedCall.of(edit, self.module)
                else:
                    change = _SlideList.holding(edit, self.module)
                changed = add_imports(change.with_edit(source), change.imports)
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
    if older.changed_slide != edit.changed_slide:
        return False
    if isinstance(older, Change) and isinstance(edit, Change):
        return older.changes.keys() <= edit.changes.keys()
    return isinstance(edit, Remove) or (
        isinstance(older, Move) and isinstance(edit, Move)
    )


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


def _deck_call(module: DeckModule) -> ast.Call:
    """The ``Deck(...)`` that made the deck."""
    span = _constructor_span(module.unedited_deck, module)
    for call in ast.walk(ast.parse(module.source)):
        if isinstance(call, ast.Call) and _span_of(call) == span:
            return call
    raise MergeError("the deck is not made by a `Deck(...)` in deck.py")


def _slide_list(module: DeckModule) -> ast.List:
    """The list in the ``Deck(slides=[...])`` that made the deck."""
    for keyword in _deck_call(module).keywords:
        if keyword.arg == "slides" and isinstance(keyword.value, ast.List):
            return keyword.value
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
    """The lines of each entry, with the comment lines right above it.

    A comment that is indented differently can belong to the entry before, so it stays.
    """
    blocks: list[range] = []
    previous_end = display.lineno
    for element in display.elts:
        start, end = element.lineno - 1, cast("int", element.end_lineno)
        before, _ = split_at(lines[start], element.col_offset)
        _, after = split_at(lines[end - 1], cast("int", element.end_col_offset))
        has_own_lines = not before.strip() and after.split("#")[0].strip() == ","
        if not has_own_lines:
            raise MergeError(
                "an entry of its list shares a line with other code or has parentheses"
            )
        while start > previous_end and lines[start - 1].startswith(f"{before}#"):
            start -= 1
        blocks.append(range(start, end))
        previous_end = end
    return blocks


def _lines_with_last_comma(display: ast.List, source: str) -> list[str]:
    """The lines of ``source``, with a comma behind the last entry of ``display``."""
    lines = split_lines(source)
    if display.elts:
        last = display.elts[-1]
        row = cast("int", last.end_lineno) - 1
        before, after = split_at(lines[row], cast("int", last.end_col_offset))
        closing_row = cast("int", display.end_lineno) - 1
        closing, _ = split_at(
            lines[closing_row], cast("int", display.end_col_offset) - 1
        )
        # A comma or a parenthesis can follow on a line of its own.
        rest = [after, *lines[row + 1 : closing_row], closing]
        if not any(line.split("#")[0].strip() for line in rest):
            lines[row] = f"{before},{after}"
    return lines


def _whole_line(display: ast.List, lines: list[str]) -> Bracketed:
    """The line of a list that is written on a single one, with what is around it."""
    line = lines[display.lineno - 1]
    before, _ = split_at(line, display.col_offset)
    _, after = split_at(line, cast("int", display.end_col_offset))
    entries = tuple(
        line.encode()[entry.col_offset : entry.end_col_offset].decode()
        for entry in display.elts
    )
    return Bracketed(f"{before}[", entries, f"]{after}")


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
        if type(edit) is not Move and type(edit) is not Remove:
            raise MergeError(f"edits.{type(edit).__name__} is never merged")
        deck = module.unedited_deck
        _check_code_has_slides(edit, deck)
        display = _slide_list(module)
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
        if self.display.lineno == self.display.end_lineno:
            return "".join(self._changed_line(split_lines(source)))
        lines = _lines_with_last_comma(self.display, source)
        return "".join(self._changed_lines(lines))

    # ── All on one line ──

    def _changed_line(self, lines: list[str]) -> list[str]:
        number = self.display.lineno - 1
        line = _whole_line(self.display, lines)
        entries = list(line.items)
        entry = entries.pop(self.index)
        if self.target is not None:
            entries.insert(self.target, entry)
        changed = on_one_line(dataclasses.replace(line, items=tuple(entries)))
        return [*lines[:number], changed, *lines[number + 1 :]]

    # ── One entry per line ──

    def _changed_lines(self, lines: list[str]) -> list[str]:
        blocks = _blocks(self.display, lines)
        cut = blocks[self.index]
        moved = lines[cut.start : cut.stop]
        others = [block for block in blocks if block is not cut]
        if self.target is None:
            return [*lines[: cut.start], *lines[cut.stop :]]
        if self.is_after:
            at = others[self.target - 1].stop
        else:
            at = others[self.target].start
        if at <= cut.start:
            return [*lines[:at], *moved, *lines[at : cut.start], *lines[cut.stop :]]
        return [*lines[: cut.start], *lines[cut.stop : at], *moved, *lines[at:]]

    def comments_removed(self, source: str) -> list[str]:
        """The comments that go with the removed entry, none for a move."""
        if self.target is not None or self.display.lineno == self.display.end_lineno:
            return []
        lines = _lines_with_last_comma(self.display, source)
        block = _blocks(self.display, lines)[self.index]
        return [text for row, text in _comments(source) if row in block]


@dataclass(frozen=True)
class _Insertion:
    """A new entry for the list in the code."""

    display: ast.List
    at: int
    """The index of the new entry."""
    is_after: bool
    """Whether it goes right behind the entry before it, and not right in front of the
    one after it. Blank lines and comments can lie between them."""
    entry: ValueCode

    @classmethod
    def of(cls, edit: Add, module: DeckModule, copy_of: str | None) -> _Insertion:
        deck = module.unedited_deck
        _check_code_has_slides(edit, deck)
        display = _slide_list(module)
        at, is_after = len(display.elts), True
        for anchor in edit.slides_needed:
            is_after = edit.after is not None
            at = _index_of(anchor, deck, display) + is_after
        if copy_of is None:
            entry = value_code(edit.slide)
        else:
            entry = _copied_entry(copy_of, edit.slide, module)
        return cls(display, at, is_after, entry)

    @property
    def imports(self) -> frozenset[Import]:
        return self.entry.imports

    def with_edit(self, source: str) -> str:
        if self.display.lineno == self.display.end_lineno:
            return "".join(self._with_longer_line(split_lines(source)))
        lines = _lines_with_last_comma(self.display, source)
        return "".join(self._with_own_lines(lines))

    def comments_removed(self, _source: str) -> list[str]:
        return []

    def _with_longer_line(self, lines: list[str]) -> list[str]:
        row = self.display.lineno - 1
        line = _whole_line(self.display, lines)
        entries: list[Node] = list(line.items)
        entries.insert(self.at, self.entry.node)
        widened = dataclasses.replace(line, items=tuple(entries))
        return [*lines[:row], *_line_laid_out(widened), *lines[row + 1 :]]

    def _with_own_lines(self, lines: list[str]) -> list[str]:
        blocks = _blocks(self.display, lines)
        if blocks:
            row = blocks[self.at - 1].stop if self.is_after else blocks[self.at].start
            first = self.display.elts[0]
            indent, _ = split_at(lines[first.lineno - 1], first.col_offset)
        else:
            row = cast("int", self.display.end_lineno) - 1
            closing = lines[row]
            indent = closing.removesuffix(closing.lstrip()) + INDENT
        new = _ended(lay_out(self.entry.node, indent, ","))
        return [*lines[:row], *new, *lines[row:]]


def _line_laid_out(line: Bracketed) -> list[str]:
    """The lines for ``line``, which has the code around the bracket in it."""
    opening = line.opening.lstrip()
    closing = line.closing.rstrip("\n")
    indent = line.opening.removesuffix(opening)
    return _ended(lay_out(Bracketed(opening, line.items, closing), indent))


def _ended(lines: list[str]) -> list[str]:
    return [f"{line}\n" for line in lines]


def _comments(source: str) -> list[tuple[int, str]]:
    """The comments with the index of their line."""
    return [
        (token.start[0] - 1, token.string)
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT
    ]


# ── Arguments ──


def _slide_call(name: str, module: DeckModule) -> tuple[ast.Call, Slide]:
    """The ``Slide(...)`` in the list that made the slide called ``name``."""
    deck = module.unedited_deck
    display = _slide_list(module)
    entry = display.elts[_index_of(name, deck, display)]
    slide = next(slide for slide in deck.slides if slide.name == name)
    if not isinstance(entry, ast.Call) or (
        _span_of(entry) != _constructor_span(slide, module)
    ):
        raise MergeError(f"slide {name!r} is not written as `Slide(...)` in the list")
    return entry, slide


def _changed_text(
    call: ast.Call,
    made: Slide | Deck,
    changes: Mapping[str, object],
    module: DeckModule,
) -> tuple[CallText, frozenset[Import]]:
    """The code of ``call``, which made ``made``, with other arguments."""
    source = cast("str", ast.get_source_segment(module.source, call))
    fields = {field.name: field for field in dataclasses.fields(made)}
    text = CallText(source, tuple(fields), vars(module.module))
    imports: frozenset[Import] = frozenset()
    for name, value in changes.items():
        default = default_of(cast("dataclasses.Field[object]", fields[name]))
        code = value_code(value)
        if default is not dataclasses.MISSING and (
            structure(value) == structure(default)
        ):
            text = text.without_argument(name, on_one_line(code.node))
            continue
        # Behind the long list of slides, a setting of the deck would be hard to find.
        text = text.with_argument(name, on_one_line(code.node), in_front_of="slides")
        imports |= code.imports
    return text, imports


@dataclass(frozen=True)
class _ChangedCall:
    """The call that makes a slide or the deck, with other arguments."""

    call: ast.Call
    text: CallText
    imports: frozenset[Import]
    display: ast.List | None
    """The list that a slide is in."""

    @classmethod
    def of(cls, edit: Change, module: DeckModule) -> _ChangedCall:
        _check_code_has_slides(edit, module.unedited_deck)
        display = None
        if type(edit) is ChangeSlide:
            call, made = _slide_call(edit.slide, module)
            display = _slide_list(module)
        elif type(edit) is ChangeDeck:
            call, made = _deck_call(module), module.unedited_deck
        else:
            raise MergeError(f"edits.{type(edit).__name__} is never merged")
        text, imports = _changed_text(call, made, edit.changes, module)
        if text.text == ast.get_source_segment(module.source, call):
            raise MergeError("there is nothing to change in the code")
        return cls(call, text, imports, display)

    def with_edit(self, source: str) -> str:
        lines = split_lines(source)
        first, last = self.call.lineno - 1, cast("int", self.call.end_lineno)
        before, _ = split_at(lines[first], self.call.col_offset)
        _, after = split_at(lines[last - 1], cast("int", self.call.end_col_offset))
        new = [before + self.text.text + after]
        if "\n" not in self.text.text and len(new[0].rstrip("\n")) > LINE_WIDTH:
            new = _line_laid_out(self._split_line(lines, before, after))
        return "".join([*lines[:first], *new, *lines[last:]])

    def _split_line(self, lines: list[str], before: str, after: str) -> Bracketed:
        """The line of the call, taken apart where it is split best."""
        call = self.text.split
        if self.display is None or self.display.lineno != self.display.end_lineno:
            return Bracketed(before + call.opening, call.items, call.closing + after)
        line = _whole_line(self.display, lines)
        index = next(
            index
            for index, entry in enumerate(self.display.elts)
            if _span_of(entry) == _span_of(self.call)
        )
        items = (*line.items[:index], call, *line.items[index + 1 :])
        return dataclasses.replace(line, items=items)

    def comments_removed(self, _source: str) -> list[str]:
        return []


def _copied_entry(original_name: str, copied: Slide, module: DeckModule) -> ValueCode:
    """The code of the entry of ``original_name``, changed to make ``copied``."""
    if original_name not in {slide.name for slide in module.unedited_deck.slides}:
        raise MergeError("the original is not in the code")
    call, original = _slide_call(original_name, module)
    changes = {
        field.name: new
        for field in dataclasses.fields(original)
        if (new := cast("object", getattr(copied, field.name)))
        != cast("object", getattr(original, field.name))
    }
    text, imports = _changed_text(call, original, changes, module)
    return ValueCode(text.text, imports)
