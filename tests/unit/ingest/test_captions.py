"""Diagram context: side to move, players, event, exercise numbers, folios."""

from __future__ import annotations

import pytest

from caissa.ingest.pdf.captions import (
    CaptionLine,
    NearbyLine,
    assign_lines_to_diagrams,
    bare_integers,
    caption_lines,
    context_from_lines,
    dominant_placement,
    fold,
    lines_near,
    page_contexts,
    page_scope_declaration,
    parse_context,
    running_page_number,
)
from caissa.ingest.pdf.geometry import PageFrame
from caissa.ingest.pdf.textlayer import PageText, TextLine, TextSpan


def _line(text: str, box: tuple[float, float, float, float], block: int = 0) -> TextLine:
    return TextLine(box=box, spans=(TextSpan(text=text, box=box, size=10.0),), block_index=block)


def _page(lines: list[TextLine], width: float = 612.0, height: float = 792.0) -> PageText:
    return PageText(frame=PageFrame.synthetic(0, width, height), lines=tuple(lines))


# --------------------------------------------------------------------------- #
# Side to move
# --------------------------------------------------------------------------- #


def test_fold_handles_eszett_and_dashes():
    assert fold("Weiß am Zug — sofort") == "weiss am zug - sofort"


@pytest.mark.parametrize(
    ("caption", "white"),
    [
        ("Brancas jogam", True),
        ("31: Jogada das pretas", False),
        ("Jogar de pretas", False),
        ("White to play and win", True),
        ("Black to move", False),
        ("Weiß am Zug", True),
        ("Schwarz zieht", False),
        ("Juegan las blancas", True),
        ("Negras juegan", False),
        ("Les blancs jouent", True),
        ("Trait aux noirs", False),
        ("◻", True),
        ("■", False),
        ("W?", True),
        ("B", False),
    ],
)
def test_side_declarations_in_every_language(caption, white):
    assert parse_context(caption).side_to_move is white


def test_a_hypothetical_clause_is_not_a_declaration():
    """ "Se as brancas jogarem 32.f2xg2" describes a line, not whose turn it is."""
    assert parse_context("se as brancas jogarem 32.f2xg2").side_to_move is None


def test_contradiction_yields_no_side():
    assert parse_context("11: Brancas jogam\n12: Pretas jogam").side_to_move is None


def test_in_prose_the_pattern_must_open_the_line():
    prose = CaptionLine("it was possible for White to play 20.Nd3", (0, 0, 200, 10), block_words=40)
    opener = CaptionLine("White to play and win — do you like it?", (0, 0, 200, 10), block_words=40)
    from caissa.ingest.pdf.captions import NearbyLine

    assert context_from_lines([NearbyLine(prose, 5.0, "below", True)]).side_to_move is None
    assert context_from_lines([NearbyLine(opener, 5.0, "below", True)]).side_to_move is True


def test_the_evidence_is_kept_for_the_user():
    context = parse_context("№79. Steinitz - Bird\nBrancas jogam")
    assert context.side_to_move_evidence == "brancas jogam"
    assert context.side_to_move_origin == "text"


# --------------------------------------------------------------------------- #
# Numbers, players, events
# --------------------------------------------------------------------------- #


def test_players_event_and_number():
    context = parse_context("№79. Steinitz - Bird\nParis, 1858")
    assert context.exercise_number == 79
    assert context.players == ("Steinitz", "Bird")
    assert context.event == "Paris"
    assert context.year == 1858


def test_a_compound_label_is_a_label_not_a_number():
    context = parse_context("4-10\nW?")
    assert context.label == "4-10"
    assert context.exercise_number is None
    assert context.side_to_move is True


def test_a_move_number_is_not_an_exercise_number():
    assert parse_context("3.Kxc7 Kf7 4.Kd6").exercise_number is None


