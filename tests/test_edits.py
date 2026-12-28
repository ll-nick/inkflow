from __future__ import annotations

import logging
from dataclasses import dataclass

import pytest

from inkflow import Deck, Slide, edits
from inkflow.edits import Edit
from inkflow.ids import slide_ids
from inkflow.logging import collect_logs
from inkflow.provenance import source_location


def _apply(deck: Deck, *changes: Edit) -> Deck:
    @edits.apply(changes)
    def main() -> Deck:
        return deck

    return main()


def _ids(deck: Deck) -> list[str]:
    return slide_ids(deck.slides)


def _deck(*srcs: str) -> Deck:
    return Deck(slides=[Slide(src) for src in srcs])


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
        ],
        ids=repr,
    )
    def test_one_edit(self, edit: Edit, expected: str) -> None:
        assert _ids(_apply(_deck(*"abcd"), edit)) == list(expected)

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

        assert _ids(_apply(deck, edit)) == list(expected)

    def test_edits_apply_in_order(self) -> None:
        moved = _apply(
            _deck(*"abc"),
            edits.Move("a", after="b"),
            edits.Move("c", before="a"),
            edits.Remove("b"),
        )

        assert _ids(moved) == ["c", "a"]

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

        assert (_ids(deck), deck.title) == (["b"], "Short")
        assert main.__name__ == "main"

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
        ],
        ids=repr,
    )
    def test_an_edit_without_its_slide_warns_and_the_rest_applies(
        self, edit: Edit, missing: str
    ) -> None:
        with collect_logs(logging.WARNING) as entries:
            deck = _apply(_deck(*"abc"), edit, edits.Remove("b"))

        assert _ids(deck) == ["a", "c"]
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

    def test_a_lost_place_does_not_matter_for_a_slide_that_is_removed(self) -> None:
        with collect_logs(logging.WARNING) as entries:
            deck = _apply(_deck("b"), edits.Move("b", after="x"), edits.Remove("b"))

        assert _ids(deck) == []
        assert [skipped.moot for skipped in edits.skipped(deck)] == [True]
        assert entries == []

    def test_a_slide_that_is_removed_earlier_does_not_make_an_edit_moot(self) -> None:
        deck = _apply(_deck("a", "x"), edits.Remove("x"), edits.Move("x", after="a"))

        assert [skipped.moot for skipped in edits.skipped(deck)] == [False]

    @pytest.mark.parametrize(
        "edit",
        [
            edits.Remove("a"),
            edits.Remove("a-2"),
            edits.Move("a", after="b"),
            edits.Move("b", before="a"),
        ],
        ids=repr,
    )
    def test_a_name_that_several_slides_share_is_skipped(self, edit: Edit) -> None:
        deck = _apply(_deck("a", "a", "b"), edit)

        assert _ids(deck) == ["a", "a-2", "b"]
        (skipped,) = edits.skipped(deck)
        assert not skipped.moot
        assert "2 slides are called 'a'. Give them an id" in skipped.message

    def test_an_id_that_is_also_the_name_of_a_file_is_shared(self) -> None:
        deck = Deck(slides=[Slide("a"), Slide("b", id="a")])

        assert len(edits.skipped(_apply(deck, edits.Remove("a")))) == 1

    def test_slides_that_share_a_name_do_not_affect_others(self) -> None:
        deck = _apply(_deck("a", "b", "a"), edits.Remove("b"))

        assert _ids(deck) == ["a", "a-2"]

    def test_edits_skipped_in_an_imported_deck_are_reported(self) -> None:
        with collect_logs(logging.WARNING) as entries:
            inner = _apply(_deck("a"), edits.Move("x", after="a"))
            outer = _apply(inner, edits.Move("y", after="a"))

        assert len(entries) == 2
        assert [s.edit.slide for s in edits.skipped(outer)] == ["x", "y"]

    def test_a_deck_without_edits_skipped_none(self) -> None:
        assert edits.skipped(Deck()) == ()
