---
paths:
  - "src/inkflow/layout.py"
  - "src/inkflow/pipeline.py"
  - "src/inkflow/references.py"
  - "src/inkflow/sync.py"
  - "src/inkflow/verify.py"
  - "src/inkflow/svg.py"
  - "src/inkflow/clean.py"
  - "src/inkflow/ops/parent.py"
  - "src/inkflow/ops/svg.py"
  - "src/inkflow/theme/**"
---

# Composition: layouts and overlays

There are two separate axes:

- `inkflow:parent` says what a slide is built on. It composites **behind** the slide.
- `Overlay` says what goes on top whatever the slide is built on. It composites **above** it.

This lets a logo or footer reach every layout without a wrapper layout per layout.

**Overlays compose in front rather than sit at the root of the parent chain**
because the root layout is a full-canvas background rect that would paint over them.

**`layouts/` and `overlays/` are separate namespaces with one grammar**.
`Layout` and `Overlay` share the base `ComposableSvg`, and their `kind` is the folder.
The separation is load-bearing:
a bare parent on an overlay can only find another overlay,
so it cannot pull in a layout whose background would cover the whole deck.
`verify` catches the explicit-path version of that mistake through `is_full_canvas_fill`.

Overlays become part of the slide SVG, so they move with it during a transition.
That is accepted and documented.
The alternative would be a persistent layer outside the stage.

# Editor previews

`svg sync` writes locked preview layers into SVGs so Inkscape shows the composed slide.
They exist for authoring only: the pipeline strips them and never reads the attributes that steer them.
`strip_preview_layers` must remove both kinds (`inkflow:layout-*` behind, `inkflow:overlay-*` in front),
otherwise a synced slide paints its chrome twice and an ancestor's previews leak into its children.

`plan_preview` is the single answer to "what does this file preview",
shared by `svg sync`, `parent set` and `verify` so they cannot disagree about staleness.

**Which overlays a file previews has no single right answer**,
because overlays are declared on slides and one layout can back slides that disagree.
The order is:

1. an `inkflow:preview-overlays` attribute on the file
2. what every slide using the file agrees on
3. the deck default

The last is a guess, biased towards showing chrome because reserving too much space beats an overlap.
The rule that fired is printed per file (`PreviewRule`).
With `--no-deck` only the attribute counts.

**A file that is itself an overlay gets no default chrome and no default backdrop.**
It previews its own ancestors and whatever its `inkflow:preview` (backdrop)
and `inkflow:preview-overlays` (chrome) attributes name.
An overlay cannot know what it lands on,
and guessing the theme's base would show the wrong canvas size and colour.
A file counts as an overlay when it sits in an `overlays/` directory or the deck uses it as one.

Layer digests are canonical XML with whitespace stripped,
so an ancestor that was itself synced does not read as stale forever.
