// @vitest-environment happy-dom
import { afterEach, beforeAll, expect, test, vi } from "vitest";

// websocket.ts and its imports look up DOM elements while they load.

let connectWS: typeof import("./websocket").connectWS;

beforeAll(async () => {
    document.body.innerHTML = `
        <div id="stage"></div>
        <div id="slide-info"></div>
        <div id="step-info"></div>
        <div id="mhud-slide-info"></div>
        <div id="mhud-step-ring"></div>
        <div id="ws-dot"></div>
        <button id="btn-presenter-view"></button>
        <div id="overview"></div>
        <div id="overview-grid"></div>
        <div id="curtain"></div>
        <div id="help"></div>
        <div id="error-overlay"></div>
        <div id="error-msg"></div>
        <div id="log-banner"><ul id="log-list"></ul><button id="log-close"></button></div>
        <button id="log-indicator"></button>
        <div id="statusbar"></div>
        <div id="mobile-hud"></div>
        <aside id="pv"></aside>
        <div id="pv-resize-handle"></div>
        <div id="pv-strip"></div>
        <div id="pv-clock"></div>
        <div id="pv-elapsed"></div>
        <button id="pv-timer-toggle"></button>
        <button id="pv-timer-reset"></button>
        <div id="pv-slide-info"></div>
        <div id="pv-step-ring"></div>
        <div id="pv-next-inner"></div>
        <div id="pv-notes"></div>
        <span class="edit-wrap">
            <button id="btn-edit"></button>
            <div id="edit-menu"></div>
        </span>
        <button id="notify-close"></button>
        <button id="notify-history-btn"></button>
        <div id="notify-history"><button id="notify-history-close"></button></div>
    `;
    ({ connectWS } = await import("./websocket"));
});

afterEach(() => {
    vi.unstubAllGlobals();
});

test.each([
    ["http://localhost:9000/", "ws://localhost:7778"],
    ["http://192.168.0.5:7777/#slide=2", "ws://192.168.0.5:7778"],
    ["http://[::1]:7777/", "ws://[::1]:7778"],
])("a page opened at %s connects to %s", (page, expected) => {
    const opened: string[] = [];
    vi.stubGlobal("location", new URL(page));
    vi.stubGlobal(
        "WebSocket",
        class {
            constructor(url: string) {
                opened.push(url);
            }
        },
    );
    connectWS(7778, false);
    expect(opened).toEqual([expected]);
});
