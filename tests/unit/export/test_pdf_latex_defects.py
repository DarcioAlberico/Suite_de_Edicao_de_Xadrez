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
    Diagram,
    Document,
    DocumentMetadata,
    Endnote,
    Footnote,
    GameScore,
    ListBlock,
    ListItem,
    ListKind,
    MoveNode,
    NoteRef,
    Paragraph,
    Table,
    TableCell,
    TableRow,
    Text,
)
from caissa.export.base import ExportError, ExportResult
from caissa.export.latex import LatexExporter, LatexOptions
from caissa.export.pdf import PdfExporter, PdfOptions
from caissa.export.text import game_from_pgn

pymupdf = pytest.importorskip("pymupdf")

KINGS = "8/8/8/8/8/8/8/K6k w - - 0 1"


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


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="Nenhum pdflatex nesta maquina.")
@pytest.mark.timeout(300)
def test_an_annotated_game_compiles(tmp_path: Path) -> None:
    """``xskak`` replays the moves: a wrong number or colour is a fatal error."""
    game = game_from_pgn(
        '[SetUp "1"]\n[FEN "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 12"]\n\n'
        "12. Nf3 $1 (12. f4 {risky} exf4 (12... d5 13. exd5 Qxd5 $141) 13. Nf3 $14) "
        "12... Nc6 {quiet} 13. Bc4 Nf6 14. O-O $146 *"
    )
    _, result = _latex(tmp_path, game)
    engine = shutil.which("pdflatex") or ""
    flags = ["-interaction=nonstopmode", "-halt-on-error"]
    if "miktex" in engine.lower():
        flags.append("--disable-installer")  # a test never downloads a package
    run = subprocess.run(  # noqa: S603 - the engine found on this machine
        [engine, *flags, result.path.name],
        cwd=tmp_path,
        capture_output=True,
        timeout=280,
        check=False,
    )
    assert run.returncode == 0, run.stdout.decode("utf-8", "replace")[-3000:]
    with pymupdf.open(str(tmp_path / "livro.pdf")) as handle:
        printed = "".join(page.get_text() for page in handle)
    assert [word for word in ("risky", "quiet", "$141") if word not in printed] == []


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
