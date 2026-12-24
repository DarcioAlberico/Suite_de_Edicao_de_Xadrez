"""Sol §SOL-0/§SOL-11: a labelling project records every verdict, exports
to the three consumers in their shapes, and never lets a blind page out as
training or calibration data."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest

from caissa.ocr.golden import Partition, load_manifest, partition_for
from caissa.ocr.labeling import (
    LabelProject,
    LineLabel,
    LineStatus,
    PageLabels,
    RegionLabel,
    WordHint,
    item_id_for,
)
from caissa.ocr.labeling.export import (
    calibration_pairs,
    corrections,
    manifest_items,
    merge_into_manifest,
    normalise_truth,
    partition_split,
    write_ground_truth,
)
from caissa.ocr.review import blind_guard

# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #


def _line(index: int, y: float, text: str, conf: float = 0.95, *, alt: tuple = ()) -> LineLabel:
    words = tuple(
        WordHint(text=w, confidence=conf if n else 0.99, box=(50 + 30 * n, y, 78 + 30 * n, y + 10))
        for n, w in enumerate(text.split())
    )
    return LineLabel(
        index=index,
        box=(50, y, 300, y + 10),
        hypothesis=text,
        confidence=conf,
        words=words,
        alternatives=alt,
    )


def _page(document: str = "Livro", page_index: int = 3, *, pdf_path: str = "") -> PageLabels:
    region = RegionLabel(
        index=0,
        rect=(50, 100, 300, 150),
        kind="paragraph",
        reading_order=0,
        engine="tesseract",
        score=0.8,
        decision="review",
        prose_lang="pt",
        notation_lang="pt",
        lines=[
            _line(0, 100, "1.e4 e5 2.Cf3 Cc6 3.Bb5 a6 4.Ba4 Cf6"),
            _line(
                1,
                115,
                "a torre pertence à coluna aberta",
                conf=0.6,
                alt=(("upscale/tesseract", "a torre pertence a coluna aberta"),),
            ),
            _line(2, 130, "ruído", conf=0.2),
        ],
    )
    return PageLabels(
        document=document,
        pdf_path=pdf_path,
        page_index=page_index,
        width_pt=400,
        height_pt=600,
        dpi=300,
        lang="por+eng",
        regions=[region],
    )


def _blind_page_index(document: str, rect=(50, 100, 300, 150)) -> tuple[int, int]:
    """A page index whose region id hashes to blind, and one that does not."""
    blind = next(
        i for i in range(1000) if partition_for(item_id_for(document, i, rect)) is Partition.BLIND
    )
    open_ = next(
        i
        for i in range(1000)
        if partition_for(item_id_for(document, i, rect)) is not Partition.BLIND
    )
    return blind, open_


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #


def test_decisions_are_recorded_timed_and_audited(tmp_path: Path):
    project = LabelProject.open_or_create(tmp_path / "proj", reviewer="ana")
    page = _page()
    project.put_page(page)
    l0, l1, l2 = page.regions[0].lines
    project.decide(page, l0, LineStatus.ACCEPTED, seconds=2.5)
    project.decide(
        page, l1, LineStatus.EDITED, text="a torre pertence à coluna aberta.", seconds=8.0
    )
    project.decide(page, l2, LineStatus.REJECTED, seconds=1.0, note="mancha")
    assert l0.text == l0.hypothesis
    assert l1.text.endswith(".")
    assert l2.text == ""
    assert l0.reviewer == "ana"
    assert page.seconds == pytest.approx(11.5)
    assert page.regions[0].complete
    audit = [
        json.loads(row)
        for row in (tmp_path / "proj" / "audit.jsonl").read_text("utf-8").splitlines()
    ]
    assert [a["action"] for a in audit] == ["accepted", "edited", "rejected"]
    with pytest.raises(ValueError, match="texto corrigido"):
        project.decide(page, l0, LineStatus.EDITED)


def test_project_round_trips_through_disk(tmp_path: Path):
    project = LabelProject.open_or_create(tmp_path / "proj", name="p", reviewer="ana")
    project.add_document(tmp_path / "Livro.pdf")
    page = _page()
    project.put_page(page)
    project.decide(page, page.regions[0].lines[1], LineStatus.EDITED, text="corrigida")
    project.save()
    again = LabelProject.load(tmp_path / "proj")
    assert again.reviewer == "ana"
    assert "Livro" in again.documents
    loaded = again.page("Livro", 3)
    assert loaded is not None
    line = loaded.regions[0].lines[1]
    assert line.status is LineStatus.EDITED
    assert line.truth == "corrigida"
    assert line.alternatives == (("upscale/tesseract", "a torre pertence a coluna aberta"),)
    assert loaded.regions[0].lines[0].words[1].confidence == pytest.approx(0.95)
    assert again.summary()["lines"]["edited"] == 1


def test_doubt_follows_weak_words_empty_readings_and_disagreement():
    page = _page()
    l0, l1, l2 = page.regions[0].lines
    assert not l0.doubtful(0.85)
    assert l1.doubtful(0.85)
    assert l1.low_confidence_words(0.85)
    assert l2.doubtful(0.85)
    assert LineLabel(index=9, box=(0, 0, 1, 1), hypothesis="").doubtful(0.85)
    sure = _line(3, 0, "texto", conf=0.99, alt=(("x", "outro"),))
    assert sure.doubtful(0.85), "a candidate that disagrees is a doubt even at high confidence"


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #


def _decided_project(
    tmp_path: Path, page_index: int, *, document: str = "Livro"
) -> tuple[LabelProject, PageLabels]:
    project = LabelProject.open_or_create(tmp_path / "proj", name="p", reviewer="ana")
    page = _page(document, page_index)
    project.put_page(page)
    l0, l1, l2 = page.regions[0].lines
    project.decide(page, l0, LineStatus.ACCEPTED)
    project.decide(page, l1, LineStatus.EDITED, text="a torre pertence à coluna aberta.")
    project.decide(page, l2, LineStatus.REJECTED)
    return project, page


def test_manifest_items_carry_the_human_truth_and_the_scan_source(tmp_path: Path):
    _, open_index = _blind_page_index("Livro")
    project, page = _decided_project(tmp_path, open_index)
    page.regions[0].start_fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    items = manifest_items(project)
    assert len(items) == 1
    item = items[0]
    assert item.regions[0].start_fen.startswith("rnbqkbnr/")
    assert str(item.source) == "pdf-scan"
    assert item.book == "Livro"
    assert item.page_index == open_index
    assert item.clip == (50.0, 100.0, 300.0, 150.0)
    assert (
        item.regions[0].truth
        == "1.e4 e5 2.Cf3 Cc6 3.Bb5 a6 4.Ba4 Cf6\na torre pertence à coluna aberta."
    )
    assert item.genre == "movetext"
    assert item.regions[0].kind == "movetext"
    assert item.regions[0].moves[:3] == ("e4", "e5", "Cf3")
    assert "human-labelled" in item.tags
    assert item.strata == ("native",)
    # Incomplete region: nothing exported.
    project.reset(page, page.regions[0].lines[0])
    assert manifest_items(project) == []


def test_merge_into_manifest_replaces_by_id_and_keeps_blind(tmp_path: Path):
    blind_index, open_index = _blind_page_index("Livro")
    project, _ = _decided_project(tmp_path, open_index)
    blind_page = _page("Livro", blind_index)
    project.put_page(blind_page)
    for line in blind_page.regions[0].lines:
        project.decide(blind_page, line, LineStatus.ACCEPTED)
    manifest = tmp_path / "manifest.json"
    added, replaced = merge_into_manifest(manifest, manifest_items(project))
    assert (added, replaced) == (2, 0)
    added, replaced = merge_into_manifest(manifest, manifest_items(project))
    assert (added, replaced) == (0, 2)
    assert len(load_manifest(manifest, include_blind=True)) == 2
    assert len(load_manifest(manifest)) == 1, "the blind item is hidden by default"


def test_corrections_and_pairs_withhold_blind_pages(tmp_path: Path):
    blind_index, open_index = _blind_page_index("Livro")
    project, _ = _decided_project(tmp_path, open_index)
    blind_page = _page("Livro", blind_index)
    project.put_page(blind_page)
    for line in blind_page.regions[0].lines:
        project.decide(blind_page, line, LineStatus.ACCEPTED)
    rows = corrections(project)
    assert {r["page_index"] for r in rows} == {open_index}
    assert sorted(r["action"] for r in rows) == ["accept", "edit"]
    pairs = calibration_pairs(project)
    assert all(p["engine"] == "tesseract" for p in pairs)
    assert len(pairs) == 2
    edited = next(p for p in pairs if len(p["pairs"]) == 6)
    assert [ok for _, ok in edited["pairs"]] == [True] * 5 + [False], "the last word changed"
    assert project.blind_regions() == 1
    # The review model's guard agrees on which page is blind.
    guard = blind_guard(i.id for i in manifest_items(project))
    assert guard("Livro", blind_index)
    assert not guard("Livro", open_index)


def test_normalise_truth_is_nfc_single_spaced():
    assert normalise_truth("á  torre\t x") == "á torre x"


def test_ground_truth_writes_line_images_gt_and_index(tmp_path: Path):
    pymupdf = pytest.importorskip("pymupdf")
    blind_index, open_index = _blind_page_index("Livro")
    pdf = tmp_path / "Livro.pdf"
    doc = pymupdf.open()
    for _ in range(max(blind_index, open_index) + 1):
        page = doc.new_page(width=400, height=600)
        page.insert_text((50, 108), "1.e4 e5 2.Cf3 Cc6", fontsize=9)
        page.insert_text((50, 123), "a torre pertence", fontsize=9)
    doc.save(pdf)
    doc.close()
    project = LabelProject.open_or_create(tmp_path / "proj", reviewer="ana")
    project.add_document(pdf)
    open_page = _page("Livro", open_index, pdf_path=str(pdf))
    blind_page = _page("Livro", blind_index, pdf_path=str(pdf))
    for pg in (open_page, blind_page):
        project.put_page(pg)
        for line in pg.regions[0].lines[:2]:
            project.decide(pg, line, LineStatus.ACCEPTED)
        project.decide(pg, pg.regions[0].lines[2], LineStatus.REJECTED)
    report = write_ground_truth(project, tmp_path / "gt")
    assert report.written == 2
    assert report.withheld_blind == 2
    assert blind_page.blind_regions == 1
    assert open_page.blind_regions == 0
    names = sorted(p.name for p in (tmp_path / "gt").glob("*.png"))
    assert names == [f"Livro_p{open_index}_r0_l0.png", f"Livro_p{open_index}_r0_l1.png"]
    assert (tmp_path / "gt" / f"Livro_p{open_index}_r0_l0.gt.txt").read_text(
        "utf-8"
    ) == "1.e4 e5 2.Cf3 Cc6 3.Bb5 a6 4.Ba4 Cf6\n"
    split = partition_split(tmp_path / "gt" / "index.jsonl")
    assert sum(len(v) for v in split.values()) == 2
    assert "blind" not in split
    from PIL import Image

    with Image.open(tmp_path / "gt" / names[0]) as image:
        assert image.height > 20
        assert image.width > image.height


# --------------------------------------------------------------------------- #
# Recognition → labels, with a fake service
# --------------------------------------------------------------------------- #


@dataclass
class _Word:
    text: str
    confidence: float
    box: object


@dataclass
class _Line:
    words: tuple
    box: object
    block_index: int = 0
    paragraph_index: int = 0

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def confidence(self) -> float:
        return min(w.confidence for w in self.words)


@dataclass
class _Result:
    lines: tuple = ()


@dataclass
class _Candidate:
    variant: str
    engine: str
    result: _Result


@dataclass
class _Region:
    reading_order: int
    kind: str
    box_px: object
    result: _Result
    decision: object
    engine: str = "tesseract"
    variant: str = "original"
    score: float = 0.7
    candidates: tuple = ()


@dataclass
class _Recognition:
    dpi: float
    regions: list
    engines: dict = field(default_factory=lambda: {"tesseract": "5.5"})
    notes: list = field(default_factory=list)


class _FakeService:
    lang = "por+eng"

    def recognize_image(self, image, *, dpi, lang="", page_index=0):
        from caissa.ocr.types import BBox

        scale = dpi / 72.0
        w1 = _Word("Olá", 0.98, BBox(50 * scale, 100 * scale, 30 * scale, 10 * scale))
        w2 = _Word("mundo", 0.40, BBox(85 * scale, 100 * scale, 40 * scale, 10 * scale))
        line = _Line((w1, w2), BBox(50 * scale, 100 * scale, 75 * scale, 10 * scale))
        line2 = _Line(
            (_Word("segundo", 0.9, BBox(50 * scale, 130 * scale, 60 * scale, 10 * scale)),),
            BBox(50 * scale, 130 * scale, 60 * scale, 10 * scale),
            paragraph_index=1,
        )
        other = _Line((_Word("Olá", 0.9, w1.box), _Word("mundo!", 0.9, w2.box)), line.box)
        decision = SimpleNamespace(decision="review", reasons_pt=("Escore 0.70 abaixo do limite",))
        region = _Region(
            0,
            "page",
            BBox(0, 0, 400 * scale, 600 * scale),
            _Result((line, line2)),
            decision,
            candidates=(
                _Candidate("original", "tesseract", _Result((line, line2))),
                _Candidate("upscale", "tesseract", _Result((other,))),
            ),
        )
        return _Recognition(dpi=dpi, regions=[region])


def test_label_page_lays_out_lines_in_points_with_alternatives(tmp_path: Path):
    pymupdf = pytest.importorskip("pymupdf")
    from caissa.ocr.labeling.recognise import label_page, recognise_rect

    pdf = tmp_path / "Livro.pdf"
    doc = pymupdf.open()
    doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    page = label_page(_FakeService(), pdf, "Livro", 0, dpi=300, lang="por+eng")
    assert page.width_pt == 400
    assert page.engines == {"tesseract": "5.5"}
    # A whole-page region is split by the engine's own paragraphs.
    assert [r.kind for r in page.regions] == ["paragraph", "paragraph"]
    first = page.regions[0]
    assert first.rect == (50.0, 100.0, 125.0, 110.0)
    line = first.lines[0]
    assert line.hypothesis == "Olá mundo"
    assert line.box == (50.0, 100.0, 125.0, 110.0)
    assert line.low_confidence_words(0.85) == ("mundo",)
    assert line.alternatives == (("upscale/tesseract", "Olá mundo!"),)
    assert first.reasons == ("Escore 0.70 abaixo do limite",)
    assert first.prose_lang == "pt"
    drawn = recognise_rect(_FakeService(), page, (200, 300, 100, 200))
    assert drawn.drawn
    assert drawn.rect == (100, 200, 200, 300)
    assert drawn.index == 2
    assert drawn.lines[0].box[0] == pytest.approx(150.0), "boxes are offset by the clip origin"


# --------------------------------------------------------------------------- #
# The page's diagrams: located by the import's finder, their ink off the queue
# --------------------------------------------------------------------------- #

#: A board 150 pt square, where the fake finder says it is.
_BOARD = (50.0, 150.0, 200.0, 300.0)


class _BoardPageService:
    """A page with prose above a board, the board's border read as text, the
    file letters under it and a caption under those."""

    lang = "spa"

    def recognize_image(self, image, *, dpi, lang="", page_index=0):
        from caissa.ocr.types import BBox

        scale = dpi / 72.0

        def line(text: str, x0: float, y0: float, x1: float, y1: float, paragraph: int) -> _Line:
            box = BBox(x0 * scale, y0 * scale, (x1 - x0) * scale, (y1 - y0) * scale)
            return _Line((_Word(text, 0.9, box),), box, paragraph_index=paragraph)

        lines = (
            line("Las blancas juegan", 50, 100, 200, 110, 0),
            line("cO - OO OO W r", 184, 175, 188, 290, 1),  # the border, inside the board
            line("a b c d e f g h", 55, 302, 195, 310, 2),  # the file letters, just under it
            line("Juegan las negras", 80, 320, 170, 330, 3),  # the caption: text
        )
        decision = SimpleNamespace(decision="review", reasons_pt=())
        region = _Region(0, "page", BBox(0, 0, 400 * scale, 600 * scale), _Result(lines), decision,
                         candidates=(_Candidate("original", "tesseract", _Result(lines)),))
        return _Recognition(dpi=dpi, regions=[region])


def _board_finder(page, frame, text):
    from caissa.core.model import RecognitionPath
    from caissa.ingest.pdf.importer import DiagramHit

    return [DiagramHit(box=_BOARD, fen="3qr1k1/8/8/8/8/8/8/6K1 w - - 0 1", confidence=0.97,
                       path=RecognitionPath.NEURAL, method="raster")]


def _blank_pdf(tmp_path: Path) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    pdf = tmp_path / "Livro.pdf"
    doc = pymupdf.open()
    doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    return pdf


def test_label_page_keeps_the_diagrams_and_drops_the_lines_the_import_drops(tmp_path: Path):
    from caissa.ocr.labeling.recognise import label_page

    pdf = _blank_pdf(tmp_path)
    page = label_page(_BoardPageService(), pdf, "Livro", 0, lang="spa", finder=_board_finder)
    [diagram] = page.diagrams
    assert diagram.rect == _BOARD
    assert diagram.fen.startswith("3qr1k1/")
    assert diagram.path == "neural"
    texts = [line.hypothesis for _, line in page.lines()]
    # The border inside the board and the file letters beside it are the
    # board's, as in the import; the caption under them is text.
    assert texts == ["Las blancas juegan", "Juegan las negras"]
    assert any("1 diagrama(s) localizado(s), 1 lido(s); 2 linha(s)" in n for n in page.notes)
    # Saved and loaded, the page keeps its boards.
    again = PageLabels.from_dict(json.loads(json.dumps(page.as_dict())))
    assert again.diagrams == page.diagrams


def test_label_page_without_boards_lays_every_line_out(tmp_path: Path):
    from caissa.ocr.labeling.recognise import label_page

    pdf = _blank_pdf(tmp_path)
    page = label_page(_BoardPageService(), pdf, "Livro", 0, lang="spa", diagrams=())
    assert page.diagrams == []
    assert len(list(page.lines())) == 4
    # And the boards a caller already has are used as given (the measurement's way).
    kept = label_page(_BoardPageService(), pdf, "Livro", 0, lang="spa",
                      diagrams=(_diagram_label(),))
    assert [line.hypothesis for _, line in kept.lines()] == [
        "Las blancas juegan", "Juegan las negras"]


def _diagram_label():
    from caissa.ocr.labeling.model import DiagramLabel

    return DiagramLabel(index=0, rect=_BOARD)


def test_a_finder_that_cannot_run_is_a_note_and_the_page_is_still_labelled(tmp_path: Path):
    from caissa.ocr.labeling.recognise import label_page

    def broken(page, frame, text):
        raise ImportError("sem o tronco")

    pdf = _blank_pdf(tmp_path)
    page = label_page(_BoardPageService(), pdf, "Livro", 0, lang="spa", finder=broken)
    assert page.diagrams == []
    assert len(list(page.lines())) == 4
    assert page.notes[0] == "diagramas não localizados: sem o tronco"


def test_a_page_saved_before_the_diagrams_loads_without_them():
    data = {"document": "Livro", "page_index": 3, "regions": []}
    assert PageLabels.from_dict(data).diagrams == []


# --------------------------------------------------------------------------- #
# The queue by value (OCR_UI_ROADMAP passo 5)
# --------------------------------------------------------------------------- #


def _valued_page(
    document: str, page_index: int, *, decision: str, kind: str = "paragraph",
    lines: int = 3, conf: float = 0.95, rect=(50, 100, 300, 150),
) -> PageLabels:
    region = RegionLabel(
        index=0, rect=rect, kind=kind, reading_order=0, decision=decision,
        lines=[_line(n, 100 + 12 * n, f"linha {n}", conf) for n in range(lines)],
    )
    return PageLabels(
        document=document, pdf_path="", page_index=page_index, width_pt=400, height_pt=600,
        dpi=300, lang="eng", regions=[region],
    )


def test_value_counts_review_lines_doubt_fen_and_never_the_blind_partition():
    from caissa.ocr.labeling.queue import (
        WEIGHT_DOUBT,
        WEIGHT_MOVETEXT_FEN,
        BookContext,
        value_of,
    )

    blind, open_ = _blind_page_index("Livro")
    known = BookContext(labelled_pages=2, manifest_items=4)
    accepted = value_of(
        _valued_page("Livro", open_, decision="accepted"), threshold=0.85, book=known
    )
    assert accepted.score == 0 and accepted.review_lines == 0
    assert accepted.reasons == ("nada a corrigir: a página já sai aceita",)

    review = value_of(_valued_page("Livro", open_, decision="review"), threshold=0.85, book=known)
    assert review.review_lines == 3 and review.score == 3

    doubtful = value_of(
        _valued_page("Livro", open_, decision="accepted", conf=0.5), threshold=0.85, book=known
    )
    assert doubtful.doubtful_lines == 3 and doubtful.score == pytest.approx(3 * WEIGHT_DOUBT)

    moves = value_of(
        _valued_page("Livro", open_, decision="review", kind="movetext"), threshold=0.85, book=known
    )
    assert moves.movetext_without_fen == 1
    assert moves.score == pytest.approx(3 + WEIGHT_MOVETEXT_FEN)
    assert any("sem FEN inicial" in r for r in moves.reasons)

    hidden = value_of(_valued_page("Livro", blind, decision="review"), threshold=0.85, book=known)
    assert hidden.score == 0 and hidden.blind_lines == 3, "blind regions train nothing"
    assert any("partição cega" in r for r in hidden.reasons)


def test_value_rewards_a_new_book_and_a_manifest_facet_gap():
    from caissa.ocr.labeling.queue import (
        FACET_GAP_BONUS,
        NEW_BOOK_FACTOR,
        BookContext,
        value_of,
    )

    _blind, open_ = _blind_page_index("Novo")
    page = _valued_page("Novo", open_, decision="review", lines=4)
    fresh = value_of(page, threshold=0.85, book=BookContext())
    assert fresh.score == pytest.approx(4 * NEW_BOOK_FACTOR)
    assert "livro sem rótulo" in fresh.reasons
    gappy = value_of(page, threshold=0.85, book=BookContext(manifest_items=3, facet_gaps=3))
    assert gappy.score == pytest.approx(4 + FACET_GAP_BONUS)
    assert any("sem idioma/estrato" in r for r in gappy.reasons)


def test_book_context_reads_the_project_and_the_manifest(tmp_path: Path):
    from caissa.ocr.golden import GoldenItem, GoldenManifest, Source
    from caissa.ocr.labeling.queue import BookContext

    project = LabelProject(root=tmp_path, reviewer="ana")
    project.put_page(_page("Livro", 3))
    manifest = GoldenManifest(items=[
        GoldenItem(id="a", source=Source.PDF_SCAN, book="Livro", page_index=3, prose_lang="pt",
                   notation_lang="pt"),
        GoldenItem(id="b", source=Source.PDF_SCAN, book="Livro", page_index=4, prose_lang="",
                   notation_lang=""),
        GoldenItem(id="c", source=Source.PDF_SCAN, book="Outro", page_index=1, strata=()),
    ])
    livro = BookContext.of(project, "Livro", manifest)
    assert (livro.labelled_pages, livro.manifest_items, livro.facet_gaps) == (1, 2, 1)
    assert not livro.is_new
    outro = BookContext.of(project, "Outro", manifest)
    assert (outro.manifest_items, outro.facet_gaps) == (1, 1)
    assert BookContext.of(project, "Ninguém", manifest).is_new
    assert BookContext.of(project, "Ninguém", None).is_new


class _PagedFakeService(_FakeService):
    """The fake service, but page 2 of the book comes out clean and accepted."""

    def __init__(self) -> None:
        self.seen: list[int] = []

    def recognize_image(self, image, *, dpi, lang="", page_index=0):
        self.seen.append(page_index)
        recognition = super().recognize_image(image, dpi=dpi, lang=lang, page_index=page_index)
        if page_index == 2:
            for region in recognition.regions:
                region.decision = SimpleNamespace(decision="accepted", reasons_pt=())
                for line in region.result.lines:
                    for word in line.words:
                        word.confidence = 0.99
                region.candidates = region.candidates[:1]
        return recognition


def test_rank_pages_samples_skips_labelled_orders_by_value_and_cancels(tmp_path: Path):
    pymupdf = pytest.importorskip("pymupdf")
    import threading

    from caissa.ocr.labeling.queue import rank_pages

    pdf = tmp_path / "Livro.pdf"
    doc = pymupdf.open()
    for _ in range(6):
        doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    project = LabelProject(root=tmp_path / "proj", reviewer="ana")
    project.add_document(pdf)
    project.languages["Livro"] = "eng"
    project.put_page(_page("Livro", 1, pdf_path=str(pdf)))

    service = _PagedFakeService()
    ranking = rank_pages(service, project, "Livro", indices=[1, 2, 3, 4], dpi=150)
    assert ranking.skipped_labelled == [1]
    assert ranking.sampled == [2, 3, 4]
    assert service.seen == [2, 3, 4]
    assert ranking.lang == "eng"
    assert ranking.book.is_new is False
    assert [v.page_index for v in ranking.values] == [3, 4, 2], "the clean page goes last"
    assert ranking.values[0].score > 0
    assert ranking.values[-1].score == 0
    assert ranking.median_review_lines() >= 0
    assert "página(s) pontuada(s)" in ranking.describe_pt()
    assert ranking.as_dict()["values"][0]["page_index"] == 3

    # The spaced sample of a six-page book skips both covers.
    seen_before = list(service.seen)
    spaced = rank_pages(service, project, "Livro", sample=2, dpi=150)
    assert spaced.sampled == [2, 4]
    assert service.seen[len(seen_before):] == [2, 4]

    # Cancelled before the first page: nothing recognised, flag set.
    stop = threading.Event()
    stop.set()
    told: list[str] = []
    halted = rank_pages(service, project, "Livro", indices=[2, 3], dpi=150, cancel=stop,
                        progress=told.append)
    assert halted.cancelled
    assert halted.values == []
    assert told == []
    assert "cancelado" in halted.describe_pt()

    # A constant score keeps the sampled order (the benchmark's sabotage).
    from caissa.ocr.labeling.queue import PageValue

    flat = rank_pages(service, project, "Livro", indices=[4, 3, 2], dpi=150,
                      score=lambda p: PageValue(p.document, p.page_index, score=1.0))
    assert [v.page_index for v in flat.values] == [2, 3, 4]


# --------------------------------------------------------------------------- #
# Books of one name, rectangles past the page, work that ends late
# --------------------------------------------------------------------------- #


def _pdf_with(path: Path, text: str) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    doc.new_page(width=400, height=600).insert_text((40, 80), text)
    doc.save(path)
    doc.close()
    return path


def test_a_second_pdf_of_the_same_name_gets_its_own_key(tmp_path: Path):
    one = _pdf_with(tmp_path / "um" / "partidas.pdf", "um")
    two = _pdf_with(tmp_path / "dois" / "partidas.pdf", "dois")
    project = LabelProject.open_or_create(tmp_path / "proj")
    assert project.add_document(one) == "partidas"
    second = project.add_document(two)
    assert second != "partidas"
    assert project.pdf_for("partidas") == one
    assert project.pdf_for(second) == two
    assert project.add_document(two) == second, "opened again: the same key"
    assert project.add_document(one) == "partidas"
    project.save()
    assert LabelProject.load(tmp_path / "proj").documents == project.documents
    # A golden id cuts the book's name at 24 characters: the two must differ before that.
    assert item_id_for("x" * 40, 0, (1, 2, 3, 4)) != item_id_for(
        project.add_document(_pdf_with(tmp_path / "a" / ("x" * 40 + ".pdf"), "a")) and
        project.add_document(_pdf_with(tmp_path / "b" / ("x" * 40 + ".pdf"), "b")),
        0, (1, 2, 3, 4))


def test_a_moved_pdf_and_a_copy_of_it_keep_the_labels(tmp_path: Path):
    old = _pdf_with(tmp_path / "antes" / "Livro.pdf", "o livro")
    project = LabelProject.open_or_create(tmp_path / "proj")
    project.add_document(old)
    project.put_page(_page("Livro", 0, pdf_path=str(old)))
    copy = tmp_path / "copia" / "Livro.pdf"
    copy.parent.mkdir()
    copy.write_bytes(old.read_bytes())
    assert project.add_document(copy) == "Livro", "the same bytes are the same book"
    moved = tmp_path / "depois" / "Livro.pdf"
    moved.parent.mkdir()
    copy.replace(moved)
    assert project.add_document(moved) == "Livro"
    assert project.pdf_for("Livro") == moved
    [page] = project.pages_of("Livro")
    assert page.pdf_path == str(moved), "crops and ground truth are cut from the file that is there"


def test_a_region_drawn_past_the_page_edge_is_cut_to_the_page(tmp_path: Path):
    from caissa.ocr.labeling.recognise import recognise_rect
    from caissa.ocr.types import BBox

    seen: list[tuple[int, int]] = []

    class _Service:
        def recognize_image(self, image, *, dpi, lang="", page_index=0):
            seen.append(image.shape)
            box = BBox(0, 0, 100, 50)
            lines = (_Line((_Word("ab", 0.9, box),), box),)
            decision = SimpleNamespace(decision="accept", reasons_pt=())
            region = _Region(0, "paragraph", box, _Result(lines), decision, candidates=())
            return _Recognition(dpi=dpi, regions=[region])

    pdf = _blank_pdf(tmp_path)
    page = _page("Livro", 0, pdf_path=str(pdf))
    page.dpi = 72
    region = recognise_rect(_Service(), page, (-60, -30, 150, 100))
    assert region.rect == (0.0, 0.0, 150.0, 100.0)
    assert seen == [(100, 150)]
    assert region.lines[0].box == (0.0, 0.0, 100.0, 50.0)
    region = recognise_rect(_Service(), page, (300, 550, 500, 700))
    assert region.rect == (300.0, 550.0, 400.0, 600.0)
    assert region.lines[0].box[:2] == (300.0, 550.0)
    with pytest.raises(ValueError, match="fora da página"):
        recognise_rect(_Service(), page, (-90, -90, -10, -10))


@pytest.fixture(scope="module")
def tk_root():
    """One Tcl interpreter for the module: each test gets its own window on it."""
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"sem display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def bench(tmp_path: Path, tk_root):
    """The Tk bench on a two-page book, with the worker's jobs held for the test to finish."""
    tk = pytest.importorskip("tkinter")
    pymupdf = pytest.importorskip("pymupdf")
    from caissa.ocr.labeling import app

    pdf = tmp_path / "Livro.pdf"
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    project = LabelProject.open_or_create(tmp_path / "proj", reviewer="ana")
    project.add_document(pdf)
    for n in (0, 1):
        page = _page("Livro", n, pdf_path=str(pdf))
        for _, line in page.lines():
            line.hypothesis = f"p{n} {line.index}"
        project.put_page(page)
    root = tk.Toplevel(tk_root)
    root.withdraw()
    window = app.LabelWindow(root, project)
    window.service = object()
    jobs: list = []

    def run(fn, done, **_kwargs):
        if window.worker.busy:
            return False
        window.worker.busy = True
        jobs.append((fn, done))
        return True

    def finish() -> None:
        fn, done = jobs.pop(0)
        window.worker.busy = False
        done("ok", fn())

    window.worker.run = run
    yield SimpleNamespace(window=window, project=project, pdf=pdf, finish=finish, app=app)
    root.destroy()


