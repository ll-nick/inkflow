// Runs in the page before any of its own scripts and gives the checks two things:
// a clock they control, and a comparable description of what the stage shows.
(() => {
    // ── Clock ────────────────────────────────────────────────────────────────

    let now = 0;
    let nextFrameId = 1;
    let queuedFrames = new Map();

    window.requestAnimationFrame = (callback) => {
        queuedFrames.set(nextFrameId, callback);
        return nextFrameId++;
    };
    window.cancelAnimationFrame = (id) => {
        queuedFrames.delete(id);
    };

    // Work that follows a frame sits in promise callbacks, which all run before the
    // next task does.
    function pendingPromises() {
        return new Promise((resolve) => {
            const channel = new MessageChannel();
            channel.port1.onmessage = () => {
                channel.port1.close();
                resolve();
            };
            channel.port2.postMessage(null);
        });
    }

    async function paintFrame(elapsedMs) {
        now += elapsedMs;
        const callbacks = [...queuedFrames.values()];
        queuedFrames = new Map();
        for (const callback of callbacks) callback(now);
        await pendingPromises();
    }

    async function play(frameMs, durationMs) {
        for (let elapsed = 0; elapsed < durationMs; elapsed += frameMs)
            await paintFrame(frameMs);
    }

    // The presenter starts a trimmed clip only once its metadata has loaded.
    async function mediaMetadata() {
        const loading = [...stageElement().querySelectorAll("video")].filter(
            (video) => video.readyState < 1 && !video.error,
        );
        await Promise.all(
            loading.map(
                (video) =>
                    new Promise((resolve) => {
                        video.addEventListener("loadedmetadata", resolve);
                        video.addEventListener("error", resolve, true);
                    }),
            ),
        );
    }

    // Returns how long the page kept animating, or null if it never came to rest.
    async function settle(frameMs, limitMs) {
        await pendingPromises();
        const startedAt = now;
        while (queuedFrames.size > 0) {
            if (now - startedAt > limitMs) return null;
            await paintFrame(frameMs);
        }
        await mediaMetadata();
        return now - startedAt;
    }

    // ── Video ────────────────────────────────────────────────────────────────

    // Real playback depends on codecs and wall-clock time, so only the presenter's
    // decision to play is observed.
    const playing = new WeakSet();
    HTMLMediaElement.prototype.play = function () {
        playing.add(this);
        return Promise.resolve();
    };
    HTMLMediaElement.prototype.pause = function () {
        playing.delete(this);
    };

    // ── Snapshot ─────────────────────────────────────────────────────────────

    function computedStyles(element) {
        const computed = getComputedStyle(element);
        const styles = {};
        for (const property of computed)
            styles[property] = computed.getPropertyValue(property);
        return styles;
    }

    // [left, top, right, bottom], cut off at the edges of the stage.
    function visibleBox(element) {
        const stage = stageElement().getBoundingClientRect();
        const box = element.getBoundingClientRect();
        const clampX = (x) => Math.min(Math.max(x, stage.left), stage.right);
        const clampY = (y) => Math.min(Math.max(y, stage.top), stage.bottom);
        return [
            clampX(box.left),
            clampY(box.top),
            clampX(box.right),
            clampY(box.bottom),
        ];
    }

    function describeElement(element) {
        return {
            tag: element.tagName,
            depth: depthInStage(element),
            id: element.id,
            text: [...element.childNodes]
                .filter((node) => node.nodeType === Node.TEXT_NODE)
                .map((node) => node.data)
                .join(""),
            styles: computedStyles(element),
            box: visibleBox(element),
            playing: playing.has(element),
        };
    }

    function depthInStage(element) {
        let depth = 0;
        for (let node = element; node.id !== "stage"; node = node.parentElement)
            depth++;
        return depth;
    }

    function stageElement() {
        return document.getElementById("stage");
    }

    function snapshot() {
        // CSS transitions (code line dimming) run on the wall clock, not on frames.
        for (const animation of document.getAnimations())
            if (animation instanceof CSSTransition) animation.finish();
        const stage = stageElement();
        const slide = stage.querySelector("svg");
        return JSON.stringify({
            pixelsPerSlideUnit: slide?.getScreenCTM()?.a ?? 1,
            elements: [stage, ...stage.querySelectorAll("*")].map(
                describeElement,
            ),
        });
    }

    // ── Checks that need no second state to compare with ─────────────────────

    // What the cues themselves say about an element at rest on `step`: 1 visible,
    // 0 hidden, null when they leave it as authored.
    function expectedOpacity(cues, step) {
        const visibilityCues = cues.filter((cue) => cue.kind !== "emphasis");
        const governing = visibilityCues.findLast((cue) => cue.step <= step);
        if (governing) return governing.kind === "enter" ? 1 : 0;
        return visibilityCues[0]?.kind === "enter" ? 0 : null;
    }

    function visibilityProblems(step) {
        const problems = [];
        for (const element of stageElement().querySelectorAll("[data-cues]")) {
            const expected = expectedOpacity(
                JSON.parse(element.dataset.cues),
                step,
            );
            const actual = Number(getComputedStyle(element).opacity);
            if (expected !== null && Math.abs(actual - expected) > 0.001)
                problems.push(
                    `#${element.id} has opacity ${actual}, its cues say ${expected}`,
                );
        }
        return problems;
    }

    function slideBoxProblems() {
        const stage = stageElement();
        const slide = stage.firstElementChild;
        if (stage.childElementCount !== 1 || !(slide instanceof SVGSVGElement))
            return [
                `the stage holds ${stage.childElementCount} elements, not one slide`,
            ];
        const problems = [];
        const outer = stage.getBoundingClientRect();
        const box = slide.getBoundingClientRect();
        if (
            box.left < outer.left - 1 ||
            box.top < outer.top - 1 ||
            box.right > outer.right + 1 ||
            box.bottom > outer.bottom + 1
        )
            problems.push("the slide is larger than the stage");
        const view = slide.viewBox.baseVal;
        const boxRatio = box.width / box.height;
        const viewRatio = view.width / view.height;
        if (Math.abs(boxRatio / viewRatio - 1) > 0.01)
            problems.push(
                `the slide's box has aspect ratio ${boxRatio.toFixed(3)}, ` +
                    `its viewBox ${viewRatio.toFixed(3)}`,
            );
        if (getComputedStyle(slide).overflow !== "hidden")
            problems.push("the slide does not clip what lies outside its box");
        return problems;
    }

    // The last step any cue in the mounted slide belongs to.
    function lastCueStep() {
        const steps = [0];
        for (const element of stageElement().querySelectorAll("[data-cues]"))
            for (const cue of JSON.parse(element.dataset.cues))
                steps.push(cue.step);
        return Math.max(...steps);
    }

    window.inkflowProbe = {
        isAnimating: () => queuedFrames.size > 0,
        lastCueStep,
        play,
        problemsAtRest: (step) => [
            ...visibilityProblems(step),
            ...slideBoxProblems(),
        ],
        settle,
        snapshot,
    };
})();
