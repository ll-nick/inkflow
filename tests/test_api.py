"""The HTTP API, over a real connection to the server's HTTP handler."""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import json
import logging
import re
import secrets
import socket
from collections.abc import AsyncGenerator, Mapping
from dataclasses import MISSING, dataclass, fields
from pathlib import Path
from typing import cast

import pytest
from click.testing import CliRunner

from inkflow import Direction, server, transitions
from inkflow.api import OpsApi, read_fields
from inkflow.cli import main
from inkflow.deck_writer import DeckModule
from inkflow.http_messages import Request
from inkflow.logging import Levels
from inkflow.manifest import Deck
from inkflow.ops import ChangeSet, ConflictError, OpError, registered_ops
from inkflow.server import make_http_handler

_TOKEN = "s3cret"
_BEARER = {"Authorization": f"Bearer {_TOKEN}"}
_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"/>\n'
_DECK = """\
from inkflow import Deck, Slide


def main() -> Deck:
    return Deck(slides=[Slide("a"), Slide("b")])
"""


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str]
    body: bytes

    @property
    def document(self) -> dict[str, object]:
        return cast("dict[str, object]", json.loads(self.body))

    @property
    def error(self) -> str:
        assert self.document["api"] == "v0"
        return cast("str", self.document["error"])


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Another folder than the project, as paths must not depend on it.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    project_dir = tmp_path / "project"
    (project_dir / "slides").mkdir(parents=True)
    for name in ("a", "b"):
        (project_dir / f"slides/{name}.svg").write_text(_SVG, encoding="utf-8")
    (project_dir / "deck.py").write_text(_DECK, encoding="utf-8")
    return project_dir


def _send(
    project: Path,
    path: str,
    body: bytes | None = None,
    headers: Mapping[str, str] = _BEARER,
    method: str = "POST",
    *,
    is_enabled: bool = True,
) -> Answer:
    async def exchange() -> Answer:
        api = OpsApi(project / "deck.py", _TOKEN, asyncio.Lock())
        handler = make_http_handler(7778, project, api=api if is_enabled else None)
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = cast("int", server.sockets[0].getsockname()[1])

        def ask() -> Answer:
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            connection.request(method, path, body, dict(headers))
            response = connection.getresponse()
            answer = Answer(response.status, dict(response.headers), response.read())
            connection.close()
            return answer

        async with server:
            return await asyncio.to_thread(ask)

    return asyncio.run(exchange())


def _run(project: Path, op: str, **request: object) -> Answer:
    return _send(project, f"/api/v0/{op}", json.dumps(request).encode())


def _deck(project: Path) -> Deck:
    return DeckModule.load(project / "deck.py").deck


