"""Merge edits into the code of ``deck.py`` where it is written out.

A deck made by ``Deck(slides=[...])`` has one entry per slide there, except for starred
ones. `DeckDraft.merged` moves or removes the text of an entry, runs the result and
compares the decks. Whatever else uses that list changes too, as it does when the author
edits it. Any other edit stays in ``EDITS``, which works for every deck, so this never
has to handle every way a deck can be written.
"""

from __future__ import annotations

import ast
import dataclasses
import io
import tokenize
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

from inkflow.deck_writer import (
    DeckModule,
    WriteError,
    drop_unused_imports,
    structure,
)
from inkflow.edits import Edit, Move, Remove, edited, skipped, slide_problem
from inkflow.manifest import Deck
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

    def merged(self, edit: Edit) -> DeckDraft:
        """The draft with ``edit`` made in the code, or a `MergeError`."""
        return self._merged(edit, self.pending, (), edit.apply(self.deck))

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
    ) -> DeckDraft:
        # The new place of a slide replaces where older edits put it.
        kept = (
            *(e for e in earlier if e.changed_slide != edit.changed_slide),
            *later,
        )
        try:
            # Python has shown the syntax warnings of deck.py when it was loaded.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                source = self.module.source
                slide_list = _SlideList.holding(edit, self.module)
                changed = drop_unused_imports(slide_list.with_edit(source), source)
                module = self.module.rewritten(changed, kept)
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
        comments = slide_list.comments_removed(source)
        return DeckDraft(module, kept, (*self.removed_comments, *comments))


def _are_equal(deck: Deck, other: Deck) -> bool:
    try:
        return structure(deck) == structure(other)
    except WriteError as exc:
        raise MergeError(f"the changed deck cannot be checked: {exc}") from exc


def _written_out_list(module: DeckModule) -> ast.List:
    """The list in the ``Deck(slides=[...])`` that made the deck."""
    location = source_location(module.unedited_deck)
    if location is not None and location.path == module.path:
        span = (
            location.line,
            location.column,
            location.end_line,
            location.end_column,
        )
        for node in ast.walk(ast.parse(module.source)):
            if isinstance(node, ast.Call) and span == (
                node.lineno,
                node.col_offset,
                node.end_lineno,
                node.end_col_offset,
            ):
                for keyword in node.keywords:
                    if keyword.arg == "slides" and isinstance(keyword.value, ast.List):
                        return keyword.value
    raise MergeError("the deck is not made by a `Deck(slides=[...])` in deck.py")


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

    @classmethod
    def holding(cls, edit: Edit, module: DeckModule) -> _SlideList:
        """The list that ``edit`` changes."""
        if type(edit) not in (Move, Remove):
            raise MergeError(f"edits.{type(edit).__name__} is never merged")
        deck = module.unedited_deck
        problem = slide_problem(edit, deck)
        if problem is not None:
            raise MergeError(problem.message)
        display = _written_out_list(module)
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
        line = lines[number]
        before, _ = split_at(line, self.display.col_offset)
        _, after = split_at(line, cast("int", self.display.end_col_offset))
        entries = [
            line.encode()[e.col_offset : e.end_col_offset].decode()
            for e in self.display.elts
        ]
        if before + _one_line(entries) + after != line:
            raise MergeError("its list is not formatted as `ruff format` does")
        if self.target is None and not self._keeps_layout(lines, after):
            raise MergeError("the code around its list would need a new layout")
        changed = before + _one_line(self._rearranged(entries)) + after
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

    def _blocks(self, lines: list[str]) -> list[range]:
        """The lines of each entry, with the comment lines right above it."""
        blocks: list[range] = []
        previous_end = self.display.lineno
        for element in self.display.elts:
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

    def _changed_lines(self, lines: list[str]) -> list[str]:
        blocks = self._blocks(lines)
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
        block = self._blocks(split_lines(source))[self.index]
        return [
            token.string
            for token in tokenize.generate_tokens(io.StringIO(source).readline)
            if token.type == tokenize.COMMENT and token.start[0] - 1 in block
        ]


def _one_line(entries: Sequence[str]) -> str:
    return "[" + ", ".join(entries) + "]"
