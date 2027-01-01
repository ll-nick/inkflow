# Markdown content

A Markdown file with a slide's name fills the slide's [zones](slides.md#zones):

```python
from inkflow import Deck, Slide


def main() -> Deck:
    return Deck(
        slides=[
            Slide("intro", svg="content"),
        ]
    )
```

This slide uses `slides/intro.md`.
To use another file, write its path relative to `deck.py`, such as `md=Path("text/intro.md")`.
A string, such as `md="# Title\n\nBody"`, is the Markdown itself.

Here `"content"` happens to be a [built-in layout](../design/layouts.md#built-in-layouts),
but Markdown does not require one.
It fills whatever zones the slide's SVG defines.

## Where the content goes

inkflow routes a Markdown file into zones in two ways.

### Automatic

With no markers at all:

- a leading `# H1` goes to `zone-title`
- an `## H2` immediately after it goes to `zone-subtitle`
- everything else goes to the [default zone](../design/layouts.md#the-default-zone)

```markdown
# My slide title
## Optional subtitle

The body content goes here.
```

### Explicit markers

`::zone-name::` routes everything after it to that zone,
until the next marker:

```markdown
::left::

## Left column

Content for the left side.

::right::

## Right column

Content for the right side.
```

A marker stands on a line of its own.
It has no effect inside a code block or an HTML comment.

Explicit markers always win over the automatic routing.

### Comments

An HTML comment does not appear on the slide.
Use it for a reminder, or to leave out a part of the slide for a while:

```markdown
# My slide title

<!--
::step::

Maybe next time.
-->
```

## Alignment inside a zone

Zone markers take optional `key=value` parameters:

```markdown
::content align=center valign=center padding=60::

Horizontally and vertically centered, with 60 units of padding.
```

| Parameter | Values | Controls |
|---|---|---|
| `align` | `left`, `center`, `right`, `justify` | Horizontal text alignment |
| `valign` | `top`, `center`, `bottom` | Vertical position of the content block |
| `padding` | number, in SVG user units | Inner spacing on all sides |

All three are optional and combine freely.
Anything else is ignored with a warning.

These are the most specific of three layers.
A marker parameter beats a CSS variable set in the layout SVG,
which beats the built-in default (`left`, `top`, `0`):

```css
/* in the layout SVG's <defs><style> — applies to every slide using it */
#zone-title   { --inkflow-valign: center; }
#zone-content { --inkflow-padding: 40px; }
```

From `deck.py`, pass `align`, `valign` and `padding` to
[`TextBox`](../reference/manifest.md#inkflow.manifest.TextBox) instead.

## Revealing content in steps

`::step::` and `::steps::` split a zone into chunks that appear on successive keypresses.
They share one timeline with the slide's animations,
so they are covered together on [Steps](steps.md#markdown-reveals).

## Code blocks

Fenced code blocks are syntax-highlighted automatically with Pygments.
Write a standard fence with a language tag, and nothing else is needed:

````markdown
```python
def greet(name: str) -> str:
    return f"Hello, {name}!"
```
````

A `{…}` spec after the language name walks the block line by line as you advance,
which is a step feature: see [code walkthroughs](steps.md#code-walkthroughs).

## Images

Standard Markdown syntax works:

```markdown
![A diagram](assets/diagram.png)
```

**A path resolves relative to the file it is written in.**
This is what every editor already assumes, so there is no separate convention:

| Reference in | Points at |
|---|---|
| `![](assets/diagram.png)` in `slides/intro.md` | `slides/assets/diagram.png` |
| `<image href="../assets/diagram.png">` in `slides/intro.svg` | `assets/diagram.png` |
| `Image("assets/diagram.png")` in `deck.py` | `assets/diagram.png` |

A slide SVG keeps rendering in Inkscape
and a Markdown file keeps previewing in your editor.

The file itself must live inside the project directory,
or inside the active theme's asset directory.
Anything outside both cannot be served or exported,
and is reported as a warning naming the file and the reference.
To use a directory elsewhere, symlink it in:

```bash
ln -s ../shared/assets assets
```

Local files are copied into the output of
[`inkflow build` and `inkflow export`](../presenting/export.md).
Remote `https://` and `data:` URIs are left alone.

## Linking to another slide

A link with the `slide:` scheme jumps to the slide with that name:

```markdown
See the [architecture overview](slide:overview) for the full picture.
```

Clicking it cuts straight to that slide at its first step,
and the browser's Back button returns you.

If the name contains a space, put the target in angle brackets:
`[results](<slide:first results>)`.
A link to a name that no slide has is left inert.

## Speaker notes

`::notes::` routes everything after it to the speaker notes
rather than onto the slide:

```markdown
# My slide title

The visible slide body goes here.

::notes::

These are my private notes. They support **Markdown** and appear
only in the presenter panel.
```

Or write them in a file of their own, `notes/<name>.md`,
which is found by the slide's name.
`notes=` in `deck.py` replaces that file:

```python
from pathlib import Path

from inkflow import Slide

Slide("title", notes="Remember to greet the audience.")
Slide("bullets", svg="content", notes=Path("notes/shared.md"))
```

A `Path` is a file, a string is the text itself.
In every case the content is rendered as Markdown.
When a slide also has a `::notes::` marker, the two are concatenated,
with the marker's text last.

Notes show in the [presenter panel](../presenting/presenter-panel.md).