def test_a_page_number_equal_to_the_folio_is_ignored():
    assert parse_context("41", page_number=41).exercise_number is None
    assert parse_context("41", page_number=12).exercise_number == 41


def test_loose_number_prefix_from_split_digits():
    """The AAGAARD numbers ``1 19 Bartrina - Ghitescu`` for exercise 119."""
    context = parse_context("1 19 Bartrina - Ghitescu")
    assert context.exercise_number == 119
    assert context.players == ("Bartrina", "Ghitescu")


def test_moves_and_events_do_not_pass_for_players():
    assert parse_context("12.Na4! - forte").players is None
    assert parse_context("1937 Kemeri").players is None
    assert parse_context("1937 Kemeri").year == 1937


# --------------------------------------------------------------------------- #
# Geometry: nearby lines, placement, assignment
# --------------------------------------------------------------------------- #

BOARD = (100.0, 100.0, 300.0, 300.0)


def test_lines_near_requires_cross_axis_overlap():
    above = CaptionLine("acima", (120, 80, 280, 92), 2)
    beside_other_column = CaptionLine("outra coluna", (320, 80, 500, 92), 2)
    found = lines_near([above, beside_other_column], BOARD)
    assert [n.text for n in found] == ["acima"]
    assert found[0].placement == "above"


def test_dominant_placement_is_decided_per_page():
    """Distance alone assigns systematically wrong (Karpov: 10 pt above, 7 pt below)."""
    boards = [(100.0, 100.0, 300.0, 300.0), (100.0, 329.0, 300.0, 529.0)]
    # Captions 10 pt above each board; the caption of board 2 is therefore
    # only 7 pt below board 1 -- the trap distance alone falls into.
    lines = [
        CaptionLine("№79. Steinitz - Bird", (120, 78, 280, 90), 4, group_id=0),
        CaptionLine("№80. Steinitz - Mortimer", (120, 307, 280, 319), 4, group_id=1),
    ]
    buckets = assign_lines_to_diagrams(lines, boards)
    assert [n.text for n in buckets[0] if n.primary] == ["№79. Steinitz - Bird"]
    assert [n.text for n in buckets[1] if n.primary] == ["№80. Steinitz - Mortimer"]


def test_a_group_serves_one_diagram_only():
    boards = [(100.0, 100.0, 300.0, 300.0), (350.0, 100.0, 550.0, 300.0)]
    lines = [CaptionLine("5", (120, 305, 280, 317), 1, group_id=0)]
    buckets = assign_lines_to_diagrams(lines, boards)
    assert [n.primary for n in buckets[0]] == [True]
    assert buckets[1] == []


def test_move_text_never_claims_a_caption():
    """Analysis continuing from the previous page sits above the board."""
    boards = [BOARD]
    lines = [
        CaptionLine("♕b3+! 4.♕xb3 axb3+", (120, 60, 280, 72), 3, group_id=0),
        CaptionLine("16-43", (180, 305, 220, 317), 1, group_id=1),
    ]
    buckets = assign_lines_to_diagrams(lines, boards)
    primary = [n.text for n in buckets[0] if n.primary]
    assert primary == ["16-43"]


def test_a_group_within_reach_comes_whole():
    """ "W?" printed under "4-10" is 71 pt from the board and still caption."""
    lines = [
        CaptionLine("4-10", (180, 340, 220, 352), 2, group_id=0),
        CaptionLine("W?", (185, 358, 215, 370), 2, group_id=0),
    ]
    buckets = assign_lines_to_diagrams(lines, [BOARD])
    assert [n.text for n in buckets[0]] == ["4-10", "W?"]
    context = context_from_lines(buckets[0])
    assert context.label == "4-10"
    assert context.side_to_move is True


def _captions(boxes, *blocks) -> list[str]:
    """What each board prints, from blocks of ``(text, box)`` lines."""
    lines = [_line(text, box, block) for block, rows in enumerate(blocks) for text, box in rows]
    contexts, _ = page_contexts(_page(lines), boxes)
    return [context.caption_primary for context in contexts]


