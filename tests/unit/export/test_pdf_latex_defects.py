"""What the PDF and LaTeX writers used to lose without a word.

Each test exports through the public exporter and reads the file back -- the text
layer for the PDF, the source for the ``.tex`` -- because every defect here was
invisible from inside: the export finished, the report was clean, and the reader
got a book with a variation, half a table cell or a footnote missing.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest

from caissa.core.model import (
    CaptionPosition,
    Diagram,
    DiagramStyle,
    Document,
    DocumentMetadata,
    Endnote,
    Footnote,
    GameHeaders,
    GameRenderOptions,
    GameScore,
    Heading,
    LineBreak,
    ListBlock,
    ListItem,
    ListKind,
    MoveNode,
    NagSymbol,
    NoteRef,
    Paragraph,
    Strong,
    Table,
    TableCell,
    TableRow,
    Text,
)
from caissa.export.base import ExportError, ExportResult
from caissa.export.latex import LatexExporter, LatexOptions
from caissa.export.pdf import PdfExporter, PdfOptions
from caissa.export.text import NAG_SYMBOLS, game_from_pgn

pymupdf = pytest.importorskip("pymupdf")

KINGS = "8/8/8/8/8/8/8/K6k w - - 0 1"


def needs_pdflatex(test: Callable[[Path], None]) -> Callable[[Path], None]:
    """Skip where there is no engine; give it five minutes where there is one."""
    missing = shutil.which("pdflatex") is None
    skip = pytest.mark.skipif(missing, reason="Nenhum pdflatex nesta maquina.")
    return skip(pytest.mark.timeout(300)(test))


def _paragraph(*content: object) -> Paragraph:
    """A paragraph where a plain string stands for a ``Text``."""
    return Paragraph(
        content=tuple(Text(content=item) if isinstance(item, str) else item for item in content)
    )


def _cell(text: str, **fields: object) -> TableCell:
    return TableCell(content=(_paragraph(text),), **fields)


def _document(*blocks: object) -> Document:
    return Document(metadata=DocumentMetadata(title="Teste", language="pt-BR"), body=blocks)


def _latex(tmp_path: Path, *blocks: object) -> tuple[str, ExportResult]:
    """Export to LaTeX and return the document body with the result."""
    result = LatexExporter().export(
        _document(*blocks), tmp_path / "livro.tex", LatexOptions(embed_ir=False, include_toc=False)
    )
    source = result.path.read_text(encoding="utf-8")
    body = source.partition("\\maketitle")[2].partition("\\end{document}")[0]
    return body, result


def _pdf(tmp_path: Path, *blocks: object) -> tuple[list[list[tuple]], ExportResult]:
    """Export to PDF and return each page's words as ``(x0, y0, x1, y1, word, ...)``."""
    result = PdfExporter().export(
        _document(*blocks), tmp_path / "livro.pdf", PdfOptions(embed_ir=False)
    )
    with pymupdf.open(str(result.path)) as handle:
        return [page.get_text("words", sort=True) for page in handle], result


def _text(pages: list[list[tuple]]) -> str:
    return " ".join(word[4] for page in pages for word in page)


def _warned(result: ExportResult) -> set[str]:
    return {warning.property for warning in result.degradation.warnings}


# --------------------------------------------------------------------------- #
# LaTeX: the game tree
# --------------------------------------------------------------------------- #
def test_a_game_keeps_its_variations_comments_and_nags(tmp_path: Path) -> None:
    """The variation belongs to the position before 2.Nf3, not to the initial array."""
    game = game_from_pgn(
        "{King's pawn.} 1. e4 {Best by test.} e5 2. Nf3! (2. f4 exf4) 2... Nc6 $14 *"
    )
    body, result = _latex(tmp_path, game)

    assert body.split("\n")[1:-1] == [
        "\\newchessgame",
        "King's pawn.",
        "\\mainline{1. e4}",
        "Best by test.",
        "\\mainline{1... e5 2. Nf3 $1}",
        "(\\variation{2. f4 exf4})",
        "\\mainline{2... Nc6 $14}",
        "*",
    ]
    assert not {"game_score", "game_score.variation"} & _warned(result)


