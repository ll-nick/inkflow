# Inkflow

SVG-first presentation tool.
`deck.py` describes a deck, a Python pipeline composes the slide SVGs,
and a TypeScript presenter shows them in the browser.

This file is the map.
Design rationale lives in `.claude/rules/`,
where each file loads by itself once you read or edit code it covers.
Before planning a change, read the rule files for the areas it touches.
What a single module does is documented in its docstring, not here.

## Commands

```bash
mise run check                             # lint, format, types, lockfile and tests, Python and JS
mise run test-browser                      # walk the test decks in headless Chromium, not part of check
mise run fix                               # apply Python and JS autofixes
mise run bundle                            # rebuild bundles after editing src/ts/ or src/css/
uv run inkflow serve --deck demo/deck.py   # localhost:7777
uv run inkflow verify --deck demo/deck.py  # authoring checks
uv run inkflow setup-git                   # once per clone: SVG pre-commit hook and diff driver
```

Run JS tools through `mise`, never `npx`, so the pinned versions are used.
The package manager is pnpm.

## Map

| Path | Contents | Rule file |
|---|---|---|
| `src/inkflow/{manifest,enums,animations,transitions,references,themes,edits}.py` | the deck DSL, exported from `inkflow` | `dsl.md` |
| `src/inkflow/{pipeline,slides,content,zones,parameters,steps,markdown,svg,svgio,clean,loaders}.py` | slide SVG and Markdown to annotated SVG | `pipeline.md` |
| `src/inkflow/{layout,sync,verify}.py`, `theme/` | layout chains, overlays, editor previews, built-in theme | `composition.md` |
| `src/inkflow/{assets,fonts,export,chromium}.py` | asset references, font embedding, static and PDF output | `assets-and-export.md` |
| `src/inkflow/ops/`, `cli/`, `{code_layout,call_text,deck_writer,deck_imports,deck_merging,outline}.py` | deck and file edits, and the commands generated from them | `ops-and-cli.md` |
| `src/inkflow/{server,api,http_messages,logging}.py`, `presenter.html` | live server, HTTP API, reload, logs, position sync | `server-and-sync.md` |
| `src/ts/shared/`, `src/ts/presenter/status.ts` | step engine and authored camera | `step-engine.md` |
| `src/ts/presenter/{transitions,morph}.ts` | slide transitions | `slide-transitions.md` |
| `src/inkflow/edit.py`, `src/ts/presenter/edit.ts` | the Edit button, which opens a slide's files in an editor | |
| `src/inkflow/bundles/` | generated JS and CSS, committed, never edited by hand | |
| `src/inkflow/templates/` | files `inkflow init` copies into new projects | |
| `tests/decks/` | one deck per browser feature, build-tested by `tests/test_decks.py` | |
| `tests/browser/` | walks those decks in a real browser | `browser-checks.md` |
| `demo/`, `docs/`, `teaser/` | demo deck, user documentation (mkdocs), teaser deck | |

## Rules that hold everywhere

- **The serve and build pipeline never modifies files on disk.**
  Parent chains, overlays and asset references are resolved in memory.
  Only explicit commands change a project's files,
  and the ones that edit slides or the deck write through `ChangeSet.apply`.
  The one exception is the `__pycache__` Python writes for modules that `deck.py` imports.
- **All SVG parsing goes through `svgio.py`.**
  Its hardened parser turns a hostile or broken entity into an inert node instead of a crash.
- **Library code logs through `inkflow.logging`, it never prints.**
  A command's result goes to stdout, diagnostics go to stderr.
- **Step numbers come from triggers**, resolved in one place (`StepResolver`).
  Never compute one by hand elsewhere.
- **Built-in animation and transition defaults are Python dataclass defaults.**
  Never add or rely on a fallback value in CSS or TypeScript.
- **Docstrings of DSL classes and CLI commands are the published user reference.**
  Write them for deck authors, and do not trim them as internal comments.
- **SVGs in the repo carry no Inkscape metadata.**
  The pre-commit hook strips it and CI checks it.
- **After changing `src/ts/` or `src/css/`, commit the rebuilt bundles.**
  They ship in the wheel so users need no Node.
  CI fails when they are stale, `mise run check` does not notice.

## Before a pull request

Run the `review-loop` skill once the work is complete and committed.
Independent reviewers check it, and you then tell the user what to read closely.

## JS toolchain

Biome lints and formats, tsc only type-checks, esbuild only bundles.
`verbatimModuleSyntax` requires `import type` for type-only imports,
because esbuild transpiles each file without type information.
