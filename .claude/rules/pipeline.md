---
paths:
  - "src/inkflow/pipeline.py"
  - "src/inkflow/slides.py"
  - "src/inkflow/content.py"
  - "src/inkflow/zones.py"
  - "src/inkflow/parameters.py"
  - "src/inkflow/steps.py"
  - "src/inkflow/markdown.py"
  - "src/inkflow/svg.py"
  - "src/inkflow/svgio.py"
  - "src/inkflow/clean.py"
  - "src/inkflow/loaders.py"
  - "src/inkflow/contract.css"
---

# Slide pipeline

Each slide is one lxml tree: parsed once, passed through `SlideSvg`, serialized once.
`SlideSvg` methods mutate the tree in place like `list.sort()`.
The functions they delegate to take a root element and return it.

## Order in `process_slide` matters

1. Compose ancestors behind the slide, then overlays on top.
2. Number slides, inject content into zones, annotate cues.
3. Add styles, prune unfilled zones, scope the styles.

Overlays are composed before everything in step 2,
so slide numbers, zone content and cues reach overlay elements without extra code.

## Slide names and files

Every slide has a unique name, and `slides.py` is the only place that finds files by it.
What is written in `svg`, `md` or `notes` wins over that convention and has to exist.

- In these fields a file is always a `Path`, and a string is a name or the text itself.
  What a string means therefore never depends on which files exist.
  `inkflow:parent` is an SVG attribute and has only strings, so there a slash marks a path,
  except after a prefix: `local:sub/foo` is a name in a subfolder, in both places.
- A name that is not allowed raises in `Slide(...)`.
  `name_errors` finds names that several slides have. It takes the whole deck, hidden slides included,
  and is reported by whoever uses the deck.
- Only `svg` is required to exist by convention.
  `verify` therefore lists unused files, the one place where a misnamed `.md` shows.

## Markers in Markdown

The Markdown parser finds the `::markers::`, through a rule of our own.
Only it knows what is code or a comment, so never search the source for them.
The text between two markers is then rendered on its own.

## Steps

`StepResolver` is the only place a trigger becomes a step number.
Markdown reveals (`::step::`, `::steps::`) are numbered first
and the `animations=[...]` list continues the count, so both form one timeline.
Code-highlight stages take steps without a trigger and are folded in with `StepResolver.bump`.

## Cue annotation

- Cues are grouped per target element into one `data-cues` JSON array.
  `opts` holds the timing for `element.animate()`,
  `vars` holds strings substituted for `var(--anim-<key>)` in the keyframes.
- `Frame` cues become one `data-camera` array on the root, with the full slide as a null target.
- `PlayVideo` sets `data-play-on-step` on the zone's `<video>`.
  It wins over `autoplay=True`, which is suppressed before injection with a warning
  so that `Muted.AUTO` resolves to unmuted.
- An element whose first cue is an enter gets `anim-pending`.
  The class stays on and hides the element at every step where no cue governs it.
- The `anim-<slug>` class is a styling hook only, the engine never reads it.

Slide styles are wrapped in `@scope` so they cannot bleed onto the neighbouring slide mid-transition.
`@keyframes` are lifted out first, because the step engine looks them up by name in the whole document.

## Pruning

An unfilled zone is removed only if its shape has no `class`.
A class on a zone placeholder, whether authored, from `svg colorize` or added by an earlier pipeline step,
therefore leaves a painted box on every slide that does not fill the zone.

## Content injection

A zone `<rect>` is replaced by a `<foreignObject>` of the same geometry:

```
<foreignObject>
  <div class="inkflow-wrapper">      vertical alignment, padding
    <div class="inkflow-content">    text alignment
```

Alignment and padding have three layers of increasing specificity:

1. `--inkflow-align`, `--inkflow-valign` and `--inkflow-padding` in the layout SVG,
   consumed by `contract.css`. This is pure CSS cascade, the pipeline never extracts them.
2. Markdown marker parameters: `::content align=center valign=center padding=60::`.
3. `TextBox(align=..., valign=..., padding=...)` in `deck.py`.

Layers 2 and 3 become inline styles, emitted only when a value is set,
so a layout default is never overwritten by accident.

Vertical alignment has two vocabularies:
`--inkflow-valign` takes the CSS values `start`, `center` and `end`,
the other two layers take `top`, `center` and `bottom`.

## CSS cascade

`load_deck_styles` concatenates `contract.css`, the active theme's tokens,
the built-in theme's `styles.css`, the active theme's `styles.css`, then the project's.
The built-in stylesheet loads for every deck because any theme can fall back to the built-in layouts,
so its rules must stay scoped to `.layout-*`.

Slide content uses only `--inkflow-*` tokens.
Unprefixed ones such as `--accent` belong to the presenter UI:
they ignore the deck's theme and are undefined in a PDF.