def test_a_nested_variation_stays_inside_its_parent(tmp_path: Path) -> None:
    """An inner line used to turn the whole game into ``\\texttt`` and vanish itself."""
    game = game_from_pgn("1. e4 e5 2. Nf3 (2. f4 exf4 (2... d5 3. exd5) 3. Nf3) 2... Nc6 *")
    body, result = _latex(tmp_path, game)

    assert (
        "(\\variation{2. f4 exf4}\n(\\variation{2... d5 3. exd5})\n\\variation{3. Nf3})\n"
        "\\mainline{2... Nc6}"
    ) in body
    assert "\\texttt" not in body
    assert "game_score" not in _warned(result)


def test_a_comment_is_escaped_prose(tmp_path: Path) -> None:
    """A comment is the annotator's text: ``%`` would swallow the rest of the line."""
    body, _ = _latex(tmp_path, game_from_pgn("1. e4 {50% & more_here} *"))
    assert "50\\% \\& more\\_here" in body


def test_an_opening_bracket_is_not_an_option_of_newchessgame(tmp_path: Path) -> None:
    """``\\newchessgame`` looks past the line end for ``[``, and would eat the comment."""
    body, _ = _latex(tmp_path, game_from_pgn("{[Adaptado] Inicio.} 1. e4 *"))
    assert "\\newchessgame\n{[}Adaptado] Inicio.\n" in body


def test_a_nag_xskak_cannot_draw_is_printed_by_its_code(tmp_path: Path) -> None:
    """``xskak`` typesets nothing for an undefined NAG, so the code itself is printed."""
    body, _ = _latex(tmp_path, game_from_pgn("1. e4 $141 e5 $9 *"))
    assert "\\mainline{1. e4 \\xskakcomment{\\$141} e5 \\xskakcomment{\\$9}}" in body


def test_an_illegal_variation_is_printed_and_reported(tmp_path: Path) -> None:
    """Only the line that does not replay loses its macro; the game keeps its own."""
    game = GameScore(
        children=(
            MoveNode(san="e4", ply=1),
            MoveNode(san="Qh5", ply=1, children=(MoveNode(san="e5", ply=2, nags=(2,)),)),
        )
    )
    body, result = _latex(tmp_path, game)

    assert "\\mainline{1. e4}" in body
    assert "(\\texttt{1. Qh5 e5 \\$2})" in body
    assert "game_score.variation" in _warned(result)


def test_an_unplayable_game_is_printed_whole(tmp_path: Path) -> None:
    """The text fallback used to drop the comments and the side lines as well."""
    game = GameScore(
        children=(
            MoveNode(san="Qh8", ply=1, comment_after="nota"),
            MoveNode(san="e4", ply=1),
        )
    )
    body, result = _latex(tmp_path, game)

    assert "\\texttt{1. Qh8 \\{nota\\} (1. e4) *}" in body
    assert "game_score" in _warned(result)


def test_move_data_latex_does_not_print_is_reported(tmp_path: Path) -> None:
    """A clock reading or an arrow has no place in ``\\mainline``; the report says so."""
    _, result = _latex(tmp_path, game_from_pgn("1. e4 {[%clk 1:00:00][%cal Ge2e4]} *"))
    assert {"move_node.clock", "move_node.arrows"} <= _warned(result)


@needs_pdflatex
def test_an_annotated_game_compiles(tmp_path: Path) -> None:
    """``xskak`` replays the moves: a wrong number or colour is a fatal error."""
    game = game_from_pgn(
        '[SetUp "1"]\n[FEN "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 12"]\n\n'
        "12. Nf3 $1 (12. f4 {risky} exf4 (12... d5 13. exd5 Qxd5 $141) 13. Nf3 $14) "
        "12... Nc6 {quiet} 13. Bc4 Nf6 14. O-O $146 *"
    )
    _, result = _latex(tmp_path, game)
    printed = _compiled(result.path)
    assert [word for word in ("risky", "quiet", "$141") if word not in printed] == []


def _compiled(source: Path) -> str:
    """Compile a ``.tex`` and return the text of the PDF; any TeX error fails the test."""
    engine = shutil.which("pdflatex") or ""
    flags = ["-interaction=nonstopmode", "-halt-on-error"]
    if "miktex" in engine.lower():
        flags.append("--disable-installer")  # a test never downloads a package
    run = subprocess.run(  # noqa: S603 - the engine found on this machine
        [engine, *flags, source.name],
        cwd=source.parent,
        capture_output=True,
        timeout=280,
        check=False,
    )
    assert run.returncode == 0, run.stdout.decode("utf-8", "replace")[-3000:]
    with pymupdf.open(str(source.with_suffix(".pdf"))) as handle:
        return "".join(page.get_text() for page in handle)


