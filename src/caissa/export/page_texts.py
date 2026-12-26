"""The trunk's corrected pages, in place of the import's reading, before a book is written.

The trunk (ChessVisionOFF) corrects a book page by page in its *Texto* tab and keeps every
corrected page in a notebook of its own (its ``text/caderno.py``, S-610).  *Exportar o livro
para EPUB…/DOCX…* wrote the suite's reading of the same pages, so an afternoon of corrections
never reached the book (the trunk's ``docs/ROADMAP_MESA_DE_TEXTO.md``, R7).

What crosses is plain data -- a list of dicts, version :data:`FORMAT` -- because neither package
imports the other: in a checkout the suite runs on its own Python.  :meth:`PageText.from_dict`
reads it, and :func:`apply_page_texts` is the same move as
:func:`caissa.export.book.apply_diagram_decisions`: the import, with the person's work applied
to the pages it covers.

**The rule, per corrected page.**

* The page's **text** goes: every top-level :class:`Paragraph`, :class:`Heading` and
  :class:`GameScore` whose provenance places it on the page, the image of a page the import
  could not read (a bare :class:`ImageBlock` of kind ``IMAGE`` with no confidence), and the
  figure of an abstained OCR region (``note`` starting with ``"OCR abstido"``).  The notebook
  holds what those said, read and corrected.
* The page's **pictures** stay -- diagrams, figures -- in their order, and each diagram mark
  of the notebook takes the one printed at the same place of the page (its ``rect``), so the
  diagram lands between the paragraphs where the person sees it.  What no mark took follows the
  page's text.  The order alone does not say which is which: the two readers order the columns
  differently and one may miss a diagram the other found, and an arrow would land on the wrong
  board.  It decides only where a side has no place to compare (:func:`_diagram_of_each_mark`).
* The **marks printed on a diagram** (the trunk's ``marks``: star, X, ring, dot, cross, read
  from the crop by two readers that agreed) go onto the diagram the mark took, as IR
  :class:`Mark` s -- see :data:`_MARK_OF_NOTEBOOK`.  The import's reading has no such marks, so
  nothing of it is lost.  Its ``strokes`` -- the arrows, rules and frames a person annotated --
  go with them, with the exact path the book has.
* The new blocks take the place of the page's first block, or follow the previous page's last
  one when the import had nothing on the page.

A paragraph the import joined across two pages belongs to its first page; replacing that page
drops the continuation, and :attr:`PageTextsApplied.notes` says so -- it is the one loss the
rule makes, and saying it is what keeps it from being silent.

**And the way back** (:func:`page_texts_of`, the trunk's R7 de volta): the pages of an import
written in the same format, so the corrections made in the *Revisão de texto* window reach the
trunk's notebook.  The page's paragraphs, headings and scores in order, each diagram as a mark
with its position; emphasis, style and alignment as above, read back.  Who decides which pages go
and how the import got the decisions is :mod:`caissa.export.reviewed_pages`.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from caissa.core.model import (
    Alignment,
    Block,
    Diagram,
    Document,
    Emphasis,
    Figure,
    GameScore,
    Heading,
    ImageBlock,
    Mark,
    MarkKind,
    Paragraph,
    ParagraphProps,
    Provenance,
    RunProps,
    SourceKind,
    StrikeStyle,
    Strong,
    Text,
    UnderlineStyle,
    inline_children,
    plain_text,
)
from caissa.core.model.marks import is_square_name, squares_of_path
from caissa.ingest.pdf import ImportResult

__all__ = [
    "FORMAT",
    "PageText",
    "PageTextsApplied",
    "TextParagraph",
    "TextRun",
    "apply_page_texts",
    "ir_marks",
    "ir_strokes",
    "page_text_of",
    "page_texts_from",
    "page_texts_of",
]

FORMAT: Final = 1
"""The version of the data the trunk sends (its ``text/caderno_na_suite.FORMATO``)."""

_STYLES: Final[dict[str, str]] = {
    "": "Body",
    "heading": "Heading 1",
    "notation": "Movetext",
    "caption": "Caption",
}
_ALIGNMENTS: Final[dict[str, Alignment]] = {
    "left": Alignment.LEFT,
    "center": Alignment.CENTER,
    "right": Alignment.RIGHT,
    "justify": Alignment.JUSTIFY,
}
_MARK_OF_NOTEBOOK: Final[dict[str, tuple[MarkKind, str | None, bool]]] = {
    "bolinha-branca": (MarkKind.DOT, None, False),
    "bolinha-preta": (MarkKind.DOT, None, True),
    "x": (MarkKind.CROSS, None, False),
    "cruz": (MarkKind.LABEL, "+", False),
    "estrela-preta": (MarkKind.LABEL, "★", False),
    "estrela-branca": (MarkKind.LABEL, "☆", False),
}
"""The trunk's square marks (its ``marcas_de_casa``) as IR marks: kind, label text, filled.