@pytest.mark.parametrize("replace", [False, True])
def test_the_bench_asks_before_replacing_what_was_decided_during_the_recognition(
        bench, monkeypatch, replace: bool):
    asked: list[str] = []
    monkeypatch.setattr(bench.app.messagebox, "askyesno",
                        lambda _t, text, **_k: asked.append(text) or replace)
    fresh = _page("Livro", 0, pdf_path=str(bench.pdf))
    fresh.regions[0].lines[0].hypothesis = "leitura nova"
    monkeypatch.setattr(bench.app, "label_page", lambda *_a, **_k: fresh)
    window = bench.window
    window.recognise_page()
    assert asked == []
    window.decide(LineStatus.ACCEPTED)
    bench.finish()
    assert len(asked) == 1
    lines = [line for _, line in bench.project.page("Livro", 0).lines()]
    assert lines[0].hypothesis == ("leitura nova" if replace else "p0 0")
    assert lines[0].done is not replace


def test_the_bench_keeps_a_drawn_region_on_its_own_page(bench, monkeypatch):
    drawn = RegionLabel(index=1, rect=(50, 200, 300, 230), kind="paragraph", reading_order=1,
                        lines=[_line(0, 200, "desenhada")])
    monkeypatch.setattr(bench.app, "recognise_rect", lambda *_a, **_k: drawn)
    window = bench.window
    window._recognise_drawn((50, 200, 300, 230))
    window.go_page(1)
    bench.finish()
    assert window.current[1].hypothesis.startswith("p1")
    assert [r.index for r in bench.project.page("Livro", 0).regions] == [0, 1]
    window.go_page(0)
    window.worker.busy = True
    window._recognise_drawn((50, 300, 300, 330))
    assert "Aguarde" in window.status.cget("text")


def test_the_learning_rate_is_read_with_a_comma():
    from caissa.ocr.labeling.helpers import decimal_number

    assert decimal_number("0,002", 0.001) == 0.002
    assert decimal_number(" 0.5 ", 0.001) == 0.5
    assert decimal_number("", 0.001) == 0.001
    with pytest.raises(ValueError, match="dois"):
        decimal_number("dois", 0.001)


def test_the_bench_queue_of_one_book_does_not_turn_the_pages_of_another(bench, tmp_path: Path):
    from caissa.ocr.labeling.queue import PageValue, Ranking

    window = bench.window
    value = PageValue(document="Livro", page_index=1, score=5.0, reasons=("r",))
    dialog = bench.app.QueueDialog(window, Ranking(document="Livro", values=[value]), [value])
    book = bench.project.add_document(_pdf_with(tmp_path / "Outro.pdf", "o"))
    window._select_document(book)
    dialog.abrir()
    assert (window.document, window.page_index) == ("Outro", 0)
    assert "«Livro»" in window.status.cget("text")
