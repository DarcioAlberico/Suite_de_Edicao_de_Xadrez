"""Page layout: columns, reading order, furniture, footnotes, captions.

Synthetic pages first, because a hand-built page has an unarguable answer: this
file decides where the columns are, so it knows what reading order is correct.

Then real corpus pages, because a synthetic page is always cleaner than a book.
The corpus half asserts on properties that survive OCR noise — the column
count, the running head being removed, the printed folio being found — rather
than on exact strings, which would make the test a transcription check.
"""

from __future__ import annotations

import pytest

from caissa.ocr.layout.analyze import (
    LayoutConfig,
    LayoutInput,
    LayoutLine,
    RunningFurnitureDetector,
    analyze_document,
    analyze_page,
    body_font_size,
    detect_columns,
    fingerprint,
    is_page_number,
    is_score_row,
    lines_from_pdf_page,
)
from caissa.ocr.types import BBox, RegionKind

from .conftest import requires_pymupdf

PAGE = BBox.from_edges(0.0, 0.0, 600.0, 800.0)
LINE_H = 12.0


def line(text: str, x: float, y: float, *, width: float | None = None,
         size: float = 10.0) -> LayoutLine:
    """A line box at a chosen place, with a width that follows the text."""
    w = width if width is not None else 5.0 * max(len(text), 1)
    return LayoutLine(box=BBox.from_edges(x, y, x + w, y + LINE_H),
                      text=text, font_size=size)


def two_column_page(*, rows: int = 20, gutter: float = 40.0,
                    head: str | None = "CHAPTER FOUR",
                    folio: str | None = "57") -> LayoutInput:
    """Two columns of ``rows`` lines each, plus optional furniture.

    Left column carries ``L00``..; right column ``R00``.., so the correct
    reading order is every ``L`` then every ``R`` — checkable at a glance and
    impossible to satisfy by accident with a naive top-to-bottom sort.
    """
    left_x, right_x = 50.0, 50.0 + 230.0 + gutter
    lines: list[LayoutLine] = []
    if head is not None:
        lines.append(line(head, 220.0, 20.0))
    if folio is not None:
        lines.append(line(folio, 540.0, 20.0))
    top = 70.0
    for i in range(rows):
        y = top + i * (LINE_H + 6.0)
        lines.append(line(f"L{i:02d} the rook belongs behind the pawn",
                          left_x, y, width=230.0))
        lines.append(line(f"R{i:02d} and the defender simply waits",
                          right_x, y, width=230.0))
    return LayoutInput(page_box=PAGE, lines=tuple(lines))


def body_indices(layout, prefix: str) -> list[str]:
    return [layout.lines[i].text.split()[0] for i in layout.order
            if layout.lines[i].text.startswith(prefix)]


# --------------------------------------------------------------------------- #
# Small pieces
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("text,expected", [
    ("57", True), ("  128  ", True), ("- 42 -", True), ("[9]", True),
    ("xiv", True), ("XVII", True),
    ("1.e4 e5", False), ("Chapter 4", False),
    ("The rook", False), ("2024", True),
    # Documented and deliberate: an empty line in the margin is furniture
    # whichever way it is classified, so the predicate says True.
    ("", True), ("   ", True),
])
def test_is_page_number(text, expected):
    assert is_page_number(text) is expected


def test_fingerprint_ignores_the_folio_but_not_the_words():
    """A running head is the same words with a different number every page."""
    assert fingerprint("CHAPTER FOUR   57") == fingerprint("CHAPTER FOUR   58")
    assert fingerprint("CHAPTER FOUR") != fingerprint("CHAPTER FIVE")


def test_body_font_size_is_the_dominant_size_not_the_mean():
    """One 28 pt heading must not drag the body size up."""
    lines = [line("heading", 50.0, 20.0, size=28.0)]
    lines += [line(f"body {i}", 50.0, 60.0 + 14.0 * i, size=10.0)
              for i in range(30)]
    assert body_font_size(lines) == pytest.approx(10.0, abs=0.5)


# --------------------------------------------------------------------------- #
# Columns
# --------------------------------------------------------------------------- #


