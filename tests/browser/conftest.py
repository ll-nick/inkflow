from __future__ import annotations

import atexit
import os
import signal
from collections.abc import Generator
from contextlib import ExitStack

import pytest

from inkflow.chromium import DevToolsConnection, find_chromium, launch_chromium


def pytest_configure() -> None:
    """Treat termination like Ctrl+C, so that pytest unwinds and closes its browsers.

    They run in their own sessions and would outlive it otherwise.
    """
    signal.signal(signal.SIGTERM, signal.default_int_handler)


@pytest.fixture
def browser() -> Generator[DevToolsConnection]:
    executable = find_chromium()
    assert executable is not None, "the browser checks need a Chromium-based browser"
    with ExitStack() as cleanup:
        # An interrupt during another fixture's teardown makes pytest skip this one.
        atexit.register(cleanup.close)
        yield cleanup.enter_context(
            launch_chromium(
                executable, no_sandbox="INKFLOW_TEST_NO_SANDBOX" in os.environ
            )
        )
