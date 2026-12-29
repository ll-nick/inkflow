---
paths:
  - "src/inkflow/__init__.py"
  - "src/inkflow/manifest.py"
  - "src/inkflow/enums.py"
  - "src/inkflow/animations.py"
  - "src/inkflow/transitions.py"
  - "src/inkflow/references.py"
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
- **A string is accepted where it can mean only one thing.**
  In `svg` and `overlays` it is a name, in `md`, `notes`, `style` and `extra_style` the text itself,
  and in a zone Markdown, with or without a `TextBox`.
  A file is a `Path` in all of them.
  In `Image` and `Video` a string is a URL or a file, which are told apart by how they start.
- **Fields keep what the author wrote**, because commands write it back into `deck.py`.
  Code that uses a value gets its type from `references.py`: `as_layout`, `as_overlays`, `media_source`.
- **What is wrong whatever files there are raises a `DeckError` when it is constructed**,
  such as a slide name with a slash.
  It names the line in `deck.py`, so commands print it without a traceback.
  What depends on files or on other slides is left to `verify` and the build.
- **`Media` is the `Image | Video` union**, usable in annotations but not callable.
- **`references.py` is separate from `manifest.py`** because `themes` needs `Overlay` too.

## Edits

`edits.X` are changes that commands write into `deck.py`, see `ops-and-cli.md`.
An edit copies the deck and the slides it changes with `copy.copy`, never `dataclasses.replace`.
A copy keeps where the object was constructed and does not run an author's `__post_init__` again.

## Provenance

`SourceTracked` records the constructor call site of each instance as a plain attribute,
not a dataclass field, so it never affects equality, repr or `dataclasses.fields()`.
Serializers must therefore iterate `fields()`, never `vars()`.
Messages cite it as `deck.py:57`, and deck edits use it to find the `Deck(...)` call.