def test_two_columns_are_found():
    # No furniture: a running head sits inside a column's x-range and would be
    # counted as one of its lines, which is a question for analyze_page and not
    # for the column finder.
    page = two_column_page(head=None, folio=None)
    columns = detect_columns(page.lines, page.page_box, LayoutConfig())
    assert len(columns) == 2
    left, right = columns
    assert left.box.x1 <= right.box.x0
    assert len(left.line_indices) == len(right.line_indices) == 20


_SCORE = [("21. Tel—dl", "Lc8—d7"), ("22. Tdl—d2", "h5—h4"), ("23. Dg3—g4", "Pe7—f5"),
          ("24. Ld3Xf 5", "e6xf 5"), ("25. Dg4—f 3", "Dd8—b6f"), ("26. Kgl—hl", "0—0—0")]


def _score_at(x: float, rows=_SCORE) -> list[LayoutLine]:
    return [line(text, x + dx, 70.0 + 18.0 * i, width=70.0)
            for i, row in enumerate(rows) for dx, text in zip((0.0, 120.0), row, strict=True)]


def test_the_gap_between_whites_moves_and_blacks_is_not_a_gutter():
    """Mieses, *Blind Schaken*, p. 39: two columns of the page, a score in each."""
    lines = [*_score_at(50.0), *_score_at(330.0)]
    columns = detect_columns(lines, PAGE)
    assert [len(c.line_indices) for c in columns] == [12, 12]


@pytest.mark.parametrize("rows", [
    [(f"{n}. Qh{n}+", f"{n + 20}. Rf{n}") for n in range(1, 8)],  # two lists of answers
    [(f"{n}", f"Qh{n}+ Kf8 wins") for n in range(1, 8)],  # the number apart from its text
    [(f"The rook on e{n} is", f"waiting for d{n}") for n in range(1, 8)],  # prose
])
def test_a_gutter_with_no_score_across_it_stays(rows):
    assert len(detect_columns(_score_at(50.0, rows), PAGE)) == 2


@pytest.mark.parametrize(("left", "right", "row"), [
    ("10. ", "Pf3xd4 Pd7—c5", True), ("11.", "Tfl—el Lc8—d7", True),
    ("24 . ....", "b4Xe3", True), ("27. c3—c4", ".......", True), ("9.", "o_o d7—d6", True),
    ("1.", "pc7. Da4. 8 varianten van de", False), ("2.", "Pf6—d5 7. Pf3Xe5", False),
    ("1.", "Belgrade Gambit", False), ("21. Nf3", "37. Qg6", False),
    ("1. e4", "Weiß steht gut", False), ("2.", "Bauern - Endspiele", False),
])
def test_the_cells_of_a_score_are_told_from_a_numbered_title(left, right, row):
    assert is_score_row(left, right) is row


def test_a_single_column_page_is_one_column():
    lines = tuple(line(f"line {i} of ordinary prose across the measure",
                       50.0, 60.0 + 20.0 * i, width=500.0) for i in range(25))
    columns = detect_columns(lines, PAGE, LayoutConfig())
    assert len(columns) == 1


def test_a_narrow_gutter_is_not_a_gutter():
    """Word spacing must not be mistaken for a column break."""
    page = two_column_page(gutter=4.0)
    columns = detect_columns(page.lines, page.page_box, LayoutConfig())
    assert len(columns) == 1, [(c.box.x0, c.box.x1) for c in columns]


def test_a_spanning_heading_does_not_destroy_the_gutter():
    """A full-width line crosses both columns; a naive projection loses the
    gutter entirely because of it."""
    page = two_column_page()
    lines = list(page.lines)
    lines.insert(2, line("A FULL WIDTH SECTION HEADING", 50.0, 50.0,
                         width=500.0, size=14.0))
    columns = detect_columns(tuple(lines), PAGE, LayoutConfig())
    assert len(columns) == 2


def test_column_count_is_capped():
    config = LayoutConfig(max_columns=2)
    lines: list[LayoutLine] = []
    for c in range(4):
        for i in range(12):
            lines.append(line(f"c{c} line {i}", 20.0 + c * 150.0,
                              60.0 + 20.0 * i, width=110.0))
    columns = detect_columns(tuple(lines), PAGE, config)
    assert len(columns) <= 2


