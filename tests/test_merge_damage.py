# pyright: reportPrivateUsage=none
"""Merges every edit into every deck of the repo, and checks that nothing else in the
code changes."""

from __future__ import annotations

import ast
import io
import subprocess
import sys
import tokenize
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from inkflow import edits
from inkflow.deck_merging import DeckDraft, MergeError
from inkflow.deck_writer import DeckModule
from inkflow.edits import Edit
from inkflow.ids import slide_name
from inkflow.init import _DECK_PY
from inkflow.manifest import Deck

_REPO = Path(__file__).parents[1]
_DECKS = {
    "demo": _REPO / "demo" / "deck.py",
    "teaser": _REPO / "teaser" / "deck.py",
    "showcase": _REPO / "src" / "inkflow" / "theme" / "showcase" / "deck.py",
    **{path.stem: path for path in sorted((_REPO / "tests" / "decks").glob("*.py"))},
}


def _names(deck: Deck) -> list[str]:
    return [slide_name(slide) for slide in deck.slides]


def _comments(source: str) -> Counter[str]:
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    return Counter(t.string for t in tokens if t.type == tokenize.COMMENT)


def _code_lines(source: str) -> Counter[str]:
    imports = [n for n in ast.parse(source).body if isinstance(n, ast.ImportFrom)]
    imported = {
        number for n in imports for number in range(n.lineno, (n.end_lineno or 0) + 1)
    }
    return Counter(
        line
        for number, line in enumerate(source.split("\n"), 1)
        if line.strip() and number not in imported
    )


def _every_edit(names: list[str]) -> Iterator[tuple[Edit, list[str]]]:
    """Each edit of slides with a unique name, and the names it should leave."""
    unique = [name for name in names if names.count(name) == 1]
    for name in unique:
        others = [other for other in names if other != name]
        yield edits.Remove(name), others
        for other in unique:
            if other == name:
                continue
            place = others.index(other)
            after = [*others[: place + 1], name, *others[place + 1 :]]
            yield edits.Move(name, after=other), after
            if place == 0:
                yield edits.Move(name, before=other), [name, *others]


def _assert_ruff_clean(sources: list[str], directory: Path) -> None:
    directory.mkdir()
    for number, source in enumerate(sources):
        _ = (directory / f"deck_{number}.py").write_text(source, encoding="utf-8")
    for command in (["format", "--diff"], ["check", "--select", "E,F,I"]):
        result = subprocess.run(
            [sys.executable, "-m", "ruff", *command, "--isolated", str(directory)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout[:3000]


def _assert_no_damage(path: Path, tmp_path: Path) -> dict[Edit, str]:
    """Merge every edit of the deck at ``path`` on its own and check what it did to
    the code. Returns the edits that did not merge, with the reason."""
    module = DeckModule.load(path)
    comments, code_lines = _comments(module.source), _code_lines(module.source)
    refused: dict[Edit, str] = {}
    merged: list[str] = []
    for edit, expected in _every_edit(_names(module.deck)):
        try:
            draft = DeckDraft(module, module.edits).merged(edit)
        except MergeError as exc:
            refused[edit] = str(exc)
            continue
        source = draft.module.source
        merged.append(source)
        assert _names(draft.module.deck) == expected, edit
        assert draft.module.edits == ()
        assert _comments(source) + Counter(draft.removed_comments) == comments, edit
        if isinstance(edit, edits.Move):
            assert _code_lines(source) == code_lines, edit
        else:
            assert _code_lines(source) < code_lines, edit
    _assert_ruff_clean(merged, tmp_path / "merged")
    return refused


_STAY = {
    "deck_edits": {
        "merge-before",
        "merge-after",
        "rebase-before",
        "rebase-after",
        "agenda-repair",
        "reflog",
        "revert",
    },
    "morph": {
        f"morph-{name}-{side}"
        for name in ("paths", "stroke", "fallback", "context", "zorder")
        for side in "ab"
    },
    "multi_animation": {"multi"},
}
"""The slides per deck that come from a starred entry or lie between two of them, or
that are the only one."""


@pytest.mark.parametrize("name", _DECKS)
def test_every_edit_of_every_deck(name: str, tmp_path: Path) -> None:
    refused = _assert_no_damage(_DECKS[name], tmp_path)

    staying = _STAY.get(name, set())
    names = _names(DeckModule.load(_DECKS[name]).deck)
    expected = {
        edit
        for edit, _ in _every_edit(names)
        if not staying.isdisjoint(edit.slides_needed)
    }
    reasons = {edit: reason for edit, reason in refused.items() if edit not in expected}
    assert not reasons, "add slides that have no entry of their own to _STAY"
    assert refused.keys() == expected


def test_the_starter_deck(tmp_path: Path) -> None:
    path = tmp_path / "deck.py"
    _ = path.write_text(_DECK_PY, encoding="utf-8")

    assert _assert_no_damage(path, tmp_path) == {}
