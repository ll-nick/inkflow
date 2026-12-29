from dataclasses import dataclass, field

from inkflow import (
    Deck,
    Direction,
    Image,
    MediaFit,
    Overlay,
    Slide,
    Transition,
    Trigger,
    Video,
    animations,
    transitions,
)


# Custom animation: subclass a semantic base (Enter/Exit/Emphasis) and write a matching
# @keyframes in styles.css. The keyframes name is derived from the type: Flicker ->
# @keyframes anim-flicker; the step engine drives it.
@dataclass
class Flicker(animations.Enter):
    """Neon-light flicker-on effect defined in this deck, not in inkflow itself."""

    duration: float = field(default=0.7, kw_only=True)


# Custom transition: subclass Transition, register a matching JS handler in scripts.js.
# The type name becomes the handler key: Flip -> "flip".
@dataclass
class Flip(Transition):
    """3D card-flip effect defined in this deck, not in inkflow itself."""

    axis: str = "horizontal"  # "horizontal" (rotateY) or "vertical" (rotateX)
    perspective: int = 1200  # viewer distance in px; smaller = more dramatic 3D


def main() -> Deck:
    return Deck(
        title="Inkflow Demo",
        # The inkflow mark, on top of every slide whatever layout it uses.
        overlays=[Overlay("footer")],
        slides=[
            Slide(
                "title",
                # Opt out: the cover art is full-bleed and carries its own branding.
                overlays=[],
                zones={
                    "media": Image(
                        src="assets/cover-dark.webp",
                        alt_src="assets/cover-light.webp",
                        fit=MediaFit.COVER,
                    )
                },
            ),
            Slide(
                "features",
                svg="content",
                transition=transitions.Crossfade(),
            ),
            # The web interface, introduced early so viewers know the keys to try live.
            Slide(
                "interface",
                svg="content",
                transition=transitions.Push(direction=Direction.LEFT),
            ),
            # Architecture diagram, revealed step by step.
            Slide(
                "how-it-works",
                zones={"title": "# How it works"},
                transition=transitions.Cut(),
                animations=[
                    animations.SlideIn(
                        "box-svg", direction=Direction.LEFT, distance=300
                    ),
                    animations.ScaleIn("arrow-svg", scale=0.6),
                    animations.ScaleIn("box-deck", Trigger.WITH_PREVIOUS, scale=0.6),
                    animations.SlideIn(
                        "box-md", direction=Direction.DOWN, distance=300
                    ),
                    animations.SlideIn(
                        "arrow-md",
                        Trigger.WITH_PREVIOUS,
                        direction=Direction.DOWN,
                        distance=300,
                    ),
                    animations.SlideIn(
                        "arrow-render", direction=Direction.RIGHT, distance=500
                    ),
                    animations.SlideIn(
                        "box-browser",
                        Trigger.WITH_PREVIOUS,
                        direction=Direction.RIGHT,
                        distance=500,
                    ),
                    animations.FadeIn("inherit"),
                ],
            ),
            # deck.py shown as line-stepped, syntax-highlighted code (self-referential).
            Slide(
                "deckpy",
                svg="content",
                transition=transitions.Push(direction=Direction.LEFT),
                font_size=30,
            ),
            # Markdown + math, full width with room to breathe.
            Slide(
                "markdown",
                svg="content",
                transition=transitions.Push(direction=Direction.LEFT),
            ),
            # Animation variety, one step per click; Flicker is the custom type above.
            Slide(
                "animations",
                zones={"title": "# Animations"},
                transition=transitions.Crossfade(),
                animations=[
                    animations.FadeIn("shape-fade"),
                    animations.SlideIn("shape-slide", direction=Direction.DOWN),
                    animations.ScaleIn("shape-scale", scale=0.4),
                    animations.Bounce("shape-bounce"),
                    animations.Highlight("shape-highlight"),
                    Flicker("shape-flicker", delay=0.1),
                ],
            ),
            # Morph: matching ids interpolate between these two slides.
            Slide(
                "morph",
                zones={"title": "# I like to morph it, morph it!"},
                transition=transitions.Morph(duration=1.5),
            ),
            # Frame elements: one slide with several stops
            Slide(
                "canvas",
                transition=transitions.Crossfade(),
                animations=[
                    animations.Frame("period", margin=4, duration=1.5),
                    animations.Frame("explanation", duration=3.5),
                    animations.Frame(duration=2),
                ],
            ),
            # Media: image and video injection, light/dark mode
            Slide(
                "media",
                zones={
                    "title": "# Media",
                    "image": Image(
                        src="assets/cover-dark.webp",
                        alt_src="assets/cover-light.webp",
                        fit=MediaFit.COVER,
                        y=-100,
                    ),
                    "video": Video(
                        "assets/logo.mp4",
                        fit=MediaFit.COVER,
                        loop=True,
                    ),
                },
                transition=transitions.Crossfade(),
                animations=[
                    animations.PlayVideo("video"),
                    animations.FadeIn("video-section", Trigger.WITH_PREVIOUS),
                ],
            ),
            # Close. Arrives via the custom Flip transition it then name-checks.
            Slide(
                "hackable",
                svg="content",
                transition=Flip(duration=0.8),
            ),
            Slide(
                "end",
                svg="center",
                font_size=50,
                transition=transitions.Crossfade(),
            ),
        ],
    )
