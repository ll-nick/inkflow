"""Feature-test deck for editing ``deck.py`` with commands.

Its slides come from every place a deck builds them in: written out in the list, a
helper that returns one slide, a helper that returns several, and a loop. The first
two can be moved and removed in the code. The others need an entry in ``EDITS``, and
so does a slide between two starred entries.
With ``--diff`` the commands show what they would change without writing it:

    inkflow slide move staging --after push --diff --deck tests/decks/deck_edits.py
"""

from enum import StrEnum

from inkflow import Deck, Image, Inline, Slide, animations, transitions


class Part(StrEnum):
    RECORD = "Record"
    SHARE = "Share"
    REPAIR = "Repair"


def agenda(current: Part) -> Slide:
    """The agenda with the current part in bold."""
    parts = [f"- **{part}**" if part is current else f"- {part}" for part in Part]
    return Slide(
        "content",
        id=f"agenda-{current.lower()}",
        md=Inline("# A Git session\n\n" + "\n".join(parts)),
        transition=transitions.Push(),
    )


def before_and_after(name: str, before: str, after: str) -> list[Slide]:
    return [
        Slide("center", id=f"{name}-before", md=Inline(f"# {before}")),
        Slide("center", id=f"{name}-after", md=Inline(f"# {after}")),
    ]


COMMANDS = {"reflog": "Find a lost commit", "revert": "Undo a public commit"}


def main() -> Deck:
    return Deck(
        slides=[
            Slide("builtin:center", id="welcome", md=Inline("# Git in an hour")),
            # ── Part 1: Record ──
            agenda(Part.RECORD),
            # Staging comes first, because a commit takes what is staged.
            Slide("content", id="staging", md=Inline("# `git add`")),
            Slide(
                "content",
                id="commit",
                md=Inline("# `git commit`"),
                # The title is a zone, so no SVG of its own is needed.
                animations=[animations.FadeIn("zone-title")],
            ),
            # ── Part 2: Share ──
            agenda(Part.SHARE),
            Slide("content", id="push", md=Inline("# `git push`")),  # needs a remote
            *before_and_after("merge", "Two branches", "One branch"),
            *before_and_after("rebase", "A fork", "One straight line"),
            # ── Part 3: Repair ──
            agenda(Part.REPAIR),
            *[
                Slide("content", id=name, md=Inline(f"# `git {name}`\n\n{purpose}"))
                for name, purpose in COMMANDS.items()
            ],
            Slide(
                "media-right",
                id="end",
                zones={"title": "# Questions?", "media": Image("assets/poster.webp")},
            ),
        ],
    )
