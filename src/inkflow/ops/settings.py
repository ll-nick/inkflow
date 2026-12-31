"""Settings of a slide or the deck as a request gives them, and the values they mean."""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Iterable, Mapping, Sequence
from enum import Enum, StrEnum
from pathlib import Path
from typing import cast

from inkflow import transitions
from inkflow.deck_writer import DeckModule, default_of
from inkflow.enums import Easing
from inkflow.layout import resolve_reference
from inkflow.manifest import Deck, Slide
from inkflow.ops.changeset import ChangeSet, OpError
from inkflow.ops.registry import OpContext
from inkflow.outline import JsonValue, ValueOutline
from inkflow.parameters import (
    coerce_value,
    read_parameters,
    strip_optional,
)
from inkflow.references import Layout, Overlay, from_attribute
from inkflow.transitions import Transition

__all__ = [
    "changed_settings",
    "checked_overlays",
    "listed_settings",
    "make_transition",
    "parse_reference",
    "with_preview_hint",
]


def changed_settings(
    given: Mapping[str, object], reset: Sequence[StrEnum], owner: type[Slide | Deck]
) -> dict[str, object]:
    """The new value of every setting that is given, or reset to the default of
    ``owner``. A setting that is None in ``given`` is not given."""
    settings = {name: value for name, value in given.items() if value is not None}
    fields = {field.name: field for field in dataclasses.fields(owner)}
    for name in dict.fromkeys(map(str, reset)):
        if name in settings:
            raise OpError(f"{_shown(name)} is both given and reset")
        settings[name] = default_of(cast("dataclasses.Field[object]", fields[name]))
    if not settings:
        raise OpError("nothing to change, name at least one setting")
    for name, value in settings.items():
        if value in ("", Path()):
            raise OpError(f"{_shown(name)} is empty. To restore the default, reset it")
    if isinstance(size := settings.get("font_size"), int) and size <= 0:
        raise OpError("the font size has to be above 0")
    return settings


def listed_settings(settings: Iterable[str]) -> str:
    return ", ".join(map(_shown, settings))


def _shown(name: str) -> str:
    return name.replace("_", " ")


def with_preview_hint(changes: ChangeSet, settings: Mapping[str, object]) -> ChangeSet:
    """``changes`` with a note if the previews in the SVG files show the old look."""
    if not changes.changed or settings.keys().isdisjoint(("overlays", "mode")):
        return changes
    hint = ". `inkflow svg sync` updates the previews in the SVG files"
    return dataclasses.replace(changes, summary=changes.summary + hint)


def parse_reference(text: str, reference: type[Layout | Overlay]) -> Path | str:
    """A path if there is a slash in ``text``, otherwise a name."""
    # Shells on Windows complete paths with backslashes.
    text = text.replace("\\", "/")
    if text.endswith("/"):
        raise OpError(f"{text} is a folder, not an SVG")
    try:
        return from_attribute(text, reference).src
    except ValueError as exc:
        raise OpError(str(exc)) from exc


def checked_overlays(
    references: Sequence[str], project_dir: Path, context: OpContext
) -> list[Path | str]:
    """The overlays that ``references`` name. All of them have to exist."""
    parsed = [parse_reference(reference, Overlay) for reference in references]
    for source in parsed:
        try:
            _ = resolve_reference(
                Overlay(source), project_dir, project_dir, context.theme
            )
        except ValueError as exc:
            raise OpError(str(exc)) from exc
    return parsed


def make_transition(value: ValueOutline, module: DeckModule) -> Transition:
    """The transition that ``value`` describes, with every field checked."""
    types = _transition_types(module)
    transition_type = types.get(value.type)
    if transition_type is None:
        raise OpError(
            f"there is no transition {value.type!r}, only {', '.join(sorted(types))}"
        )
    read = read_parameters(transition_type, value.fields, _checked_value)
    if read.problems:
        raise OpError("; ".join(read.problems))
    try:
        return transition_type(**read.values)  # pyright: ignore[reportArgumentType]
    except (TypeError, ValueError) as exc:
        raise OpError(f"{value.type}: {exc}") from exc


def _transition_types(module: DeckModule) -> dict[str, type[Transition]]:
    """The built-in transitions, and those that ``deck.py`` defines or imports."""
    names: dict[str, object] = {**vars(transitions), **vars(module.module)}
    return {
        value.__name__: value
        for value in names.values()
        if isinstance(value, type)
        and issubclass(value, Transition)
        and value is not Transition
    }


def _checked_value(annotation: object, given: JsonValue) -> object:
    """Like `coerce_value`, but nothing passes that was not checked. The command line
    gives every value as text, other callers can give a number, a bool or None."""
    expected = strip_optional(annotation)
    if given is None and expected is not annotation:
        return None
    if not isinstance(expected, type) or not issubclass(
        expected, (Enum, str, float, int)
    ):
        raise ValueError("can only be set in deck.py")
    if not isinstance(given, str):
        is_number = isinstance(given, (int, float)) and not isinstance(given, bool)
        takes_number = issubclass(expected, (int, float)) and expected is not bool
        fits = takes_number if is_number else expected is type(given)
        if not fits:
            raise ValueError(f"cannot be {given!r}")
    value = coerce_value(expected, str(given))
    return _easing(value) if isinstance(value, Easing) else value


def _easing(value: Easing) -> Easing:
    """A preset or a curve, or a `ValueError`."""
    if value in _EASINGS:
        return value
    function, _, rest = value.partition("(")
    try:
        if function != "cubic-bezier" or not rest.endswith(")"):
            raise ValueError("neither a preset nor a curve")
        x1, y1, x2, y2 = map(_number, rest[:-1].split(","))
    except ValueError as exc:
        presets = ", ".join(sorted(_EASINGS))
        raise ValueError(
            f"cannot be {str(value)!r}, only {presets} or cubic-bezier(x1,y1,x2,y2)"
        ) from exc
    return Easing.cubic_bezier(x1, y1, x2, y2)


def _number(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"{text!r} is not a finite number")
    # As an author writes it: 1, not 1.0.
    return int(number) if number.is_integer() else number


_EASINGS = {
    str(value)
    for value in cast("Mapping[str, object]", vars(Easing)).values()
    if isinstance(value, Easing)
}