def test_a_game_says_who_played_and_how_it_ended(tmp_path: Path) -> None:
    """The moves came out with no players, no event and no result."""
    game = game_from_pgn(
        '[Event "Copa & Liga"]\n[Date "1999.??.??"]\n[White "Ana"]\n[Black "Bia"]\n'
        '[Result "1-0"]\n\n1. e4 e5 1-0'
    )
    body, _ = _latex(tmp_path, game)
    assert "\\gameheading{Ana \u2013 Bia\\\\ Copa \\& Liga, 1999}\n\\newchessgame" in body
    assert "\\mainline{1. e4 e5}\n1-0" in body


def test_the_render_options_silence_the_header_and_the_result(tmp_path: Path) -> None:
    """``show_headers`` and ``show_result`` are the author's say in it."""
    game = GameScore(
        headers=GameHeaders(white="Ana", black="Bia", result="1-0"),
        render=GameRenderOptions(show_headers=False, show_result=False),
        children=(MoveNode(san="e4", ply=1),),
    )
    body, _ = _latex(tmp_path, game)
    assert "Ana" not in body
    assert "1-0" not in body


def test_a_sign_inputenc_refuses_becomes_a_macro(tmp_path: Path) -> None:
    """A raw ``U+2A72`` stops pdflatex, in a paragraph, a title and a caption alike."""
    sign = NagSymbol(nag=14)
    body, _ = _latex(
        tmp_path,
        Heading(level=1, content=(Text(content="T"), sign)),
        _paragraph(sign, NagSymbol(nag=13)),
        Diagram(fen=KINGS, caption=(Text(content="50% "), sign)),
    )
    assert "\\chapter[T\\texorpdfstring{\\wbetter{}}{}]{T\\wbetter{}}" in body
    assert "\n\\wbetter{}\\unclear{}\n" in body
    assert "50\\% \\wbetter{}" in body


def test_a_note_and_its_call_print_the_same_number(tmp_path: Path) -> None:
    """The call printed ``fn-0002`` while LaTeX numbered the note on its own."""
    body, _ = _latex(
        tmp_path,
        _paragraph("a", NoteRef(ref="fn-0002"), " b", NoteRef(ref="en-0001"), NoteRef(ref="z")),
        Endnote(ref="z", content=(_paragraph("ZE"),)),
        Endnote(ref="en-0001", content=(_paragraph("EN"),)),
        Footnote(ref="fn-0002", content=(_paragraph("FN"),)),
    )
    assert "a\\textsuperscript{1} b\\textsuperscript{2}\\textsuperscript{3}" in body
    assert "{\\renewcommand{\\thefootnote}{1}\\footnotetext{FN}}" in body
    assert "\\item[{2}] EN\n  \\item[{3}] ZE" in body


def test_a_line_break_does_not_end_the_table_row(tmp_path: Path) -> None:
    """``\\\\`` in a cell closed the row and pushed the next cell to a new one."""
    cell = TableCell(content=(_paragraph("a", LineBreak(), "b"),))
    body, _ = _latex(tmp_path, Table(rows=(TableRow(cells=(cell, _cell("c"))),)))
    assert (
        "\\parbox[t]{\\dimexpr\\linewidth*1/2-2\\tabcolsep\\relax}"
        "{\\raggedright a\\\\\nb\\strut} & c"
    ) in body


def test_a_tall_latex_cell_holds_its_column_in_the_rows_below(tmp_path: Path) -> None:
    """The next row used to slide under it, and the rule ran through it."""
    table = Table(
        rows=(
            TableRow(cells=(_cell("um"), _cell("alta", row_span=2, col_span=2), _cell("dois"))),
            TableRow(cells=(_cell("tres"), _cell("quatro"))),
            TableRow(cells=(_cell("a"), _cell("b"), _cell("c"), _cell("d"))),
        )
    )
    body, _ = _latex(tmp_path, table)
    assert "\\begin{tabular}{|l|l|l|l|}" in body
    assert (
        "um & \\multicolumn{2}{|l|}{alta} & dois \\\\\n\\cline{1-1}\\cline{4-4}\n"
        "tres & \\multicolumn{2}{|l|}{} & quatro \\\\\n\\hline\n"
        "a & b & c & d \\\\\n\\hline\n"
    ) in body, body


