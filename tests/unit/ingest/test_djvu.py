"""A ``.djvu`` opens as its PDF: the seam with the trunk's conversion.

The conversion itself is measured in the trunk (``tests/test_livro_djvu.py``); what
is tested here is what the suite does around it.  The page is the smallest the format
allows, an ``INFO`` chunk alone, because ``djvu-rs`` does not encode.
"""

from __future__ import annotations

import builtins
import struct
from pathlib import Path

import pytest

pytest.importorskip("djvu_rs")
pytest.importorskip("pymupdf")

from caissa.ingest.pdf import PdfOpenError, book_pdf, open_pdf
from caissa.vision.classify.cvoff import ensure_cvoff_on_path

ensure_cvoff_on_path()
livro_djvu = pytest.importorskip("chess_diagram_ocr.livro_djvu")


def _djvu(path: Path, *, cut: int = 0) -> Path:
    info = struct.pack(">HH", 600, 1200) + bytes([26, 0]) + struct.pack("<H", 300) + bytes([22, 1])
    body = b"DJVU" + b"INFO" + struct.pack(">I", len(info)) + info
    data = b"AT&TFORM" + struct.pack(">I", len(body)) + body
    path.write_bytes(data[: len(data) - cut])
    return path


@pytest.fixture(autouse=True)
def convertidos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    pasta = tmp_path / "convertidos"
    monkeypatch.setattr(livro_djvu, "PASTA_PADRAO", pasta)
    return pasta


def test_a_pdf_is_returned_untouched(tmp_path: Path) -> None:
    pdf = tmp_path / "livro.pdf"
    assert book_pdf(pdf) == pdf


def test_a_djvu_opens_as_its_pdf_in_any_case(tmp_path: Path, convertidos: Path) -> None:
    for nome in ("russo.djvu", "OUTRO.Djvu"):
        with open_pdf(_djvu(tmp_path / nome)) as doc:
            assert doc.page_count == 1
            assert doc.path is not None
            assert doc.path.suffix == ".pdf"
            assert doc.path.is_relative_to(convertidos)


def test_opening_twice_reuses_the_conversion(tmp_path: Path) -> None:
    origem = _djvu(tmp_path / "russo.djvu")
    assert book_pdf(origem) == book_pdf(origem)


def test_a_damaged_djvu_is_refused_as_any_other_book(tmp_path: Path) -> None:
    with pytest.raises(PdfOpenError, match="incompleto"):
        open_pdf(_djvu(tmp_path / "cortado.djvu", cut=6))


def test_a_missing_djvu_is_said_in_portuguese(tmp_path: Path) -> None:
    with pytest.raises(PdfOpenError, match="não existe"):
        book_pdf(tmp_path / "nada.djvu")


def test_the_export_comes_out_beside_the_djvu_and_not_in_the_data_folder(tmp_path: Path) -> None:
    from caissa.export import export_book

    origem = _djvu(tmp_path / "russo.djvu")
    resultado = export_book(origem, None, "epub", enable_ocr=False)
    assert resultado.path == tmp_path / "russo.epub"
    assert resultado.path.is_file()


def test_without_the_trunk_the_refusal_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    importar = builtins.__import__

    def sem_tronco(nome: str, *args: object, **kwargs: object) -> object:
        if nome == "chess_diagram_ocr.livro_djvu":
            raise ImportError(nome)
        return importar(nome, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", sem_tronco)
    with pytest.raises(PdfOpenError, match="tronco"):
        book_pdf(tmp_path / "russo.djvu")
