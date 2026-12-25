---
paths:
  - "src/ts/shared/step.ts"
  - "src/ts/shared/keyframes.ts"
  - "src/ts/shared/camera.ts"
  - "src/ts/shared/camera-dom.ts"
  - "src/ts/shared/zoom-camera.ts"
  - "src/ts/shared/svg-geometry.ts"
  - "src/ts/presenter/status.ts"
  - "src/ts/presenter/navigation.ts"
  - "src/ts/presenter/zoom.ts"
  - "src/ts/presenter/video.ts"
  - "src/css/shared/animations.css"
  - "src/inkflow/animations.py"
---

# Step engine

**One progress value drives a whole step.**
Each cue is a paused Web Animations API animation that is only ever sought, never played.
A step's cues form one run on a shared timeline and `ProgressDriver` walks 0 to 1 across it.
Reversing is the value gliding back, snapping is the value jumping to its end.

**At rest, the governing cue owns visibility.**
That is the last enter or exit whose step has been reached. It is held at its end
and every other cue is cancelled, so the result never depends on how held animations stack.
`restingActions` is the pure, tested form of this rule.

This gives the invariant to protect:
**reaching a step by playing, reversing or jumping ends in the same state.**

**A step change must not re-render the stage.**
Setting `innerHTML` would destroy the animation objects that hold the state.
Only `loadSlide` and `snapInflight`, which cuts a running transition short, replace the content.
For the same reason a DOM snapshot loses the step state,
so `commitStepStyles` bakes it into inline styles before a transition captures the outgoing slide.

`maxStep` is computed from the slide data, not the live stage,
because the stage holds two slides during a transition.
Anything new that reacts to steps must be counted there,
or navigation leaves the slide before its last steps.

# Custom animations

A subclass and a `@keyframes anim-<slug>` rule are enough, no JS is needed.
**An enter's keyframes must end at `opacity: 1`.**
`.anim-pending` keeps the element at `opacity: 0` and is never removed,
so only the held end frame makes it visible.
`.anim-<slug>` may carry constant styles a keyframe cannot hold at the right cascade level.
The scale animations use it for `transform-box: fill-box`,
so that morph's inline `view-box` pin wins without `!important`.

# Authored camera

`Frame` cues are one more item in the step run, so the camera reverses and snaps like any cue.

- `camera.ts` is pure maths. Each cue starts from wherever the camera is at that moment
  and follows the van Wijk and Nuij zoom-pan path.
- Step −1 is the step 0 timeline at time 0.
  A zero-length zoom on step 0 is therefore the arrival view,
  and a timed one plays after the transition.
- `camera-dom.ts` measures targets with the same helpers as morph.
  It lifts `display: none` on the target and its ancestors only while measuring,
  since frames usually sit on a hidden Inkscape layer.
  A preview without layout cannot be measured, so the panel renders its next preview again when it opens.
- `applyStepInstant` also writes the resting view, so thumbnails and previews are right for free.
- The outgoing slide keeps its step's viewBox, so a transition leaves from the zoomed view.

The manual Ctrl camera (`zoom.ts`) uses the live viewBox as its base, so it works inside a frame.
It registers through `setBeforeCameraGesture` because a direct import would be a cycle.