def test_a_latex_table_is_as_wide_as_its_spans(tmp_path: Path) -> None:
    """Counting cells gave one column to a row of one double cell, which TeX refuses."""
    body, _ = _latex(tmp_path, Table(rows=(TableRow(cells=(_cell("x", col_span=2),)),)))
    assert "\\begin{tabular}{|l|l|}" in body


def test_a_latex_diagram_prints_its_label_and_its_solution(tmp_path: Path) -> None:
    """Both stayed in the IR; the label stands for the number, which is still counted."""
    diagram = Diagram(
        fen=KINGS,
        number=99,
        label="Diagrama 12_a",
        caption=(Text(content="Legenda"),),
        solution=GameScore(children=(MoveNode(san="Kb2", ply=1),)),
    )
    body, result = _latex(tmp_path, diagram)
    assert "\\refstepcounter{diagrama}\\textbf{Diagrama 12\\_a} \\quad Legenda" in body
    assert "\\diagramnumber" not in body
    # The moves are played from the diagram, not from the starting array.
    after = body.partition("\\end{diagrama}")[2]
    assert f"{KINGS}" in after
    assert "\\mainline{1. Kb2}" in after
    assert "game_score" not in _warned(result)


@needs_pdflatex
def test_notes_signs_headers_and_broken_cells_compile(tmp_path: Path) -> None:
    """The constructs above only count if the engine takes them."""
    signs = tuple(NagSymbol(nag=nag) for nag in NAG_SYMBOLS)
    broken = Strong(content=(Text(content="alto"), LineBreak(), Text(content="baixo")))
    game = game_from_pgn('[White "Ana"]\n[Black "Bia"]\n[Event "[Copa]"]\n\n1. e4 *')
    _, result = _latex(
        tmp_path,
        Heading(level=1, content=(Text(content="Titulo"), *signs)),
        _paragraph(*signs, NoteRef(ref="fn-1"), NoteRef(ref="en-1")),
        Footnote(ref="fn-1", marker="*", content=(_paragraph("RODAPE"),)),
        Endnote(ref="en-1", content=(_paragraph("FIM"),)),
        Table(rows=(TableRow(cells=(TableCell(content=(_paragraph(broken),)), _cell("lado"))),)),
        Table(
            rows=(
                TableRow(cells=(_cell("torre", row_span=2, col_span=2), _cell("dama"))),
                TableRow(cells=(_cell("bispo"),)),
            )
        ),
        Diagram(
            fen=KINGS,
            number=1,
            label="Estudo",
            solution=GameScore(children=(MoveNode(san="Kb2", ply=1),)),
        ),
        game,
    )
    printed = _compiled(result.path)
    expected = ("RODAPE", "FIM", "alto", "baixo", "lado", "Ana", "[Copa]")
    expected += ("torre", "dama", "bispo", "Estudo", "b2")
    assert [word for word in expected if word not in printed] == []


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
LONG_CELL = "The Sicilian Defence is analysed at length well past sixty characters until the END"


def test_a_long_table_cell_wraps_inside_its_column(tmp_path: Path) -> None:
    """The text was cut at sixty characters, and what was left ran over the neighbour."""
    table = Table(
        rows=(
            TableRow(cells=(_cell(LONG_CELL), _cell("vizinha"))),
            TableRow(cells=(_cell("seguinte"), _cell("outra"))),
        )
    )
    pages, _ = _pdf(tmp_path, table)
    words = pages[0]
    where = {word[4]: word for word in words}

    assert [word for word in LONG_CELL.split() if word not in where] == []
    column = where["vizinha"][0]
    assert all(where[word][2] < column for word in LONG_CELL.split())
    assert where["vizinha"][1] == pytest.approx(where["The"][1], abs=0.5)
    assert where["seguinte"][1] > where["END"][1] + 5, "a linha seguinte caiu sobre a celula"