The book's hollow dot is a ``DOT`` that is not ``filled``, and not a ``CIRCLE``: the circle is
the analysis ring round the whole square, and the printed one is under half of it.
:mod:`caissa.export.diagrams` draws all six as the book's symbols (``bsvg.SymbolMark``).  A mark
the trunk names and this table does not is left out, with a note, rather than drawn as
something else."""

_STROKE_OF_NOTEBOOK: Final[dict[str, MarkKind]] = {
    "seta": MarkKind.ARROW,
    "reta": MarkKind.LINE,
    "moldura": MarkKind.FRAME,
}
"""The trunk's strokes (its ``TIPOS_DE_TRACO``) as IR marks, each with its exact path."""

_BOARD_SIDE: Final = 8.0

Stroke = tuple[str, float, float, float, float]
"""``(trunk stroke, x0, y0, x1, y1)``, in squares from the a8 corner."""

PageRect = tuple[float, float, float, float]
"""``(x0, y0, x1, y1)`` on the page, in points from its top left corner."""

_SAME_PLACE: Final = 0.5
"""From this share of overlap (intersection over union) two rectangles are the same diagram.  The
two detectors differ by a point or so on a board 150 points wide; neighbours do not overlap."""

_JOINED: Final = "continua até a página"
"""What the importer writes in ``provenance.note`` of a paragraph joined across pages."""


@dataclass(frozen=True, slots=True)
class TextRun:
    """A stretch of one paragraph with one emphasis."""

    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False

    def props(self) -> RunProps:
        return RunProps(
            font_weight=700 if self.bold else None,
            italic=True if self.italic else None,
            underline=UnderlineStyle.SINGLE if self.underline else None,
            strikethrough=StrikeStyle.SINGLE if self.strike else None,
        )


@dataclass(frozen=True, slots=True)
class TextParagraph:
    """A paragraph of the page, or the mark of where one of its diagrams goes."""

    kind: str = "text"
    """``"text"`` or ``"diagram"``."""
    runs: tuple[TextRun, ...] = ()
    style: str = ""
    """``"heading"``, ``"notation"``, ``"caption"`` or ``""`` (body)."""
    alignment: str = ""
    fen: str = ""
    """For a diagram mark: the placement the trunk read, or ``""``.  Informative only."""
    marks: tuple[tuple[str, str], ...] = ()
    """For a diagram mark: ``(square, trunk mark)`` pairs, sorted by square."""
    strokes: tuple[Stroke, ...] = ()
    """For a diagram mark: the arrows, rules and frames a person annotated on it."""
    rect: PageRect | None = None
    """For a diagram mark: where the diagram is on the page; ``None`` from a trunk before it."""

    @property
    def is_diagram(self) -> bool:
        return self.kind == "diagram"


