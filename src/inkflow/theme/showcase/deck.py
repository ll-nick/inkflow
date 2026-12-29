from inkflow import Deck, Image, MediaFit, Slide, transitions


def main() -> Deck:
    return Deck(
        transition=transitions.Crossfade(),
        slides=[
            Slide(
                "cover",
                svg="cover",
                zones={
                    "media": Image(
                        "https://images.unsplash.com/photo-1560237731-890b122a9b6c?q=80&w=1740&auto=format&fit=crop&ixlib=rb-4.1.0&ixid=M3wxMjA3fDB8MHxwaG90by1wYWdlfHx8fGVufDB8fHx8fA%3D%3D",
                        alt_src="https://images.unsplash.com/photo-1428908728789-d2de25dbd4e2?q=80&w=1740&auto=format&fit=crop&ixlib=rb-4.1.0&ixid=M3wxMjA3fDB8MHxwaG90by1wYWdlfHx8fGVufDB8fHx8fA%3D%3D",
                        fit=MediaFit.COVER,
                    )
                },
            ),
            Slide("content", svg="content"),
            Slide("section", svg="section"),
            Slide("center", svg="center"),
            Slide("two-cols", svg="two-cols"),
            Slide("fact", svg="fact"),
            Slide("quote", svg="quote"),
            Slide(
                "media-left",
                svg="media-left",
                zones={
                    "media": Image(
                        "https://images.unsplash.com/photo-1560237731-890b122a9b6c?q=80&w=1740&auto=format&fit=crop&ixlib=rb-4.1.0&ixid=M3wxMjA3fDB8MHxwaG90by1wYWdlfHx8fGVufDB8fHx8fA%3D%3D",
                        fit=MediaFit.COVER,
                    )
                },
            ),
            Slide(
                "media-right",
                svg="media-right",
                zones={
                    "media": Image(
                        "https://images.unsplash.com/photo-1560237731-890b122a9b6c?q=80&w=1740&auto=format&fit=crop&ixlib=rb-4.1.0&ixid=M3wxMjA3fDB8MHxwaG90by1wYWdlfHx8fGVufDB8fHx8fA%3D%3D",
                        fit=MediaFit.COVER,
                    )
                },
            ),
            Slide("end", svg="end"),
        ],
    )
