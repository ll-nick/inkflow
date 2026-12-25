---
paths:
  - "src/ts/presenter/transitions.ts"
  - "src/ts/presenter/progress-driver.ts"
  - "src/ts/presenter/morph.ts"
  - "src/ts/presenter/ghost-layer.ts"
  - "src/ts/presenter/ghost-placement.ts"
  - "src/ts/shared/morph-math.ts"
  - "src/ts/shared/path-data.ts"
  - "src/ts/shared/svg-refs.ts"
  - "src/ts/shared/easing.ts"
  - "src/inkflow/transitions.py"
---

# Slide transitions

Most transitions are one pure `Render` function that paints two layers for a given progress.
`registerProgressTransition` wraps it, owns the layers and handles reversal.
Only `cut` and `morph` implement the `Transition` interface directly.

- **All animation state is one progress value**, so any number of direction changes compose.
  Geometry stays as the forward play set it, and only the progress direction flips.
- **The framework owns the swap.** `prepare` captures the old slide, `start` only animates.
- **`then` runs at most once**, after completion or cancellation.
  It is skipped when the transition fails,
  and when a newer load replaces one parked behind the camera's zoom-out ease.
  Cleanup that must always happen does not belong there.
- **Going backward uses the outgoing slide's transition**, so it plays in reverse.
- **A reversal that ends on the outgoing slide mounts its authored markup again.**
  The snapshot it animated has the step baked in, which later steps cannot undo.
- **Layers are divs around the SVG.**
  Percentage CSS transforms on an SVG element resolve in user units, not CSS pixels.
- **Defaults for easing, direction, amount and colour come from the Python class**, which always sends them.
  The fallbacks in the TypeScript are redundant, do not rely on them.

# Morph

Morph interpolates in screen space and writes SVG attributes in a frame loop, not CSS transforms.

- Only leaf graphics morph. A `<g>` just contributes its transform and its id for matching.
- Leaves pair by their nearest ancestor with a matched id, in document order. Unpaired ones crossfade.
- Content of `defs`, `marker`, `clipPath` and similar never pairs,
  because Inkscape reuses stock ids across files.
- Outgoing elements fade as pruned clones of the whole old tree,
  which keeps the ancestors that carry their paint, custom properties and coordinates.
- Finishing must restore the exact authored markup.
  Unchanged chrome is recognised by identical `outerHTML`,
  so a leftover `style=""` makes it flicker on the next navigation.