@dataclass(frozen=True, slots=True)
class PageText:
    """One corrected page of the trunk's notebook (zero-based ``page_index``)."""

    page_index: int
    paragraphs: tuple[TextParagraph, ...] = ()
    state: str = ""
    """``"editada"`` or ``"conferida"``, the notebook's words."""
    saved_at: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PageText:
        """Read one page; ``ValueError`` for a format this suite does not know."""
        version = data.get("format", FORMAT)
        if version != FORMAT:
            raise ValueError(f"formato de folha do caderno desconhecido: {version!r}")
        paragraphs = []
        for item in data.get("paragraphs", ()):
            kind = str(item.get("kind", "text"))
            if kind not in ("text", "diagram"):
                raise ValueError(f"parágrafo de tipo desconhecido: {kind!r}")
            runs = tuple(
                TextRun(
                    text=str(run.get("text", "")),
                    bold=bool(run.get("bold", False)),
                    italic=bool(run.get("italic", False)),
                    underline=bool(run.get("underline", False)),
                    strike=bool(run.get("strike", False)),
                )
                for run in item.get("runs", ())
            )
            paragraphs.append(
                TextParagraph(
                    kind=kind,
                    runs=runs,
                    style=str(item.get("style", "")),
                    alignment=str(item.get("alignment", "")),
                    fen=str(item.get("fen", "")),
                    marks=_marks_from(item.get("marks")),
                    strokes=_strokes_from(item.get("strokes")),
                    rect=_rect_from(item.get("rect")),
                )
            )
        return cls(
            page_index=int(data["page_index"]),
            paragraphs=tuple(paragraphs),
            state=str(data.get("state", "")),
            saved_at=str(data.get("saved_at", "")),
        )


def _marks_from(value: object) -> tuple[tuple[str, str], ...]:
    """``{"c6": "x"}`` as sorted pairs; absent is none.  ``ValueError`` for a bad square."""
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise ValueError(f"marcas do diagrama ilegíveis: {value!r}")
    pairs = []
    for square, kind in value.items():
        if not isinstance(square, str) or not is_square_name(square) or not isinstance(kind, str):
            raise ValueError(f"marca de diagrama inválida: {square!r}: {kind!r}")
        pairs.append((square, kind))
    return tuple(sorted(pairs))


def _strokes_from(value: object) -> tuple[Stroke, ...]:
    """``[{"kind": "seta", "from": [x, y], "to": [x, y]}]``; absent is none, a bad one refuses."""
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, str):
        raise ValueError(f"tracos do diagrama ilegiveis: {value!r}")
    strokes: list[Stroke] = []
    for item in value:
        try:
            kind = item["kind"]
            (x0, y0), (x1, y1) = item["from"], item["to"]
            numbers = (float(x0), float(y0), float(x1), float(y1))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"traco de diagrama invalido: {item!r}") from error
        if not isinstance(kind, str) or not all(0.0 <= number <= _BOARD_SIDE for number in numbers):
            raise ValueError(f"traco de diagrama invalido: {item!r}")
        strokes.append((kind, *numbers))
    return tuple(strokes)


def _rect_from(value: object) -> PageRect | None:
    """``[x0, y0, x1, y1]``; absent or without area is none, one that does not read refuses."""
    if value is None:
        return None
    try:
        x0, y0, x1, y1 = (float(number) for number in value)  # type: ignore[attr-defined]
    except (TypeError, ValueError) as error:
        raise ValueError(f"lugar do diagrama ilegível: {value!r}") from error
    if not all(math.isfinite(number) for number in (x0, y0, x1, y1)):
        raise ValueError(f"lugar do diagrama ilegível: {value!r}")
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


def ir_strokes(strokes: Iterable[Stroke]) -> tuple[tuple[Mark, ...], tuple[str, ...]]:
    """The trunk's strokes as IR marks; and the kinds this suite does not know."""
    marks: list[Mark] = []
    unknown: list[str] = []
    for name, *numbers in strokes:
        kind = _STROKE_OF_NOTEBOOK.get(name)
        if kind is None:
            unknown.append(name)
            continue
        x0, y0, x1, y1 = numbers
        path = (x0, y0, x1, y1)
        marks.append(Mark(kind=kind, squares=squares_of_path(path), path=path))
    return tuple(marks), tuple(unknown)