def test_a_word_wider_than_its_column_is_broken(tmp_path: Path) -> None:
    """With no space to break at, the word breaks: it neither overlaps nor disappears."""
    word = "abcdefghij" * 12
    pages, _ = _pdf(tmp_path, Table(rows=(TableRow(cells=(_cell(word), _cell("vizinha"))),)))
    column = next(item[0] for item in pages[0] if item[4] == "vizinha")
    pieces = [item for item in pages[0] if item[4] != "vizinha"]
    assert "".join(item[4] for item in pieces) == word
    assert all(item[2] < column for item in pieces)


def test_a_table_crosses_the_page_without_losing_a_row(tmp_path: Path) -> None:
    """Tall rows move to the next page whole; one taller than the page is continued."""
    rows = tuple(
        TableRow(cells=(_cell(f"r{index} {LONG_CELL} f{index}"), _cell(f"v{index}")))
        for index in range(30)
    )
    huge = TableRow(cells=(_cell(" ".join(f"h{index}" for index in range(900))), _cell("lado")))
    pages, _ = _pdf(tmp_path, Table(rows=(*rows, huge)))
    page_of = {word[4]: number for number, page in enumerate(pages) for word in page}

    for index in range(30):
        assert page_of[f"r{index}"] == page_of[f"f{index}"] == page_of[f"v{index}"]
    assert [index for index in range(900) if f"h{index}" not in page_of] == []
    assert page_of["h0"] < page_of["h899"]
    assert max(word[3] for page in pages for word in page) < 210 * 72 / 25.4


def test_a_spanning_cell_uses_the_columns_it_covers(tmp_path: Path) -> None:
    """The next cell starts after the span, not on top of it."""
    table = Table(
        rows=(
            TableRow(cells=(_cell("um"), _cell("dois"), _cell("tres"))),
            TableRow(cells=(_cell("larga", col_span=2), _cell("fim"))),
        )
    )
    pages, _ = _pdf(tmp_path, table)
    where = {word[4]: word for word in pages[0]}
    assert where["fim"][0] == pytest.approx(where["tres"][0], abs=0.5)


def test_a_list_inside_a_cell_is_printed(tmp_path: Path) -> None:
    """Only the inline content of a cell's paragraphs used to be read."""
    items = ListBlock(items=(ListItem(content=(_paragraph("DENTRO"),)),))
    pages, _ = _pdf(tmp_path, Table(rows=(TableRow(cells=(TableCell(content=(items,)),)),)))
    assert "DENTRO" in _text(pages)


def test_a_board_inside_a_cell_is_reported(tmp_path: Path) -> None:
    """This writer sets text in a cell; a block it cannot set there is on the record."""
    table = Table(rows=(TableRow(cells=(TableCell(content=(Diagram(fen=KINGS),)),)),))
    _, result = _pdf(tmp_path, table)
    assert "table_cell.content" in _warned(result)


def test_notes_are_numbered_and_printed_whole(tmp_path: Path) -> None:
    """The call printed the internal key, and a list inside the note was dropped."""
    inside = ListBlock(items=(ListItem(content=(_paragraph("LISTA"),)),))
    pages, _ = _pdf(
        tmp_path,
        _paragraph("Primeira", NoteRef(ref="fn-0002"), " segunda", NoteRef(ref="en-0001"), "."),
        Endnote(ref="en-0001", content=(_paragraph("CORPO-B"),)),
        Footnote(ref="fn-0002", content=(_paragraph("CORPO-A"), inside)),
    )
    text = _text(pages)

    assert "fn-0" not in text
    assert "en-0" not in text
    assert "LISTA" in text
    assert "2 CORPO-B" in text
    assert "1 CORPO-A" in text
    body = text.partition("CORPO")[0]
    assert body.index("1") < body.index("segunda") < body.rindex("2")


def test_a_literal_note_marker_is_kept_on_both_sides(tmp_path: Path) -> None:
    """A marker the author fixed is not renumbered, and no automatic number repeats it."""
    pages, _ = _pdf(
        tmp_path,
        _paragraph("x", NoteRef(ref="b"), " y", NoteRef(ref="a")),
        Footnote(ref="a", marker="1", content=(_paragraph("FIXA"),)),
        Footnote(ref="b", content=(_paragraph("LIVRE"),)),
    )
    text = _text(pages)
    assert "1 FIXA" in text
    assert "2 LIVRE" in text


