from __future__ import annotations

import subprocess
import sys
import time

from inkflow.os_compat import kill_process_tree

# Like a launcher script around `flatpak run`: starts the real program, then waits.
# Both hold the write end of stdout, so it only reaches EOF once both are gone.
_LAUNCHER = """
import subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print("started", flush=True)
child.wait()
"""


def test_kill_process_tree_reaches_what_the_process_launched() -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", _LAUNCHER],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    assert process.stdout is not None
    assert process.stdout.readline() == "started\n"
    started_killing = time.monotonic()
    kill_process_tree(process)
    assert process.stdout.read() == ""
    assert time.monotonic() - started_killing < 30
    process.stdout.close()


def test_kill_process_tree_accepts_an_exited_process() -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", ""], text=True, start_new_session=True
    )
    process.wait()
    kill_process_tree(process)
