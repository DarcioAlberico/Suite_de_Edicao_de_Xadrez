"""The layer's words on the page the glyph reader read."""

from __future__ import annotations

import pytest

from caissa.ingest.pdf.geometry import PageFrame
from caissa.ingest.pdf.layer_words import with_layer_words
from caissa.ingest.pdf.textlayer import PageText, TextLine, TextSpan

ENG = ("eng",)


def _page(*rows: str | tuple[TextSpan, ...]) -> PageText:
    lines = []
    for i, row in enumerate(rows):
        box = (50.0, 100.0 + 20 * i, 350.0, 112.0 + 20 * i)
        spans = row if isinstance(row, tuple) else (TextSpan(text=row, box=box),)
        lines.append(TextLine(box=box, spans=spans, block_index=i))
    return PageText(frame=PageFrame(0, 400.0, 600.0), lines=tuple(lines))


def _layer(*rows: str) -> list[tuple[float, float, float, float, str]]:
    return [(50.0 + 20 * k, 101.0 + 20 * i, 68.0 + 20 * k, 111.0 + 20 * i, word)
            for i, row in enumerate(rows) for k, word in enumerate(row.split())]


def _mended(read: str, layer: str) -> str:
    return with_layer_words(_page(read), _layer(layer), ENG).lines[0].text


@pytest.mark.parametrize(("read", "layer", "expected"), [
    ("with his rcok, but", "with his rook, but", "with his rook, but"),
    ("disldgeßlack's rcok from", "dislodge Black's rook from", "dislodge Black's rook from"),
    ("afunnyand sharp line", "a funny and sharp line", "a funny and sharp line"),
    ("the queeningofthepawn now", "the queening of the pawn now", "the queening of the pawn now"),
    ("the a.file is open", "the a-file is open", "the a-file is open"),
])
def test_a_word_only_the_layer_has_is_taken(read, layer, expected):
    assert _mended(read, layer) == expected


@pytest.mark.parametrize(("read", "layer", "expected"), [
    # Letters that touch, and digits for letters.
    ("with his r(mk.", "with his rook.", "with his rook."),
    ("took t(m long", "took too long", "took too long"),
    ("áe recipr∞a1 zugzwang", "the reciprocal zugzwang", "the reciprocal zugzwang"),
    ("first of a11, f6rther", "first of all, further", "first of all, further"),
    ("()ne special type", "One special type", "One special type"),
])
def test_what_the_reader_garbles_by_habit_is_known(read, layer, expected):
    assert _mended(read, layer) == expected


@pytest.mark.parametrize(("read", "layer"), [
    ("see diagram43 now", "see diagram now"),  # the number ran into the word
    ("after f6 here", "after is here"),
    ("the darksquared bishop", "the dark bishop"),
    ("line B1) wins", "line Bl) wins"),
])
def test_a_number_or_a_square_is_not_taken_for_a_garbled_word(read, layer):
    assert _mended(read, layer) == read


#: A line that leaves no doubt of which reading is the better.
_BAD, _GOOD = "the pesition with transpesing", "the position with transposing"


@pytest.mark.parametrize(("read", "layer", "expected"), [
    ("bot luckily", "but luckily", "but luckily"),
    ("he Then plays", "he then plays", "he then plays"),
    ("However' the win. even", "However, the win, even", "However, the win, even"),
    ("a draw or else", "a draw, or else", "a draw, or else"),
    ("that White s knight", "that White's knight", "that White's knight"),
    # Not even so: a closed quotation, an accent, a mark nobody lost.
    ("the 'tourney' was", "the 'tourney, was", "the 'tourney' was"),
    ("the São Paulo", "the Sao Paulo", "the São Paulo"),
    ("it ends. Then", "it ends Then", "it ends. Then"),
])
def test_the_better_reading_of_the_page_settles_the_doubts(read, layer, expected):
    page = with_layer_words(_page(_BAD, read), _layer(_GOOD, layer), ENG)
    assert page.lines[1].text == expected
    worse = with_layer_words(_page(_GOOD, read), _layer(_BAD, layer), ENG)
    assert worse.lines[1].text == read