_BOARD = (50.0, 200.0, 180.0, 330.0)


def test_the_paragraph_above_a_board_is_not_its_caption():
    """Nunn, *Pawnless Endings*: the prose introduces the board, the credit is below."""
    prose = [("Finally, the longest win in the ending", (50.0, 170.0, 180.0, 180.0)),
             ("of queen and bishop against queen:", (50.0, 182.0, 180.0, 192.0))]
    credit = [("Averbakh, 1958", (80.0, 345.0, 150.0, 355.0))]
    assert _captions([_BOARD], prose, credit) == ["Averbakh, 1958"]
    assert _captions([_BOARD], prose) == [""]


def test_a_declaration_is_a_caption_however_it_reads():
    rows = [("it is now white to move and", (50.0, 335.0, 180.0, 345.0)),
            ("he wins by a quiet move.", (50.0, 347.0, 180.0, 357.0))]
    assert _captions([_BOARD], rows) == ["it is now white to move and\nhe wins by a quiet move."]


def test_a_caption_above_keeps_its_reading_order():
    """Nearest first put the year before the number (Schiller)."""
    rows = [("438", (100.0, 160.0, 120.0, 170.0)),
            ("Unzicker-Antoshin", (70.0, 172.0, 150.0, 182.0)),
            ("Sochi, 1965", (80.0, 184.0, 140.0, 194.0))]
    assert _captions([_BOARD], rows) == ["438\nUnzicker-Antoshin\nSochi, 1965"]


def test_a_caption_printed_in_two_blocks_is_joined():
    assert _captions(
        [_BOARD],
        [("1991. F. Prokop", (60.0, 168.0, 170.0, 178.0))],
        [("1936", (100.0, 181.0, 130.0, 191.0))],
    ) == ["1991. F. Prokop\n1936"]


def test_the_commentary_under_a_caption_stays_in_the_text():
    rows = [("Averbakh, 1955", (60.0, 335.0, 170.0, 345.0)),
            ("(318): Black draws by", (50.0, 347.0, 180.0, 357.0)),
            ("keeping his king near.", (50.0, 359.0, 180.0, 369.0))]
    assert _captions([_BOARD], rows) == ["Averbakh, 1955"]


_PROSE_BELOW = [("leads to a draw, as the king is", (50.0, 359.0, 180.0, 369.0)),
                ("too far from the pawn.", (50.0, 371.0, 150.0, 381.0))]


def test_a_credit_glued_to_the_paragraph_below_is_part_of_the_caption():
    """The page reader joins "Budapest 1993" to the text under it (Nunn)."""
    players = [("Purtov-Mikhalevski", (70.0, 335.0, 160.0, 344.0))]
    place = [("Budapest 1993", (85.0, 347.0, 145.0, 356.0)), *_PROSE_BELOW]
    assert _captions([_BOARD], players, place) == ["Purtov-Mikhalevski\nBudapest 1993"]
    assert _captions([_BOARD], place) == ["Budapest 1993"]


@pytest.mark.parametrize("first", [
    ("193", (105.0, 347.0, 125.0, 356.0)),  # the next board's number
    ("so that White", (50.0, 347.0, 110.0, 356.0)),  # not centred: prose
    ("(Stellung nach", (85.0, 347.0, 145.0, 356.0)),  # goes on below
    ("The whole combi-", (85.0, 347.0, 145.0, 356.0)),  # so does this
    ("after 5.Nf3 d6", (85.0, 347.0, 145.0, 356.0)),
])
def test_what_is_not_a_credit_stays_with_its_paragraph(first):
    assert _captions([_BOARD], [first, *_PROSE_BELOW]) == [""]


