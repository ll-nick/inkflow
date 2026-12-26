"""Says in which elements and properties two stage snapshots differ."""

from __future__ import annotations

import json
import math
import re
from typing import TypedDict, cast

# Browsers lay out in 1/64 px, which reaches computed lengths as noise.
_STYLE_TOLERANCE_PX = 0.05
# The size a browser measures for text depends slightly on the zoom it is measured at,
# and a camera frame around text inherits that.
_BOX_TOLERANCE_SLIDE_UNITS = 1.0
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:e[-+]?\d+)?")
_MAX_REPORTED = 12


class ElementSnapshot(TypedDict):
    tag: str
    depth: int
    id: str
    text: str
    styles: dict[str, str]
    box: list[float]
    playing: bool


class StageSnapshot(TypedDict):
    pixelsPerSlideUnit: float
    elements: list[ElementSnapshot]


def _numbers(text: str) -> list[float]:
    return [float(match.group()) for match in _NUMBER.finditer(text)]


def _all_close(actual: list[float], expected: list[float], tolerance: float) -> bool:
    return all(
        math.isclose(a, b, abs_tol=tolerance)
        for a, b in zip(actual, expected, strict=True)
    )


def _same_value(actual: str, expected: str) -> bool:
    if actual == expected:
        return True
    if _NUMBER.sub("#", actual) != _NUMBER.sub("#", expected):
        return False
    return _all_close(_numbers(actual), _numbers(expected), _STYLE_TOLERANCE_PX)


def _changed_styles(actual: dict[str, str], expected: dict[str, str]) -> list[str]:
    return [
        f"{name}: {actual.get(name)!r}, expected {expected.get(name)!r}"
        for name in sorted(actual.keys() | expected.keys())
        if name not in actual
        or name not in expected
        or not _same_value(actual[name], expected[name])
    ]


def _element_differences(
    actual: ElementSnapshot, expected: ElementSnapshot, box_tolerance: float
) -> list[str]:
    differences = _changed_styles(actual["styles"], expected["styles"])
    if actual["text"] != expected["text"]:
        differences.append(f"text: {actual['text']!r}, expected {expected['text']!r}")
    if not _all_close(actual["box"], expected["box"], box_tolerance):
        differences.append(f"box: {actual['box']}, expected {expected['box']}")
    if actual["playing"] != expected["playing"]:
        differences.append(
            f"playing: {actual['playing']}, expected {expected['playing']}"
        )
    return differences


def _outline(elements: list[ElementSnapshot]) -> list[tuple[int, str]]:
    return [(element["depth"], element["tag"]) for element in elements]


def describe_differences(actual: str, expected: str) -> list[str]:
    """Readable differences between two snapshots, empty when they show the same."""
    if actual == expected:
        return []
    actual_elements = cast(StageSnapshot, json.loads(actual))["elements"]
    expected_stage = cast(StageSnapshot, json.loads(expected))
    expected_elements = expected_stage["elements"]
    box_tolerance = _BOX_TOLERANCE_SLIDE_UNITS * expected_stage["pixelsPerSlideUnit"]
    if _outline(actual_elements) != _outline(expected_elements):
        return [
            f"the element trees differ ({len(actual_elements)} elements, "
            + f"expected {len(expected_elements)})"
        ]
    differences = [
        f"<{expected_element['tag']} id={expected_element['id']!r}> " + difference
        for actual_element, expected_element in zip(
            actual_elements, expected_elements, strict=True
        )
        for difference in _element_differences(
            actual_element, expected_element, box_tolerance
        )
    ]
    hidden = len(differences) - _MAX_REPORTED
    if hidden > 0:
        return [*differences[:_MAX_REPORTED], f"and {hidden} more"]
    return differences