class TestOps:
    def test_a_write(self, project: Path) -> None:
        push = {"type": "Push", "fields": {"duration": 0.8, "direction": "right"}}
        answer = _run(project, "slide.set", slide="a", title="Hé", transition=push)

        assert (answer.status, answer.headers["Content-Type"]) == (
            200,
            "application/json",
        )
        assert answer.document["op"] == "slide.set"
        assert answer.document["applied"] is True
        slide = _deck(project).slides[0]
        assert slide.title == "Hé"
        assert slide.transition == transitions.Push(0.8, Direction.RIGHT)

    def test_a_read_without_a_body(self, project: Path) -> None:
        answer = _send(project, "/api/v0/deck.show")

        assert answer.status == 200
        assert (answer.document["api"], answer.document["op"]) == ("v0", "deck.show")
        slides = cast("list[dict[str, object]]", answer.document["slides"])
        assert [slide["name"] for slide in slides] == ["a", "b"]

    def test_paths_start_at_the_project(self, project: Path) -> None:
        answer = _run(project, "svg.new", file="slides/new.svg")

        assert answer.status == 200
        assert (project / "slides/new.svg").is_file()

    def test_a_refusal_changes_nothing(self, project: Path) -> None:
        answer = _run(project, "slide.set", slide="nope", title="x")

        assert (answer.status, "nope" in answer.error) == (400, True)
        assert (project / "deck.py").read_text(encoding="utf-8") == _DECK

    @pytest.mark.parametrize(
        "code", ["raise SystemExit(1)", "1 / 0", "def main(:"], ids=str
    )
    def test_a_deck_that_does_not_run(self, code: str, project: Path) -> None:
        (project / "deck.py").write_text(code, encoding="utf-8")
        answer = _send(project, "/api/v0/deck.show")
        assert (answer.status, "deck.py does not run" in answer.error) == (400, True)

    def test_a_file_that_cannot_be_written(self, project: Path) -> None:
        answer = _run(project, "svg.new", file="deck.py/x.svg")
        assert (answer.status, bool(answer.error)) == (400, True)

    def test_an_unexpected_error(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail(_changes: ChangeSet) -> None:
            raise RuntimeError("oh no")

        monkeypatch.setattr(ChangeSet, "apply", fail)
        answer = _run(project, "slide.remove", slides=["a"])
        assert (answer.status, "oh no" in answer.error) == (500, True)
        assert answer.headers["Access-Control-Allow-Origin"] == "*"

    def test_each_op_sees_the_deck_as_it_is(self, project: Path) -> None:
        async def run() -> None:
            api = OpsApi(project / "deck.py", _TOKEN, asyncio.Lock())
            for slide in ("a", "b"):
                body = json.dumps({"slides": [slide]}).encode()
                headers = {"authorization": f"Bearer {_TOKEN}"}
                request = Request("POST", "/api/v0/slide.remove", headers, body)
                assert (await api.respond(request)).status == 200

        asyncio.run(run())
        assert _deck(project).slides == []

    def test_a_file_that_changed_meanwhile(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def conflict(_changes: ChangeSet) -> None:
            raise ConflictError([project / "deck.py"])

        monkeypatch.setattr(ChangeSet, "apply", conflict)
        assert _run(project, "slide.remove", slides=["a"]).status == 409

    def test_an_op_waits_for_the_lock(self, project: Path) -> None:
        async def run() -> None:
            api = OpsApi(project / "deck.py", _TOKEN, asyncio.Lock())
            handler = make_http_handler(7778, project, api=api)
            server = await asyncio.start_server(handler, "127.0.0.1", 0)
            port = cast("int", server.sockets[0].getsockname()[1])
            async with server:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                async with api.lock:
                    writer.write(
                        b"POST /api/v0/deck.show HTTP/1.1\r\n"
                        + f"Authorization: Bearer {_TOKEN}\r\n\r\n".encode()
                    )
                    answer = asyncio.create_task(reader.read())
                    done, _ = await asyncio.wait({answer}, timeout=0.2)
                    assert not done
                assert (await answer).startswith(b"HTTP/1.1 200")
                writer.close()

        asyncio.run(run())


class TestProtection:
    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"Authorization": ""},
            {"Authorization": "Bearer"},
            {"Authorization": "Bearer wrong"},
            {"Authorization": f"Bearer {_TOKEN}x"},
            {"Authorization": f"Basic {_TOKEN}"},
            {"Authorization": _TOKEN},
        ],
    )
    @pytest.mark.parametrize("op", ["deck.show", "slide.remove", "nope"])
    def test_nothing_without_the_token(
        self, op: str, headers: dict[str, str], project: Path
    ) -> None:
        answer = _send(project, f"/api/v0/{op}", b'{"slides": ["a"]}', headers)
        assert answer.status == 401
        assert answer.headers["WWW-Authenticate"] == "Bearer"
        assert (project / "deck.py").read_text(encoding="utf-8") == _DECK

    def test_it_is_off_by_default(self, project: Path) -> None:
        answer = _send(project, "/api/v0/deck.show", is_enabled=False)
        assert (answer.status, "--allow-edits" in answer.error) == (404, True)

    def test_the_token_is_not_in_the_page(self, project: Path) -> None:
        page = _send(project, "/", method="GET", headers={})
        assert page.status == 200
        assert _TOKEN.encode() not in page.body
        assert _TOKEN not in repr(OpsApi(project, _TOKEN, asyncio.Lock()))

    def test_a_page_of_another_origin_may_ask(self, project: Path) -> None:
        preflight = _send(project, "/api/v0/deck.show", headers={}, method="OPTIONS")
        assert preflight.status == 204
        allowed = preflight.headers["Access-Control-Allow-Headers"]
        assert allowed == "Authorization, Content-Type"
        assert preflight.headers["Access-Control-Allow-Origin"] == "*"
        # It has to be able to read errors too.
        for headers in (_BEARER, {}):
            answer = _send(project, "/api/v0/deck.show", headers=headers)
            assert answer.headers["Access-Control-Allow-Origin"] == "*"

    @pytest.mark.parametrize(
        "file", ["../project-old/x.svg", "{outside}", "slides/link/x.svg"]
    )
    def test_files_outside_the_project(self, file: str, project: Path) -> None:
        # Its name starts like that of the project, which is not enough.
        outside = project.parent / f"{project.name}-old"
        outside.mkdir()
        try:
            (project / "slides/link").symlink_to(outside)
        except OSError:
            pytest.skip("symlinks are not allowed here")
        file = file.format(outside=(outside / "x.svg").as_posix())

        answer = _run(project, "svg.new", file=file)

        assert (answer.status, "outside the project" in answer.error) == (400, True)
        assert not (outside / "x.svg").exists()

    def test_a_list_of_files_outside_the_project(self, project: Path) -> None:
        outside = project.parent / "x.svg"
        inkscape = "http://www.inkscape.org/namespaces/inkscape"
        dirty = _SVG.replace("viewBox", f'xmlns:i="{inkscape}" i:a="" viewBox')
        outside.write_text(dirty, encoding="utf-8")

        answer = _run(project, "svg.clean", files=["slides/a.svg", "../x.svg"])

        assert (answer.status, "outside the project" in answer.error) == (400, True)
        assert outside.read_text(encoding="utf-8") == dirty

    def test_a_text_that_links_outside(self, project: Path) -> None:
        (project.parent / "secret").write_text("x", encoding="utf-8")
        try:
            (project / "link.md").symlink_to(project.parent / "secret")
        except OSError:
            pytest.skip("symlinks are not allowed here")
        answer = _run(project, "slide.set", slide="a", md="link.md")
        assert (answer.status, "outside the project" in answer.error) == (400, True)

    def test_the_command_line_may_use_texts_from_outside(self, project: Path) -> None:
        (project.parent / "shared.md").write_text("x", encoding="utf-8")
        args = ["slide", "set", "a", "--md", "../shared.md"]
        result = CliRunner().invoke(main, [*args, "--deck", str(project / "deck.py")])
        assert result.exit_code == 0, result.output

    @pytest.mark.parametrize("field", ["md", "notes"])
    @pytest.mark.parametrize("op", ["slide.add", "slide.set"])
    def test_texts_outside_the_project(
        self, op: str, field: str, project: Path
    ) -> None:
        (project.parent / "project-secret").write_text("x", encoding="utf-8")
        name = {"slide.add": "name", "slide.set": "slide"}[op]
        slide = {"slide.add": "c", "slide.set": "a"}[op]
        (project / "slides/c.svg").write_text(_SVG, encoding="utf-8")

        answer = _run(project, op, **{name: slide, field: "../project-secret"})

        assert (answer.status, "outside the project" in answer.error) == (400, True)
        assert (project / "deck.py").read_text(encoding="utf-8") == _DECK