def test_a_board_left_without_caption_takes_the_one_on_the_other_side():
    """One "White to play and win" under three boards serves only one (Kasparian)."""
    boards = [(x, 200.0, x + 100.0, 300.0) for x in (50.0, 200.0, 350.0)]
    above = [[(f"{n}. H. Rinck", (b[0], 180.0, b[2], 190.0))]
             for n, b in zip((597, 598, 599), boards, strict=True)]
    below = [("White to play and win", (50.0, 303.0, 450.0, 313.0))]
    captions = _captions(boards, *above, below)
    assert sorted(captions)[:2] == ["598. H. Rinck", "599. H. Rinck"]


@pytest.mark.parametrize("text", ["Diagrama 5. Jogam as pretas", "№!123. Anand - Rublevsky",
                                  "Ex 7.5"])
def test_a_numbered_label_is_not_a_move(text):
    assert _captions([_BOARD], [(text, (50.0, 335.0, 180.0, 345.0))]) == [text]


@pytest.mark.parametrize("text", ["12.Nf3 d5", "*", "m"])
def test_moves_and_stray_marks_are_no_caption(text):
    assert _captions([_BOARD], [(text, (50.0, 335.0, 180.0, 345.0))]) == [""]


def test_dominant_placement_none_without_candidates():
    assert dominant_placement([], {}, 1) is None


# --------------------------------------------------------------------------- #
# Page lines: margin band, axis labels, column split
# --------------------------------------------------------------------------- #


def test_caption_lines_drop_the_margin_band_and_axis_labels():
    lines = [
        _line("Cabeçalho corrente", (72, 30, 300, 42), block=0),
        _line("41", (300, 770, 312, 782), block=1),
        _line("a b c d e f g h", (100, 305, 300, 317), block=2),
    ]
    lines += [
        _line(str(d), (88, 100 + i * 25, 96, 112 + i * 25), block=3 + i)
        for i, d in enumerate("87654321")
    ]
    lines.append(_line("Brancas jogam", (120, 330, 280, 342), block=20))
    page = _page(lines)
    body = caption_lines(page)
    assert [line.text for line in body] == ["Brancas jogam"]
    margin = caption_lines(page, margin=True)
    assert {line.text for line in margin} == {"Cabeçalho corrente", "41"}


def test_crosstable_results_are_not_axis_labels():
    """The 1937 Kemeri crosstable has dozens of loose 1s -- repeated, not a border."""
    lines = [_line("1", (100 + i * 20, 200, 108 + i * 20, 212), block=i) for i in range(8)]
    page = _page(lines)
    assert len(caption_lines(page)) == 8


def test_one_block_spanning_two_columns_is_split_into_groups():
    lines = [
        _line("№79. Steinitz - Bird", (82, 80, 181, 92), block=0),
        _line("№80. Steinitz - Mortimer", (278, 80, 402, 92), block=0),
    ]
    out = caption_lines(_page(lines))
    assert out[0].group_id != out[1].group_id


def test_page_scope_declaration_in_the_margin():
    page = _page([_line("LAS BLANCAS JUEGAN PRIMERO", (72, 30, 400, 42))])
    scope = page_scope_declaration(page)
    assert scope is not None
    assert scope.color is True
    assert scope.origin == "text-page-scope"


def test_page_contexts_apply_scope_only_where_the_caption_is_silent():
    lines = [
        _line("LAS BLANCAS JUEGAN PRIMERO", (72, 30, 400, 42), block=0),
        _line("12", (180, 305, 220, 317), block=1),
        _line("Jogada das pretas", (400, 305, 540, 317), block=2),
    ]
    boards = [(100.0, 100.0, 300.0, 300.0), (350.0, 100.0, 550.0, 300.0)]
    contexts, consumed = page_contexts(_page(lines), boards)
    assert contexts[0].side_to_move is True
    assert contexts[0].side_to_move_origin == "text-page-scope"
    assert contexts[1].side_to_move is False
    assert contexts[1].side_to_move_origin == "text"
    assert len(consumed) == 2