def ir_marks(pairs: Iterable[tuple[str, str]]) -> tuple[tuple[Mark, ...], tuple[str, ...]]:
    """The trunk's marks as IR marks, one per square; and the ones this suite does not know."""
    marks: list[Mark] = []
    unknown: list[str] = []
    for square, name in pairs:
        known = _MARK_OF_NOTEBOOK.get(name)
        if known is None:
            unknown.append(name)
            continue
        kind, text, filled = known
        marks.append(Mark(kind=kind, squares=(square,), text=text, filled=filled))
    return tuple(marks), tuple(unknown)


def page_texts_from(items: Iterable[PageText | Mapping[str, Any]]) -> dict[int, PageText]:
    """The pages by index; a later page with the same index replaces the earlier one."""
    pages: dict[int, PageText] = {}
    for item in items:
        page = item if isinstance(item, PageText) else PageText.from_dict(item)
        pages[page.page_index] = page
    return pages


@dataclass(frozen=True, slots=True)
class PageTextsApplied:
    """What :func:`apply_page_texts` did, besides the counter in the report."""

    imported: ImportResult
    pages: tuple[int, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)
    """One line per loss, one-based page first, in Portuguese for the status bar."""


def _page_of(block: Block) -> int | None:
    provenance = getattr(block, "provenance", None)
    source = block.source if isinstance(block, Diagram) else None
    if source is not None and source.page_index is not None:
        return int(source.page_index)
    if provenance is None or provenance.page_index is None:
        return None
    return int(provenance.page_index)


def _is_text(block: Block) -> bool:
    """A block whose words the notebook holds -- the ones that go."""
    if isinstance(block, (Paragraph, Heading, GameScore)):
        return True
    provenance = getattr(block, "provenance", None)
    note = (provenance.note or "") if provenance is not None else ""
    if isinstance(block, ImageBlock):
        # The image of a page the import did not read (`_scan_node`): a figure has a Figure.
        return provenance is not None and provenance.kind is SourceKind.IMAGE and not (
            provenance.confidence
        )
    if isinstance(block, Figure):
        return note.startswith("OCR abstido")
    return False


def _paragraph(item: TextParagraph, provenance: Provenance) -> Block:
    content = tuple(Text(content=run.text, props=run.props()) for run in item.runs if run.text)
    props = ParagraphProps(
        style=_STYLES.get(item.style, "Body"), alignment=_ALIGNMENTS.get(item.alignment)
    )
    if item.style == "heading":
        return Heading(level=1, content=content, props=props, provenance=provenance)
    return Paragraph(content=content, props=props, provenance=provenance)


def _provenance(page: PageText, model: Provenance | None) -> Provenance:
    when = f" em {page.saved_at}" if page.saved_at else ""
    return Provenance(
        kind=SourceKind.HUMAN,
        document_path=model.document_path if model is not None else None,
        document_hash=model.document_hash if model is not None else None,
        page_index=page.page_index,
        engine="caderno",
        confidence=1.0,
        verified_by_human=True,
        note=f"corrigido no caderno da aba Texto{when}",
    )


def _rect_of(block: Block) -> PageRect | None:
    """Where the import found the block, when it said so in points of the page."""
    rect = getattr(getattr(block, "provenance", None), "rect", None)
    if rect is None or rect.unit != "pt" or rect.width <= 0 or rect.height <= 0:
        return None
    return (rect.x, rect.y, rect.right, rect.bottom)


