# pyright: reportPrivateUsage=none
"""Merges every edit into every deck of the repo, and checks that nothing else in the
code changes."""

from __future__ import annotations

import ast
import copy
import io
import subprocess
import sys
import tokenize
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from inkflow import Slide, animations, edits
from inkflow.deck_merging import DeckDraft, MergeError
from inkflow.deck_writer import DeckModule
from inkflow.edits import Edit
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
    return [slide.name for slide in deck.slides]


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


_NEW_SLIDES = [
    Slide("new", svg="center", title="New"),
    Slide(
        "new",
        svg="content",
        md="# New\n\nA slide that is too long for one line.",
        animations=[animations.FadeIn("zone-title"), animations.FadeOut("zone-title")],
    ),
]


def _every_addition(names: list[str]) -> Iterator[tuple[Edit, list[str]]]:
    """New slides at every place, and the names the deck should have then."""
    for slide in _NEW_SLIDES:
        yield edits.Add(slide), [*names, "new"]
        for place, name in enumerate(names):
            if names.count(name) == 1:
                before = [*names[:place], "new", *names[place:]]
                after = [*names[: place + 1], "new", *names[place + 1 :]]
                yield edits.Add(slide, before=name), before
                yield edits.Add(slide, after=name), after


def _copied(slide: Slide) -> Slide:
    """A copy with files of its own, as `inkflow slide duplicate` makes it."""
    result = copy.copy(slide)
    result.name = f"{slide.name}-2"
    for field in ("svg", "md", "notes"):
        file = cast("object", getattr(slide, field))
        if isinstance(file, Path):
            setattr(result, field, file.with_name(f"{result.name}{file.suffix}"))
    return result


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


def _assert_no_damage(path: Path, tmp_path: Path) -> dict[str, str]:
    """Merge every edit of the deck at ``path`` on its own and check what it did to
    the code. Returns the edits that did not merge, with the reason."""
    module = DeckModule.load(path)
    comments, code_lines = _comments(module.source), _code_lines(module.source)
    refused: dict[str, str] = {}
    merged: list[str] = []
    names = _names(module.deck)
    for edit, expected in [*_every_edit(names), *_every_addition(names)]:
        try:
            draft = DeckDraft(module, module.edits).merged(edit)
        except MergeError as exc:
            refused[repr(edit)] = str(exc)
            continue
        source = draft.module.source
        merged.append(source)
        assert _names(draft.module.deck) == expected, edit
        assert draft.module.edits == ()
        assert _comments(source) + Counter(draft.removed_comments) == comments, edit
        if isinstance(edit, edits.Move):
            assert _code_lines(source) == code_lines, edit
        elif isinstance(edit, edits.Add):
            assert _code_lines(source) > code_lines, edit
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
        repr(edit)
        for edit, _ in [*_every_edit(names), *_every_addition(names)]
        if not staying.isdisjoint(edit.slides_needed)
        and (len(names) > 1 or isinstance(edit, edits.Remove))
    }
    reasons = {edit: reason for edit, reason in refused.items() if edit not in expected}
    assert not reasons, "add slides that have no entry of their own to _STAY"
    assert refused.keys() == expected


# How many slides of a deck are not written as `Slide(...)` that can be repeated.
_WRITTEN_OUT = {"deck_edits": 2, "edit_button": 1, "overlays": 5, "video": 10}


@pytest.mark.parametrize("name", _DECKS)
def test_a_copy_of_every_slide(name: str, tmp_path: Path) -> None:
    module = DeckModule.load(_DECKS[name])
    comments, code_lines = _comments(module.source), _code_lines(module.source)
    names = _names(module.deck)
    merged: list[str] = []
    written_out = 0
    for slide in module.deck.slides:
        original = slide.name
        if original in _STAY.get(name, set()) or names.count(original) > 1:
            continue
        edit = edits.Add(_copied(slide), after=original)
        draft = DeckDraft(module, module.edits).merged(edit, copy_of=original)
        merged.append(draft.module.source)
        written_out += draft.copy_problem is not None
        assert draft.module.edits == ()
        assert _comments(draft.module.source) >= comments
        assert _code_lines(draft.module.source) > code_lines
    assert written_out == _WRITTEN_OUT.get(name, 0)
    _assert_ruff_clean(merged, tmp_path / "merged")


def test_the_starter_deck(tmp_path: Path) -> None:
    path = tmp_path / "deck.py"
    _ = path.write_text(_DECK_PY, encoding="utf-8")

    assert _assert_no_damage(path, tmp_path) == {}