def test_a_definition_list_prints_its_terms(tmp_path: Path) -> None:
    """A glossary without its terms is a list of answers with no questions."""
    glossary = ListBlock(
        kind=ListKind.DEFINITION,
        items=(ListItem(term=(Text(content="Zugzwang"),), content=(_paragraph("compulsion"),)),),
    )
    pages, _ = _pdf(tmp_path, glossary)
    assert _text(pages) == "Zugzwang compulsion"


def test_a_diagram_prints_its_label_and_stipulation(tmp_path: Path) -> None:
    """Stipulation above the board, label in the caption: where the DOCX and the HTML put them."""
    diagram = Diagram(
        fen=KINGS,
        number=99,
        label="Diagrama 12a",
        stipulation="Mate em 3",
        caption=(Text(content="Legenda"),),
    )
    result = _pdf(tmp_path, diagram)[1]
    with pymupdf.open(str(result.path)) as handle:
        page = handle[0]
        where = {word[4]: word for word in page.get_text("words")}
        board = max((item["rect"] for item in page.get_drawings()), key=lambda rect: rect.width)

    assert where["Mate"][3] <= board.y0 + 1
    assert {"Diagrama", "12a", "Legenda"} <= set(where), sorted(where)
    assert where["12a"][1] >= board.y1 - 1
    assert "99" not in where, "o rotulo explicito substitui o numero derivado"


def test_a_tall_cell_holds_its_column_in_the_rows_below(tmp_path: Path) -> None:
    """The cells of the next row used to slide left, under the tall one."""
    table = Table(
        rows=(
            TableRow(cells=(_cell("alta", row_span=2), _cell("um"), _cell("dois"))),
            TableRow(cells=(_cell("tres"), _cell("quatro"))),
            TableRow(cells=(_cell("base"), _cell("cinco"), _cell("seis"))),
        )
    )
    pages, _ = _pdf(tmp_path, table)
    where = {word[4]: word for word in pages[0]}
    for first, below in (("um", "tres"), ("dois", "quatro"), ("alta", "base")):
        assert where[below][0] == pytest.approx(where[first][0], abs=0.5)
        assert where[below][1] > where[first][1]


def test_the_text_of_a_tall_cell_runs_down_its_rows(tmp_path: Path) -> None:
    """It takes the height of the rows it spans, and only its last row grows for it."""
    table = Table(
        rows=(
            TableRow(cells=(_cell(LONG_CELL, row_span=2), _cell("um"))),
            TableRow(cells=(_cell("dois"),)),
            TableRow(cells=(_cell("base"), _cell("tres"))),
        )
    )
    pages, _ = _pdf(tmp_path, table)
    where = {word[4]: word for word in pages[0]}
    assert [word for word in LONG_CELL.split() if word not in where] == []
    assert where["dois"][1] - where["um"][1] < 16
    assert where["base"][1] > where["END"][1] + 5


@pytest.mark.parametrize("above", [True, False])
def test_a_table_prints_its_caption(tmp_path: Path, above: bool) -> None:
    """On the side of the table the author chose."""
    table = Table(
        rows=(TableRow(cells=(_cell("celula"),)),),
        caption=(Text(content="LEGENDA"),),
        caption_above=above,
        number=4,
    )
    pages, _ = _pdf(tmp_path, table)
    expected = ["Tabela", "4", "LEGENDA"]
    assert _text(pages).split() == ([*expected, "celula"] if above else ["celula", *expected])


def test_a_diagram_prints_its_solution(tmp_path: Path) -> None:
    """As in the DOCX: a study whose solution stays in the IR is not printed at all."""
    diagram = Diagram(fen=KINGS, solution=GameScore(children=(MoveNode(san="Kb2", ply=1),)))
    pages, _ = _pdf(tmp_path, diagram)
    assert "1. Kb2" in _text(pages)


def test_a_caption_above_the_board_is_printed_above_it(tmp_path: Path) -> None:
    """``caption_position`` was read by nobody here."""
    diagram = Diagram(
        fen=KINGS,
        caption=(Text(content="LEGENDA"),),
        style=DiagramStyle(caption_position=CaptionPosition.ABOVE),
    )
    pages, _ = _pdf(tmp_path, diagram)
    where = {word[4]: word for word in pages[0]}
    assert where["LEGENDA"][3] < where["8"][1]


