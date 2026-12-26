---
paths:
  - "tests/browser/**"
  - "tests/decks/**"
---

# Browser checks

`mise run test-browser` walks every deck in `tests/decks` in a real browser.
**However a stop is reached, it must look like a fresh load of that position.**
A new deck is picked up without any registration.

- **Time is manual.** `probe.js` replaces `requestAnimationFrame` before the page loads,
  and a page is at rest once no frame is queued.
  Never sleep in a check.
  Only a change from outside the tab (`test_live_sync.py`) is polled for, with a deadline.
  Give no verdict on smoothness, which stays a manual check.
- **Interrupt animations as well as letting them finish.**
  Damage from a reversal often shows only on the next move.
- **Compare what is visible, not markup.**
  Element tree, computed styles, and boxes clipped to the stage.
- Paths that agree can still all be wrong,
  so `problemsAtRest` also checks each stop on its own against its `data-cues`.
- Video playback is stubbed, only the decision to play is observed.
- Launch the browser through `launch_chromium` only.
  It asks the browser to close and only then kills its process tree.
  A flatpak browser that is just killed leaves helpers running outside that tree.