# --------------------------------------------------------------------------- #
# Side to move from the numbering (OCR_UI_ROADMAP passo 7)
# --------------------------------------------------------------------------- #


def test_the_first_move_under_the_diagram_says_whose_turn_it_is():
    """``22... ♖g8`` is Black's move; ``23 ♘c4`` (SFC4 prints no dot) is White's."""
    black = CaptionLine("22... ♖g8", (100, 310, 300, 322), block_words=6)
    white = CaptionLine("23 ♘c4 ♗d5", (100, 322, 300, 334), block_words=6)
    context = context_from_lines(
        [NearbyLine(white, 22.0, "below"), NearbyLine(black, 10.0, "below")]
    )
    assert context.side_to_move is False
    assert context.side_to_move_origin == "move-number"
    assert context.first_move_number == (22, True)
    assert context.side_to_move_evidence == "22... ♖g8"
    assert context.side_to_move_confidence == pytest.approx(0.9)
    only_white = context_from_lines([NearbyLine(white, 10.0, "below")])
    assert only_white.side_to_move is True
    assert only_white.first_move_number == (23, False)
    # A line above the diagram is the game so far, not its continuation.
    assert context_from_lines([NearbyLine(black, 10.0, "above")]).side_to_move is None


def test_a_caption_after_move_gives_the_side_to_move_next():
    for caption, side, number in (
        ("Position after 23...Bd5", True, 24),
        ("após 23.♘c4", False, 23),
        ("Stellung nach 12...Sf6", True, 13),
    ):
        context = parse_context(caption)
        assert context.side_to_move is side, caption
        assert context.side_to_move_origin == "caption-after"
        assert context.caption_after_move == (number, not side)


def test_words_beat_the_numbering_and_the_numbering_beats_the_page_scope():
    declared = CaptionLine("Black to move", (100, 310, 300, 322), block_words=3)
    moves = CaptionLine("23 ♘c4", (100, 322, 300, 334), block_words=6)
    context = context_from_lines(
        [NearbyLine(declared, 10.0, "below", True), NearbyLine(moves, 22.0, "below")]
    )
    assert context.side_to_move is False
    assert context.side_to_move_origin == "text"
    assert context.first_move_number == (23, False), "read, but outranked"
    lines = [
        _line("WHITE TO PLAY", (72, 30, 400, 42), block=0),
        _line("22... ♖g8", (100, 305, 300, 317), block=1),
    ]
    contexts, _ = page_contexts(_page(lines), [(100.0, 100.0, 300.0, 300.0)])
    assert contexts[0].side_to_move is False
    assert contexts[0].side_to_move_origin == "move-number"


def test_an_exercise_number_before_a_name_is_not_a_move():
    from caissa.ingest.pdf.captions import move_start

    assert move_start("119 Bartrina - Ghitescu") is None
    assert move_start("12") is None
    assert move_start("14... a6") == (14, True)
    assert move_start("5 O-O") == (5, False)


# --------------------------------------------------------------------------- #
# Printed folio
# --------------------------------------------------------------------------- #


def test_running_page_number_needs_a_consecutive_neighbour_in_the_same_column():
    current = [(46, (300.0, 770.0, 312.0, 782.0)), (10, (150.0, 320.0, 162.0, 332.0))]
    neighbours = {1: [(47, (300.0, 770.0, 312.0, 782.0)), (11, (150.0, 320.0, 162.0, 332.0))]}
    # Both step by one; the folio is the one at the page edge.
    assert running_page_number(current, neighbours, 792.0) == 46
    assert running_page_number(current, {}, 792.0) is None
    assert running_page_number([], neighbours, 792.0) is None


def test_bare_integers_of_a_page():
    page = _page(
        [_line("(41)", (0, 0, 10, 10)), _line("4-10", (0, 20, 10, 30)), _line("7", (0, 40, 5, 50))]
    )
    assert [v for v, _ in bare_integers(page)] == [41, 7]


