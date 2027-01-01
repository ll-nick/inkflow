---
paths:
  - "src/inkflow/server.py"
  - "src/inkflow/api.py"
  - "src/inkflow/http_messages.py"
  - "src/inkflow/logging.py"
  - "src/inkflow/presenter.html"
  - "src/ts/globals.d.ts"
  - "src/ts/shared/types.ts"
  - "src/ts/presenter/websocket.ts"
  - "src/ts/presenter/windowsync.ts"
  - "src/ts/presenter/syncmenu.ts"
  - "src/ts/presenter/deck-url.ts"
  - "src/ts/presenter/status.ts"
  - "src/ts/presenter/ui.ts"
  - "src/ts/presenter/pv.ts"
---

# Server

HTTP and WebSocket run on separate ports (7777 and 7778 by default).
The page is one document: `build_html` inlines the bundles, styles and slide data into `presenter.html`.
It does so by replacing `__NAME__` tokens, and `main.ts` reads the data ones as globals.
A new one needs the replacement in `build_html`, a declaration in `globals.d.ts` and a reader in `main.ts`.
A missing replacement raises nothing in Python and only fails in the browser.

**Reload swaps slides over the WebSocket instead of reloading the page**,
which keeps the current position.
The `update` message carries only slides, transitions and logs.
A change to `styles.css`, theme tokens, `scripts.js`, fonts, mode or `@keyframes`
is rebuilt on the server but needs a browser refresh to show.

Non-fatal log records from the rebuild travel with the `update` message and show as a dismissible banner.
A failed build is a separate `error` message shown as a full-screen overlay.
A static build puts no logs on the page, they go to the CLI.

**The WebSocket refuses pages from another host**,
because browsers let any website open one.
The page connects to the host it was opened from, and the server compares that with `Origin`.
Everyone who can open the deck may move its slides, from another device too.

Two gaps are accepted:

- Ports are ignored, because a tunnel can change them.
  So another page on the same host may connect.
- A website that points its own name at this computer (DNS rebinding) gets in,
  and can read the page over HTTP as well.
  Allowing only known names would lock out those a router or VPN gives.

# HTTP API

`serve --allow-edits` offers every registered op as `POST /api/v0/<op>`, so a new op needs no code here.

- **The token is the whole protection**, for reads too.
  It never appears in the page or the logs.
  Any origin may call, because a browser never adds the token by itself.
- Ops and rebuilds share one lock, because both run `deck.py`.
- Assets are looked up first, so that a deck can have a folder named `api`.
- What `deck.py` or the op raises during a request becomes an `error` in the response.

# Position sync

**The server is a relay that knows nothing about sync modes.**
It validates and clamps a position, remembers the last one and passes it to the other clients.
Each window decides by its own mode whether it sends and whether it applies what it receives.

- A window opened from a deep link, or one that reconnects, asserts its own position
  and ignores the first one pushed to it, provided its mode sends. Any other window adopts it.
- **Applying a received position never sends one.**
  That alone prevents echoes, so no state has to block sending meanwhile.
- Switching into a receiving mode sends `sync-request` to catch up.
- The mode is stored in `sessionStorage`, so two windows can differ.
- A static build has no server, so two windows sync through `window.open` and `postMessage` instead.
  Both transports share `applyIncomingPosition`, so they cannot drift apart.

**The deck position lives only in the URL fragment**, `#slide=7&steps=2`.
A path segment would return 404 on a static host and be refused by the browser on `file://`.
`deck-url.ts` holds the pure conversion. `status.ts` supplies `window.location`
and guards `replaceState` with a `try`.

# Presenter panel

The panel is a sidebar in the same page, not a separate route.
It reads `state.slides` directly, so it needs no connection or sync of its own.
For a second screen, open the deck in two windows and show the panel in one.

# Logging

Console, file and browser are independent sinks, each with its own level.
`configure` also takes over the root logger,
so records from dependencies follow the same levels instead of going straight to stderr.
