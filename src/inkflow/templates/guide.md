# How this template works

Each slide is one `Slide(...)` in `deck.py`, in order.
Its files have the slide's name.
This deck has three:

<br>

title
: a plain SVG: `slides/title.svg`. Draw an SVG, add a `Slide` with its name, done.

this slide
: a built-in layout (`content`) with its zone filled from `slides/guide.md`.

diagram
: your own SVG with a parent layout, a zone filled from `slides/diagram.md`, and an animation that reveals the element `box-browser`.

::step::

<br>

See the [docs](https://github.com/ll-nick/inkflow) if you want to learn more about how to use Inkflow.

