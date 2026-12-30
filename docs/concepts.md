# Concepts

This page explains the mental model behind Inkflow.
Reading it first makes everything else click faster.

## Your project has two things

**Your drawings:** SVG files, one per slide.
Open them in any editor, draw freely, save.
A slide carries no inkflow-specific markup beyond an `id` on anything you animate.
Slides built on a [layout](#the-layout-system) add one attribute, `inkflow:parent`.

**Your deck:** `deck.py`, a plain Python file.
It says which slides to show, in what order, and which elements to animate.
Each slide has a name, by which its files are found, and elements are referenced by ID.
The SVG files themselves are not modified.

Inkflow reads both at serve time and connects them in memory.
Nothing on disk changes.

## The deck manifest

`deck.py` is a plain Python module that defines a `main()` function returning a `Deck`.
Inkflow calls it with `importlib` at serve time.
This means you get full Python: loops, conditionals, variables, imports.

```python
from inkflow import Deck, Slide, animations


def main() -> Deck:
    return Deck(
        slides=[
            Slide(
                "title",
                animations=[
                    animations.FadeIn("headline"),
                    animations.FadeIn("subtitle"),
                ],
            ),
        ]
    )
```

The above example is a single slide called `title`, drawn in `slides/title.svg`,
with two animated elements: `headline` and `subtitle`.

!!! warning "Decks are executable code"
    A `deck.py` is a Python program that Inkflow imports and runs. Serving,
    building, or exporting a deck executes it. Only run decks you trust.

### Splitting a deck into modules

`deck.py` can import the modules and packages next to it, like any Python script.
Helpers, themes and custom animations can move to files of their own:

```python
# helpers.py, next to deck.py
from pathlib import Path

from inkflow import Slide


def figure(name: str) -> Slide:
    return Slide(name, svg=Path(f"figures/{name}.svg"))
```

```python
# deck.py
from helpers import figure
from inkflow import Deck


def main() -> Deck:
    return Deck(slides=[figure("setup"), figure("results")])
```

`inkflow serve` reloads the deck when one of these files changes.
Paths in a `Slide` stay relative to `deck.py`, wherever the slide is made.

Do not give a file or folder next to `deck.py` the name of a standard or installed module,
such as `calendar.py` or `numpy/`.
`deck.py` or a package it uses can then get the wrong one,
or `inkflow serve` can fail to reload the deck.

## Slides and steps

A **slide** maps to one SVG file.
A **step** is a keypress within a slide.
You never number steps by hand.
Each animation and each Markdown reveal declares *when* it should fire,
and inkflow works out the numbering from those declarations and their order.
See [Steps](authoring/steps.md).

## Zones and Markdown

Every slide is built on an SVG file.
The simplest slide is just that SVG: you draw everything in your editor, and
Inkflow serves it as-is.

Two things SVG editors do not handle well: formatted text and video.
Text reflow, bullet lists, tables, and code blocks have no equivalent in SVG.
Video is simply not something an SVG file contains.
For both cases, Inkflow lets you mark an area in the SVG as a zone
by giving it an ID like `zone-title` or `zone-content`.
Inkflow replaces that element with your content at build time.
You fill zones from `deck.py` with text, `Image`, or `Video`:

```python
Slide(
    "welcome",
    zones={
        "title": "Hello world",
        "content": Image("assets/photo.jpg"),
    },
)
```

For slides that are mostly text, write a Markdown file with the slide's name instead:

```python
Slide("intro", svg="content")
```

This fills the zones of the layout (see below) called `content` with `slides/intro.md`.
See [Markdown content](authoring/markdown.md) for what these files can contain and how they map to zones.

## The layout system

Layouts are reusable SVG templates, similar to master slides in PowerPoint or Keynote.
A slide points to a parent layout SVG via the `inkflow:parent` attribute on the root `<svg>` element.
During the build process, Inkflow adds the layout as a background layer of the slide.
Inkflow's layout system is hierarchical: a layout can itself inherit from another layout.
```
slides/some-slide.svg   ← your slide, with content and animations
  ↑ inkflow:parent
layouts/content.svg     ← defines zone-title, zone-content
  ↑ inkflow:parent
theme/main.svg          ← background, brand elements (chain ends here)
```

Inkflow resolves the full chain at build time and composites the layers in memory.
The SVG files on disk are not modified.
[`inkflow svg sync`](authoring/inkscape.md#previewing-the-full-slide-sync) can optionally write locked preview layers into each SVG
so you can see the inherited background while editing in Inkscape.

## Overlays

Inheritance answers "what am I built on", and composites behind a slide.
Elements that cut across layouts, such as a brand logo, ask a different question:
"what goes on top of every slide, regardless of what it is built on".

Overlays are that second axis.
They live in `overlays/`, are listed on the deck, and composite above the finished slide:

```python
Deck(
    overlays=["footer", "logo"],
    slides=[Slide("title", overlays=[]), Slide("intro", svg="content")],
)
```

Overlays can inherit from other overlays.
See [Overlays](design/overlays.md) for the full picture.

## Themes

A theme bundles a color palette, typography setting, a set of layouts,
overlays, a CSS stylesheet, and/or custom JavaScript.
It's a regular Python class that subclasses `inkflow.themes.Theme`.
By default, a deck uses the built-in theme.
To use your own, point `Deck` at it:

```python
from my_package import MyTheme

Deck(theme=MyTheme())
```

The CSS stylesheet is injected into every slide.
You can override individual variables or rules at the deck using the `style` parameter,
or at the slide level using the `extra_style` parameter,
without touching the theme files.
Themes can opt-in to provide light/dark-mode variants which can be toggled in the presenter.

## The pipeline

When you run `inkflow serve`, Inkflow reads `deck.py` to get the slide list,
then processes each SVG in memory: stripping editor metadata, resolving the layout chain,
injecting zone content, and annotating animated elements.
The result is served to the browser.
Nothing on disk is touched.

## The presenter

The deck runs in the browser.
Navigation and animation happen client-side,
and a WebSocket pushes changed slides in place as you save,
without a full reload and without losing your place.

Any number of windows can be open at once and they
[stay in sync](presenting/sync.md),
which is how a second screen with speaker notes works.

See [Presenting a deck](presenting/index.md).
