"""Feature-test deck for authored camera moves (``animations.Frame``).

Serve it with ``uv run inkflow serve -d tests/decks/camera.py`` and step
through with the arrow keys, forwards and backwards. Press an arrow again while a
camera move is still running: same direction snaps it, opposite direction reverses it.

1. pipeline: arrives already framed on "ingest" (zero-length step-0 frame), then walks
   queue → workers (the note fades in with the move) → storage → full slide. The
   frames sit on a hidden layer with a pink stroke: none of them may ever show.
   Ctrl-zoom inside a frame stays inside it, and ``0`` returns to the frame, not the
   full slide. Stepping while Ctrl-zoomed eases back to the frame first.
2. dive: arrives at the full slide and dives into the corner after the transition
   (timed step-0 frame). The corner touches the canvas edge, so the view stays inside
   the slide. The next step reads note a, then note b, as one chained step.
3. framing: a wide strip, a tall column, a small text label with a margin, a card
   rotated inside nested transforms, and a frame hanging off the top-left corner.
   Every view keeps the slide's shape. The slide ends zoomed in.
4. layout: pushes in from that zoomed view. The camera targets ``zone-content``,
   a zone that lives in the built-in ``content`` layout.
5-6. morph: both slides arrive zoomed on opposite sides; the morph carries the shapes
   from one zoomed view into the other.

Also check the presenter panel (``p``): its next preview shows the next step's
framing. The overview thumbnails show each slide's last step.

Also built (not served) by ``tests/test_decks.py`` as a compilation smoke test.
"""

from pathlib import Path

from inkflow import Deck, Slide, Trigger, animations, transitions


def main() -> Deck:
    return Deck(
        transition=transitions.Crossfade(),
        slides=[
            Slide(
                "pipeline",
                svg=Path("slides/zoom-pipeline.svg"),
                animations=[
                    animations.Frame("frame-ingest", Trigger.WITH_PREVIOUS, duration=0),
                    animations.Frame("frame-queue"),
                    animations.Frame("frame-workers"),
                    animations.FadeIn("workers-note", Trigger.WITH_PREVIOUS, delay=0.5),
                    animations.Frame("frame-storage"),
                    animations.Frame(),
                ],
            ),
            Slide(
                "dive",
                svg=Path("slides/zoom-dive.svg"),
                animations=[
                    animations.Frame("corner", Trigger.WITH_PREVIOUS, duration=1.2),
                    animations.Frame("note-a", margin=20),
                    animations.Frame("note-b", Trigger.AFTER_PREVIOUS, margin=20),
                ],
            ),
            Slide(
                "framing",
                svg=Path("slides/zoom-framing.svg"),
                animations=[
                    animations.Frame("timeline", margin=20),
                    animations.Frame("column", margin=20),
                    animations.Frame("tiny-label", margin=30),
                    animations.Frame("rotated-card", margin=20),
                    animations.Frame("frame-corner"),
                ],
            ),
            Slide(
                "layout",
                svg="content",
                transition=transitions.Push(),
                md=(
                    "# Zones are targets too\n\n"
                    + "- the camera frames `zone-content`\n"
                    + "- which the built-in layout declares\n"
                ),
                animations=[
                    animations.Frame("zone-content", margin=20),
                    animations.Frame(),
                ],
            ),
            Slide(
                "morph-a",
                svg=Path("slides/zoom-morph-a.svg"),
                transition=transitions.Cut(),
                animations=[
                    animations.Frame("frame-left", Trigger.WITH_PREVIOUS, duration=0),
                ],
            ),
            Slide(
                "morph-b",
                svg=Path("slides/zoom-morph-b.svg"),
                transition=transitions.Morph(duration=2.0),
                animations=[
                    animations.Frame("frame-right", Trigger.WITH_PREVIOUS, duration=0),
                ],
            ),
        ],
    )