def _overlap(a: PageRect, b: PageRect) -> float:
    """Intersection over union of two rectangles with area."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    shared = width * height
    return shared / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - shared)


def _diagram_of_each_mark(
    marks: Sequence[TextParagraph], blocks: Sequence[Block]
) -> dict[int, tuple[int, bool]]:
    """``mark -> (block, sure)``: the diagram each notebook mark is, by its place on the page.

    Where one side has no place, the mark takes the next diagram left, as it did before the
    trunk sent it.  With places on both sides and **none** that meets, the two are not measuring
    the same page: the order still says where the diagrams go in the text, but ``sure`` is
    ``False``, and what was printed on one diagram must not be drawn on another.
    """
    diagrams = {i: _rect_of(b) for i, b in enumerate(blocks) if isinstance(b, Diagram)}
    pairs = sorted(
        (
            (_overlap(mark.rect, rect), m, d)
            for m, mark in enumerate(marks)
            for d, rect in diagrams.items()
            if mark.rect is not None and rect is not None
        ),
        key=lambda pair: (-pair[0], pair[1], pair[2]),
    )
    found: dict[int, tuple[int, bool]] = {}
    left = dict(diagrams)
    for share, m, d in pairs:
        if share >= _SAME_PLACE and m not in found and d in left:
            found[m] = (d, True)
            del left[d]
    same_page = bool(found)
    for m, mark in enumerate(marks):
        if m in found:
            continue
        for d, rect in left.items():
            comparable = mark.rect is not None and rect is not None
            if comparable and same_page:
                continue
            found[m] = (d, not comparable)
            del left[d]
            break
    return found


def _with_printed(diagram: Diagram, mark: TextParagraph) -> tuple[Diagram, tuple[str, ...]]:
    """The diagram with what the book prints on it, and the names this suite does not know."""
    if not (mark.marks or mark.strokes):
        return diagram, ()
    marks, unknown = ir_marks(mark.marks)
    strokes, unknown_strokes = ir_strokes(mark.strokes)
    marked = replace(diagram, marks=(*diagram.marks, *strokes, *marks))
    return marked, (*unknown, *unknown_strokes)


@dataclass(slots=True)
class _Left:
    """What the notebook's page has and the book will not."""

    diagrams: int = 0
    """Marks with no diagram in the import."""
    printed: int = 0
    """Diagrams whose printed marks were left out for want of the right board."""
    unknown: list[str] = field(default_factory=list)
    """Printed marks this suite does not know."""


def _new_blocks(
    page: PageText, kept: Sequence[Block], model: Provenance | None
) -> tuple[list[Block], _Left]:
    """The page as the notebook has it, with the kept pictures; and what was left out."""
    provenance = _provenance(page, model)
    found = _diagram_of_each_mark([p for p in page.paragraphs if p.is_diagram], kept)
    taken = {d for d, _sure in found.values()}
    waiting = dict(enumerate(kept))
    blocks: list[Block] = []
    left = _Left()
    mark = -1
    for item in page.paragraphs:
        if not item.is_diagram:
            if any(run.text for run in item.runs):
                blocks.append(_paragraph(item, provenance))
            continue
        mark += 1
        if mark not in found:
            left.diagrams += 1
            left.printed += bool(item.marks or item.strokes)
            continue
        index, sure = found[mark]
        # The pictures before it come along, but not a diagram another mark is waiting for.
        along = [i for i in waiting if i < index and i not in taken]
        blocks.extend(waiting.pop(i) for i in along)
        diagram = waiting.pop(index)
        if sure and isinstance(diagram, Diagram):
            diagram, unknown = _with_printed(diagram, item)
            left.unknown.extend(unknown)
        else:
            left.printed += bool(item.marks or item.strokes)
        blocks.append(diagram)
    blocks.extend(waiting.values())
    return blocks, left