def test_too_few_lines_gives_one_column_covering_the_page():
    """Fewer than four lines is not enough evidence for a gutter, and the
    honest answer is one column, not zero."""
    assert len(detect_columns((), PAGE, LayoutConfig())) == 1
    assert len(detect_columns((line("solitary", 50.0, 400.0),), PAGE,
                              LayoutConfig())) == 1


# --------------------------------------------------------------------------- #
# Reading order
# --------------------------------------------------------------------------- #


def test_reading_order_finishes_a_column_before_starting_the_next():
    """The property that a top-to-bottom sort gets wrong on every book."""
    layout = analyze_page(two_column_page())
    assert layout.column_count == 2

    order = [layout.lines[i].text.split()[0] for i in layout.order]
    body = [tag for tag in order if tag[0] in "LR"]
    assert body == [f"L{i:02d}" for i in range(20)] + \
                   [f"R{i:02d}" for i in range(20)], body[:6]


def test_reading_order_within_a_column_is_top_to_bottom():
    layout = analyze_page(two_column_page())
    assert body_indices(layout, "L") == [f"L{i:02d}" for i in range(20)]


def test_body_text_joins_in_reading_order():
    layout = analyze_page(two_column_page())
    text = layout.body_text()
    assert text.index("L00") < text.index("L19") < text.index("R00")


def test_a_spanning_heading_is_read_before_both_columns():
    page = two_column_page(head=None, folio=None)
    lines = [line("A SECTION HEADING", 50.0, 45.0, width=500.0, size=16.0)]
    lines += list(page.lines)
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=tuple(lines)))
    order = [layout.lines[i].text for i in layout.order]
    assert order[0].startswith("A SECTION HEADING"), order[:3]


def _tags(page: LayoutInput) -> list[str]:
    layout = analyze_page(page)
    assert layout.column_count == 2
    return [layout.lines[i].text.split()[0] for i in layout.order]


def _column(tag: str, x: float, rows: range) -> list[LayoutLine]:
    return [line(f"{tag}{i:02d} text", x, 70.0 + 16.0 * i, width=230.0) for i in rows]


def test_the_hole_a_diagram_leaves_does_not_cut_across_the_columns():
    """Caldeira p. 26: text under a diagram came out after the right column."""
    left = _column("L", 50.0, range(12, 30))
    right = _column("R", 320.0, range(8)) + _column("R", 320.0, range(24, 30))
    boards = (BBox.from_edges(60.0, 70.0, 250.0, 255.0),
              BBox.from_edges(330.0, 205.0, 520.0, 450.0))
    tags = _tags(LayoutInput(page_box=PAGE, lines=tuple(left + right), diagrams=boards))
    assert tags == [ln.text.split()[0] for ln in left + right]


def test_a_folio_in_the_gutter_does_not_interleave_the_columns():
    """Gambit p. 116: the folio read "1 16" stayed in the text."""
    page = two_column_page(head=None, folio=None)
    folio = line("1 16", 285.0, max(ln.box.y1 for ln in page.lines) + 4.0, width=30.0)
    tags = _tags(LayoutInput(page_box=PAGE, lines=(*page.lines, folio)))
    assert tags == [f"{side}{i:02d}" for side in "LR" for i in range(20)] + ["1"]


@pytest.mark.parametrize("separator", ["heading", "diagram"])
def test_what_spans_the_gutter_parts_the_columns(separator):
    top = _column("L", 50.0, range(8)) + _column("R", 320.0, range(8))
    low = _column("L", 50.0, range(20, 28)) + _column("R", 320.0, range(20, 28))
    between, boards = [], ()
    if separator == "heading":
        between = [line("HEADING", 220.0, 300.0, width=160.0)]
    else:
        boards = (BBox.from_edges(200.0, 210.0, 400.0, 380.0),)
    lines = (*low, *between, *top)
    tags = _tags(LayoutInput(page_box=PAGE, lines=lines, diagrams=boards))
    assert tags == [ln.text.split()[0] for ln in (*top, *between, *low)]


