"""What one page leaves for the next, and what the reviewer settled, whoever read the page."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from caissa.core.model import Figure, Heading, Paragraph, plain_text
from caissa.ingest.pdf import PdfImportOptions, import_pdf
from caissa.ingest.pdf.textlayer import PageText, TextLine, TextSpan
from caissa.ocr.review import Action, Decided, ReviewDecisions

from .conftest import LOREM, PageSpec, requires_pymupdf, two_column_page

pytestmark = requires_pymupdf

SCAN = PageSpec(images=[(0.0, 0.0, 612.0, 792.0, 200, 260)])
FIRST, SECOND = (72.0, 96.0, 300.0, 108.0), (72.0, 288.0, 300.0, 300.0)


class GlyphLikeReader:
    """A reader that answers with the page's text and keeps no regions, as the trunk's does."""

    name = "glifo"

    def __init__(self) -> None:
        self.pages_read: list[int] = []

    def __call__(self, _page, frame, _verdict):
        self.pages_read.append(frame.index)
        return PageText(frame=frame, source="glifo", lines=tuple(
            TextLine(box=box, block_index=n, spans=(
                TextSpan(text=text, box=box, size=10.0, confidence=0.6),))
            for n, (box, text) in enumerate([(FIRST, "the r0ok belongs"), (SECOND, "clean line")])))


def _texts(document):
    return [plain_text(b.content) for b in document.body if isinstance(b, Paragraph | Heading)]


def _import(path, *decided):
    return import_pdf(path, PdfImportOptions(
        ocr=GlyphLikeReader(), detect_diagrams=False,
        review_decisions=ReviewDecisions(entries=decided)))


@pytest.mark.parametrize("action", [Action.EDIT, Action.ACCEPT])
def test_the_reviewers_text_reaches_the_book_whoever_reads_the_page(pdf_file, action):
    done = _import(pdf_file([SCAN]), Decided(0, FIRST, action, text="the rook belongs"))
    assert _texts(done.document) == ["the rook belongs", "clean line"]
    settled, clean = (b for b in done.document.body if isinstance(b, Paragraph))
    assert settled.provenance.verified_by_human
    assert settled.provenance.confidence == 1.0
    assert not clean.provenance.verified_by_human
    assert done.report.counters["review_decisions_applied"] == 1


def test_a_region_kept_as_an_image_is_an_image(pdf_file):
    done = _import(pdf_file([SCAN]), Decided(0, FIRST, Action.KEEP_IMAGE))
    assert _texts(done.document) == ["clean line"]
    assert any(isinstance(b, Figure) for b in done.document.body)


def test_a_decision_that_decides_nothing_changes_nothing(pdf_file):
    done = _import(pdf_file([SCAN]), Decided(0, FIRST, Action.ACCEPT),
                   Decided(0, SECOND, Action.SKIP))
    assert _texts(done.document) == ["the r0ok belongs", "clean line"]
    assert done.report.counters["review_decisions_applied"] == 0


class NothingReadable:
    """The service on a page it abstains from: a trace with the region, and no text."""

    last = None

    def __call__(self, _page, frame, _verdict):
        from caissa.ingest.pdf.ocr_service import PageRecognition, RegionRecognition
        from caissa.ocr.decision import Decision, RegionDecision
        from caissa.ocr.types import BBox, OcrResult, RegionKind

        box = BBox(300.0, 400.0, 950.0, 50.0)
        self.last = PageRecognition(page_index=frame.index, dpi=300.0, regions=[RegionRecognition(
            reading_order=0, kind=RegionKind.PARAGRAPH, box_px=box,
            result=OcrResult(engine="tesseract", lang="eng", lines=()),
            decision=RegionDecision(Decision.ABSTAINED, 0.1, 0.78, 0.55, ("ilegível",)),
            engine="tesseract", variant="base", score=0.1)],
            portfolio=None, notes=[], duration_s=0.1, whole_page=False, engines={})


def test_an_unread_page_leaves_no_picture_on_the_next_one(pdf_file):
    text_page, _ = two_column_page([LOREM], [LOREM])
    done = import_pdf(pdf_file([SCAN, text_page]), PdfImportOptions(
        ocr=NothingReadable(), detect_diagrams=False))
    second = [b for b in done.document.body if b.provenance and b.provenance.page_index == 1]
    assert second
    first = [b for b in done.document.body if b not in second]
    assert len(first) == 1, "the page is there once, as the picture of the whole of it"


def test_the_first_page_the_service_reads_knows_its_diagrams(pdf_file, monkeypatch):
    """The service is built when the first page needs it, after that page's boards were found."""
    from caissa.ingest.pdf import DiagramHit, ocr_service

    seen = []

    class Service:
        name, available, last, book_cipher, page_context, lang = "ocr", True, None, None, None, ""

        def __init__(self, **_kwargs) -> None:
            pass

        def __call__(self, _page, frame, _verdict):
            seen.append(tuple(d.fen for d in self.page_context.diagrams)
                        if self.page_context else None)

    monkeypatch.setattr(ocr_service, "OcrService", Service)
    fen = "8/8/4k3/8/8/4K3/4P3/8 w - - 0 1"
    import_pdf(pdf_file([SCAN, SCAN]), PdfImportOptions(
        page_reader="servico", book_models=False, book_cipher=False,
        diagram_finder=lambda *_: [DiagramHit(box=(100.0, 400.0, 300.0, 600.0), fen=fen)]))
    assert seen == [(fen,), (fen,)]


def test_a_rotated_page_keeps_its_text_where_the_reader_sees_it(tmp_path):
    """MuPDF gives text boxes before the page's rotation; the page is seen after it."""
    pymupdf = pytest.importorskip("pymupdf")
    from caissa.ocr.engines.pdf_text_layer import PdfTextLayerEngine
    from caissa.ocr.layout.analyze import lines_from_pdf_page
    from caissa.ocr.types import BBox

    doc = pymupdf.open()
    page = doc.new_page(width=400, height=600)
    page.insert_text((50, 80), "Torre na sétima", fontsize=12)
    page.set_rotation(90)
    where = pymupdf.Rect(page.search_for("Torre")[0]) * page.rotation_matrix
    seen = SimpleNamespace(x=(where.x0 + where.x1) / 2, y=(where.y0 + where.y1) / 2)

    def holds(box) -> bool:
        return box.x0 <= seen.x <= box.x1 and box.y0 <= seen.y <= box.y1

    assert holds(lines_from_pdf_page(page)[0].box)
    engine = PdfTextLayerEngine()
    line = engine._extract_lines(page, clip=None, scale=1.0, confidence=1.0, region_kind=None)[0]
    assert holds(line.box)
    assert holds(line.words[0].box)
    clip = BBox.from_edges(where.x0 - 5, where.y0 - 5, where.x1 + 5, where.y1 + 5)
    assert "Torre" in engine._page_text(page, clip)
