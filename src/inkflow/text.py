"""Splitting Python source the way Python and ``ast`` count lines and columns."""

from __future__ import annotations

import io

__all__ = ["split_at", "split_lines"]


def split_lines(text: str) -> list[str]:
    """Lines with their endings as they are, broken at ``\\n`` only.

    ``str.splitlines`` would also break at a form feed or U+2028.
    """
    return io.StringIO(text, newline="\n").readlines()


def split_at(line: str, column: int) -> tuple[str, str]:
    """``line`` around ``column``, a UTF-8 byte offset as ``ast`` reports it."""
    encoded = line.encode()
    return encoded[:column].decode(), encoded[column:].decode()