@pytest.mark.parametrize(("gap", "last"), [(60.0, "N"), (4.0, "R")])
def test_the_notes_of_the_left_column_come_after_the_right_one(gap, last):
    """Small print right under the text of its column is not a note of the page."""
    body = _column("L", 50.0, range(36)) + _column("R", 320.0, range(20))
    foot = max(ln.box.y1 for ln in body) + gap
    notes = [line(f"N{i} note", 50.0, foot + 10.0 * i, width=230.0, size=8.0) for i in range(2)]
    assert _tags(LayoutInput(page_box=PAGE, lines=(*body, *notes)))[-1][0] == last


def test_a_false_gutter_inside_one_column_does_not_cut_the_other():
    """Euwe 7 p. 30: full lines around the left column's move tables cut the right one."""
    left = [line("L text", 50.0, 70.0 + 16.0 * i, width=230.0) for i in (0, 9, 18)]
    moves = [line(f"{side} move", x, 70.0 + 16.0 * i, width=90.0)
             for i in range(28) if i not in (0, 9, 18)
             for side, x in (("W", 50.0), ("B", 190.0))]
    right = _column("R", 320.0, range(28))
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=(*left, *moves, *right)))
    assert layout.column_count == 3
    sides = [layout.lines[i].text[0] == "R" for i in layout.order]
    assert sides == sorted(sides)


@pytest.mark.parametrize(("numbers", "across"), [
    ((121, 122, 123, 124), True),      # the Gambit book
    ((28, 30, 29, 31), False),         # the Caldeira
    ((None, 177, 178, None), True),    # two captions claimed elsewhere
    ((121, None, None, 124), False),   # both orders explain these
    ((121, 722, 123, 124), True),      # one number misread
])
def test_a_grid_of_boards_is_read_as_its_numbers_run(numbers, across):
    places = [(50.0, 70.0), (320.0, 70.0), (50.0, 400.0), (320.0, 400.0)]
    boards = tuple(BBox.from_edges(x, y, x + 200.0, y + 200.0) for x, y in places)
    lines = []
    for k, ((x, y), number) in enumerate(zip(places, numbers, strict=True)):
        lines.append(line(f"{number or 'sem'} T{k}", x, y + 210.0))
        lines += [line(f"text T{k}", x, y + 210.0 + 16.0 * i, width=230.0) for i in (1, 2, 3)]
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=tuple(lines), diagrams=boards))
    assert bool(layout.signals["grid_breaks"]) is across
    order = list(dict.fromkeys(layout.lines[i].text[-2:] for i in layout.order))
    assert order == (["T0", "T1", "T2", "T3"] if across else ["T0", "T2", "T1", "T3"])


def test_the_column_edge_goes_where_no_line_crosses():
    """A short left column: the tolerance let the gutter run into it."""
    left = [line(f"L{i:02d}", 50.0, 400.0 + 16.0 * i, width=40.0 if i > 1 else 230.0)
            for i in range(6)]
    right = _column("R", 320.0, range(36))
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=tuple(left + right)))
    assert layout.column_count == 2
    assert 280.0 < layout.columns[0].box.x1 < 320.0


def test_reading_order_is_deterministic():
    page = two_column_page()
    orders = [analyze_page(page).order for _ in range(5)]
    assert all(o == orders[0] for o in orders)


# --------------------------------------------------------------------------- #
# Running heads and folios
# --------------------------------------------------------------------------- #


def test_a_folio_is_furniture_on_a_single_page():
    """A page number is recognisable without seeing another page."""
    layout = analyze_page(two_column_page(head=None, folio="57"))
    kinds = {layout.lines[i].text.strip(): k
             for i, k in enumerate(layout.kinds)}
    assert kinds["57"] is RegionKind.PAGE_NUMBER
    assert "57" not in layout.body_text()


def test_a_running_head_needs_more_than_one_page():
    """One page cannot tell a running head from a heading, and must say so
    rather than guess."""
    layout = analyze_page(two_column_page(head="CHAPTER FOUR"))
    assert any("repete" in note for note in layout.notes), layout.notes
    assert layout.lines_of_kind(RegionKind.HEADER) == ()