class TestRequests:
    @pytest.mark.parametrize("path", ["/api/v0/nope", "/api/v1/deck.show", "/api/"])
    def test_wrong_addresses(self, path: str, project: Path) -> None:
        answer = _send(project, path)
        assert (answer.status, bool(answer.error)) == (404, True)

    def test_a_wrong_method(self, project: Path) -> None:
        answer = _send(project, "/api/v0/deck.show", method="GET")
        assert (answer.status, bool(answer.error)) == (405, True)
        assert answer.headers["Allow"] == "POST"

    @pytest.mark.parametrize(
        "body", [b"{", b"[]", b"\xff", b"[" * 100_000, b'{"a": "\\ud83d"}']
    )
    def test_bodies_that_are_no_object(self, body: bytes, project: Path) -> None:
        answer = _send(project, "/api/v0/deck.show", body)
        assert (answer.status, "the body is not" in answer.error) == (400, True)

    @pytest.mark.parametrize(
        ("op", "request_fields", "message"),
        [
            ("slide.set", {}, "'slide' is missing"),
            ("slide.set", {"slide": "a", "nme": 1}, "no field 'nme'. The fields are"),
            ("slide.set", {"slide": 1}, "slide has to be a string"),
            ("slide.set", {"slide": None}, "'slide' is missing"),
            ("slide.remove", {"slides": []}, "at least one slide"),
            ("slide.set", {"slide": "a", "font_size": True}, "has to be an int"),
            ("slide.set", {"slide": "a", "font_size": "9"}, "has to be an int"),
            ("slide.set", {"slide": "a", "visible": 0}, "has to be a bool"),
            ("slide.set", {"slide": "a", "overlays": "x"}, "has to be a list"),
            ("slide.set", {"slide": "a", "overlays": [1]}, "has to be a string"),
            ("slide.set", {"slide": "a", "reset": ["x"]}, "'x', only svg, md"),
            ("slide.set", {"slide": "a", "transition": "Cut"}, "has to look like"),
            ("slide.set", {"slide": "a", "transition": {}}, "has to look like"),
            (
                "slide.set",
                {"slide": "a", "transition": {"type": "Cut", "duration": 1}},
                "has to look like",
            ),
            (
                "slide.set",
                {"slide": "a", "transition": {"type": "Cut", "fields": [1]}},
                "has to look like",
            ),
            ("deck.set", {"mode": "blue"}, "mode cannot be 'blue', only dark, light"),
            ("svg.new", {"file": "a\0"}, "file "),
        ],
    )
    def test_fields_that_do_not_fit(
        self, op: str, request_fields: dict[str, object], message: str, project: Path
    ) -> None:
        answer = _run(project, op, **request_fields)
        assert answer.status == 400
        assert message in answer.error
        assert (project / "deck.py").read_text(encoding="utf-8") == _DECK

    def test_null_means_not_given(self, project: Path) -> None:
        answer = _run(project, "slide.set", slide="a", title="x", md=None, reset=None)
        assert answer.status == 200

    def test_every_op_can_be_requested(self, tmp_path: Path) -> None:
        for op in registered_ops():
            required = [
                item.name for item in fields(op.request_type) if item.default is MISSING
            ]
            for item in fields(op.request_type):
                # A type that cannot be read raises a TypeError instead.
                with contextlib.suppress(OpError):
                    request = {**dict.fromkeys(required, "x"), item.name: "x"}
                    _ = read_fields(op.request_type, request, tmp_path)
                with contextlib.suppress(OpError):
                    request = {**dict.fromkeys(required, "x"), item.name: ["x"]}
                    _ = read_fields(op.request_type, request, tmp_path)


