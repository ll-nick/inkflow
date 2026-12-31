# HTTP API

External editors can change a deck through the running server.
They use the same operations as the [commands](cli.md).

```bash
inkflow serve --allow-edits
```

The API is experimental.
Its version `v0` can change in any release.

## Requests

Every operation is a `POST` to `/api/v0/` and its name, with the fields as a JSON object:

```bash
curl http://localhost:7777/api/v0/slide.set \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"slide": "intro", "title": "Hello", "transition": {"type": "Push", "fields": {"direction": "right"}}}'
```

The response is what the command prints with `--json`.
A request can be up to 1 MiB and needs a `Content-Length`, which clients usually add.
A changed deck then reloads in the browser as after any other edit.

| Operation | Fields |
|---|---|
| `deck.show` | |
| `deck.set` | `title`, `transition`, `overlays`, `mode`, `font_size`, `embed_fonts`, `reset` |
| `deck.merge-edits` | |
| `slide.add` | **`name`**, `svg`, `md`, `notes`, `title`, `before`, `after` |
| `slide.set` | **`slide`**, `svg`, `md`, `notes`, `title`, `transition`, `overlays`, `visible`, `font_size`, `reset` |
| `slide.move` | **`slide`**, `before`, `after` |
| `slide.duplicate` | **`slide`**, `name`, `before`, `after` |
| `slide.remove` | **`slides`** |
| `layout.list` | |
| `parent.get` | `files` |
| `parent.set` | **`file`**, **`parent`** |
| `parent.strip` | `files` |
| `svg.new` | **`file`**, `parent` |
| `svg.sync` | `files`, `mode` |
| `svg.clean` | `files` |
| `svg.cleaned` | **`file`** |
| `svg.colorize` | `files`, `mode` |
| `svg.label2id` | `files`, `all_tags`, `refs` |
| `theme.palette` | `mode` |

Fields in bold are required.
They mean the same as the arguments and options of the command, with these differences:

- `transition` and `overlays` have the shape that `deck.show` returns.
- `overlays`, `slides`, `files` and `reset` are lists. `reset` takes the names of other fields.
- A field that is `null` counts as not given.
- Paths start at the folder of `deck.py`.
  Files to work on, Markdown and notes have to be inside that folder.

## Errors

An error is a JSON object with the message in `error`.

| Status | Meaning |
|---|---|
| 400 | The request is wrong, or the operation is not possible. |
| 401 | The token is missing or wrong. |
| 404 | There is no such operation, or the server runs without `--allow-edits`. |
| 405 | The request is not a `POST`. |
| 409 | A file changed while the operation ran. Nothing was written, so try again. |
| 500 | Something unexpected went wrong in Inkflow or `deck.py`. |

## The token

Every request needs the token in its `Authorization` header.
It keeps other web pages and other computers from changing your deck.
The server makes up a new one at each start and shows it in the terminal.
An editor that starts the server can choose the token itself with the environment variable `INKFLOW_API_TOKEN`.

!!! warning "On a shared network"

    With `--host 0.0.0.0`, other computers can reach the server, and HTTP is not encrypted.
    Someone who can read the network traffic can also read the token, and then change your deck.
    Use an SSH tunnel, a VPN or a reverse proxy with HTTPS on a network you do not trust.
