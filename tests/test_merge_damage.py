# pyright: reportPrivateUsage=none
"""Merges every edit into every deck of the repo, and checks that nothing else in the
code changes."""

from __future__ import annotations

import ast
import copy
import dataclasses
import io
import subprocess
import sys
import tokenize
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from inkflow import ColorMode, Slide, animations, edits, transitions
from inkflow.deck_merging import DeckDraft, MergeError
from inkflow.deck_writer import DeckModule
from inkflow.edits import Edit
from inkflow.init import _DECK_PY
from inkflow.manifest import Deck
from inkflow.provenance import source_location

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


def _assert_names_are_imported(sources: list[str], directory: Path) -> None:
    directory.mkdir()
    for number, source in enumerate(sources):
        _ = (directory / f"deck_{number}.py").write_text(source, encoding="utf-8")
    # An import that is no longer used may stay.
    rules = ["--select", "F", "--ignore", "F401"]
    command = ["ruff", "check", *rules, "--isolated", str(directory)]
    result = subprocess.run(
        [sys.executable, "-m", *command], capture_output=True, text=True, check=False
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
    _assert_names_are_imported(merged, tmp_path / "merged")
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
}
"""The slides per deck that come from a starred entry or lie between two of them."""


@pytest.mark.parametrize("name", _DECKS)
def test_every_edit_of_every_deck(name: str, tmp_path: Path) -> None:
    refused = _assert_no_damage(_DECKS[name], tmp_path)

    staying = _STAY.get(name, set())
    names = _names(DeckModule.load(_DECKS[name]).deck)
    expected = {
        repr(edit)
        for edit, _ in [*_every_edit(names), *_every_addition(names)]
        if not staying.isdisjoint(edit.slides_needed)
    }
    reasons = {edit: reason for edit, reason in refused.items() if edit not in expected}
    assert not reasons, "add slides that have no entry of their own to _STAY"
    assert refused.keys() == expected


# How many slides of a deck are not written as `Slide(...)` that can be repeated.
_WRITTEN_OUT = {"deck_edits": 2, "overlays": 5, "video": 10}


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
    _assert_names_are_imported(merged, tmp_path / "merged")


def test_the_starter_deck(tmp_path: Path) -> None:
    path = tmp_path / "deck.py"
    _ = path.write_text(_DECK_PY, encoding="utf-8")

    assert _assert_no_damage(path, tmp_path) == {}


_NEW_SETTINGS: dict[str, object] = {
    "svg": Path("figures/new.svg"),
    "md": Path("new.md"),
    "notes": Path("new.md"),
    "title": "A new 'title' with \"quotes\"",
    "transition": transitions.Push(duration=0.8),
    "overlays": ["footer", Path("chrome/logo.svg")],
    "visible": False,
    "mode": ColorMode.LIGHT,
    "font_size": 17,
    "embed_fonts": False,
}


def _defaults(owner: Slide | Deck) -> dict[str, object]:
    return {
        name: getattr(owner, name) for name in _NEW_SETTINGS if hasattr(owner, name)
    }


def _every_change(deck: Deck) -> Iterator[tuple[edits.Change, str]]:
    """Every setting of every slide and the deck, with a new value and the default."""
    slide_defaults = _defaults(Slide("x"))
    deck_defaults = _defaults(Deck())
    for name, default in deck_defaults.items():
        for value in (_NEW_SETTINGS[name], default):
            yield edits.ChangeDeck(**{name: value}), name  # pyright: ignore[reportArgumentType]
    names = _names(deck)
    for slide in names:
        for name, default in slide_defaults.items():
            for value in (_NEW_SETTINGS[name], default):
                if names.count(slide) == 1:
                    yield edits.ChangeSlide(slide, **{name: value}), name  # pyright: ignore[reportArgumentType]


def _code_beside(module: DeckModule, slide: str | None, setting: str) -> str:
    """The code without its imports and one argument of the call that makes ``slide``,
    or the deck."""
    deck = module.unedited_deck
    made = next((s for s in deck.slides if s.name == slide), deck)
    location = source_location(made)
    assert location is not None
    tree = ast.parse(module.source)
    tree.body = [n for n in tree.body if not isinstance(n, ast.ImportFrom)]
    for call in ast.walk(tree):
        if isinstance(call, ast.Call) and (call.lineno, call.col_offset) == (
            location.line,
            location.column,
        ):
            call.keywords = [word for word in call.keywords if word.arg != setting]
            position = [f.name for f in dataclasses.fields(made)].index(setting)
            del call.args[position : position + 1]
    return ast.dump(tree)


# The settings that the code of a deck computes, with the number of slides.
_COMPUTED = {
    "auto_advance": {"md": 1},
    "step_animations": {"md": 1},
    "theme": {"md": 2},
    "transitions": {"transition": 9},
}

# The settings of a slide, or of the deck, that cannot go without their comment.
_COMMENTED: dict[str, set[tuple[str | None, str]]] = {
    "auto_advance": {(None, "transition")},
    "demo": {(None, "overlays"), ("title", "overlays")},
    "overlays": {(None, "overlays")},
    "step_animations": {(None, "transition")},
}


@pytest.mark.parametrize("name", _DECKS)
def test_every_setting_of_every_slide(name: str, tmp_path: Path) -> None:
    module = DeckModule.load(_DECKS[name])
    comments = _comments(module.source)
    merged: list[str] = []
    computed: set[tuple[str | None, str]] = set()
    commented: set[tuple[str | None, str]] = set()
    without_own_call: set[str | None] = set()
    for edit, setting in _every_change(module.deck):
        slide = edit.changed_slide
        if edit.apply(module.deck) == module.deck:
            continue
        try:
            draft = DeckDraft(module, module.edits).merged(edit)
        except MergeError as exc:
            if "the code computes" in str(exc):
                computed.add((slide, setting))
            elif "a comment is above" in str(exc):
                commented.add((slide, setting))
            else:
                without_own_call.add(slide)
            continue
        merged.append(draft.module.source)
        assert draft.module.edits == ()
        assert _comments(draft.module.source) == comments, edit
        assert _code_beside(draft.module, slide, setting) == (
            _code_beside(module, slide, setting)
        ), edit
    _assert_names_are_imported(merged, tmp_path / "merged")
    assert Counter(setting for _, setting in computed) == _COMPUTED.get(name, {})
    assert commented == _COMMENTED.get(name, set())
    staying = _STAY.get(name, set())
    assert without_own_call >= staying
    assert len(without_own_call - staying) == _WRITTEN_OUT.get(name, 0)


def test_all_settings_at_once_and_back() -> None:
    module = DeckModule.load(_DECKS["camera"])
    for slide in _names(module.deck):
        defaults = _defaults(Slide("x"))
        new = {name: _NEW_SETTINGS[name] for name in defaults}
        draft = DeckDraft(module, module.edits)
        for settings in (new, defaults):
            draft = draft.merged(edits.ChangeSlide(slide, **settings))  # pyright: ignore[reportArgumentType]
        assert draft.pending == ()
        assert _comments(draft.module.source) == _comments(module.source)
