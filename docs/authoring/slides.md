# Slides

Every slide is one SVG file.
You draw it in your editor and inkflow serves it as-is.

`Slide` is how `deck.py` refers to that file, by the slide's name.
It also carries everything inkflow adds on top:
content injected into zones,
animations on individual elements,
and the transition into the slide.

## The smallest deck

```python
from inkflow import Deck, Slide


def main() -> Deck:
    return Deck(
        slides=[
            Slide("title"),
        ]
    )
```

That is a complete slide.
`slides/title.svg` is loaded, stripped of editor metadata, and served.

## Names and files

Every slide has a name, and its files are found by it.
Each field can be set to something else:

| Field | Default | Can be set to |
|---|---|---|
| `svg` | `slides/<name>.svg`, which has to exist | a [layout](../design/layouts.md#finding-a-layout-by-name) or a path |
| `md` | `slides/<name>.md`, if it exists | a path or the text itself |
| `notes` | `notes/<name>.md`, if it exists | a path or the text itself |

```python
from pathlib import Path

from inkflow import Slide

Slide("title")  # everything found by the name
Slide("agenda", svg="content")  # the layout "content", filled with slides/agenda.md
Slide("results", svg=Path("figures/plot.svg"), md=Path("text/results.md"))
Slide("welcome", svg="center", md="# Hi")
```

**In these fields a file is always a `Path`**, relative to `deck.py` and with its extension.
A string is never a path: in `svg` it is the name of a layout,
in `md` and `notes` it is the text itself.

A file you write has to exist, and it wins over the one with the slide's name.
An empty string ignores that file without a replacement.

A name is unique in the deck, hidden slides included.
It cannot contain `/`, `\` or `:`, or end in `.svg` or `.md`.
Anything else is allowed, such as spaces.

If your files are organized differently, a small helper saves the typing:

```python
def figure(name: str) -> Slide:
    return Slide(name, svg=Path(f"figures/{name}.svg"))
```

A Markdown or notes file with a typo in its name is not an error, because both are optional.
[`inkflow verify`](inkscape.md#checking-a-deck-verify) lists the files that no slide uses.

## Element IDs

The one convention a slide must follow:
**anything you want to animate or morph needs an `id`.**

In Inkscape, set it in the XML editor (<kbd>Ctrl+Shift+X</kbd>)
or in Object Properties (<kbd>Ctrl+Shift+O</kbd>).
Other editors have an equivalent field.

IDs can be anything without spaces.
`headline`, `box-a`, `arrow-pipeline` are all fine.
Elements you never animate do not need one.

!!! tip "Naming many elements at once"
    Inkscape's Layers & Objects panel edits an element's *label*, not its `id`.
    Label things there and run [`inkflow svg label2id`](inkscape.md#naming-elements-label2id)
    to promote every label to an `id` in one pass.

Nothing else is required.
The file stays a standard vector graphic that opens anywhere.

## Zones

Two things SVG editors handle badly: formatted text and video.
Text reflow, bullet lists, tables and code blocks have no real SVG equivalent,
and video is not something an SVG file can hold at all.

A **zone** is how you leave room for both.
Give any shape in the SVG an `id` starting with `zone-`,
and inkflow replaces that shape with your content when it builds the slide:

```xml
<rect id="zone-content" x="120" y="200" width="1680" height="760"/>
```

Any SVG can define zones,
whether it is a one-off slide or a [layout](../design/layouts.md) shared by many slides.
The full zone rules, including non-rectangular shapes and reserved names,
live on the [Layouts](../design/layouts.md#zones) page.

### Filling zones from `deck.py`

Pass content into named zones with the `zones` dict.
Keys are zone names *without* the `zone-` prefix:

```python
from inkflow import Image, MediaFit, Slide

Slide(
    "title",
    zones={
        "title": "My talk title",
        "media": Image("assets/headshot.jpg", fit=MediaFit.COVER),
    },
)
```

| Value | Result |
|---|---|
| `str` | Rendered as inline Markdown |
| `TextBox` | The same, with explicit `align`, `valign` and `padding` |
| `Image` / `Video` | Media, fitted and cropped to the zone. Takes a file, relative to `deck.py`, or a URL |

A zone the slide never fills is removed from the output rather than left empty.

### Filling zones from Markdown

When most of a slide is text, writing it in a `.md` file beats filling zones by hand.
Give the file the slide's name and inkflow routes its sections into the slide's zones:

```python
Slide("intro", svg="content")  # filled with slides/intro.md
```

That is the subject of its own page: [Markdown content](markdown.md).

## Media zones

For an image or a video that should *fill* a zone rather than sit inline in text,
pass `Image` or `Video` through `zones`:

```python
from inkflow import Image, MediaFit, Slide

Slide(
    "feature",
    svg="media-right",
    zones={"media": Image("assets/screenshot.png", fit=MediaFit.COVER)},
)
```

Both share the same placement fields:
`fit`, `align`, `x`, `y`, and `alt_src` (a different file for the other color mode).
The [manifest reference](../reference/manifest.md#inkflow.manifest.Image) lists them all.

### Video playback

`Video` adds playback control on top of those:

```python
from inkflow import Slide, Video

Slide(
    "demo",
    svg="media-right",
    zones={"media": Video("assets/demo.mp4", autoplay=True, loop=True)},
)
```

`controls`, `autoplay`, `muted`, `loop`, `poster`, and `start`/`end` trim points
are all documented in the
[manifest reference](../reference/manifest.md#inkflow.manifest.Video).

**Starting a clip on a step.**
To play a video partway through a slide instead of on load,
add a `PlayVideo` cue targeting the video's zone key:

```python
from inkflow import Slide, Video, animations

Slide(
    "demo",
    svg="media-right",
    zones={"media": Video("assets/demo.mp4")},
    animations=[animations.PlayVideo("media")],  # plays on the next click
)
```

It joins the [step timeline](steps.md) like any other cue.
Leaving the slide pauses and rewinds the clip,
and stepping back past the cue resets it to the start.

**Muting.**
Browsers refuse to autoplay video with sound until the viewer has interacted with the page.
`Muted.AUTO`, the default, mutes a clip *only* when it autoplays,
so autoplay always works while a `PlayVideo` cue keeps its audio.
`Muted.ON` always mutes.
`Muted.OFF` never does, which means an autoplaying clip may be blocked on a cold load.

!!! note "Zones only"
    Playback control applies to `Video` passed through `zones`.
    A video written into Markdown as `![](clip.mp4)` renders as a plain element.

## Slide dimensions

inkflow does not enforce a canvas size.
Draw at whatever suits the talk: 16:9, 4:3, square, portrait.
The presenter scales the slide to fill the available screen area.

The built-in layouts are authored at **1920 × 1080**,
so slides built on them share that coordinate space.
For a different aspect ratio, draw your own layouts at matching dimensions.
The pipeline treats them identically.

PDF export reads the page size from the first slide's `viewBox`,
and [`--size`](../presenting/export.md#slide-dimensions) overrides it.

## Per-slide CSS

`extra_style` injects a `<style>` block into one slide.
Use it for one-off tweaks.
For anything systematic, use a [theme](../design/themes.md).

A string is the CSS itself, a `Path` is a file:

```python
from pathlib import Path

from inkflow import Slide

Slide(
    "title",
    extra_style="#headline { font-size: 72px; fill: var(--inkflow-accent); }",
)

Slide("diagram", extra_style=Path("styles/diagram.css"))  # relative to deck.py
```

`Deck(style=...)` takes the same two.

## Hiding a slide

`visible=False` drops a slide from the presentation without deleting it:

```python
Slide("backup-numbers", visible=False)
```

Useful for backup slides and for cutting a section down to time.
[`inkflow verify`](inkscape.md#checking-a-deck-verify) skips hidden slides
unless you pass `--all`, except when it checks names or `EDITS`.

## Changing the deck with commands

You can always edit `deck.py` by hand.
These commands do it for you, which is handy in scripts and for tools built on Inkflow:

```bash
inkflow slide add summary --svg content --after intro
inkflow slide duplicate summary
inkflow slide move summary --after intro
inkflow slide remove backup-numbers
inkflow slide set summary --title "In short" --transition Fade
inkflow deck set --mode light
```

`inkflow deck show` lists the names of the slides.

Add `--diff` to see the change without writing it.
The commands run the changed `deck.py` to check the result, also with `--diff`.

### Adding a slide

`slide add` takes the name of the new slide, which no other slide may have.
Its [files are found by the name](#names-and-files) as usual,
so `inkflow slide add diagram` is all that `slides/diagram.svg` needs.

`--svg`, `--md`, `--notes` and `--title` set the fields of the same name:

```bash
inkflow slide add summary --svg content
inkflow slide add results --svg figures/plot.svg --md text/results.md
```

`--svg` takes the name of a layout or a path.
A path needs a slash there, so a file next to `deck.py` is `./plot.svg`.
`--md` and `--notes` always take a path.
All paths start at the folder of `deck.py`.

Without `--before` or `--after`, the slide goes to the end of the deck.

The command creates no files, so they have to exist already.
For a new drawing, create the SVG first:

```bash
inkflow svg new slides/diagram.svg --parent content
inkflow slide add diagram
```

### Duplicating a slide

`slide duplicate` makes a slide that you can change without touching the original.
It copies the slide's SVG, Markdown and notes files.
Each copy lies next to its original and is called like the new slide,
for example `slides/summary-2.md` for `slides/summary.md`.
`--name` sets another name than the next free number.
Scripts should pass it, so that they know what the new slide is called.
The copy goes right behind the original, unless you pass `--before` or `--after`.

Layouts, media and CSS files stay shared.
A layout is what `svg` gives by name or as a `Layout`.
A `Path` counts as the slide's own drawing and is copied,
even `svg=Path("layouts/wide.svg")`, so write `svg="wide"` for a layout.

Files outside the project stay shared too, and the output names them.
No file is ever overwritten: if one with the name of a copy exists already, the command stops.
It also stops if two copies would get the same name,
as with a Markdown and a notes file in the same folder.

If your `deck.py` makes a slide for every file it finds in `slides/`,
a copied file already becomes a slide there, and the new entry is one too many.
In `EDITS` it is skipped with a warning.
In the slide list it gives the deck two slides with the same name,
which is an error until you delete the entry.

### Removing a slide

`slide remove` only takes a slide out of the deck.
Its SVG, Markdown and notes files stay on disk.

### Changing settings

`slide set` changes settings of a slide, and `deck set` those of the deck.
What you do not name stays as it is.

| Setting | `slide set` | `deck set` |
|---|---|---|
| `--svg`, `--md`, `--notes` | yes | |
| `--title` | yes | yes |
| `--transition` | yes | yes |
| `--overlays` | yes | yes |
| `--font-size` | yes | yes |
| `--visible`, `--no-visible` | yes | |
| `--mode` | | yes |
| `--embed-fonts`, `--no-embed-fonts` | | yes |

`--svg`, `--md` and `--notes` work as in `slide add`.

A transition is written like a [reveal in Markdown](steps.md#choosing-the-animation-with-type):
its type, then any of its fields as `key=value`.
Transitions that your `deck.py` defines or imports work too.

```bash
inkflow slide set intro --transition Fade
inkflow slide set intro --transition "Push direction=right duration=0.8"
inkflow slide set intro --transition "Zoom easing='cubic-bezier(0.1, 0.2, 0.3, 1)'"
```

A name or value that does not fit is an error, and nothing changes.

`--overlays` takes names or paths, separated by spaces.
A path needs a slash there, and an empty text means no overlays at all:

```bash
inkflow deck set --overlays "footer chrome/logo.svg"
inkflow slide set intro --overlays ""
```

`--reset` restores the default of a setting and can be given several times:

```bash
inkflow slide set intro --reset transition --reset overlays
```

The previews in your SVG files show the overlays and the color mode.
After you change those, `inkflow svg sync` updates the previews.

### What changes in `deck.py`

The only condition is that `deck.py` defines `main()` itself, with `def main()` at the top level.

If the slides are written out in `Deck(slides=[...])`,
one per line or all on one line,
the commands change that list.
An entry is moved as it is, so it can also be a call of your own helper or contain computed values.
A duplicate repeats the code of a `Slide(...)` with the new name and paths in it.
If a helper makes the slide, or the code computes its name or a path that changes,
the duplicate is written out with the values it has at that moment, and the output says so.
If another version of the talk uses the same list, it changes too,
as it does when you edit the list by hand.
Comments right above a slide belong to it if they are indented like it:
they move with the slide and are removed with it.
Other comments stay where they are.
The output names the comments that were removed.

A setting changes in the `Slide(...)` or `Deck(...)` itself.
If the code computes the old value or takes it from a constant or a helper, it stays,
because other code may use it too.
The same goes if a comment on the setting would get lost or end up in the wrong place.
The new value then goes into the list of edits described below,
while the other settings of the same command still change in the code.

New code is put on one line if it is short, otherwise on one line per argument or entry.
Run your own formatter afterwards if you want another layout.
Missing imports are added, but those that are no longer needed stay.
A linter such as Ruff can remove them.

The commands also work when the code builds its slides in another way,
for example in a loop, in a helper that returns several, or in a list outside `Deck(...)`.
The same goes for a slide that stands between two such loops or helpers in the list.
They then keep a list of edits above `main()`, which is applied to the deck that it returns.

```python
# Changes made with Inkflow on top of main(). Inkflow rewrites this list.
EDITS = [
    edits.Add(Slide("summary", svg="content"), after="intro"),
    edits.Remove("backup-numbers"),
    edits.ChangeSlide("intro", title="Hello", font_size=32),
]


@edits.apply(EDITS)
def main() -> Deck:
    return build_deck()
```

You can change or delete entries by hand.
`inkflow deck merge-edits` moves entries into the code of `deck.py` where that is safe,
and says why the others stay.
Comments inside the list are lost when Inkflow writes it the next time.
The [edits reference](../reference/edits.md) describes each edit.

If you later take a slide out of the code that an entry still names,
or give another slide the name of one that an entry changes or adds,
the entry is skipped with a warning, and `inkflow verify` reports it as an error.

The exception is a slide that the list removes:
once it is gone from the code, its entries are skipped silently,
and the next command that writes the list drops them.
As long as a `Remove` entry is in the list, a new slide with the same name is removed as well.
If you remove a slide that only the list adds, its entries are deleted instead,
unless another entry names it.

## Tips

- Keep IDs short and semantic: `title`, `diagram-step-1`, `callout`.
- The pipeline strips editor metadata on every load,
  so there is nothing to clean up by hand.
- SVGs from any editor work without pre-processing:
  Figma exports, Affinity Designer, hand-written files.
