"""Settings of a slide or the deck as a request gives them, and the values they mean."""

from __future__ import annotations

import dataclasses
import math
import shlex
from collections.abc import Iterable, Mapping, Sequence
from enum import Enum, StrEnum
from pathlib import Path
from typing import cast, get_type_hints

from inkflow import transitions
from inkflow.deck_writer import DeckModule, default_of
from inkflow.enums import Easing
from inkflow.layout import resolve_reference
from inkflow.manifest import Deck, Slide
from inkflow.ops.changeset import ChangeSet, OpError
from inkflow.ops.registry import OpContext
from inkflow.references import Layout, Overlay, from_attribute
from inkflow.transitions import Transition
from inkflow.zones import coerce_value, strip_optional

__all__ = [
    "changed_settings",
    "listed_settings",
    "parse_overlays",
    "parse_reference",
    "parse_transition",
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


def parse_overlays(
    text: str, project_dir: Path, context: OpContext
) -> list[Path | str]:
    """Overlays separated by spaces. An empty text means none."""
    parsed = [
        parse_reference(word, Overlay) for word in _words(text.replace("\\", "/"))
    ]
    for source in parsed:
        try:
            _ = resolve_reference(
                Overlay(source), project_dir, project_dir, context.theme
            )
        except ValueError as exc:
            raise OpError(str(exc)) from exc
    return parsed


def parse_transition(text: str, module: DeckModule) -> Transition:
    """A transition written like a reveal in Markdown: its type, then ``key=value``."""
    type_name, *parameters = _words(text) or [""]
    types = _transition_types(module)
    transition_type = types.get(type_name)
    if transition_type is None:
        raise OpError(
            f"there is no transition {type_name!r}, only {', '.join(sorted(types))}"
        )
    try:
        hints: dict[str, object] = get_type_hints(transition_type)
    except NameError as exc:
        raise OpError(f"the types of {type_name} cannot be read: {exc}") from exc
    names = [field.name for field in dataclasses.fields(transition_type) if field.init]
    values: dict[str, object] = {}
    for parameter in parameters:
        name, equals, value = parameter.partition("=")
        if not equals:
            raise OpError(f"{parameter!r} is not written as key=value")
        if name not in names:
            raise OpError(f"{type_name} has no {name!r}, only {', '.join(names)}")
        values[name] = _parameter(name, value, hints[name])
    try:
        return transition_type(**values)  # pyright: ignore[reportArgumentType]
    except (TypeError, ValueError) as exc:
        raise OpError(f"{type_name}: {exc}") from exc


def _words(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError as exc:
        raise OpError(f"{text!r} cannot be read: {exc}") from exc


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


def _parameter(name: str, text: str, annotation: object) -> object:
    expected = strip_optional(annotation)
    if not isinstance(expected, type) or not issubclass(
        expected, (Enum, str, float, int)
    ):
        raise OpError(f"{name} can only be set in deck.py")
    try:
        value = coerce_value(expected, text)
        if isinstance(value, Easing):
            return _easing(value)
    except ValueError as exc:
        choices = ""
        if issubclass(expected, Enum):
            values = cast("list[object]", [member.value for member in expected])
            choices = f", only {', '.join(map(str, values))}"
        elif issubclass(expected, Easing):
            choices = (
                f", only {', '.join(sorted(_EASINGS))} or cubic-bezier(x1,y1,x2,y2)"
            )
        raise OpError(f"{name} cannot be {text!r}{choices}") from exc
    return value


def _easing(value: Easing) -> Easing:
    """A preset or a curve, or a `ValueError`."""
    if value in _EASINGS:
        return value
    function, _, rest = value.partition("(")
    if function != "cubic-bezier" or not rest.endswith(")"):
        raise ValueError(f"unknown easing {value!r}")
    x1, y1, x2, y2 = map(_number, rest[:-1].split(","))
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
