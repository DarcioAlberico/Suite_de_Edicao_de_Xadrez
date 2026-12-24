"""Sol §SOL-11: the review queue shows only doubt, records every decision,
measures the time, and never leaks a blind page into training data."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from caissa.ocr.golden import Partition, partition_for
from caissa.ocr.review import Action, ReviewQueue, blind_guard


def _report():
    items = [
        SimpleNamespace(page_index=3, rect=(10.0, 20.0, 200.0, 60.0), kind="paragraph",
                        decision="review", reasons=("Escore 0.70 abaixo do limite",),
                        text="the r0ok belongs", engine="tesseract", score=0.70,
                        alternatives=(("upscale/tesseract", "the rook belongs"),)),
        SimpleNamespace(page_index=3, rect=(10.0, 300.0, 200.0, 340.0), kind="movetext",
                        decision="abstained", reasons=("Nenhum texto",), text="",
                        engine="tesseract", score=0.1, alternatives=()),
        SimpleNamespace(page_index=7, rect=(10.0, 20.0, 200.0, 60.0), kind="movetext",
                        decision="review", reasons=("1 lance(s) sem leitura legal: Nz6",),
                        text="1.e4 e5 2.Nf3 Nz6", engine="tesseract", score=0.82,
                        alternatives=()),
    ]
    traces = {3: {"dpi": 300.0, "regions": [{
        "box_px": [41.7, 83.3, 833.3, 250.0],
        "decision": {"flagged_words": ["r0ok"]},
        "fusion": {"changed_tokens": [{"text": "r0ok", "alternative": "rook", "disputed": True}]},
        "legality": {},
    }]}, 7: {"dpi": 300.0, "regions": [{
        "box_px": [41.7, 83.3, 833.3, 250.0], "decision": {"flagged_words": []},
        "fusion": {}, "legality": {"unresolved": 1, "replayed_to_end": False},
    }]}}
    return SimpleNamespace(review_items=items, ocr_traces=traces)


def test_the_queue_holds_only_doubt_ordered_by_risk_with_context():
    queue = ReviewQueue.from_import(_report(), document="livro", reviewer="ana")
    assert [i.decision for i in queue.items] == ["abstained", "review", "review"]
    doubtful = next(i for i in queue.items if i.text == "the r0ok belongs")
    assert doubtful.low_confidence_words == ("r0ok",)
    assert doubtful.disputed_tokens == (("r0ok", "rook"),)
    assert doubtful.alternatives == (("upscale/tesseract", "the rook belongs"),)
    legality = next(i for i in queue.items if i.page_index == 7)
    assert legality.legality["unresolved"] == 1
    assert legality.risk > doubtful.risk


def test_decisions_are_audited_and_timed():
    queue = ReviewQueue.from_import(_report(), document="livro", reviewer="ana",
                                    render=lambda d, p, r: b"PNG")
    key = next(i for i in queue.items if i.text == "the r0ok belongs").key
    assert queue.crop(key) == b"PNG"
    queue.open(key)
    entry = queue.decide(key, Action.EDIT, text="the rook belongs", note="0 lido como o")
    assert entry.reviewer == "ana" and entry.seconds >= 0.0
    assert entry.text == "the rook belongs"
    with pytest.raises(ValueError):
        queue.decide(queue.items[0].key, Action.EDIT)
    queue.decide(queue.items[0].key, Action.KEEP_IMAGE)
    assert len(queue.pending()) == 1
    assert ("livro", 3) in queue.seconds_per_page()
    corrections = queue.corrections()
    assert corrections == [{
        "document": "livro", "page_index": 3, "rect": [10.0, 20.0, 200.0, 60.0],
        "kind": "paragraph", "engine": "tesseract", "hypothesis": "the r0ok belongs",
        "truth": "the rook belongs", "action": "edit", "reviewer": "ana", "at": entry.at,
    }]


def test_a_suggestion_is_shown_and_never_applied():
    queue = ReviewQueue.from_import(_report(), document="livro")
    key = next(i for i in queue.items if i.text == "the r0ok belongs").key
    queue.suggest(key, "the rook belongs behind the pawn")
    item = queue.open(key)
    assert item.suggestion == "the rook belongs behind the pawn"
    assert item.text == "the r0ok belongs"
    entry = queue.decide(key, Action.ACCEPT)
    assert entry.text == "the r0ok belongs"     # accept means the OCR's reading, not the model's


def test_blind_pages_never_reach_the_corrections(tmp_path):
    ids = [f"real:livro:{n}:100" for n in range(200)]
    blind_pages = [int(i.split(":")[2]) for i in ids if partition_for(i) is Partition.BLIND]
    assert blind_pages
    guard = blind_guard(ids)
    assert guard("livro", blind_pages[0])
    report = _report()
    clear = [p for p in range(200) if p not in blind_pages]
    report.review_items[0].page_index = blind_pages[0]
    report.review_items[1].page_index = clear[0]
    report.review_items[2].page_index = clear[1]
    queue = ReviewQueue.from_import(report, document="livro", blind=guard)
    for item in queue.items:
        queue.decide(item.key, Action.ACCEPT)
    exported = queue.corrections()
    assert all(not guard(c["document"], c["page_index"]) for c in exported)
    assert queue.withheld() == 1
    queue.save(tmp_path / "review.json")
    saved = json.loads((tmp_path / "review.json").read_text("utf-8"))
    assert len(saved["log"]) == 3 and saved["items"]


# --------------------------------------------------------------------------- #
# OCR_UI_ROADMAP passo 14: the decisions outlive the window and reach the import
# --------------------------------------------------------------------------- #


def _recognition(page_index: int = 3, dpi: float = 300.0):
    """A service result with two regions: one for review, one accepted."""
    from caissa.ingest.pdf.ocr_service import PageRecognition, RegionRecognition
    from caissa.ocr.decision import Decision, RegionDecision
    from caissa.ocr.types import BBox, OcrLine, OcrResult, OcrWord, RegionKind

    def region(order, y_px, text, decision):
        box = BBox(41.7, y_px, 791.6, 166.7)
        words = tuple(OcrWord(text=w, box=box, confidence=0.7) for w in text.split())
        result = OcrResult(engine="tesseract", lang="eng", lines=(
            OcrLine(words=words, box=box, kind=RegionKind.PARAGRAPH),))
        return RegionRecognition(reading_order=order, kind=RegionKind.PARAGRAPH, box_px=box,
                                 result=result, decision=RegionDecision(decision, 0.7, 0.78, 0.55,
                                                                        ("Escore baixo",)),
                                 engine="tesseract", variant="base", score=0.7)

    return PageRecognition(page_index=page_index, dpi=dpi, regions=[
        region(0, 83.3, "the r0ok belongs", Decision.REVIEW),
        region(1, 1250.0, "a clean line", Decision.ACCEPTED),
    ], portfolio=None, notes=[], duration_s=0.1, whole_page=False, engines={})


class _Frame:
    index = 3

    @staticmethod
    def pixels_to_page(rect, dpi):
        s = dpi / 72.0
        return tuple(v / s for v in rect)


def test_decisions_reduce_the_log_and_apply_to_the_regions_on_import(tmp_path):
    from caissa.ocr.decision import Decision
    from caissa.ocr.review import ReviewDecisions

    queue = ReviewQueue.from_import(_report(), document="livro", reviewer="ana")
    key = next(i for i in queue.items if i.text == "the r0ok belongs").key
    queue.decide(key, Action.SKIP)
    queue.decide(key, Action.EDIT, text="the rook belongs")
    queue.decide(queue.items[0].key, Action.KEEP_IMAGE)
    decisions = queue.decisions()
    assert len(decisions) == 2, "the skip is not a decision; the edit is the last word on its item"
    path = decisions.save(tmp_path / "revisao" / "livro.json")
    loaded = ReviewDecisions.load(path)
    assert loaded.entries == decisions.entries

    recognition = _recognition()
    assert loaded.apply(recognition, _Frame()) == 1
    edited, clean = recognition.regions
    assert edited.decision.decision is Decision.ACCEPTED
    assert edited.verified and edited.result.text == "the rook belongs"
    assert edited.result.lines[0].confidence == 1.0
    assert "aceita pelo revisor" in edited.decision.reasons_pt
    assert not clean.verified, "an accepted region is not the reviewer's"
    assert not recognition.review_regions

    # The same decisions, another page: nothing matches, nothing changes.
    other = _recognition(page_index=9)
    frame9 = type("F", (), {"index": 9, "pixels_to_page": staticmethod(_Frame.pixels_to_page)})()
    assert loaded.apply(other, frame9) == 0


def test_keep_image_abstains_the_region_and_accept_verifies_it():
    from caissa.ocr.decision import Decision
    from caissa.ocr.review import Decided, ReviewDecisions

    rect = (10.0, 20.0, 200.0, 60.0)   # the review region of _recognition, in points
    kept = ReviewDecisions(entries=(Decided(3, rect, Action.KEEP_IMAGE, reviewer="ana"),))
    recognition = _recognition()
    assert kept.apply(recognition, _Frame()) == 1
    assert recognition.regions[0].decision.decision is Decision.ABSTAINED
    assert recognition.regions[0] in recognition.abstained_regions
    # an accept records the reading it accepted (ReviewQueue.decide)
    accepted = ReviewDecisions(entries=(Decided(3, rect, Action.ACCEPT, text="the r0ok belongs"),))
    recognition = _recognition()
    assert accepted.apply(recognition, _Frame()) == 1
    assert recognition.regions[0].verified
    assert recognition.regions[0].result.text == "the r0ok belongs", "accept keeps the OCR's text"
    # A box that does not overlap the region is not the region.
    elsewhere = ReviewDecisions(entries=(
        Decided(3, (300.0, 300.0, 400.0, 320.0), Action.ACCEPT, text="the r0ok belongs"),))
    assert elsewhere.apply(_recognition(), _Frame()) == 0


#: The two page items of the importer, the page's whole rectangle and no reading: the OCR that
#: raised (``PdfImporter._failed_for_review``) and the contested text layer the OCR could not
#: answer (``PdfImporter._contested_without_answer``).
PAGE_ITEMS = {
    "ocr-que-levantou": ("abstained", (
        "O OCR falhou nesta página (o provedor falhou: bad allocation): ela não foi lida.",)),
    "camada-contestada": ("review", (
        "camada de texto acusada: notação danificada",
        "OCR de contestação sem resultado: o provedor falhou: bad allocation")),
}


def _page_item_report(which: str = "ocr-que-levantou"):
    """A report whose one review item is a page item of :data:`PAGE_ITEMS`."""
    decision, reasons = PAGE_ITEMS[which]
    return SimpleNamespace(review_items=[SimpleNamespace(
        page_index=3, rect=(0.0, 0.0, 612.0, 792.0), kind="page", decision=decision,
        reasons=reasons, text="", engine="", score=0.0, alternatives=())], ocr_traces={})


def _whole_page_recognition():
    """The next import of that page: one region over the whole page, for review."""
    from caissa.ingest.pdf.ocr_service import PageRecognition, RegionRecognition
    from caissa.ocr.decision import Decision, RegionDecision
    from caissa.ocr.types import BBox, OcrLine, OcrResult, OcrWord, RegionKind

    box = BBox(0.0, 0.0, 2550.0, 3300.0)       # 612 × 792 pt at 300 DPI
    words = tuple(OcrWord(text=w, box=box, confidence=0.6)
                  for w in ("1", "e4", "e5", "2", "e4", "e5"))
    result = OcrResult(engine="tesseract", lang="eng", lines=(
        OcrLine(words=words, box=box, kind=RegionKind.PARAGRAPH),))
    return PageRecognition(page_index=3, dpi=300.0, regions=[RegionRecognition(
        reading_order=0, kind=RegionKind.PARAGRAPH, box_px=box, result=result,
        decision=RegionDecision(Decision.REVIEW, 0.6, 0.78, 0.55,
                                ("sequência de lances repetida: suspeita de invenção",)),
        engine="tesseract", variant="base", score=0.6)],
        portfolio=None, notes=[], duration_s=0.1, whole_page=True, engines={})


@pytest.mark.parametrize("which", sorted(PAGE_ITEMS))
def test_a_decision_on_a_page_item_is_refused_left_out_and_never_applied(monkeypatch, which):
    """Crítico da fase 5, ciclo 6: the page item of a ``MemoryError``, accepted with the Enter on
    the empty truth, was an accept over the whole page, and the next import applied it to the
    reading that came then -- «aceita pelo revisor», verified, out of the queue; the contested
    page the OCR could not answer is the same item.  Ciclo 7: the refusal told the reviewer to
    write the text or keep the page as a picture, and on a page of several regions the next import
    applied neither.  Every decision on a page item is refused, with a phrase that promises nothing
    the import does not do; none is left in the decisions or counted as taken -- the page stays
    pending --, and a file written before with the accept is not applied.  The sabotage: a decision
    that decides nothing counts again, and the whole page is accepted."""
    from caissa.ocr import review
    from caissa.ocr.decision import Decision
    from caissa.ocr.review import Decided, ReviewDecisions

    queue = ReviewQueue.from_import(_page_item_report(which), document="livro", reviewer="ana")
    (item,) = queue.items
    for action in (Action.ACCEPT, Action.EDIT, Action.KEEP_IMAGE):
        frase = queue.refusal(item.key, action)
        assert frase.startswith("o OCR não leu esta página"), (action, frase)
        assert "grave a edição" not in frase
        assert "mantenha" not in frase
    assert queue.refusal(item.key, Action.SKIP) == ""
    queue.decide(item.key, Action.ACCEPT)          # an old window, or a script
    queue.decide(item.key, Action.KEEP_IMAGE, note="uma janela do ciclo 7")
    assert len(queue.decisions()) == 0
    assert queue.pending() == [item], "the page stays pending"
    old_file = ReviewDecisions(entries=(Decided(3, item.rect, Action.ACCEPT, reviewer="ana"),))
    recognition = _whole_page_recognition()
    assert old_file.apply(recognition, _Frame()) == 0
    assert recognition.regions[0].decision.decision is Decision.REVIEW
    assert not recognition.regions[0].verified

    monkeypatch.setattr(review, "sem_efeito", lambda _item, _action: False)
    monkeypatch.setattr(review, "accepts_nothing", lambda action, reading: False)
    assert queue.refusal(item.key, Action.ACCEPT) == ""
    assert len(queue.decisions()) == 1
    assert queue.pending() == []
    recognition = _whole_page_recognition()
    assert old_file.apply(recognition, _Frame()) == 1
    assert recognition.regions[0].verified
    assert "aceita pelo revisor" in recognition.regions[0].decision.reasons_pt


def _read_page_report():
    """A report whose one review item is a page the OCR read in one region -- ``RegionKind.PAGE``,
    the whole page with no division of the layout --, with the reading and the engine: the
    Gallagher p. 54 of the critic (fase 5, ciclo 8), 1.379 characters, in review."""
    return SimpleNamespace(review_items=[SimpleNamespace(
        page_index=3, rect=(0.0, 0.0, 612.0, 792.0), kind="page", decision="review",
        reasons=("sequência de lances repetida: suspeita de invenção",), text="1 e4 e5 2 e4 e5",
        engine="tesseract", score=0.6, alternatives=())], ocr_traces={})


def _read_page_recognition():
    """The next import of that page: the same region over the whole page, of kind PAGE."""
    from caissa.ingest.pdf.ocr_service import PageRecognition, RegionRecognition
    from caissa.ocr.decision import Decision, RegionDecision
    from caissa.ocr.types import BBox, OcrLine, OcrResult, OcrWord, RegionKind

    box = BBox(0.0, 0.0, 2550.0, 3300.0)       # 612 × 792 pt at 300 DPI
    words = tuple(OcrWord(text=w, box=box, confidence=0.6)
                  for w in ("1", "e4", "e5", "2", "e4", "e5"))
    result = OcrResult(engine="tesseract", lang="eng", lines=(
        OcrLine(words=words, box=box, kind=RegionKind.PAGE),))
    return PageRecognition(page_index=3, dpi=300.0, regions=[RegionRecognition(
        reading_order=0, kind=RegionKind.PAGE, box_px=box, result=result,
        decision=RegionDecision(Decision.REVIEW, 0.6, 0.78, 0.55,
                                ("sequência de lances repetida: suspeita de invenção",)),
        engine="tesseract", variant="base", score=0.6)],
        portfolio=None, notes=[], duration_s=0.1, whole_page=True, engines={})


@pytest.mark.parametrize("action", [Action.ACCEPT, Action.EDIT, Action.KEEP_IMAGE])
def test_a_decision_on_a_page_the_ocr_read_in_one_region_counts_and_is_applied(
        monkeypatch, action):
    """Crítico da fase 5, ciclo 8: a page the OCR reads with no division of the layout is one
    region of kind PAGE, and its review item is of kind «page» -- with the reading and the engine.
    The rule of cycle 8 took every item of kind «page» for a page nobody read: the accept, the edit
    and «keep as image» refused with «o OCR não leu esta página», and the page pending for ever
    (13 of 39 items of the Karpov 2 pp. 101-115).  Now the decision is not refused, counts, goes
    into the decisions, and the next import applies it to the page's region.  The sabotage: the
    rule of cycle 8 (every item of kind «page» unread) -- refused, nothing in the decisions."""
    from caissa.ocr import review
    from caissa.ocr.decision import Decision

    texto = "1 e4 e5 2 Nf3 Nc6" if action is Action.EDIT else None
    queue = ReviewQueue.from_import(_read_page_report(), document="livro", reviewer="ana")
    (item,) = queue.items
    assert item.kind == "page"
    assert not review.unread_page(item)
    assert queue.refusal(item.key, action) == ""
    queue.decide(item.key, action, text=texto)
    assert queue.pending() == []
    (decidida,) = queue.decisions().entries
    assert decidida.action is action
    recognition = _read_page_recognition()
    assert queue.decisions().apply(recognition, _Frame()) == 1
    (region,) = recognition.regions
    assert region.verified
    esperada = Decision.ABSTAINED if action is Action.KEEP_IMAGE else Decision.ACCEPTED
    assert region.decision.decision is esperada
    if action is Action.EDIT:
        assert " ".join(w.text for line in region.result.lines for w in line.words) == texto

    monkeypatch.setattr(review, "unread_page", lambda item: item.kind == "page")
    sabotada = ReviewQueue.from_import(_read_page_report(), document="livro", reviewer="ana")
    (item,) = sabotada.items
    assert sabotada.refusal(item.key, action).startswith("o OCR não leu esta página")
    sabotada.decide(item.key, action, text=texto)      # an old window, or a script
    assert len(sabotada.decisions()) == 0, "sabotaged: the decision on the page read counts not"


def test_the_edit_a_window_before_saved_on_a_page_read_in_one_region_is_kept(
        monkeypatch, tmp_path):
    """Crítico da fase 5, ciclo 8: the edit of a page read in one region, saved by a window before
    (the queue's log), was taken up again with the page pending, and the first decision on another
    item rewrote the decisions file without it -- the next import sent the page back to review and
    the reviewer's correction left the book.  Loaded and carried over to the next import's queue,
    the edit counts and stays in the decisions.  The sabotage: the rule of cycle 8 -- the edit is
    left out of the next save."""
    from caissa.ocr import review

    queue = ReviewQueue.from_import(_read_page_report(), document="livro", reviewer="ana")
    (item,) = queue.items
    queue.decide(item.key, Action.EDIT, text="1 e4 e5 2 Nf3 Nc6")
    queue.save(tmp_path / "livro.fila.json")
    retomada = ReviewQueue.load(tmp_path / "livro.fila.json")
    assert retomada.pending() == []
    nova = ReviewQueue.from_import(_read_page_report(), document="livro", reviewer="ana")
    nova.carry_over(retomada)
    assert nova.pending() == []
    assert [(d.action, d.text) for d in nova.decisions().entries] == [
        (Action.EDIT, "1 e4 e5 2 Nf3 Nc6")]

    monkeypatch.setattr(review, "unread_page", lambda item: item.kind == "page")
    sabotada = ReviewQueue.from_import(_read_page_report(), document="livro", reviewer="ana")
    sabotada.carry_over(ReviewQueue.load(tmp_path / "livro.fila.json"))
    assert len(sabotada.decisions()) == 0, "sabotaged: the old edit is left out of the save"


def test_an_old_log_with_a_decision_on_the_page_nobody_read_does_not_hide_it(
        monkeypatch, tmp_path):
    """Crítico da fase 5, ciclo 7: the queue file the tab of cycle 6 wrote after the Enter on the
    page item (an accept with no text) was taken up again with «0 pendente(s) de 1», and the next
    import's queue took the accept over (`carry_over`): the page left the list read page by page,
    which is what the page item exists for.  Loaded, the page is pending; carried over, it is
    pending in the new queue too.  The sabotage: the old accept counts, and the page hides."""
    from caissa.ocr import review

    queue = ReviewQueue.from_import(_page_item_report(), document="livro", reviewer="ana")
    (item,) = queue.items
    queue.decide(item.key, Action.ACCEPT)          # the log of the tab of cycle 6
    queue.save(tmp_path / "livro.fila.json")
    retomada = ReviewQueue.load(tmp_path / "livro.fila.json")
    assert [i.key for i in retomada.pending()] == [item.key]
    nova = ReviewQueue.from_import(_page_item_report(), document="livro", reviewer="ana")
    nova.carry_over(retomada)
    assert [i.page_index for i in nova.pending()] == [item.page_index]
    assert len(nova.decisions()) == 0

    monkeypatch.setattr(review, "sem_efeito", lambda _item, _action: False)
    assert retomada.pending() == []
    sabotada = ReviewQueue.from_import(_page_item_report(), document="livro", reviewer="ana")
    sabotada.carry_over(retomada)
    assert sabotada.pending() == [], "sabotaged: the old accept is carried over and hides the page"


def test_a_region_with_no_reading_refuses_the_accept_but_not_the_edit():
    """A region the OCR read to nothing (abstained, no text) is not a page: the accept is refused
    -- there is nothing to accept --, and the edit and «keep as image», which the next import
    applies to the region, are what the phrase offers."""
    report = _report()
    report.review_items = [report.review_items[1]]      # the abstained movetext, text ""
    queue = ReviewQueue.from_import(report, document="livro", reviewer="ana")
    (item,) = queue.items
    assert item.kind != "page"
    frase = queue.refusal(item.key, Action.ACCEPT)
    assert frase.startswith("não há leitura para aceitar: o OCR não leu esta região"), frase
    assert "grave a edição" in frase
    assert queue.refusal(item.key, Action.EDIT) == ""
    assert queue.refusal(item.key, Action.KEEP_IMAGE) == ""


def test_a_blind_page_refuses_accept_and_edit_with_the_phrase_but_not_the_image():
    ids = [f"real:livro:{n}:100" for n in range(200)]
    blind_pages = [int(i.split(":")[2]) for i in ids if partition_for(i) is Partition.BLIND]
    report = _report()
    report.review_items[0].page_index = blind_pages[0]
    queue = ReviewQueue.from_import(report, document="livro", blind=blind_guard(ids))
    key = next(i for i in queue.items if i.page_index == blind_pages[0]).key
    assert "partição cega" in queue.refusal(key, Action.EDIT)
    assert "partição cega" in queue.refusal(key, Action.ACCEPT)
    assert queue.refusal(key, Action.KEEP_IMAGE) == ""
    other = next(i for i in queue.items if i.page_index != blind_pages[0]).key
    assert queue.refusal(other, Action.EDIT) == ""
    # Sabotage: with the guard off, a correction on the blind page would leave
    # the queue as a decision — this is what the guard exists to stop.
    queue.decide(key, Action.EDIT, text="typed on a blind page")
    assert all(d.page_index != blind_pages[0] for d in queue.decisions().entries)
    unguarded = ReviewQueue.from_import(report, document="livro")
    unguarded.decide(key, Action.EDIT, text="typed on a blind page")
    assert any(d.page_index == blind_pages[0] for d in unguarded.decisions().entries)


def test_a_saved_queue_loads_with_its_log_and_clock(tmp_path):
    queue = ReviewQueue.from_import(_report(), document="livro", reviewer="ana")
    key = queue.items[1].key
    queue.open(key)
    queue.decide(key, Action.ACCEPT)
    queue.save(tmp_path / "fila.json")
    again = ReviewQueue.load(tmp_path / "fila.json")
    assert again.reviewer == "ana"
    assert [i.key for i in again.items] == [i.key for i in queue.items]
    assert [e.key for e in again.pending()] == [e.key for e in queue.pending()]
    assert again.seconds_per_page().keys() == queue.seconds_per_page().keys()


def test_only_the_reading_that_stands_becomes_truth():
    """The reviewer went back on the first text and kept the second item as a picture: the
    calibration used to learn all three."""
    queue = ReviewQueue.from_import(_report(), document="livro", reviewer="ana",
                                    blind=lambda document, page: False)
    edited = next(i.key for i in queue.items if i.text == "the r0ok belongs")
    dropped = next(i.key for i in queue.items if i.text.startswith("1.e4"))
    queue.decide(edited, Action.EDIT, text="the rook belong")
    queue.decide(edited, Action.EDIT, text="the rook belongs")
    queue.decide(dropped, Action.EDIT, text="1.e4 e5")
    queue.decide(dropped, Action.KEEP_IMAGE)
    assert [row["truth"] for row in queue.corrections()] == ["the rook belongs"]
