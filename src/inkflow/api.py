"""The HTTP API: every registered op as ``POST /api/v0/<op>``, for external editors.

The token is the only protection, against other web pages as well as other machines.
That is why any origin may call: a browser never adds the token by itself.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import Mapping
from dataclasses import MISSING, dataclass, field, fields
from enum import StrEnum
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, cast, get_args, get_origin, get_type_hints

from inkflow.deck_writer import DeckModule
from inkflow.http_messages import Request, Response
from inkflow.logging import logger
from inkflow.ops import ChangeSet, ConflictError, OpContext, OpError, OpResult
from inkflow.ops.registry import RegisteredOp, output_json, registered_ops
from inkflow.outline import API_VERSION, JsonValue, ValueOutline
from inkflow.parameters import strip_optional

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

__all__ = ["API_ROOT", "OpsApi", "api_error", "read_fields"]

API_ROOT = "/api/"
_OPS_ROOT = f"{API_ROOT}{API_VERSION}/"
_ANY_ORIGIN = {"Access-Control-Allow-Origin": "*"}


@dataclass(frozen=True)
class OpsApi:
    """Runs ops on one deck for clients that know the token."""

    deck_path: Path
    token: str = field(repr=False)
    lock: asyncio.Lock
    """Held by whoever runs ``deck.py``, which is not safe to run twice at once."""

    async def respond(self, request: Request) -> Response:
        if request.method == "OPTIONS":
            # A browser asks this before it sends a token to another origin.
            return Response(
                HTTPStatus.NO_CONTENT,
                "text/plain",
                b"",
                {
                    **_ANY_ORIGIN,
                    "Access-Control-Allow-Methods": "POST",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                },
            )
        if not self._is_authorized(request):
            return api_error(
                HTTPStatus.UNAUTHORIZED,
                "the token is missing or wrong",
                {"WWW-Authenticate": "Bearer"},
            )
        ops = {f"{_OPS_ROOT}{op.name}": op for op in registered_ops()}
        op = ops.get(request.path)
        if op is None:
            return api_error(HTTPStatus.NOT_FOUND, f"there is no {request.path}")
        if request.method != "POST":
            return api_error(
                HTTPStatus.METHOD_NOT_ALLOWED, "ops only take POST", {"Allow": "POST"}
            )
        async with self.lock:
            return await asyncio.to_thread(self._run, op, request.body)

    def _is_authorized(self, request: Request) -> bool:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        is_right = secrets.compare_digest(token.encode(), self.token.encode())
        return scheme.lower() == "bearer" and is_right

    def _run(self, op: RegisteredOp, body: bytes) -> Response:
        try:
            return _json(HTTPStatus.OK, self._result(op, body))
        except ConflictError as exc:
            return api_error(HTTPStatus.CONFLICT, str(exc))
        except (OpError, OSError) as exc:
            return api_error(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            logger.exception(f"{op.name} failed")
            return api_error(HTTPStatus.INTERNAL_SERVER_ERROR, repr(exc))

    def _result(self, op: RegisteredOp, body: bytes) -> dict[str, object]:
        project_dir = self.deck_path.parent
        values = read_fields(op.request_type, _read_json(body), project_dir)
        # Loaded for every op, whatever its `DeckUse`: here there always is a deck.
        try:
            module = DeckModule.load(self.deck_path)
        except (Exception, SystemExit) as exc:
            raise OpError(f"{self.deck_path.name} does not run: {exc!r}") from exc
        context = OpContext(
            module.deck, project_dir, module, texts_stay_in_project=True
        )
        output = op.run_with(values, context)
        if not isinstance(output, ChangeSet):
            return output_json(op, output)
        output.apply()
        return OpResult.of(op.name, output, context, applied=True).to_json()


def api_error(
    status: HTTPStatus, message: str, headers: Mapping[str, str] | None = None
) -> Response:
    return _json(status, {"api": API_VERSION, "error": message}, headers)


def _json(
    status: HTTPStatus,
    document: Mapping[str, object],
    headers: Mapping[str, str] | None = None,
) -> Response:
    body = json.dumps(document).encode()
    return Response(
        status, "application/json", body, {**_ANY_ORIGIN, **(headers or {})}
    )


def _read_json(body: bytes) -> dict[str, object]:
    """The JSON object in ``body``. An op without fields needs none."""
    if not body:
        return {}
    try:
        document = cast("object", json.loads(body))
        # Half an emoji is valid JSON, but nobody could open a page with it.
        _ = json.dumps(document, ensure_ascii=False).encode()
    except (ValueError, RecursionError) as exc:
        raise OpError(f"the body is not JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise OpError("the body is not a JSON object")
    return cast("dict[str, object]", document)


def read_fields(
    request_type: type[DataclassInstance],
    document: Mapping[str, object],
    project_dir: Path,
) -> dict[str, object]:
    """The arguments for ``request_type``. A field that is null is not given."""
    hints = cast("dict[str, object]", get_type_hints(request_type))
    unknown = [name for name in document if name not in hints]
    if unknown:
        names = ", ".join(hints) or "none"
        raise OpError(f"there is no field {unknown[0]!r}. The fields are: {names}")
    given = {name: value for name, value in document.items() if value is not None}
    for item in fields(request_type):
        if item.default is MISSING and item.name not in given:
            raise OpError(f"the field {item.name!r} is missing")
    values: dict[str, object] = {}
    for name, value in given.items():
        expected = strip_optional(hints[name])
        try:
            values[name] = _read_value(expected, value, project_dir)
        except ValueError as exc:
            raise OpError(f"{name} {exc}") from exc
    return values


def _read_value(expected: object, value: object, project_dir: Path) -> object:
    """``value`` as the expected type. The message of the `ValueError` continues a
    sentence that starts with the name of the field."""
    if get_origin(expected) is tuple:
        if not isinstance(value, list):
            raise ValueError("has to be a list")
        item = cast("tuple[object, ...]", get_args(expected))[0]
        entries = cast("list[object]", value)
        return tuple(_read_value(item, entry, project_dir) for entry in entries)
    if expected is ValueOutline:
        return _read_outline(value)
    if expected is bool or expected is int:
        if type(value) is not expected:
            raise ValueError(f"has to be {'a bool' if expected is bool else 'an int'}")
        return value
    if not isinstance(value, str):
        raise ValueError("has to be a string")
    if expected is str:
        return value
    if expected is Path:
        return _project_file(value, project_dir)
    if isinstance(expected, type) and issubclass(expected, StrEnum):
        if value not in list(expected):
            raise ValueError(f"cannot be {value!r}, only {', '.join(expected)}")
        return expected(value)
    raise TypeError(f"no JSON mapping for {expected!r}")


def _project_file(text: str, project_dir: Path) -> Path:
    root = project_dir.resolve()
    path = (root / text).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"cannot be {text!r}, which is outside the project")
    return path


def _read_outline(value: object) -> ValueOutline:
    document = cast("dict[str, object]", value) if isinstance(value, dict) else {}
    type_name = document.get("type")
    given = document.get("fields", {})
    if (
        not isinstance(type_name, str)
        or not isinstance(given, dict)
        or not document.keys() <= {"type", "fields"}
    ):
        raise ValueError('has to look like {"type": "Push", "fields": {...}}')
    # The op checks each value against the type of its field.
    return ValueOutline(type_name, cast("dict[str, JsonValue]", given))
