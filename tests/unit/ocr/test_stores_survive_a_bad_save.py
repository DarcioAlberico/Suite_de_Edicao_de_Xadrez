"""Uma gravação que falha não leva junto o que a pessoa já tinha gravado.

O texto que passa por estes arquivos vem de PDF, e um PDF entrega substituto solto (``\\ud800``)
quando a fonte tem o mapa quebrado. O UTF-8 recusa esse caractere -- e recusava **depois** de o
arquivo já ter sido truncado: o livro ficava com 0 byte no lugar das decisões.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from caissa.ocr.book_profile import BookProfile
from caissa.ocr.calibration import CalibrationSet
from caissa.ocr.labeling.model import LabelProject
from caissa.ocr.notation.book_cipher import BookCipher
from caissa.ocr.review import Action, Decided, ReviewDecisions, ReviewQueue
from caissa.ocr.training.books import BookModel, BookRegistry

LONE_SURROGATE = "\ud800"


def _decisions(text):
    decided = Decided(page_index=0, rect=(0.0, 0.0, 9.0, 9.0), action=Action.EDIT, text=text)
    return ReviewDecisions(document="livro", entries=(decided,)).save


def _queue(text):
    return ReviewQueue([], reviewer=text).save


def _profile(text):
    return BookProfile(document=text).save


def _cipher(text):
    return BookCipher(document=text).save


def _calibration(text):
    return CalibrationSet(notes=[text]).save


def _registry(text):
    model = BookModel(fingerprint="f", document=text, pdf_path="l.pdf", tessdata_dir="t")
    return lambda path: replace(BookRegistry(path), books={"f": model}).save()


STORES = [_decisions, _queue, _profile, _cipher, _calibration, _registry]


@pytest.mark.parametrize("store", STORES, ids=lambda f: f.__name__.strip("_"))
def test_a_save_that_fails_keeps_the_previous_file(store, tmp_path):
    path = tmp_path / "livro.json"
    store("Capítulo 1")(path)
    before = path.read_bytes()
    assert "Capítulo 1" in json.dumps(json.loads(before), ensure_ascii=False)

    with pytest.raises(UnicodeEncodeError):
        store(LONE_SURROGATE)(path)

    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["livro.json"]


def test_a_label_project_that_fails_to_save_still_opens(tmp_path):
    project = LabelProject(root=tmp_path / "projeto", name="Yusupov", reviewer="ana")
    project.save()
    project.name = LONE_SURROGATE
    with pytest.raises(UnicodeEncodeError):
        project.save()
    assert LabelProject.load(tmp_path / "projeto").name == "Yusupov"