def test_a_running_head_is_removed_across_a_document():
    pages = [two_column_page(head="SECRETS OF PAWNLESS ENDINGS",
                             folio=str(100 + n)) for n in range(8)]
    layouts = analyze_document(pages)

    assert len(layouts) == 8
    for n, layout in enumerate(layouts):
        heads = [l.text.strip() for l in
                 layout.lines_of_kind(RegionKind.HEADER)]
        assert heads == ["SECRETS OF PAWNLESS ENDINGS"], (n, heads)
        assert "SECRETS" not in layout.body_text()
        folios = [l.text.strip() for l in
                  layout.lines_of_kind(RegionKind.PAGE_NUMBER)]
        assert folios == [str(100 + n)], (n, folios)


#: Headings that differ in their *words*.  ``SECTION 1``..``SECTION 8`` would
#: not do: ``fingerprint`` strips digits on purpose, so those eight strings
#: share one fingerprint and are — correctly — a running head with a folio.
_DISTINCT_HEADS = (
    "THE ROOK ENDING", "OPPOSITE BISHOPS", "QUEEN AGAINST ROOK",
    "PAWN RACES", "THE LUCENA POSITION", "FORTRESS DRAWS",
    "ZUGZWANG", "TRIANGULATION",
)


def test_a_heading_that_does_not_repeat_stays_in_the_body():
    """Removing a one-off heading because it sits in the top margin would lose
    real text.  Repetition is the evidence, not position."""
    pages = [two_column_page(head=head, folio=str(10 + n))
             for n, head in enumerate(_DISTINCT_HEADS)]
    layouts = analyze_document(pages)
    for n, layout in enumerate(layouts):
        assert _DISTINCT_HEADS[n] in layout.body_text(), n
        # ...while the folio, which is furniture on its own evidence, goes.
        assert layout.lines_of_kind(RegionKind.PAGE_NUMBER), n


def test_a_head_that_differs_only_by_its_folio_is_still_a_running_head():
    """``CHAPTER FOUR 57`` and ``CHAPTER FOUR 58`` are the same head.

    ``fingerprint`` drops digits for exactly this reason, and pinning it here
    keeps the next reader from "fixing" that as a bug.
    """
    pages = [two_column_page(head=f"CHAPTER FOUR {57 + n}", folio=None)
             for n in range(8)]
    layouts = analyze_document(pages)
    for n, layout in enumerate(layouts):
        assert layout.lines_of_kind(RegionKind.HEADER), n
        assert "CHAPTER FOUR" not in layout.body_text(), n


def test_min_repeats_is_honoured():
    """Two repetitions can be coincidence; the default asks for three."""
    detector = RunningFurnitureDetector(LayoutConfig(min_repeats=3,
                                                     repeat_frac=0.0))
    head = line("A REPEATED HEAD", 220.0, 20.0)
    for _ in range(2):
        detector.observe([head], PAGE)
    assert detector.finalize() == frozenset()

    detector = RunningFurnitureDetector(LayoutConfig(min_repeats=3,
                                                     repeat_frac=0.0))
    for _ in range(3):
        detector.observe([head], PAGE)
    assert detector.finalize()


@pytest.mark.parametrize(("numbers", "is_folio"), [
    (range(40, 52), True),
    (range(40, 64, 2), True),
    ((25, 26, 30, 31, 8, 9, 22, 15, 41, 3, 17, 22), False),
])
def test_a_margin_number_is_a_folio_only_when_it_counts_the_pages(numbers, is_folio):
    """Move numbers in the bottom band sit at one position too (the Chernev)."""
    detector = RunningFurnitureDetector()
    for number in numbers:
        detector.observe([line(str(number), 50.0, 770.0)], PAGE)
    kind = detector.classify(line("22", 50.0, 770.0), PAGE)
    assert kind is (RegionKind.PAGE_NUMBER if is_folio else None)


def _headed(page_index: int, *heads: tuple[str, float]) -> LayoutInput:
    """A page of body text under the given pieces of a running head."""
    lines = [line(text, x, 20.0) for text, x in heads]
    lines += [line(f"body line of the page {page_index} row {row}", 50.0, 120.0 + 14 * row)
              for row in range(6)]
    return LayoutInput(page_box=PAGE, lines=tuple(lines), page_index=page_index)


