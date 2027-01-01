---
paths:
  - "src/inkflow/ops/**"
  - "src/inkflow/cli/**"
  - "src/inkflow/completions/**"
  - "src/inkflow/code_layout.py"
  - "src/inkflow/deck_writer.py"
  - "src/inkflow/deck_imports.py"
  - "src/inkflow/deck_merging.py"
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
- **`DeckUse` says when a command loads the deck.** The HTTP API always loads it.
  `OpContext.target_files` is the shared rule that no FILES means sweeping the deck.
- **Ops also run for requests over HTTP.** A `Path` field has to lie in the project there, `api.py` checks that.
  An op that takes a text file as `str` checks `OpContext.texts_stay_in_project` itself,
  because a slide would show any file to everyone who sees the deck.
  A reference to an SVG may lead outside, as `deck show` prints it for shared layouts.
- A library function is named after its verb,
  unless that shadows a builtin used in the module's annotations.

`--json` output carries `"api": "v0"`.
It is a public interface for editors and agents, so treat its shape as a contract.

# Editing `deck.py`

An op changes the deck through typed edits.
An edit is made in the code itself if its slides are written out in `Deck(slides=[...])`,
and a setting if the `Slide(...)` there or the `Deck(...)` does not compute the old value.
Whatever else uses that code changes too, as it does when the author edits it.
Any other edit goes into the `EDITS` list,
which `@edits.apply(EDITS)` applies to whatever `main()` returns.
That works however the slides are built, as long as `deck.py` has a top-level `def main()`.

- An op turns its request into edits,
  and `plan_edits` in `ops/deck_edits.py` does the rest for every op.
  All deck logic belongs in `Edit.apply`, because it runs again on every load.
- Inkflow owns the `EDITS` statement, the comment above it and the decorator.
  It finds them with `ast`, but reads the list from the loaded module, never from the text.
- An edit finds its slide by its name.
  One that several slides have is skipped, never applied to the first of them:
  removing that one would hide the duplicate from the check of the names.
- A new slide needs a name of its own.
  If the code gets a slide with the same name later, the `Add` is skipped, never shown twice.
- In a `Change`, a setting that is not given is `UNCHANGED`, because `None` is a value.
  A new `Change` replaces older ones in `EDITS` whose settings it all sets,
  so that an editor with a slider does not fill the list.
- Removing a slide that only `EDITS` adds takes out its entries, unless another entry needs it.
  Otherwise a leftover `Remove` would silently hide a slide the author later gives that name.
- The decorator records skipped edits on the deck. `edits.skipped(deck)` is how `verify` learns of them.
  Edits of a slide that the list removes anyway are moot, and the next write drops them.
- The written source is run to check that `main` applies exactly the new list.
  `main()` itself is not called for that, because decks can have side effects or differ on every run.
- `DeckDraft` in `deck_merging.py` makes an edit in the code instead of in the list.
  It looks only at the `Deck(...)` call that made the deck, which provenance leads to, and at its list,
  and refuses anything it does not recognize with a `MergeError`.
  Never follow variables or ask what else uses the code: that cannot be made complete.
- An entry without a star is exactly one slide, so it moves as text, whatever its code does.
- **How `deck.py` is formatted is up to its author.**
  New code only has to be readable: one line if that is short, otherwise one item per line.
  An edit is never refused because of how the result looks.
- For the same reason nothing is tidied up.
  Unused imports and doubled blank lines are left to the author's linter and formatter.
- A new entry is written with `value_code`.
  A duplicate repeats the text of the original if that is a `Slide(...)` call,
  so that shared constants stay shared.
  It is written out if the text cannot be changed safely, and the output has to say so.
- Arguments change through `CallText`, for a duplicate and for a setting alike.
  It replaces only literals, presets and constructor calls made of them,
  because a constant or a helper means more than its value.
- **Text from a request is never written as code**, only as a string or a checked value.
  The trial run would execute it, also with `--dry-run`.
- A duplicate gets copies of all files that belong to the slide.
  Whether a file does is decided by the syntax: a layout stays shared, a `Path` is copied.
  Files outside the project are never created or changed.
  If the name of a copy is taken, refuse. Never look for another file name.
- Files that an op creates come before `deck.py` in the `ChangeSet`,
  so that a running server finds them when the deck names them.
- The changed source is run, `main()` included.
  It is refused unless the deck is right with and without `EDITS`, and no pending edit is skipped.
  That covers only this run of this deck.
- `test_merge_damage.py` merges every edit into every deck of the repo.
  Extend what can be merged only together with that test.
- `DeckModule.source` has `\n` line endings, the text `with_edits` returns has those of the file.
  Hash `DeckModule.content`, never the source.
- `DeckModule.load` is the only code that runs `deck.py`, for the server and every command.
  An op takes the loaded module from `OpContext.deck_module` instead of loading it again.
- Imports in `deck.py` work as in any Python script, without rules of their own.
  `DeckModule.load` therefore loads the modules next to `deck.py` anew, as a new process would.
  It finds them by name only, which keeps it simple:
  a folder named like an installed package makes that package load again too, and some cannot.
  For the same reason a deleted or renamed module stays importable until the process ends.
  Trial runs use the modules that are already loaded.

`outline.py` reports values as written, with `None` for inherited or found by the slide's name,
except that `md` and `notes` give the file that is used,
and names layouts outside the project `builtin:x` or `theme:x`, never by install path.

# CLI

- **A typed value is one text in the grammar of the Markdown reveals**: `"Push direction=right"`.
  Only the command line has this text. A request holds the value as `deck show --json` prints it,
  so that an editor can send back what it read.
  `parameters.py` reads both and returns the problems.
  Markdown logs them so that a typo does not stop a talk, a command refuses.
- File commands come from the op registry. Hand-written commands join a noun group via `command_group`.
- Submodules register on `main` by being imported.
- Renamed commands stay as hidden pointers in `cli/deprecated.py`,
  including the ones older `setup-git` runs wrote into hooks and `.git/config`.
  A test fails once the package version reaches `REMOVE_IN`.
- `setup-git` rewrites a hook that carries its `Installed by` marker,
  so running it again updates existing clones.