def _page_blocks(page: PageText, blocks: Sequence[Block]) -> tuple[list[Block], list[str]]:
    """The new blocks of one page, from its blocks in the import; and what they left out."""
    model = next((b.provenance for b in blocks if getattr(b, "provenance", None)), None)
    notes = [
        f"página {page.page_index + 1}: o parágrafo que seguia na página seguinte saiu com o "
        "texto do caderno, e a parte de lá ficou de fora"
        for block in blocks
        if _is_text(block) and _JOINED in (getattr(block.provenance, "note", None) or "")
    ]
    new, left = _new_blocks(page, [b for b in blocks if not _is_text(b)], model)
    if left.unknown:
        notes.append(
            f"página {page.page_index + 1}: marca(s) do caderno que a suíte não conhece, "
            f"deixada(s) de fora: {', '.join(sorted(set(left.unknown)))}"
        )
    if left.diagrams:
        notes.append(
            f"página {page.page_index + 1}: {left.diagrams} diagrama(s) do caderno sem diagrama "
            "correspondente na importação"
        )
    if left.printed:
        notes.append(
            f"página {page.page_index + 1}: as setas e marcas de {left.printed} diagrama(s) do "
            "caderno ficaram de fora, porque a importação não achou o diagrama no mesmo lugar"
        )
    return new, notes


def _insert_in_order(body: list[Block], index: int, new: Sequence[Block]) -> None:
    """``new`` (page ``index``) before the first block of a later page; the body is in page order."""
    pages = [_page_of(block) for block in body]
    later = (i for i, page in enumerate(pages) if page is not None and page > index)
    at = next(later, len(body))
    body[at:at] = new


def apply_page_texts(
    imported: ImportResult, page_texts: Iterable[PageText | Mapping[str, Any]]
) -> PageTextsApplied:
    """The import with the trunk's corrected pages in place of its reading of them.

    Pages the import did not build are ignored -- the export writes the pages asked for, and
    a corrected page outside them is not one of them.  **The report is not touched**: it is
    the very object of the window's import in hand, which the next export receives again, and
    a counter added to it would count the same pages twice.  The pages applied are
    :attr:`PageTextsApplied.pages`; with none, the import comes back as it was.
    """
    pages = page_texts_from(page_texts)
    built = {int(p.index) for p in getattr(imported.report, "pages", ())}
    body = tuple(imported.document.body)
    if not built:
        built = {p for p in (_page_of(b) for b in body) if p is not None}
    wanted = {index: page for index, page in pages.items() if index in built}
    if not wanted:
        return PageTextsApplied(imported=imported)

    by_page: dict[int, list[int]] = {}
    for position, block in enumerate(body):
        index = _page_of(block)
        if index in wanted:
            by_page.setdefault(index, []).append(position)

    notes: list[str] = []
    replacement: dict[int, list[Block]] = {}  # position of the first block -> the new blocks
    dropped: set[int] = set()
    appended: list[tuple[int, list[Block]]] = []  # pages the import had nothing on
    for index, page in sorted(wanted.items()):
        positions = by_page.get(index, [])
        new, page_notes = _page_blocks(page, [body[p] for p in positions])
        notes.extend(page_notes)
        if positions:
            replacement[positions[0]] = new
            dropped.update(positions[1:])
        else:
            appended.append((index, new))

    result: list[Block] = []
    for position, block in enumerate(body):
        if position in replacement:
            result.extend(replacement[position])
        elif position not in dropped:
            result.append(block)
    for index, new in appended:
        _insert_in_order(result, index, new)

    document: Document = replace(imported.document, body=tuple(result))
    return PageTextsApplied(
        imported=ImportResult(document=document, report=imported.report),
        pages=tuple(sorted(wanted)),
        notes=tuple(notes),
    )


# --------------------------------------------------------------------------- the way back


_STYLE_BACK: Final[dict[str, str]] = {name: key for key, name in _STYLES.items() if key}
_ALIGNMENT_BACK: Final[dict[Alignment, str]] = {value: key for key, value in _ALIGNMENTS.items()}
_BOLD_FROM: Final = 600
"""The weight from which a run reads back as bold: semibold and up, as the trunk draws it."""