def _numbered(*, pages: int, read: int) -> RunningFurnitureDetector:
    """A book with the folio on its head line, read on the first ``read`` pages."""
    detector = RunningFurnitureDetector()
    for n in range(pages):
        text = str(n + 9) if n < read else "l$"
        detector.observe([line(text, 540.0 if n % 2 else 50.0, 20.0)], PAGE, n)
    return detector


@pytest.mark.parametrize(("read", "misread", "is_head"), [
    (8, line("KNIGHT l5", 505.0, 20.0), True),
    (8, line("q) ♘+♙ v ♗", 50.0, 22.0), True),
    (4, line("KNIGHT l5", 505.0, 20.0), False),  # the number is read on too few pages
    (8, line("KNIGHT l5", 505.0, 40.0), False),  # lower than the head
    (8, line("3 bishops win", 200.0, 20.0), False),  # not where the number goes
    (8, line("A line of text", 50.0, 20.0, width=450.0), False),
    (8, LayoutLine(BBox.from_edges(50.0, 6.0, 250.0, 46.0), "A Title", 30.0), False),
])
def test_a_head_whose_number_was_misread_is_told_by_its_place(read, misread, is_head):
    """``KNIGHT l5`` and ``♘+♙ v ♗ 1Ol`` stood in the text of the Nunn."""
    detector = _numbered(pages=10, read=read)
    assert detector.carries_folio(misread, PAGE, 9) is is_head


def test_a_head_that_never_repeats_is_told_by_its_page_number():
    """Each page of the Nunn has the head read in another way."""
    words = ("PAHrvIESS", "PAWNIESS", "PAWNlESS", "PAWLESS", "PAHwIESS", "PAWNIEg")
    pages = [_headed(n, (f"{n + 9} SECRETS OF {word}", 200.0)) for n, word in enumerate(words)]
    for layout in analyze_document(pages):
        assert "SECRETS" not in layout.body_text()
        assert "body line" in layout.body_text()


def test_the_rest_of_the_head_goes_with_the_page_number():
    pages = [_headed(n, (f"ROOK V {'ABCDEF'[n]}", 100.0), (f"KNIGHT {n + 9}", 300.0))
             for n in range(6)]
    assert all("ROOK" not in layout.body_text() for layout in analyze_document(pages))


def test_another_number_at_the_top_is_text():
    pages = [_headed(n, (f"{n + 9} HEAD {'ABCDEF'[n]}", 200.0)) for n in range(6)]
    pages.append(_headed(6, ("3 bishops against a queen", 50.0)))
    assert "3 bishops" in analyze_document(pages)[-1].body_text()


def test_a_footer_is_found_at_the_bottom():
    pages = []
    for n in range(6):
        page = two_column_page(head=None, folio=None, rows=12)
        lines = list(page.lines)
        lines.append(line("A CHESS BOOK", 220.0, 770.0))
        pages.append(LayoutInput(page_box=PAGE, lines=tuple(lines)))
    layouts = analyze_document(pages)
    for layout in layouts:
        feet = [l.text.strip() for l in layout.lines_of_kind(RegionKind.FOOTER)]
        assert feet == ["A CHESS BOOK"], feet


# --------------------------------------------------------------------------- #
# Footnotes
# --------------------------------------------------------------------------- #


def footnote_page() -> LayoutInput:
    lines = [line(f"body line {i} running across the measure",
                  50.0, 60.0 + 20.0 * i, width=500.0, size=10.0)
             for i in range(28)]
    lines.append(line("1 A note about the Rubinstein variation, set smaller.",
                      50.0, 700.0, width=500.0, size=8.0))
    lines.append(line("2 And a second note, also at the foot of the page.",
                      50.0, 715.0, width=500.0, size=8.0))
    return LayoutInput(page_box=PAGE, lines=tuple(lines))