# --------------------------------------------------------------------------- #
# OCR_UI ciclo 2, C12: the printed demand ("mate in 2") is read, and read the
# same way the trunk reads it
# --------------------------------------------------------------------------- #

STIPULATION_CASES = [
    "#2", "2.2 Combinations #2 (451-3514)", "3±", "3+", "4‡", "3 #", "Mate in two",
    "White to play and mate in 3", "Matt in 2 Zügen", "mate em 2 lances", "Mat en 2 coups",
    "Mat in twee zetten", "мат в 3 хода", "Mate en dos", "h#2", "s#3", "problem #2", "No. #3",
    "Black to move", "19...Qxe5 #2.5", "#7", "1.e4 e5 2.Nf3", "", "Zwarte Bristol", "3+ 4",
    "Brancas jogam e ganham", "mate in the end", "White wins",
]


def test_parse_stipulation_reads_the_collections_forms_and_refuses_the_rest():
    from caissa.ingest.pdf.captions import parse_stipulation

    read = {t: parse_stipulation(t) for t in STIPULATION_CASES}
    assert read["#2"] is not None and read["#2"].moves == 2
    assert read["2.2 Combinations #2 (451-3514)"].moves == 2
    assert read["3±"].moves == 3 and read["3±"].label == "#3" and read["3±"].description == "Mate em 3"
    assert read["Matt in 2 Zügen"].moves == 2
    assert read["мат в 3 хода"].moves == 3
    for refused in ("h#2", "s#3", "problem #2", "No. #3", "Black to move", "19...Qxe5 #2.5", "#7",
                    "", "Zwarte Bristol", "Brancas jogam e ganham", "White wins"):
        assert read[refused] is None, refused


def test_the_grammar_agrees_with_the_trunk():
    """Two grammars for the same caption would be the divergence the analysis names; the
    trunk's ``estipulacao.parse_estipulacao`` is the reference and this one must match it
    case by case -- moves and the refusal alike."""
    from caissa.ingest.pdf.captions import parse_stipulation

    try:
        from caissa.vision.classify.cvoff import ensure_cvoff_on_path

        ensure_cvoff_on_path()
        from chess_diagram_ocr.estipulacao import parse_estipulacao
    except Exception as exc:  # noqa: BLE001 - the trunk is optional at this boundary
        pytest.skip(f"tronco indisponível: {exc}")
    for text in STIPULATION_CASES:
        ours, theirs = parse_stipulation(text), parse_estipulacao(text)
        assert (ours is None) == (theirs is None), text
        if ours is not None:
            assert ours.moves == theirs.lances, text


def test_the_demand_comes_from_the_caption_or_from_the_page_band():
    from caissa.ingest.pdf.captions import page_stipulation

    lines = [
        _line("2.2 Combinations #2 (451-3514)", (72, 30, 400, 42), block=0),
        _line("1699", (180, 305, 220, 317), block=1),
        _line("1700  Mate in three", (400, 305, 560, 317), block=2),
    ]
    boards = [(100.0, 100.0, 300.0, 300.0), (350.0, 100.0, 550.0, 300.0)]
    page = _page(lines)
    band = page_stipulation(page)
    assert band is not None and band.moves == 2 and band.origin == "page"
    contexts, _consumed = page_contexts(page, boards)
    assert contexts[0].stipulation is not None
    assert (contexts[0].stipulation.moves, contexts[0].stipulation.origin) == (2, "page")
    assert contexts[1].stipulation is not None
    assert (contexts[1].stipulation.moves, contexts[1].stipulation.origin) == (3, "caption")


def test_two_demands_in_the_band_cancel_each_other():
    from caissa.ingest.pdf.captions import page_stipulation

    page = _page([_line("Mate in two", (72, 30, 300, 42)), _line("#3", (72, 760, 300, 772))])
    assert page_stipulation(page) is None
