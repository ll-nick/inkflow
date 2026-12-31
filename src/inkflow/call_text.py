"""Change the arguments of a call in the text of ``deck.py``."""

from __future__ import annotations

import ast
import dataclasses
import io
import itertools
import tokenize
import types
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from inkflow.code_layout import Bracketed
from inkflow.enums import Easing
from inkflow.text import split_at, split_lines

__all__ = ["CallText", "MergeError"]


class MergeError(Exception):
    """An edit cannot become part of the code; the message says why."""


@dataclass(frozen=True)
class _Span:
    """A part of the text, in characters."""

    start: int
    end: int


@dataclass(frozen=True)
class CallText:
    """The code of a call. Everything but the changed arguments stays as it is.

    Whether the new code means what it should is up to the caller to check, by running
    it. So this need not know every way to pass an argument.
    """

    text: str
    parameters: tuple[str, ...]
    """The names of the arguments that can be given by position."""
    namespace: Mapping[str, object]
    """What the names in the code stand for."""

    def with_argument(
        self, name: str, code: str, in_front_of: str | None = None
    ) -> CallText:
        """The call with ``code`` as its argument ``name``.

        A new argument goes in front of the keyword argument ``in_front_of``, or to the
        end if there is none.
        """
        old = self._written(name)
        if old is not None:
            return self._replaced(self._plain_span(name, old), code)
        new = f"{name}={code}"
        for keyword in self._call.keywords:
            if in_front_of is not None and keyword.arg == in_front_of:
                return self._inserted_before(self._span(keyword), new)
        return self._appended(new)

    def without_argument(self, name: str, default: str) -> CallText:
        """The call without the argument ``name``, so that its default counts.

        Given by position it becomes ``default``, because others can follow it.
        """
        old = self._written(name)
        if old is None:
            return self
        value = self._plain_span(name, old)
        spans = self._arguments
        index = next(i for i, span in enumerate(spans) if span.end >= value.end)
        span = spans[index]
        if span == value:
            return self._replaced(value, default)
        line_end = self._line_end(span.end)
        indent = self._indent(span)
        above = self.text[: self._line_start(span.start)].rstrip().rpartition("\n")[2]
        if indent is not None and above.startswith(f"{indent}#"):
            raise MergeError(f"a comment is above {name}")
        if indent is not None and self.text[span.end : line_end] == ",":
            return self._replaced(_Span(self._line_start(span.start), line_end + 1), "")
        self._check_no_comment_beside(span)
        if index:
            return self._replaced(_Span(spans[index - 1].end, span.end), "")
        end = spans[1].start if len(spans) > 1 else span.end
        return self._replaced(_Span(span.start, end), "")

    @property
    def split(self) -> Bracketed:
        """The call with its arguments apart, to be laid out anew."""
        spans = self._arguments
        items = tuple(self.text[span.start : span.end] for span in spans)
        opening = self.text[: spans[0].start] if spans else self.text[:-1]
        return Bracketed(opening, items, ")")

    # ── Reading ──

    @property
    def _call(self) -> ast.Call:
        return cast("ast.Call", ast.parse(self.text, mode="eval").body)

    @property
    def _arguments(self) -> list[_Span]:
        call = self._call
        spans = [self._span(node) for node in (*call.args, *call.keywords)]
        return sorted(spans, key=lambda span: span.start)

    def _written(self, name: str) -> ast.expr | None:
        """The code that gives the argument ``name``."""
        arguments = dict(zip(self.parameters, self._call.args, strict=False))
        arguments |= {word.arg: word.value for word in self._call.keywords if word.arg}
        return arguments.get(name)

    def _plain_span(self, name: str, node: ast.expr) -> _Span:
        """Where ``node`` is. Refuses code that computes its value or uses a constant,
        which means more than the value it has now."""
        if not self._is_plain(node):
            raise MergeError(f"the code computes {name} or takes it from elsewhere")
        return self._span(node)

    def _is_plain(self, node: ast.expr) -> bool:
        match node:
            case ast.Constant() | ast.UnaryOp(operand=ast.Constant()):
                return True
            case ast.List(elts=items) | ast.Tuple(elts=items):
                return all(map(self._is_plain, items))
            case ast.BinOp(left=left, right=right):
                return self._is_plain(left) and self._is_plain(right)
            case ast.Attribute(value=owner):
                # A member of an enum or a preset, unlike a constant in a class.
                cls = self._meaning(owner)
                return isinstance(cls, type) and isinstance(self._meaning(node), cls)
            case ast.Call(func=function, args=args, keywords=keywords):
                is_preset = isinstance(function, ast.Attribute) and (
                    self._meaning(function.value) is Easing
                )
                return (
                    (is_preset or isinstance(self._meaning(function), type))
                    and all(map(self._is_plain, args))
                    and all(
                        word.arg and self._is_plain(word.value) for word in keywords
                    )
                )
            case _:
                return False

    def _meaning(self, node: ast.expr) -> object:
        """What a dotted name stands for, or None."""
        if isinstance(node, ast.Name):
            return self.namespace.get(node.id)
        if isinstance(node, ast.Attribute):
            owner = self._meaning(node.value)
            if isinstance(owner, (type, types.ModuleType)):
                return cast("object", getattr(owner, node.attr, None))
        return None

    def _span(self, node: ast.expr | ast.keyword) -> _Span:
        end_line, end_column = node.end_lineno, node.end_col_offset
        return _Span(
            self._index(node.lineno, node.col_offset),
            self._index(cast("int", end_line), cast("int", end_column)),
        )

    def _index(self, line: int, column: int) -> int:
        lines = split_lines(self.text)
        before, _ = split_at(lines[line - 1], column)
        return sum(map(len, lines[: line - 1])) + len(before)

    def _line_start(self, index: int) -> int:
        return self.text.rfind("\n", 0, index) + 1

    def _line_end(self, index: int) -> int:
        end = self.text.find("\n", index)
        return end if end >= 0 else len(self.text)

    def _indent(self, span: _Span) -> str | None:
        """The indentation of an argument that starts a line, else None."""
        start = self._line_start(span.start)
        before = self.text[start : span.start]
        return before if start and not before.strip() else None

    def _has_comment(self, span: _Span) -> bool:
        lines = split_lines(self.text)
        starts = [0, *itertools.accumulate(map(len, lines))]
        return any(
            token.type == tokenize.COMMENT
            and span.start <= starts[token.start[0] - 1] + token.start[1] < span.end
            for token in tokenize.generate_tokens(io.StringIO(self.text).readline)
        )

    def _check_no_comment_beside(self, span: _Span) -> None:
        """Refuse a comment that would end up beside another argument."""
        rest = self.text[span.end : self._line_end(span.end)]
        if rest.lstrip(" ,").startswith("#"):
            raise MergeError("a comment is beside the argument")

    # ── Writing ──

    def _replaced(self, span: _Span, new: str) -> CallText:
        if "#" in self.text[span.start : span.end] and self._has_comment(span):
            raise MergeError("a comment is in the way")
        text = self.text[: span.start] + new + self.text[span.end :]
        return dataclasses.replace(self, text=text)

    def _inserted(self, index: int, new: str) -> CallText:
        return self._replaced(_Span(index, index), new)

    def _inserted_before(self, span: _Span, new: str) -> CallText:
        indent = self._indent(span)
        if indent is None:
            return self._inserted(span.start, f"{new}, ")
        start = self._line_start(span.start)
        # The comment lines right above an argument belong to it.
        while self.text.startswith(f"{indent}#", above := self._line_start(start - 1)):
            start = above
        return self._inserted(start, f"{indent}{new},\n")

    def _appended(self, new: str) -> CallText:
        spans = self._arguments
        if not spans:
            return self._inserted(len(self.text) - 1, new)
        last = spans[-1]
        indent = self._indent(last)
        line_end = self._line_end(last.end)
        code, _, _ = self.text[last.end : line_end].partition("#")
        if indent is not None and code.strip() == ",":
            return self._inserted(line_end + 1, f"{indent}{new},\n")
        self._check_no_comment_beside(last)
        separator = " " if indent is None else f"\n{indent}"
        return self._inserted(last.end, f",{separator}{new}")