def test_footnotes_are_separated_from_the_body():
    """Separated means *labelled and grouped*, not deleted.

    A footnote is real text and stays in reading order; what has to happen is
    that it becomes its own region of its own kind, so an exporter can set it
    as a note and the notation pass does not read it as part of the sentence
    above it.
    """
    layout = analyze_page(footnote_page())
    notes = [l.text for l in layout.lines_of_kind(RegionKind.FOOTNOTE)]
    assert len(notes) == 2, [str(k) for k in layout.kinds]
    assert layout.signals["footnotes"] == 2

    note_regions = [r for r in layout.regions if r.kind is RegionKind.FOOTNOTE]
    assert len(note_regions) == 1, "as duas notas deveriam formar um bloco só"
    body = [r for r in layout.regions if r.kind is RegionKind.PARAGRAPH]
    assert body and all(r.box.y1 <= note_regions[0].box.y0 + 1.0 for r in body)


def test_a_single_small_line_at_the_foot_is_not_a_footnote():
    """One small line at the bottom is a folio or a colophon.  Calling it a
    footnote would delete it from the body on every page of some books."""
    lines = [line(f"body line {i}", 50.0, 60.0 + 20.0 * i,
                  width=500.0, size=10.0) for i in range(28)]
    lines.append(line("a lone small line", 50.0, 715.0, width=200.0, size=8.0))
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=tuple(lines)))
    assert layout.lines_of_kind(RegionKind.FOOTNOTE) == ()


def test_a_small_line_mid_page_is_not_a_footnote():
    lines = [line(f"body line {i}", 50.0, 60.0 + 20.0 * i,
                  width=500.0, size=10.0) for i in range(28)]
    lines.append(line("a small caption in the middle", 50.0, 300.0,
                      width=200.0, size=8.0))
    lines.append(line("another small one", 50.0, 316.0, width=200.0, size=8.0))
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=tuple(lines)))
    assert layout.lines_of_kind(RegionKind.FOOTNOTE) == ()


# --------------------------------------------------------------------------- #
# Captions and diagram labels
# --------------------------------------------------------------------------- #


def test_a_caption_is_attached_to_its_diagram():
    diagram = BBox.from_edges(180.0, 200.0, 420.0, 440.0)
    lines = [line(f"body {i}", 50.0, 60.0 + 18.0 * i, width=500.0)
             for i in range(6)]
    lines.append(line("Diagram 14", 260.0, 448.0, width=80.0, size=9.0))
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=tuple(lines),
                                      diagrams=(diagram,)))
    captions = [r for r in layout.regions if r.kind is RegionKind.CAPTION]
    assert captions, [str(k) for k in layout.kinds]
    assert captions[0].attached_to == 0
    assert captions[0].attached_kind == "diagram"


def test_board_coordinate_labels_are_not_body_text():
    """``a``..``h`` printed around a diagram must not enter the prose."""
    diagram = BBox.from_edges(180.0, 200.0, 420.0, 440.0)
    lines = [line(f"body {i}", 50.0, 60.0 + 18.0 * i, width=500.0)
             for i in range(6)]
    for i, ch in enumerate("abcdefgh"):
        lines.append(LayoutLine(
            box=BBox.from_edges(190.0 + i * 28.0, 420.0,
                                200.0 + i * 28.0, 432.0),
            text=ch, font_size=7.0))
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=tuple(lines),
                                      diagrams=(diagram,)))
    body = layout.body_text()
    for ch in "abcdefgh":
        assert f"\n{ch}\n" not in f"\n{body}\n", ch


# --------------------------------------------------------------------------- #
# Robustness
# --------------------------------------------------------------------------- #


def test_an_empty_page_analyses_without_raising():
    layout = analyze_page(LayoutInput(page_box=PAGE, lines=()))
    assert layout.order == ()
    assert layout.body_text() == ""
    assert layout.describe_pt()


def test_a_one_line_page_analyses():
    layout = analyze_page(LayoutInput(
        page_box=PAGE, lines=(line("only this", 50.0, 400.0),)))
    assert len(layout.order) <= 1


def test_signals_are_reported():
    layout = analyze_page(two_column_page())
    for key in ("line_count", "columns", "body_font_size", "furniture"):
        assert key in layout.signals, sorted(layout.signals)


# --------------------------------------------------------------------------- #
# The corpus (docs/quality/CORPUS.md)
# --------------------------------------------------------------------------- #


