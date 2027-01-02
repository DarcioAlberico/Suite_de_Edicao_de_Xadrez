"""OCR_UI ciclo 2, passo A2: the product's import finds raster diagrams by default.

``docs/OCR_UI_ANALISE_C2.md`` §3.2: nothing in the product passed
``diagram_finder``, so a raster book (the Aagaard) came out of the window's
import with 0 diagrams and "nada para rever".  Pinned here, without a model:

* ``PdfImportOptions()`` resolves to :func:`~caissa.ingest.pdf.finders.combined_finder`;
  ``detect_raster_diagrams=False`` is the vector route alone and
  ``detect_diagrams=False`` is none -- the sabotage of the roadmap, at the option;
* the classifier is one per process: the three finders of a ``combined_finder``
  share it through the residency manager (``shared_square_classifier``), and a
  second book does not load it again.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import pytest

from caissa.ingest.pdf import PdfImportOptions, finders
from caissa.ingest.pdf.importer import PdfImporter, vector_diagram_finder
from caissa.vision.classify import residency


class _Document:
    """The two attributes ``PdfImporter.__init__`` reads from a ``PdfDocument``."""

    page_count = 1
    path = None
    content_hash = "0" * 64
    outline = ()

    def frame(self, index: int):
        raise AssertionError("the finder is resolved without touching a page")


def _importer(**options) -> PdfImporter:
    return PdfImporter(_Document(), PdfImportOptions(**options))  # type: ignore[arg-type]


def test_the_default_finder_is_every_route(monkeypatch) -> None:
    sentinel = object()
    monkeypatch.setattr(finders, "combined_finder", lambda **_kw: sentinel)
    assert _importer()._finder() is sentinel


def test_the_option_falls_back_to_the_vector_route_or_to_nothing(monkeypatch) -> None:
    monkeypatch.setattr(finders, "combined_finder", lambda **_kw: pytest.fail("não devia montar"))
    assert _importer(detect_raster_diagrams=False)._finder() is vector_diagram_finder
    assert _importer(detect_diagrams=False)._finder() is None
    assert _importer(detect_diagrams=False, detect_raster_diagrams=True)._finder() is None


def test_a_finder_given_by_the_caller_wins(monkeypatch) -> None:
    monkeypatch.setattr(finders, "combined_finder", lambda **_kw: pytest.fail("não devia montar"))
    def mine(_page, _frame, _text):
        return []

    assert _importer(diagram_finder=mine)._finder() is mine
    assert _importer(diagram_finder=mine, detect_diagrams=False)._finder() is mine


def test_the_classifier_is_loaded_once_per_process_and_shared(monkeypatch) -> None:
    loads: list[str] = []

    class _Manager:
        def __init__(self) -> None:
            self._specs: dict[str, object] = {}

        def registered(self) -> tuple[str, ...]:
            return tuple(self._specs)

        def register(self, spec, *, replace=False) -> None:
            self._specs[spec.name] = spec

        class _Lease:
            def __init__(self, model) -> None:
                self.model = model

        def acquire(self, name: str):
            import contextlib

            spec = self._specs[name]
            loads.append(name)
            model = spec.loader("cpu")

            @contextlib.contextmanager
            def lease():
                yield self._Lease(model)

            return lease()

    manager = _Manager()
    monkeypatch.setattr(residency, "_shared", None)
    monkeypatch.setattr(
        "caissa.vision.runtime.get_residency_manager", lambda: manager, raising=False
    )
    fake = SimpleNamespace(model_hash="deadbeef")
    monkeypatch.setattr(
        residency, "register_square_classifier",
        lambda m=None, **kw: m.register(SimpleNamespace(name=residency.SQUARE_CLASSIFIER,
                                                         loader=lambda device: fake)),
    )
    first = residency.shared_square_classifier(manager)
    second = residency.shared_square_classifier(manager)
    assert first is fake
    assert second is fake
    assert loads == [residency.SQUARE_CLASSIFIER], "uma carga por processo, e só uma"
    # The finders ask the same place, so a combined finder's three routes share it.
    monkeypatch.setattr(residency, "shared_square_classifier", lambda *a, **k: fake)
    assert finders.shared_classifier() is fake
    assert finders._model_hash(fake) == "deadbeef"


def test_without_any_classifier_the_finder_locates_and_says_so(monkeypatch, caplog) -> None:
    def refuse(*_a, **_k):
        raise RuntimeError("sem pesos")

    monkeypatch.setattr(residency, "shared_square_classifier", refuse)
    monkeypatch.setattr("caissa.vision.classify.batched.load_classifier", refuse)
    with caplog.at_level("WARNING", logger="caissa.ingest.pdf.finders"):
        assert finders.shared_classifier() is None
    assert any("Classificador indisponível" in r.getMessage() for r in caplog.records)


@dataclass(frozen=True)
class _Candidate:
    bbox_pdf: tuple[float, float, float, float]
    board_rgb: object = None


def _reading(placement: str, confidence: float = 1.0, rotation: int = 0) -> SimpleNamespace:
    return SimpleNamespace(rotation=rotation, prediction=SimpleNamespace(fen_board=placement,
                                                      min_confidence=confidence))


_KINGS, _OTHER_KINGS = "4k3/8/8/8/8/8/8/4K3", "4k3/8/8/8/8/8/8/3K4"
_NO_BLACK_KING = "8/8/8/8/8/8/8/4K3"
#: A board with the line of its number in the picture: too high by 10 points.
_HIGH = (50.0, 50.0, 180.0, 190.0)


def _reread(monkeypatch, first: str, by_box: dict, *, box=_HIGH, scan: bool = True,
            rotation: int = 0):
    monkeypatch.setattr(finders, "_is_scan", lambda _page: scan)
    monkeypatch.setattr(finders, "_render_rgb", lambda _page, dpi: dpi)
    monkeypatch.setattr(finders, "_board_pixels", lambda _rgb, crop, dpi: (crop, dpi))
    candidates, oriented = finders._with_kings(
        object(), [_Candidate(box, "old")], [_reading(first, rotation=rotation)], 150, 150,
        lambda boards: [by_box.get(b, _reading(_NO_BLACK_KING)) for b in boards])
    return candidates[0].bbox_pdf, oriented[0].prediction.fen_board


def test_a_board_without_a_king_is_read_again_from_a_square_crop(monkeypatch):
    square = (50.0, 50.0, 180.0, 180.0)
    assert _reread(monkeypatch, _NO_BLACK_KING,
                   {(square, 150): _reading(_KINGS)}) == (square, _KINGS)


def test_the_surer_reading_wins_and_between_equals_the_likelier_crop(monkeypatch):
    top, bottom = (50.0, 50.0, 180.0, 180.0), (50.0, 60.0, 180.0, 190.0)
    assert _reread(monkeypatch, _NO_BLACK_KING,
                   {(top, 150): _reading(_KINGS, 0.6),
                    (bottom, 150): _reading(_OTHER_KINGS, 0.9)}) == (bottom, _OTHER_KINGS)
    assert _reread(monkeypatch, _NO_BLACK_KING,
                   {(top, 150): _reading(_KINGS, 0.9991),
                    (bottom, 150): _reading(_OTHER_KINGS, 0.9999)}) == (top, _KINGS)


def test_a_guess_is_taken_only_for_a_board_read_upside_down(monkeypatch):
    guess = {(_HIGH, 150): _reading(_KINGS, 0.0)}
    assert _reread(monkeypatch, _NO_BLACK_KING, guess) == (_HIGH, _NO_BLACK_KING)
    assert _reread(monkeypatch, _NO_BLACK_KING, guess, rotation=180) == (_HIGH, _KINGS)
    turned = {(_HIGH, 150): _reading(_KINGS, 0.9, rotation=180)}
    assert _reread(monkeypatch, _NO_BLACK_KING, turned) == (_HIGH, _NO_BLACK_KING)


def test_a_board_cut_short_of_a_file_is_widened(monkeypatch):
    cut, whole = (45.0, 205.0, 163.0, 338.0), (45.0, 205.0, 178.0, 338.0)
    assert _reread(monkeypatch, _NO_BLACK_KING, {(whole, 150): _reading(_KINGS)},
                   box=cut) == (whole, _KINGS)


def test_a_board_printed_without_a_king_stays_as_read(monkeypatch):
    assert _reread(monkeypatch, _NO_BLACK_KING, {}) == (_HIGH, _NO_BLACK_KING)


def test_what_most_readings_add_to_a_kingless_board_is_taken(monkeypatch):
    first, whole = "8/8/2K5/8/8/8/8/8", "8/b7/2K5/1P6/N7/8/8/8"
    boxes = [(box, 150) for box in finders._crops(_HIGH)]
    most = {b: _reading(whole) for b in boxes[:3]}
    assert _reread(monkeypatch, first, most)[1] == whole
    assert _reread(monkeypatch, first, {b: _reading(whole) for b in boxes[:2]})[1] == first
    moved = {b: _reading("8/b7/3K4/1P6/N7/8/8/8") for b in boxes}
    assert _reread(monkeypatch, first, moved)[1] == first  # it takes the king from c6


def test_neither_a_whole_board_nor_a_digital_page_is_read_again(monkeypatch):
    every = {(box, dpi): _reading(_OTHER_KINGS) for box in finders._crops(_HIGH)
             for dpi in (150, finders.RESCUE_DPI)}
    assert _reread(monkeypatch, _KINGS, every) == (_HIGH, _KINGS)
    assert _reread(monkeypatch, _NO_BLACK_KING, every, scan=False) == (_HIGH, _NO_BLACK_KING)


@pytest.mark.parametrize(("first", "again", "expected"), [
    # A board only the second look saw.
    ([(50, 50, 180, 180)], [(50, 50, 180, 180), (210, 300, 340, 430)],
     [(50, 50, 180, 180), (210, 300, 340, 430)]),
    # The whole of a board the first one cut.
    ([(45, 205, 163, 338)], [(45, 205, 177, 338)], [(45, 205, 177, 338)]),
    # A board seen whole is never replaced, nor is one by another cut.
    ([(50, 50, 180, 180)], [(50, 50, 182, 181)], [(50, 50, 180, 180)]),
    ([(45, 205, 163, 338)], [(45, 205, 160, 338)], [(45, 205, 163, 338)]),
])
def test_the_second_look_only_adds_or_completes(monkeypatch, first, again, expected):
    monkeypatch.setattr(finders, "_board_pixels", lambda *_: "pixels")
    out = finders._with_rescued([_Candidate(b) for b in first], [_Candidate(b) for b in again],
                                np.zeros((1, 1, 3), np.uint8), 220)
    assert [c.bbox_pdf for c in out] == expected
