from __future__ import annotations

import importlib.resources
from dataclasses import dataclass
from pathlib import Path

from inkflow.manifest import Content, Deck
from inkflow.themes import Builtin, Theme


@dataclass(frozen=True)
class LoadedText:
    """Text plus the file it was written in, or ``None`` when it was
    written in ``deck.py`` itself.

    The path is what lets a relative asset reference inside the text resolve
    against its own file, so it must not be dropped on the way back.
    """

    text: str
    path: Path | None


def _contract_css() -> str:
    """inkflow's always-loaded runtime stylesheet (structural rules + neutral token
    floor + markdown element rules). Not a theme; loads before any theme layer."""
    return (
        importlib.resources.files("inkflow")
        .joinpath("contract.css")
        .read_text(encoding="utf-8")
    )


def _deck_theme(deck: Deck | None) -> Theme:
    return deck.theme if deck is not None else Builtin()


def _project_file(filename: str, project_dir: Path | None) -> str:
    if project_dir is not None:
        f = project_dir / filename
        if f.is_file():
            return f.read_text(encoding="utf-8")
    return ""


def load_deck_styles(deck: Deck | None, project_dir: Path | None) -> str:
    """Return concatenated CSS: contract → tokens → built-in → theme → project."""
    theme = _deck_theme(deck)
    builtin = Builtin()
    # The built-in layouts are the fallback set for every theme, so their styling
    # loads regardless of which theme is active. It reads the active theme's tokens,
    # and the theme's own styles come after it and win. Skipped when the active theme
    # *is* the built-in, which would otherwise emit the same file twice.
    active_styles = (
        "" if theme.styles_path == builtin.styles_path else theme.styles_css()
    )
    parts = [
        _contract_css(),
        theme.render_tokens_css(),
        builtin.styles_css(),
        active_styles,
        _project_file("styles.css", project_dir),
    ]
    return "\n".join(p for p in parts if p)


def load_deck_scripts(deck: Deck | None, project_dir: Path | None) -> str:
    """Return concatenated JS: theme scripts → project."""
    theme = _deck_theme(deck)
    parts = [theme.scripts_js(), _project_file("scripts.js", project_dir)]
    return "\n".join(p for p in parts if p)


# ── Content field loaders ─────────────────────────────────────────────────────


def load_style(field: str, css: Content, project_dir: Path) -> str:
    """The CSS in ``css``, which is the value of ``field`` in ``deck.py``.

    Raises `ValueError` if it names a file that cannot be read.
    """
    if not isinstance(css, Path):
        return css or ""
    path = project_dir / css
    if not path.is_file():
        raise ValueError(f"{field} file not found: {css.as_posix()}")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"cannot read {field} file {css.as_posix()}: {exc}") from exc
