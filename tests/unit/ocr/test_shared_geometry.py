"""The two geometry rules every engine and every comparison shares."""

from __future__ import annotations

import pytest

from caissa.ocr.engines.base import interpolated_words
from caissa.ocr.types import BBox, rect_iou


@pytest.mark.parametrize(("other", "expected"), [
    ((0, 0, 4, 2), 1.0),
    ((2, 0, 6, 2), 1 / 3),
    ((1, 1, 3, 3), 2 / 10),
    ((4, 0, 8, 2), 0.0),  # touching sides share no area
    ((0, 2, 4, 4), 0.0),
    ((9, 9, 10, 10), 0.0),
    ((9, 0, 12, 2), 0.0),  # apart in one direction only
    ((2, 1, 2, 1), 0.0),  # an empty rectangle is nowhere
])
def test_overlap_is_the_shared_area_over_the_whole(other, expected):
    assert rect_iou((0, 0, 4, 2), other) == pytest.approx(expected)
    assert rect_iou(other, (0, 0, 4, 2)) == pytest.approx(expected)


def test_two_empty_rectangles_share_nothing():
    assert rect_iou((1, 1, 1, 1), (1, 1, 1, 1)) == 0.0
    assert rect_iou((1, 1, 1, 3), (1, 1, 1, 3)) == 0.0
    assert rect_iou((1, 1, 3, 1), (1, 1, 3, 1)) == 0.0


def test_words_take_the_share_of_the_line_their_letters_take():
    words = interpolated_words("1.e4  e5 e5", BBox(100, 50, 110, 20), 0.8, 7)
    assert [word.text for word in words] == ["1.e4", "e5", "e5"]
    assert [(word.box.x0, word.box.x1) for word in words] == [
        pytest.approx((100, 140)), pytest.approx((160, 180)), pytest.approx((190, 210))]
    assert [(word.line_index, word.word_index) for word in words] == [(7, 0), (7, 1), (7, 2)]
    assert [char.box.x0 for char in words[1].chars] == pytest.approx([160, 170])
    assert {(word.block_index, word.paragraph_index) for word in words} == {(0, 0)}
    assert all(c.inherited_confidence and c.confidence == 0.8 and c.box.w == pytest.approx(10)
               and (c.box.y0, c.box.h) == (50, 20) for w in words for c in w.chars)


def test_a_line_without_words_has_none():
    assert interpolated_words("", BBox(0, 0, 10, 10), 0.8, 0) == ()
    assert interpolated_words("   ", BBox(0, 0, 10, 10), 0.8, 0) == ()