def test_a_game_prints_its_nags_as_signs(tmp_path: Path) -> None:
    """``$1`` is how PGN stores a ``!``; a dollar inside a comment is the author's."""
    game = game_from_pgn("1. e4 $1 {custa $5} e5 $6 2. Nf3 $14 (2. f4 $4) *")
    pages, _ = _pdf(tmp_path, game)
    text = _text(pages)
    assert "1. e4! custa $5 1... e5?! 2. Nf3\u2a72 (2. f4??) *" in text, ascii(text)


def test_a_pdf_game_says_who_played(tmp_path: Path) -> None:
    """The header stands above the moves, with the unknown fields left out."""
    game = game_from_pgn(
        '[Event "Copa"]\n[Date "1999.??.??"]\n[White "Ana"]\n[Black "Bia"]\n'
        '[Result "1-0"]\n\n1. e4 e5 1-0'
    )
    pages, _ = _pdf(tmp_path, game)
    assert _text(pages) == "Ana \u2013 Bia Copa, 1999 1. e4 e5 1-0"


def test_the_render_options_silence_the_pdf_header_and_result(tmp_path: Path) -> None:
    game = GameScore(
        title="Titulo",
        headers=GameHeaders(white="Ana", black="Bia", result="1-0"),
        render=GameRenderOptions(show_headers=False, show_result=False),
        children=(MoveNode(san="e4", ply=1),),
    )
    pages, _ = _pdf(tmp_path, game)
    assert _text(pages) == "Titulo 1. e4"


def test_a_pdf_game_header_is_not_left_alone_at_the_foot_of_the_page(tmp_path: Path) -> None:
    """Whatever stands above it, the header is on the page its moves begin on."""
    game = GameScore(
        headers=GameHeaders(white="Ana", black="Bia", event="Copa"),
        children=(MoveNode(san="e4", ply=1),),
    )
    broken = set()
    for lines in range(57, 62):
        pages, _ = _pdf(tmp_path, *[_paragraph("x")] * lines, game)
        where = {word[4]: number for number, page in enumerate(pages) for word in page}
        assert where["Ana"] == where["e4"], lines
        broken.add(where["Ana"])
    assert len(broken) == 2, "nenhuma das alturas testadas chegou ao pe da pagina"


# --------------------------------------------------------------------------- #
# A failing write keeps the previous file
# --------------------------------------------------------------------------- #
def _export_pdf(target: Path, document: Document) -> None:
    PdfExporter().export(document, target, PdfOptions())


def _export_tex(target: Path, document: Document) -> None:
    LatexExporter().export(document, target, LatexOptions())


@pytest.mark.parametrize(
    ("export", "target", "victim"),
    [
        (_export_pdf, "livro.pdf", "livro.pdf"),
        (_export_pdf, "livro.pdf", "livro.caissa.json"),
        (_export_tex, "livro.tex", "livro.tex"),
        (_export_tex, "livro.tex", "Makefile"),
    ],
)
def test_a_failed_export_keeps_the_previous_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    export: Callable[[Path, Document], None],
    target: str,
    victim: str,
) -> None:
    """The disk fills while ``victim`` is being written; the old one must survive."""
    export(tmp_path / target, _document(_paragraph("bom")))
    before = (tmp_path / victim).read_bytes()
    _full_disk_for(monkeypatch, victim)

    with pytest.raises((OSError, ExportError)):
        export(tmp_path / target, _document(_paragraph("novo " * 50)))

    assert (tmp_path / victim).read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