class TestOtherRequests:
    """What the handler answers besides the API."""

    @pytest.mark.parametrize("is_enabled", [True, False])
    @pytest.mark.parametrize("folder", ["api", "img"])
    def test_a_file_of_the_project(
        self, folder: str, is_enabled: bool, project: Path
    ) -> None:
        (project / folder).mkdir()
        (project / folder / "x.svg").write_bytes(_SVG.encode())
        path = f"/{folder}/x.svg"
        answer = _send(project, path, headers={}, method="GET", is_enabled=is_enabled)
        assert (answer.status, answer.body) == (200, _SVG.encode())
        assert answer.headers["Content-Type"] == "image/svg+xml"
        assert answer.headers["Cache-Control"] == "no-store"

    def test_a_request_that_cannot_be_read(self, project: Path) -> None:
        headers = {**_BEARER, "Transfer-Encoding": "chunked"}
        answer = _send(project, "/api/v0/deck.show", headers=headers)
        assert (answer.status, "Content-Length" in answer.error) == (400, True)
        assert answer.headers["Access-Control-Allow-Origin"] == "*"


class TestServe:
    """The API of a server that `serve` started."""

    port: int = 0

    @pytest.fixture(autouse=True)
    def _isolated(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def make_up(_bytes: int) -> str:
            return "made-up"

        # The server keeps its state in the module.
        state = {**server._state}  # pyright: ignore[reportPrivateUsage]
        monkeypatch.setattr(server, "_state", state)
        monkeypatch.setattr(secrets, "token_urlsafe", make_up)
        monkeypatch.delenv("INKFLOW_API_TOKEN", raising=False)

    @contextlib.asynccontextmanager
    async def _serving(
        self, project: Path, *, allow_edits: bool = True
    ) -> AsyncGenerator[None]:
        with socket.socket() as first, socket.socket() as second:
            for free in (first, second):
                free.bind(("127.0.0.1", 0))
            self.port = cast("int", first.getsockname()[1])
            ws_port = cast("int", second.getsockname()[1])
        levels = Levels(logging.INFO, logging.INFO, logging.INFO, None)
        address = ("127.0.0.1", self.port, ws_port, levels)
        serving = asyncio.create_task(
            server.serve(project / "deck.py", *address, allow_edits=allow_edits)
        )
        try:
            yield
        finally:
            _ = serving.cancel()
            _ = await asyncio.gather(serving, return_exceptions=True)

    async def _ask(self, token: str = "made-up") -> int:
        def ask() -> int:
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            headers = {"Authorization": f"Bearer {token}"}
            connection.request("POST", "/api/v0/deck.show", headers=headers)
            return connection.getresponse().status

        for _ in range(100):
            with contextlib.suppress(ConnectionRefusedError):
                return await asyncio.to_thread(ask)
            await asyncio.sleep(0.05)
        raise AssertionError("the server does not start")

    def _status(
        self, project: Path, token: str = "made-up", *, allow_edits: bool = True
    ) -> int:
        async def run() -> int:
            async with self._serving(project, allow_edits=allow_edits):
                return await self._ask(token)

        return asyncio.run(run())

    def test_the_token_is_shown_but_not_logged(
        self,
        project: Path,
        capsys: pytest.CaptureFixture[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monitored = logging.getLogger("inkflow")
        monitored.addHandler(caplog.handler)
        caplog.set_level(logging.DEBUG, "inkflow")
        try:
            assert self._status(project) == 200
        finally:
            monitored.removeHandler(caplog.handler)
        assert "made-up" in capsys.readouterr().out
        assert "made-up" not in caplog.text

    def test_a_chosen_token_is_not_shown(
        self,
        project: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("INKFLOW_API_TOKEN", "0wn")
        assert self._status(project, "0wn") == 200
        output = capsys.readouterr().out
        assert "from INKFLOW_API_TOKEN" in output
        assert "0wn" not in output

    def test_an_empty_token_is_not_used(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("INKFLOW_API_TOKEN", "")
        assert self._status(project, "") == 401
        assert self._status(project, "made-up") == 200

    def test_it_is_off_unless_edits_are_allowed(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert self._status(project, allow_edits=False) == 404
        assert "token" not in capsys.readouterr().out

    @pytest.mark.parametrize("flags", [[], ["--allow-edits"]])
    def test_the_flag_of_the_command(
        self, flags: list[str], project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        received: list[object] = []

        async def serve(*_args: object, allow_edits: bool) -> None:
            received.append(allow_edits)

        monkeypatch.setattr("inkflow.cli.present._serve", serve)
        deck = str(project / "deck.py")
        result = CliRunner().invoke(main, ["serve", "--deck", deck, *flags])
        assert result.exit_code == 0, result.output
        assert received == [bool(flags)]

    def test_ops_and_rebuilds_take_turns(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def run() -> None:
            started, may_finish = asyncio.Event(), asyncio.Event()

            async def rebuild(*_args: object) -> None:
                started.set()
                _ = await may_finish.wait()

            async def op_waits_for_the_rebuild() -> None:
                asking = asyncio.create_task(self._ask())
                done, _ = await asyncio.wait({asking}, timeout=0.3)
                assert not done
                may_finish.set()
                assert await asking == 200

            monkeypatch.setattr(server, "rebuild", rebuild)
            async with self._serving(project):
                _ = await asyncio.wait_for(started.wait(), timeout=10)
                await op_waits_for_the_rebuild()

                may_finish.clear()
                started.clear()
                for number in range(100):
                    # Again and again, because the watcher may not have started yet.
                    (project / "note.txt").write_text(str(number), encoding="utf-8")
                    with contextlib.suppress(TimeoutError):
                        _ = await asyncio.wait_for(started.wait(), timeout=0.1)
                        break
                assert started.is_set()
                await op_waits_for_the_rebuild()

        asyncio.run(run())


def test_the_documentation_lists_every_op_and_field() -> None:
    page = Path(__file__).parents[1] / "docs/reference/http-api.md"
    row = r"^\| `([\w.-]+)` \| (.*?) ?\|$"
    rows = cast(
        "list[tuple[str, str]]",
        re.findall(row, page.read_text(encoding="utf-8"), re.M),
    )
    documented = {name: re.findall(r"(\**)`(\w+)`", cells) for name, cells in rows}
    assert documented == {
        op.name: [
            ("**" if item.default is MISSING else "", item.name)
            for item in fields(op.request_type)
        ]
        for op in registered_ops()
    }
