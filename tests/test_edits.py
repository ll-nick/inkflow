from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from typing import cast, get_args, get_type_hints

import pytest

from inkflow import Deck, Slide, edits
from inkflow.edits import Edit
from inkflow.logging import collect_logs
from inkflow.provenance import source_location


def _apply(deck: Deck, *changes: Edit) -> Deck:
    @edits.apply(changes)
    def main() -> Deck:
        return deck

    return main()


def _names(deck: Deck) -> list[str]:
    return [slide.name for slide in deck.slides]


def _deck(*names: str) -> Deck:
    return Deck(slides=[Slide(name) for name in names])


class TestApply:
    @pytest.mark.parametrize(
        ("edit", "expected"),
        [
            (edits.Remove("b"), "acd"),
            (edits.Move("a", after="c"), "bcad"),
            (edits.Move("a", before="c"), "bacd"),
            (edits.Move("d", after="a"), "adbc"),
            (edits.Move("d", before="a"), "dabc"),
            (edits.Move("a", after="d"), "bcda"),
            (edits.Add(Slide("x")), "abcdx"),
            (edits.Add(Slide("x"), before="a"), "xabcd"),
            (edits.Add(Slide("x"), after="b"), "abxcd"),
        ],
        ids=repr,
    )
    def test_one_edit(self, edit: Edit, expected: str) -> None:
        assert _names(_apply(_deck(*"abcd"), edit)) == list(expected)

    @pytest.mark.parametrize(
        ("edit", "expected"),
        [
            (edits.Remove("a"), "bc"),
            (edits.Remove("b"), "ac"),
            (edits.Move("c", before="a"), "cab"),
        ],
        ids=repr,
    )
    def test_hidden_slides_count(self, edit: Edit, expected: str) -> None:
        deck = Deck(slides=[Slide("a", visible=False), Slide("b"), Slide("c")])

        assert _names(_apply(deck, edit)) == list(expected)

    def test_edits_apply_in_order(self) -> None:
        moved = _apply(
            _deck(*"abc"),
            edits.Move("a", after="b"),
            edits.Move("c", before="a"),
            edits.Remove("b"),
        )

        assert _names(moved) == ["c", "a"]

    def test_the_original_deck_stays_as_it_is(self) -> None:
        deck = _deck("a", "b")
        slides = list(deck.slides)

        _ = _apply(deck, edits.Remove("a"))

        assert deck.slides == slides
        _ = _apply(deck, edits.Remove("x"), edits.Move("x", after="a"))
        assert edits.skipped(deck) == ()

    def test_slides_keep_where_they_were_written(self) -> None:
        deck = _deck("a", "b")

        edited = _apply(deck, edits.Remove("a"))

        assert source_location(edited) == source_location(deck)
        assert source_location(edited.slides[0]) == source_location(deck.slides[1])

    def test_main_keeps_its_arguments_and_its_name(self) -> None:
        @edits.apply([edits.Remove("a")])
        def main(*srcs: str, title: str) -> Deck:
            deck = _deck(*srcs)
            deck.title = title
            return deck

        deck = main("a", "b", title="Short")

        assert (_names(deck), deck.title) == (["b"], "Short")
        assert main.__name__ == "main"

    def test_every_deck_gets_its_own_added_slide(self) -> None:
        @edits.apply([edits.Add(Slide("x"))])
        def main() -> Deck:
            return _deck("a")

        main().slides[1].title = "Changed"

        assert main().slides[1].title is None

    def test_an_added_slide_with_two_places_is_refused(self) -> None:
        with pytest.raises(ValueError, match="before or after another one, not both"):
            _ = edits.Add(Slide("x"), before="a", after="b")

    def test_later_edits_find_an_added_slide(self) -> None:
        added = edits.Add(Slide("x"), after="a")

        deck = _apply(_deck(*"abc"), added, edits.Move("x", after="b"))

        assert _names(deck) == ["a", "b", "x", "c"]

    def test_a_main_that_returns_nothing_is_refused(self) -> None:
        @edits.apply([])
        def main() -> Deck:
            return None  # pyright: ignore[reportReturnType]

        with pytest.raises(TypeError, match="must return a Deck, not None"):
            _ = main()

    def test_a_slide_class_of_the_author_is_not_initialized_again(self) -> None:
        @dataclass
        class Numbered(Slide):
            def __post_init__(self) -> None:
                self.title: str | None = f"{self.title}!"

        deck = Deck(slides=[Numbered("a", title="A"), Slide("b")])

        edited = _apply(deck, edits.Move("a", after="b"))

        assert type(edited.slides[1]) is Numbered
        assert edited.slides[1].title == "A!"

    @pytest.mark.parametrize(
        ("before", "after", "message"),
        [
            (None, None, "either before or after"),
            ("b", "c", "either before or after"),
            ("a", None, "next to itself"),
        ],
    )
    def test_a_move_without_one_other_slide_is_refused(
        self, before: str | None, after: str | None, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            _ = edits.Move("a", before=before, after=after)


class TestSkipped:
    @pytest.mark.parametrize(
        ("edit", "missing"),
        [
            (edits.Move("x", after="a"), "'x'"),
            (edits.Move("a", after="x"), "'x'"),
            (edits.Add(Slide("d"), after="x"), "'x'"),
        ],
        ids=repr,
    )
    def test_an_edit_without_its_slide_warns_and_the_rest_applies(
        self, edit: Edit, missing: str
    ) -> None:
        with collect_logs(logging.WARNING) as entries:
            deck = _apply(_deck(*"abc"), edit, edits.Remove("b"))

        assert _names(deck) == ["a", "c"]
        (skipped,) = edits.skipped(deck)
        assert skipped.edit is edit
        assert not skipped.moot
        assert f"is skipped: the deck has no slide {missing}. Fix" in skipped.message
        assert "(test_edits.py:" in skipped.message
        assert [entry.message for entry in entries] == [skipped.message]

    def test_edits_of_a_slide_that_is_removed_anyway_are_silent(self) -> None:
        with collect_logs(logging.WARNING) as entries:
            deck = _apply(_deck("a"), edits.Move("x", after="a"), edits.Remove("x"))

        assert [skipped.moot for skipped in edits.skipped(deck)] == [True, True]
        assert entries == []

    @pytest.mark.parametrize(
        "added",
        [edits.Add(Slide("x"), after="gone"), edits.Add(Slide("a"))],
        ids=repr,
    )
    def test_an_added_slide_that_is_removed_anyway(self, added: edits.Add) -> None:
        with collect_logs(logging.WARNING) as entries:
            deck = _apply(_deck("a"), added, edits.Remove(added.changed_slide))

        assert all(skipped.moot for skipped in edits.skipped(deck))
        assert edits.skipped(deck)[0].edit is added
        assert entries == []

    def test_a_lost_place_does_not_matter_for_a_slide_that_is_removed(self) -> None:
        with collect_logs(logging.WARNING) as entries:
            deck = _apply(_deck("b"), edits.Move("b", after="x"), edits.Remove("b"))

        assert _names(deck) == []
        assert [skipped.moot for skipped in edits.skipped(deck)] == [True]
        assert entries == []

    def test_a_slide_that_is_removed_earlier_does_not_make_an_edit_moot(self) -> None:
        deck = _apply(_deck("a", "x"), edits.Remove("x"), edits.Move("x", after="a"))

        assert [skipped.moot for skipped in edits.skipped(deck)] == [False]

    @pytest.mark.parametrize(
        "edit",
        [
            edits.Remove("a"),
            edits.Move("a", after="b"),
            edits.Move("b", before="a"),
        ],
        ids=repr,
    )
    def test_a_name_that_several_slides_share_is_skipped(self, edit: Edit) -> None:
        deck = _apply(_deck("a", "a", "b"), edit)

        assert _names(deck) == ["a", "a", "b"]
        (skipped,) = edits.skipped(deck)
        assert not skipped.moot
        assert "2 slides are called 'a'" in skipped.message

    def test_a_new_slide_whose_name_is_taken_is_skipped(self) -> None:
        with collect_logs(logging.WARNING) as entries:
            deck = _apply(_deck("a", "x"), edits.Add(Slide("x", title="New")))

        assert _names(deck) == ["a", "x"]
        assert deck.slides[1].title is None
        (skipped,) = edits.skipped(deck)
        assert not skipped.moot
        assert "the deck already has a slide 'x'. Give one" in skipped.message
        assert [entry.message for entry in entries] == [skipped.message]

    def test_slides_that_share_a_name_do_not_affect_others(self) -> None:
        deck = _apply(_deck("a", "b", "a"), edits.Remove("b"))

        assert _names(deck) == ["a", "a"]

    def test_edits_skipped_in_an_imported_deck_are_reported(self) -> None:
        with collect_logs(logging.WARNING) as entries:
            inner = _apply(_deck("a"), edits.Move("x", after="a"))
            outer = _apply(inner, edits.Move("y", after="a"))

        assert len(entries) == 2
        assert [s.edit.changed_slide for s in edits.skipped(outer)] == ["x", "y"]

    def test_a_deck_without_edits_skipped_none(self) -> None:
        assert edits.skipped(Deck()) == ()


class TestChange:
    def test_only_what_is_given_changes(self) -> None:
        slide = Slide("a", title="Old", font_size=20, visible=False)
        deck = Deck([slide, Slide("b")], title="Talk", font_size=30)

        changed = _apply(
            deck,
            edits.ChangeSlide("a", title="New", font_size=None),
            edits.ChangeDeck(font_size=None),
        )

        assert changed.slides[0] == Slide("a", title="New", visible=False)
        assert changed.slides[1] is deck.slides[1]
        assert (changed.title, changed.font_size) == ("Talk", None)
        assert (slide.title, deck.font_size) == ("Old", 30)

    @pytest.mark.parametrize("owner", [Slide, Deck])
    def test_its_settings_are_fields_of_what_it_changes(
        self, owner: type[Slide | Deck]
    ) -> None:
        change = edits.ChangeSlide if owner is Slide else edits.ChangeDeck
        own = cast("dict[str, object]", get_type_hints(owner))
        types = cast("dict[str, object]", get_type_hints(change))
        settings = {f.name for f in dataclasses.fields(change) if f.kw_only}

        for name in settings:
            allowed = cast("tuple[object, ...]", get_args(types[name]))
            expected = cast("tuple[object, ...]", get_args(own[name])) or (own[name],)
            assert set(allowed) - {edits.Unchanged} == set(expected), name

    def test_a_value_that_cannot_be_right_is_refused(self) -> None:
        with pytest.raises(ValueError, match=r"^test_edits\.py:\d+: layout 'a/b'"):
            _ = edits.ChangeSlide("a", svg="a/b")
        with pytest.raises(ValueError, match="footer"):
            _ = edits.ChangeDeck(overlays="footer")

    def test_a_slide_that_is_gone_is_skipped(self) -> None:
        deck = _apply(_deck("a"), edits.ChangeSlide("x", title="New"))

        assert [entry.moot for entry in edits.skipped(deck)] == [False]
