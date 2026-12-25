---
paths:
  - "src/inkflow/assets.py"
  - "src/inkflow/fonts.py"
  - "src/inkflow/export.py"
  - "src/inkflow/chromium.py"
  - "src/inkflow/server.py"
  - "src/inkflow/zones.py"
  - "src/inkflow/pdf.html"
  - "src/inkflow/contract.css"
  - "src/css/presenter/base.css"
---

# Asset references

A reference resolves against the file it was written in:
an `<image>` against its SVG, a Markdown image against its `.md`, `Image` and `Video` against `deck.py`.

- **Canonicalise once, while the declaring file is still known**
  (`read_resolved_svg`, `AssetSource`), into a path relative to the presentation root.
- **`AssetRoots.locate` is the only inverse.**
  `serve` and `build` both use it, so they cannot disagree about what a reference means.
- **Allowed roots** are the project directory and the active theme's asset directory (prefix `_theme/`,
  which is therefore reserved at the project root).
  A reference outside them is warned about and left as written.
- **Containment collapses `..` without resolving symlinks**,
  so symlinking a directory into the project is the supported way to bring it inside.

`build` and `export` scan the emitted SVG and notes rather than the deck,
so a pruned zone takes its asset with it.
A reference that resolves to nothing is a warning, never a silent skip.

References in CSS (`url(...)`) are the exception: they are neither resolved nor copied, without a warning.
`serve` may still deliver such a file, so the problem only shows after a build.
Use an `<image>` instead.

**A new kind of reference is added in two places.**
`REFERENCE_PATTERNS` covers the export scan and the `--inline-assets` rewrite.
Canonicalisation is separate: `AssetSource`, and `_resolve_zone_assets` for media fields in `deck.py`.

`--inline-assets` must run after font subsetting,
because the subsetter parses the slides again
and the hardened parser rejects an attribute as large as an embedded video.
It is a flag rather than the default because a shared asset is embedded once per use.

`MIME_TYPES` is also the list of suffixes `serve` delivers.
It answers any other path with the presenter page instead of a 404, while `build` copies the file.
With `--inline-assets`, an unlisted suffix is copied and warned about, never dropped.

# Fonts

Fonts named in the slide SVGs are embedded as `@font-face` data URIs with no configuration.
Families named only in theme `Typography` or in `styles.css` are not found.

All font directories are pooled and the closest style and weight wins.
The order (project `fonts/`, theme `fonts/`, user fonts, system fonts) only breaks ties,
so output is independent of the machine only if every weight and style a deck uses is committed.

- `serve` embeds full files, for speed, and caches the font index so only the first rebuild scans.
- `build` and `export` subset to the characters used and emit WOFF2 through `brotli`,
  which is a runtime dependency that nothing imports directly.
- If subsetting fails, the full file is embedded with a warning.

# PDF export

**No file crosses between Inkflow and Chromium.**
A flatpak or snap browser has its own `/tmp` and sees only part of the filesystem,
so the page is served over loopback and the PDF comes back in the DevTools reply.

**The PDF page has no JS and no presenter CSS**, only fonts and what `load_deck_styles` returns.
A style that slide content needs belongs in `contract.css`,
and `pdf.html` has to express the final step state itself.