@pytest.mark.golden
@requires_pymupdf
def test_nunn_pages_are_two_columns(corpus_doc):
    """E2, a Gambit book set in two columns.  Measured 2026-09-07."""
    doc = corpus_doc("nunn_pawnless")
    counts = []
    for index in (118, 120, 122, 124, 126, 128):
        page = doc[index]
        rect = page.rect
        layout = analyze_page(LayoutInput(
            page_box=BBox.from_edges(0.0, 0.0, rect.width, rect.height),
            lines=lines_from_pdf_page(page), page_index=index))
        counts.append(layout.column_count)
    assert counts.count(2) >= 5, counts


@pytest.mark.golden
@requires_pymupdf
def test_nunn_running_head_and_folio_are_removed(corpus_doc):
    """Measured 2026-09-07 over pages 118-129: the verso running head
    ``SECRETS OF PAWNLESS ENDINGS`` repeats and is stripped; the printed folio
    is found on 11 of 12 pages.

    Note the limitation this also pins: the *recto* running head is the chapter
    title, which changes from section to section, so it does not repeat often
    enough to be furniture and stays in the body.  That is the correct
    behaviour for a repetition-based rule and the wrong answer for the book;
    fixing it needs a section model, which is F1's, not F5's.
    """
    doc = corpus_doc("nunn_pawnless")
    pages = []
    for index in range(118, 130):
        page = doc[index]
        rect = page.rect
        pages.append(LayoutInput(
            page_box=BBox.from_edges(0.0, 0.0, rect.width, rect.height),
            lines=lines_from_pdf_page(page), page_index=index))
    layouts = analyze_document(pages)

    stripped = sum(
        1 for layout in layouts
        if any("PAWNLESS" in l.text.upper()
               for l in layout.lines_of_kind(RegionKind.HEADER)))
    assert stripped >= 5, f"cabeçalho corrente removido em apenas {stripped}/12"

    for layout in layouts:
        assert "SECRETS OF PAWNLESS ENDINGS" not in layout.body_text().upper()

    folios = sum(1 for layout in layouts
                 if layout.lines_of_kind(RegionKind.PAGE_NUMBER))
    assert folios >= 10, f"fólio encontrado em apenas {folios}/12 páginas"


@pytest.mark.golden
@requires_pymupdf
def test_corpus_reading_order_keeps_columns_apart(corpus_doc):
    """On a real two-column page, reading order must not interleave columns.

    Asserted as a property rather than as a string: within the body order, the
    left column's lines must all precede the right column's.  That is exactly
    what a naive top-to-bottom sort violates, and it is checkable without
    knowing what the page says.
    """
    doc = corpus_doc("nunn_pawnless")
    page = doc[120]
    rect = page.rect
    layout = analyze_page(LayoutInput(
        page_box=BBox.from_edges(0.0, 0.0, rect.width, rect.height),
        lines=lines_from_pdf_page(page), page_index=120))
    assert layout.column_count == 2

    boundary = layout.columns[0].box.x1
    sides = [0 if layout.lines[i].box.cx < boundary else 1
             for i in layout.order]
    # Once the right column starts, the left must never come back.
    assert sides == sorted(sides), sides


def test_a_bare_number_away_from_the_folio_position_is_text():
    """A tabular move line's ``22`` in the bottom band is not the page number.

    Found by the F2 importer on Chernev's *Melhores Finais de Capablanca*:
    the move number of the last row of a page fell inside the margin band and
    vanished as a folio.  Across a book the folio sits at fixed positions;
    a number elsewhere in the band is text.
    """
    pages = [two_column_page(head=None, folio=str(100 + n)) for n in range(6)]
    stray = line("22", 160.0, PAGE.y1 - 20.0)
    pages[3] = LayoutInput(page_box=pages[3].page_box, lines=(*pages[3].lines, stray))
    layouts = analyze_document(pages)
    kinds = {layouts[3].lines[i].text.strip(): k for i, k in enumerate(layouts[3].kinds)}
    assert kinds["103"] is RegionKind.PAGE_NUMBER
    assert kinds["22"] is RegionKind.PARAGRAPH
