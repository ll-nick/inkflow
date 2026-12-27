---
paths:
  - "src/inkflow/ops/**"
  - "src/inkflow/cli/**"
  - "src/inkflow/completions/**"
  - "src/inkflow/deck_writer.py"
  - "src/inkflow/outline.py"
  - "src/inkflow/label2id.py"
  - "src/inkflow/colors.py"
  - "src/inkflow/git_setup.py"
  - "src/inkflow/init.py"
---

# Ops

An op has one implementation behind every surface.
It takes a typed request and an `OpContext`,
and the CLI command is generated from its registration.

- **A write op returns a `ChangeSet` and never touches the disk.**
  `ChangeSet.apply` is the only writer. It checks hashes, stages, then renames atomically.
- **SVG ops build it with `ChangeSet.from_svgs`**, which drops files whose document is unchanged.
  No serializer reproduces an editor's markup,
  so comparing text would rewrite files a no-op never touched.
- **A read op returns an `OpOutput`** with `to_json()` and `render()`.
  `render()` returns a Rich renderable, or a plain `str` for file content,
  which is echoed verbatim because Rich would expand tabs and wrap lines.
- **The output type is passed to `register` explicitly**
  because a return annotation need not resolve at runtime.
- **`DeckUse` says when the deck is loaded.**
  `OpContext.target_files` is the shared rule that no FILES means sweeping the deck.
- A library function is named after its verb,
  unless that shadows a builtin used in the module's annotations.

`--json` output carries `"api": "v0"`.
It is a public interface for editors and agents, so treat its shape as a contract.

# Editing `deck.py`

`DeckModule.write` regenerates the body of `main()` from an evaluated `Deck`.
No op writes `deck.py` yet.

- Output is deterministic, so writing the same deck twice gives the same text.
- A write is refused unless the new source evaluates to an equal deck.
- Outside `main()` only imports change: missing ones are added, unused inkflow names are removed.
  Mixed line endings become those of the first line.
  The equality check cannot notice damage there, because the new `main()` calls no helpers.
- `DeckModule.source` has `\n` line endings, the text `write` returns has those of the file.
  Hash `DeckModule.content`, never the source.
- `DeckModule.load` is the only code that runs `deck.py`, for the server and every command.
  A deck can have side effects, so run it as rarely as possible:
  an op takes the loaded module from `OpContext.deck_module`.

`outline.py` reports values as written, with `None` for inherited,
and names layouts outside the project `builtin:x` or `theme:x`, never by install path.

# CLI

- File commands come from the op registry. Hand-written commands join a noun group via `command_group`.
- Submodules register on `main` by being imported.
- Renamed commands stay as hidden pointers in `cli/deprecated.py`,
  including the ones older `setup-git` runs wrote into hooks and `.git/config`.
  A test fails once the package version reaches `REMOVE_IN`.
- `setup-git` rewrites a hook that carries its `Installed by` marker,
  so running it again updates existing clones.