def _emphasis(props: RunProps | None, inherited: dict[str, bool]) -> dict[str, bool]:
    marks = dict(inherited)
    if props is None:
        return marks
    if props.font_weight is not None and props.font_weight >= _BOLD_FROM:
        marks["bold"] = True
    if props.italic:
        marks["italic"] = True
    if props.underline not in (None, UnderlineStyle.NONE):
        marks["underline"] = True
    if props.strikethrough not in (None, StrikeStyle.NONE):
        marks["strike"] = True
    return marks


def _runs(nodes: Iterable[Any], inherited: dict[str, bool]) -> list[dict[str, Any]]:
    """The inlines as runs of one emphasis each; a move or a glyph reads as its text."""
    runs: list[dict[str, Any]] = []

    def add(text: str, marks: dict[str, bool]) -> None:
        if not text:
            return
        marks = {k: v for k, v in marks.items() if v}
        if runs and {k: v for k, v in runs[-1].items() if k != "text"} == marks:
            runs[-1]["text"] += text
        else:
            runs.append({"text": text, **marks})

    def walk(items: Iterable[Any], marks: dict[str, bool]) -> None:
        for node in items:
            if isinstance(node, Text):
                add(node.content, _emphasis(node.props, marks))
                continue
            inner = _emphasis(getattr(node, "props", None), marks)
            if isinstance(node, Emphasis):
                inner["italic"] = True
            elif isinstance(node, Strong):
                inner["bold"] = True
            children = inline_children(node)
            if children:
                walk(children, inner)
            else:
                add(plain_text((node,)), inner)

    walk(nodes, inherited)
    return runs


def _paragraph_dict(block: Paragraph | Heading) -> dict[str, Any] | None:
    props = block.props
    marks = _emphasis(getattr(block, "run_props", None), {})
    runs = _runs(block.content, marks)
    if not "".join(r["text"] for r in runs).strip():
        return None
    style = "heading" if isinstance(block, Heading) else _STYLE_BACK.get(props.style or "", "")
    alignment = _ALIGNMENT_BACK.get(props.alignment, "") if props.alignment is not None else ""
    return {"kind": "text", "style": style, "alignment": alignment, "runs": runs}


def page_text_of(
    imported: ImportResult, page_index: int, *, state: str = "editada", saved_at: str = ""
) -> dict[str, Any]:
    """One page of the import in the trunk's format: its text in order, its diagrams as marks.

    A score reads as its movetext, in the notation style -- the notebook has no game object, and
    the moves are what the page printed.  Pictures that are not diagrams stay out: the notebook
    holds words and diagram marks.
    """
    from caissa.export.text import game_to_pgn

    paragraphs: list[dict[str, Any]] = []
    for block in imported.document.body:
        if _page_of(block) != page_index:
            continue
        if isinstance(block, (Paragraph, Heading)):
            paragraph = _paragraph_dict(block)
            if paragraph is not None:
                paragraphs.append(paragraph)
        elif isinstance(block, GameScore):
            moves = game_to_pgn(block, include_headers=False).strip()
            if moves:
                paragraphs.append({"kind": "text", "style": "notation", "alignment": "",
                                   "runs": [{"text": moves}]})
        elif isinstance(block, Diagram):
            mark: dict[str, Any] = {"kind": "diagram", "fen": block.fen, "alignment": ""}
            rect = _rect_of(block)
            if rect is not None:
                mark["rect"] = list(rect)
            paragraphs.append(mark)
    return {"format": FORMAT, "page_index": int(page_index), "state": state, "saved_at": saved_at,
            "paragraphs": paragraphs}


def page_texts_of(
    imported: ImportResult, pages: Iterable[int], *, saved_at: Mapping[int, str] | None = None
) -> list[dict[str, Any]]:
    """:func:`page_text_of` for each page the import built, in page order."""
    built = {int(p.index) for p in getattr(imported.report, "pages", ())}
    if not built:
        built = {p for p in (_page_of(b) for b in imported.document.body) if p is not None}
    when = saved_at or {}
    return [page_text_of(imported, index, saved_at=when.get(index, ""))
            for index in sorted({int(p) for p in pages} & built)]
