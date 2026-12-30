"""Let ``deck.py`` import the modules next to it, as any script can."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

__all__ = ["prepare_imports"]


def prepare_imports(folder: Path) -> None:
    """Let the deck in ``folder`` import what lies there, as it is on disk now."""
    if str(folder) in sys.path:
        # Python would take the bytecode of the last run for current if a file was saved
        # again within a second and kept its size. The first run still writes bytecode,
        # or large packages would load slowly every time.
        sys.dont_write_bytecode = True
    else:
        sys.path.insert(0, str(folder))
    # A server runs the deck again after a change, and its modules can have changed too.
    local_names = {entry.stem for entry in folder.iterdir()} - {"inkflow"}
    for name in list(sys.modules):
        if name.partition(".")[0] in local_names:
            del sys.modules[name]
    # Python would otherwise miss a file created right after it last looked.
    importlib.invalidate_caches()