@pytest.mark.parametrize(("read", "layer"), [
    # The reader's is a word already, and nothing says the layer is better.
    ("with his book but", "with his rook but"),
    # Neither is one, or the two do not look alike.
    ("the Zqvrt line", "the Zqvkt line"),
    ("the xqzw lime", "the bishop line"),
    ("♔ v X", "♔ v ll"),
    # A word of the layer's too many, or one missing.
    ("he exacxly knew", "he rived exactly knew"),
    ("the queeningofthepawn now", "the of the pawn now"),
    # A move, a figurine, a lost glyph.
    ("then ♗el+ wins", "then tel+ wins"),
    ("play 1 ♔d6? now", "play 1 \ufffdd6? now"),
])
def test_everything_else_stays_as_read(read, layer):
    assert _mended(read, layer) == read


def test_the_misread_move_number_beside_a_word_is_not_eaten():
    assert _mended("ampie l ♔e1 ♔e3", "ample 1 \ufffde1 \ufffde3") == "ample l ♔e1 ♔e3"


def test_a_word_broken_at_the_end_of_the_line_is_judged_whole():
    page = with_layer_words(_page("this pr", "sition is lost"),
                            _layer("this po-", "sition is lost"), ENG)
    assert [line.text for line in page.lines] == ["this po-", "sition is lost"]


@pytest.mark.parametrize(("read", "layer", "expected"), [
    ("when fle two", "when the two", "when the two"),
    ("wins the nmk) 7", "wins the rook) 7", "wins the rook) 7"),
    (")r final", "Our final", "Our final"),
])
def test_between_equals_the_word_need_not_look_alike(read, layer, expected):
    assert _mended(f"{read} pesition", f"{layer} position") == f"{expected} position"


@pytest.mark.parametrize(("above", "layer_above", "read", "layer", "expected"), [
    ("this is a re-", "this is a re-", "cipr∞a1 zugzwang", "ciprocal zugzwang",
     "ciprocal zugzwang"),
    ("it is possi-", "it is possi-", "b1e) ♘c5+", "ble) �c5+", "ble) ♘c5+"),
    # The layer's halves make no word, or there is nothing broken above.
    ("this is a zq-", "this is a zq-", "cipr∞al zugzwang", "ciprocal zugzwang",
     "cipr∞al zugzwang"),
    ("it is so", "it is so", "a1) ♘c5+", "al) �c5+", "a1) ♘c5+"),
])
def test_the_rest_of_a_broken_word_is_judged_with_its_head(
        above, layer_above, read, layer, expected):
    page = with_layer_words(_page(above, read), _layer(layer_above, layer), ENG)
    assert page.lines[1].text == expected


def test_a_hyphen_read_as_a_full_stop_comes_back():
    page = with_layer_words(_page("first moves of Do.", "brescu's line"),
                            _layer("first moves of Do-", "brescu's line"), ENG)
    assert page.lines[0].text == "first moves of Do-"


def test_rn_that_both_readings_took_for_m():
    line = "the altemative: Tum to the comer, or come home"
    assert _mended(line, line) == "the alternative: Turn to the corner, or come home"
    spanish = with_layer_words(_page("hay que comer"), _layer("hay que comer"), ("spa",))
    assert spanish.lines[0].text == "hay que comer"


def test_a_word_the_reader_already_joined_is_not_broken_again():
    page = with_layer_words(_page("a mistake allowing", "the draw"),
                            _layer("a mistake al-", "lowing the draw"), ENG)
    assert [line.text for line in page.lines] == ["a mistake allowing", "the draw"]


def test_the_styles_of_the_line_are_kept():
    box = (50.0, 100.0, 350.0, 112.0)
    page = _page((TextSpan(text="with his ", box=box), TextSpan(text="rcok", box=box, bold=True),
                  TextSpan(text=" now", box=box)))
    spans = with_layer_words(page, _layer("with his rook now"), ENG).lines[0].spans
    assert [(s.text, s.bold) for s in spans] == [
        ("with his ", False), ("rook", True), (" now", False)]


def test_a_page_without_a_layer_is_left_alone():
    page = _page("with his rcok")
    assert with_layer_words(page, [], ENG) == page
