---
paths:
  - "src/inkflow/__init__.py"
  - "src/inkflow/manifest.py"
  - "src/inkflow/enums.py"
  - "src/inkflow/animations.py"
  - "src/inkflow/transitions.py"
  - "src/inkflow/overlay.py"
  - "src/inkflow/edits.py"
  - "src/inkflow/themes.py"
  - "src/inkflow/provenance.py"
---

# Deck DSL

`deck.py` is a Python module with a `main() -> Deck` function, not YAML or TOML:
completions, type hints and plain Python are the point of the manifest.

- **Namespaces are strict.**
  Concrete animations, transitions and edits are reached only as `animations.X`, `transitions.X` and `edits.X`.
  The top level exports only what a deck needs directly.
  Of the bases that is `Cue` and `Transition`, while `TimedCue`, `Animation` and its subclasses stay in `animations`.
- **Type hierarchy of the timeline:**
  `Cue` (element, trigger) → `TimedCue` (duration, easing, delay) → `Animation`
  → `Enter` / `Exit` / `Emphasis`, which fix `kind`.
  `PlayVideo` is a plain `Cue` because it has no timing.
  `Frame` is a `TimedCue` because it moves the camera, not an element.
  Its target defaults to the `FrameTarget.FULL_SLIDE` sentinel,
  so `Cue.element` stays a `str` and `trigger` stays positional.
- **A class name is its wire name.**
  `Slugged` turns `FadeIn` into `fade-in`,
  which selects `@keyframes anim-fade-in` or the JS transition handler.
  There is no registry on the Python side,
  so a new animation is a subclass plus a `@keyframes` rule.
- **For a setting, `None` means "inherit" or "defer to CSS"**, never "off".
  Settings fall back from `Slide` (where it has them) to `Deck` to `Theme`,
  so read the deck level through `Deck.effective_*`, which includes the theme.
  An empty overlay list means none.
  For `svg`, `md` and `notes`, `None` means the file with the slide's name.
  For styles and optional media fields it simply means nothing is set.
- **`Easing` and `Trigger` are `str` value objects** with presets and a constructor
  (`Easing.cubic_bezier(...)`, `Trigger.at(n)`), so magic strings never enter the API.
- **A file is a `Path`, never a string**, in `svg`, `md`, `notes`, `style`, `extra_style` and `Overlay`.
  `Image` and `Video` take strings because they also accept URLs, and nothing else is possible there.
- **`Media` is the `Image | Video` union**, usable in annotations but not callable.
- **`Overlay` has its own module** because both `themes` and `manifest` reference it.

## Edits

`edits.X` are changes that commands write into `deck.py`, see `ops-and-cli.md`.
An edit copies the deck and the slides it changes with `copy.copy`, never `dataclasses.replace`.
A copy keeps where the object was constructed and does not run an author's `__post_init__` again.

## Provenance

`SourceTracked` records the constructor call site of each instance as a plain attribute,
not a dataclass field, so it never affects equality, repr or `dataclasses.fields()`.
Serializers must therefore iterate `fields()`, never `vars()`.
Messages cite it as `deck.py:57`, and deck edits use it to find the `Deck(...)` call.