def _full_disk_for(monkeypatch: pytest.MonkeyPatch, victim: str) -> None:
    """Make every write aimed at ``victim`` stop after its first bytes."""
    real_open, real_mkstemp, real_fdopen = Path.open, tempfile.mkstemp, os.fdopen
    handles: set[int] = set()

    class _Full:
        """A stream that takes four bytes and then reports a full disk."""

        def __init__(self, stream: object) -> None:
            self._stream = stream

        def __enter__(self) -> _Full:
            return self

        def __exit__(self, *exc: object) -> None:
            self._stream.close()

        def write(self, data: bytes | str) -> int:
            self._stream.write(data[:4])
            raise OSError(28, "No space left on device")

    def open_(self: Path, mode: str = "r", *args: object, **kwargs: object) -> object:
        stream = real_open(self, mode, *args, **kwargs)
        return _Full(stream) if self.name == victim and "w" in mode else stream

    def mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
        handle, name = real_mkstemp(*args, **kwargs)
        # The atomic helper writes to a neighbour named after the destination.
        if Path(name).name.startswith(f".{victim}."):
            handles.add(handle)
        return handle, name

    def fdopen(handle: int, *args: object, **kwargs: object) -> object:
        stream = real_fdopen(handle, *args, **kwargs)
        return _Full(stream) if handle in handles else stream

    monkeypatch.setattr(Path, "open", open_)
    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(os, "fdopen", fdopen)


# --------------------------------------------------------------------------- #
# What only looking at the page showed
# --------------------------------------------------------------------------- #
def _rows(pages: list[list[tuple]]) -> list[str]:
    """The printed lines, top to bottom, each as its words."""
    lines: dict[tuple[int, int], list[str]] = {}
    for number, page in enumerate(pages):
        for word in page:
            lines.setdefault((number, round(word[3])), []).append(word[4])
    return [" ".join(words) for _, words in sorted(lines.items())]


def test_a_list_item_starts_on_the_line_of_its_marker(tmp_path: Path) -> None:
    inner = ListBlock(items=(ListItem(content=(_paragraph("roque"),)),))
    outer = ListBlock(
        kind=ListKind.ORDERED,
        items=(
            ListItem(content=(_paragraph("Desenvolver"), _paragraph("Sem pressa"))),
            ListItem(content=(inner,)),
        ),
    )
    pages, _ = _pdf(tmp_path, outer)
    assert _rows(pages) == ["1. Desenvolver", "Sem pressa", "2.", "\u2022 roque"]


def test_a_list_inside_a_cell_starts_on_the_line_of_its_marker(tmp_path: Path) -> None:
    items = ListBlock(
        kind=ListKind.ORDERED,
        items=tuple(ListItem(content=(_paragraph(text),)) for text in ("um", "dois")),
    )
    pages, _ = _pdf(tmp_path, Table(rows=(TableRow(cells=(TableCell(content=(items,)),)),)))
    assert _rows(pages) == ["1. um", "2. dois"]


def test_a_comment_is_printed_without_the_braces_of_the_file(tmp_path: Path) -> None:
    pages, _ = _pdf(tmp_path, game_from_pgn("1. e4 {vale $5 aqui} e5 (1... c5 {Siciliana}) *"))
    assert _text(pages) == "1. e4 vale $5 aqui 1... e5 (1... c5 Siciliana) *"


def test_an_unknown_day_is_left_out_of_the_date(tmp_path: Path) -> None:
    def dated(date: str) -> str:
        headers = GameHeaders(event="Roma", date=date)
        return _latex(tmp_path, GameScore(headers=headers))[0]

    assert "Roma, 1620}" in dated("1620.??.??")
    assert "Roma, 1620.05}" in dated("1620.05.??")
    assert "Roma, 1620.05.02}" in dated("1620.05.02")


def test_a_solution_does_not_print_the_mark_of_an_unfinished_game(tmp_path: Path) -> None:
    fen = "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"
    diagram = Diagram(fen=fen, solution=GameScore(children=(MoveNode(san="Rd8#", ply=1),)))
    assert _text(_pdf(tmp_path, diagram)[0]).endswith("1. Rd8#")
    assert _latex(tmp_path, diagram)[0].rstrip().endswith("\\mainline{1. Rd8#}")


def test_a_long_cell_breaks_its_line_instead_of_leaving_the_page(tmp_path: Path) -> None:
    long = "um texto comprido que precisa quebrar dentro da sua coluna"
    row = TableRow(cells=(_cell(long), _cell("1620"), _cell("60%")))
    body, _ = _latex(tmp_path, Table(rows=(row,)))
    box = "\\parbox[t]{\\dimexpr\\linewidth*1/3-2\\tabcolsep\\relax}"
    assert f"{box}{{\\raggedright {long}" in body
    assert "\\strut} & 1620 & 60\\%" in body
