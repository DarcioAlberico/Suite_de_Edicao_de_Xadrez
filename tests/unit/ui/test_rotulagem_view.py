"""A aba Rotulagem (PyQt6) monta sobre o projeto, e as decisões que ela toma são as da
bancada Tk — porque as duas chamam os mesmos módulos sem toolkit.

Sem PyQt6 no ambiente (o `.venv` da suíte não o tem, de propósito) os testes de janela
pulam; os das funções compartilhadas rodam sempre.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from caissa.ocr.labeling import LineStatus
from caissa.ocr.labeling.helpers import (
    FIGURINE_KEYS,
    STATUS_COLOR,
    default_project_dir,
    fen_problem,
    letters_to_figurines,
    status_pt,
)
from caissa.ocr.training.negatives import RECOMMENDED_NEGATIVES

# --------------------------------------------------------------------------- #
# Shared, toolkit-free
# --------------------------------------------------------------------------- #


def test_letters_become_figurines_only_where_a_move_starts():
    assert letters_to_figurines("22...Bf8 Nf3 e4 Kg1") == "22...♗f8 ♘f3 e4 ♔g1"
    assert letters_to_figurines("Black is Better") == "Black is Better"
    assert letters_to_figurines("♖e8!") == "♖e8!"


def test_fen_problem_and_status_names():
    assert fen_problem("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1") == ""
    assert fen_problem("not a fen").startswith("FEN")
    assert status_pt(LineStatus.EDITED) == "editada"
    assert set(STATUS_COLOR) == set(LineStatus)
    assert "".join(FIGURINE_KEYS.values()) == "♔♕♖♗♘♙"


def test_default_project_dir_is_the_repository_labeling_folder_in_a_checkout():
    assert default_project_dir().name == "labeling"
    assert (default_project_dir().parent / "pyproject.toml").is_file()


# --------------------------------------------------------------------------- #
# The Qt tab
# --------------------------------------------------------------------------- #

PyQt6 = pytest.importorskip("PyQt6", reason="a aba Rotulagem é PyQt6; o .venv da suíte não o tem")


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_the_tab_mounts_on_an_empty_project_and_names_its_controls(app, tmp_path: Path):
    from caissa.ui.views.rotulagem import TITULO, DialogoDeTreino, PainelDeRotulagem, abrir_projeto

    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    painel = PainelDeRotulagem(projeto=project)
    painel.show()
    app.processEvents()
    assert TITULO == "Rotulagem"
    assert painel.document is None
    assert "F5 reconhece" in painel.status.text()
    assert painel.table.rowCount() == 0
    assert painel.visor.accessibleName()
    assert painel.truth.accessibleName() == "Verdade da linha"
    dialogo = DialogoDeTreino(painel, project, document=None)
    assert not dialogo.for_book.isEnabled(), "no book open: nothing to bind the model to"
    assert dialogo._config().documents == ()
    dialogo.close()
    painel.close()


def test_the_key_walks_the_tab_both_ways_with_every_control_in_sight(app, tmp_path: Path):
    """OCR_UI ciclo 2, fase 5, crítico do ciclo 4: the `teclado` gate, pressing the real key, put
    the focus on «Leitura do motor» with 0 px on screen at 1280x641 -- the card lives in a scroll
    area, and the scroll area only follows the focus that moves inside it.  Walked with the gate's
    own instrument (``QTest.keyClick``, Tab and Shift+Tab) on a window short enough to scroll: no
    control takes the key and keeps it, and each one is on screen when it takes the focus.  The
    sabotage: the scroll area no longer follows the focus that comes from outside."""
    from caissa.ui.audit import teclado
    from caissa.ui.views.rotulagem import PainelDeRotulagem, abrir_projeto

    painel = PainelDeRotulagem(projeto=abrir_projeto(tmp_path / "proj", revisor="ana"))
    painel.resize(1000, 360)
    painel.show()
    app.processEvents()
    focaveis = teclado._focaveis(painel)
    for de_volta in (False, True):
        volta = teclado._volta_da_tecla(painel, focaveis, de_volta=de_volta)
        assert volta.passou(), volta
    painel._segue_o_foco.desligar()
    escondidos = []
    for de_volta in (False, True):
        for barra in painel.findChildren(type(painel.truth.verticalScrollBar())):
            barra.setValue(0)
        app.processEvents()
        escondidos += teclado._volta_da_tecla(painel, focaveis, de_volta=de_volta).escondidos
    assert escondidos, "without the filter the focus hides below the fold"
    painel.close()


class _PaginaDeLinhas:
    """A service that reads ``n`` lines in one region: the tab in its working state, the table
    full -- the critic of cycle 5 recognised the Gallagher p. 51 in the panel itself (66 lines),
    where the gate and the test above had only ever measured the empty table."""

    lang = "eng"

    def __init__(self, n: int = 12, *, desiguais: bool = False) -> None:
        self.n = n
        # the odd lines with six long weak words: their reason wraps in several lines, and the card
        # above the table grows when one of them is chosen (construtor, ciclo 9 da fase 5)
        self.desiguais = desiguais

    def recognize_image(self, image, *, dpi, lang="", page_index=0):
        from types import SimpleNamespace

        from caissa.ocr.types import BBox

        s = dpi / 72.0
        linhas = []
        for k in range(self.n):
            y = (60 + 14 * k) * s
            words = (
                SimpleNamespace(text=f"linha{k}", confidence=0.5,
                                box=BBox(50 * s, y, 40 * s, 10 * s)),
                SimpleNamespace(text="fraca", confidence=0.4, box=BBox(95 * s, y, 30 * s, 10 * s)),
            )
            if self.desiguais and k % 2:
                words = tuple(
                    SimpleNamespace(text=f"linha{k}palavra{j}fracaecompridademaisparacaber",
                                    confidence=0.4, box=BBox((50 + 12 * j) * s, y, 11 * s, 10 * s))
                    for j in range(6)
                )
            linhas.append(SimpleNamespace(words=words, text=" ".join(w.text for w in words),
                                          confidence=0.4, box=BBox(50 * s, y, 75 * s, 10 * s),
                                          block_index=0, paragraph_index=0))
        result = SimpleNamespace(lines=tuple(linhas))
        decision = SimpleNamespace(decision="review", reasons_pt=())
        region = SimpleNamespace(reading_order=0, kind="paragraph",
                                 box_px=BBox(0, 0, 400 * s, 600 * s), result=result,
                                 decision=decision, engine="tesseract", variant="original",
                                 score=0.5,
                                 candidates=(SimpleNamespace(variant="original", engine="tesseract",
                                                             result=result),))
        return SimpleNamespace(dpi=dpi, regions=[region], engines={"tesseract": "5.5"}, notes=[])


def _rotulagem_com_linhas(app, tmp_path: Path, n: int = 12, *, desiguais: bool = False):
    """The tab with a book open and its page recognised by the panel itself (F5), ``n`` lines (the
    odd ones with long reasons, if ``desiguais``)."""
    import time

    pymupdf = pytest.importorskip("pymupdf")
    from caissa.ui.views.rotulagem import PainelDeRotulagem, abrir_projeto

    pdf = tmp_path / "Livro L.pdf"
    doc = pymupdf.open()
    doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    project.languages["Livro L"] = "eng"
    painel = PainelDeRotulagem(projeto=project, pdf_inicial=pdf)
    painel.show()
    app.processEvents()
    painel.service = _PaginaDeLinhas(n, desiguais=desiguais)
    painel.recognise_page()
    deadline = time.monotonic() + 30
    while painel.fila.busy and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert painel.table.rowCount() == n
    return painel


def _no_topo(painel, app) -> None:
    """Every scroll area as the user finds it: at the top."""
    from PyQt6.QtWidgets import QScrollArea

    for rolagem in painel.findChildren(QScrollArea):
        rolagem.verticalScrollBar().setValue(0)
        rolagem.horizontalScrollBar().setValue(0)
    app.processEvents()


def test_with_a_page_of_lines_the_key_walks_every_control_both_ways_in_sight(app, tmp_path: Path):
    """OCR_UI ciclo 2, fase 5, crítico do ciclo 5: with a page recognised (66 lines of the Gallagher
    p. 51), Tab went from cell to cell of «Linhas da página» -- the Qt default -- and every change
    of line sent the focus to «Verdade da linha»: the key never left the loop, and Shift+Tab reached
    23 of 37 controls, never the figurines nor the six actions.  The test above measured the empty
    table.  Walked with the gate's instrument, both ways, every scroll area at the top before each
    way: every control reached, each on screen when it takes the focus.  The sabotage: the table
    keeps the Tab again."""
    from caissa.ui.audit import teclado

    painel = _rotulagem_com_linhas(app, tmp_path)
    painel.resize(1000, 360)
    app.processEvents()
    focaveis = teclado._focaveis(painel)
    assert painel.table in focaveis
    # a stop per control: the editable combo box and its line edit are one (the focus proxy)
    paradas = len({id(w.focusProxy() or w) for w in focaveis})
    for de_volta in (False, True):
        _no_topo(painel, app)
        volta = teclado._volta_da_tecla(painel, focaveis, de_volta=de_volta)
        assert volta.passou(), volta
        assert volta.alcancados == paradas, (de_volta, volta.alcancados, paradas)
    painel.table.setTabKeyNavigation(True)
    voltas = []
    for de_volta in (False, True):
        _no_topo(painel, app)
        voltas.append(teclado._volta_da_tecla(painel, focaveis, de_volta=de_volta))
    assert not all(v.passou() and v.alcancados == paradas for v in voltas), voltas
    painel.close()


def test_the_arrows_walk_the_lines_with_the_focus_in_the_table_and_enter_goes_to_the_truth(
        app, tmp_path: Path, monkeypatch):
    """Crítico da fase 5, ciclo 5 (the same in «Revisão de texto»): the first arrow in the table
    moved to the next line and sent the focus to the truth field, where the next arrows stayed.
    The arrows walk the lines and the card follows them; Enter takes the focus to the truth.  The
    sabotage: the card takes the focus on every line, as before."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    import caissa.ui.views.rotulagem as vista

    painel = _rotulagem_com_linhas(app, tmp_path)
    painel.table.setFocus()
    app.processEvents()
    vistas = [painel.current[1]]
    for _ in range(3):
        QTest.keyClick(painel.table, Qt.Key.Key_Down)
        app.processEvents()
        assert app.focusWidget() is painel.table, "the arrow keeps the focus in the table"
        assert painel.current[1] is not vistas[-1], "the arrow moved to the next line"
        assert painel.truth.toPlainText() == painel.current[1].hypothesis, "the card follows"
        vistas.append(painel.current[1])
    QTest.keyClick(painel.table, Qt.Key.Key_Return)
    app.processEvents()
    assert app.focusWidget() is painel.truth
    monkeypatch.setattr(vista, "pelas_setas", lambda _tabela: False)
    painel.table.setFocus()
    app.processEvents()
    QTest.keyClick(painel.table, Qt.Key.Key_Down)
    app.processEvents()
    assert app.focusWidget() is painel.truth, "sabotaged: the card takes the focus"
    painel.close()


def _clique_numa_linha(app, janela, tabela, verdade, *, no_fim: bool):
    """A rolagem da janela num extremo, um clique pelo ``QWindow`` numa linha inteira à vista e
    diferente da atual (o instrumento do portão), e o texto digitado depois: a linha clicada, a
    verdade à vista (px) e se ela está inteira na rolagem que segue o foco, e o texto dela."""
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QScrollArea

    from caissa.ui.audit import teclado

    for rolagem in janela.findChildren(QScrollArea):
        barra = rolagem.verticalScrollBar()
        barra.setValue(barra.maximum() if no_fim else barra.minimum())
    app.processEvents()
    achada = teclado._linha_inteira_a_vista(tabela, tabela.currentRow())
    assert achada is not None, "a line whole in sight to click"
    linha, ponto = achada
    antes = verdade.visibleRegion().boundingRect().intersected(verdade.rect())
    if app.focusWidget() is not None:
        app.focusWidget().clearFocus()
        app.processEvents()
    teclado._clique_com_acao(janela, tabela.viewport().mapTo(janela, ponto))
    foco = app.focusWidget()
    QTest.keyClicks(foco, "XYZ")
    app.processEvents()
    vista = verdade.visibleRegion().boundingRect().intersected(verdade.rect())
    rolagem = teclado._rolagem_que_segue(verdade)
    inteira = rolagem is not None and teclado._inteiro_na_rolagem(rolagem, verdade)
    return {"linha": linha, "linha_depois": tabela.currentRow(), "foco": foco,
            "antes_px": [antes.width(), antes.height()],
            "depois_px": [vista.width(), vista.height()],
            "inteira": inteira, "digitado": "XYZ" in verdade.toPlainText()}


def test_a_click_on_a_line_shows_the_truth_after_the_release_and_the_typing_goes_there(
        app, tmp_path: Path, monkeypatch):
    """Crítico da fase 5, ciclo 7: the table «Linhas da página» changes the line on the *press*, and
    the panel sends the focus to «Verdade da linha» right there; the guard of cycle 7 (a button is
    down) took that focus for the mouse's and the follower did not scroll: the truth stayed at 0x0
    px at 1280x641 in the three skins, and what was typed went into it.  The tab with a page of
    lines, short enough that the truth is out of sight with the scroll area at its end: a click
    through the ``QWindow`` on a line whole in sight changes the line, and after the release the
    truth is whole in sight, with the typing in it.  The sabotage: the guard of cycle 7 -- the truth
    stays at 0 px."""
    from caissa.ui.audit import teclado
    from caissa.ui.widgets import foco_a_vista

    painel = _rotulagem_com_linhas(app, tmp_path)
    # the table's lines in sight and the truth above the fold, with the scroll area at its end
    painel.resize(1000, 400)
    for _vez in range(2):
        app.processEvents()
    feito = _clique_numa_linha(app, painel, painel.table, painel.truth, no_fim=True)
    assert feito["antes_px"] == [0, 0], ("the truth starts out of sight", feito)
    assert feito["linha_depois"] == feito["linha"], feito
    assert feito["foco"] is painel.truth, feito
    assert feito["inteira"], ("the truth whole in sight after the release", feito)
    assert feito["digitado"], feito
    monkeypatch.setattr(foco_a_vista, "veio_do_mouse", teclado._guarda_do_ciclo_7)
    feito = _clique_numa_linha(app, painel, painel.table, painel.truth, no_fim=True)
    assert feito["foco"] is painel.truth, feito
    assert feito["depois_px"] == [0, 0], ("sabotaged: the truth stays out of sight", feito)
    painel.close()


def _linha_da_pagina(painel, linha: int):
    """The page's line behind a line of the table «Linhas da página»."""
    from PyQt6.QtCore import Qt

    regiao_i, linha_i = painel.table.item(linha, 0).data(Qt.ItemDataRole.UserRole)
    regiao = next(g for g in painel.page.regions if g.index == regiao_i)
    return next(c for c in regiao.lines if c.index == linha_i)


def _duplo_clique_na_linha(app, painel, linha: int) -> tuple[object, object, object]:
    """The scroll area at its end, the focus outside, and a double click through the ``QWindow`` on
    ``linha`` (the second click delivered as Qt delivers it, `teclado._duplo_clique`): the control
    under the pointer at the first and at the second click, and the table's line under it at the
    second."""
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QScrollArea

    from caissa.ui.audit import teclado

    painel.table.setCurrentCell(0 if linha else 1, 0)
    if app.focusWidget() is not None:
        app.focusWidget().clearFocus()
    for _vez in range(3):  # the card takes the line's height, and the scroll area the card's
        app.processEvents()
    for rolagem in painel.findChildren(QScrollArea):
        rolagem.verticalScrollBar().setValue(rolagem.verticalScrollBar().maximum())
    app.processEvents()
    vista = painel.table.viewport()
    centro = painel.table.visualRect(painel.table.model().index(linha, 0)).center()
    ponto = vista.mapTo(painel, QPoint(min(40, vista.width() // 3), centro.y()))
    sob = painel.childAt(ponto)
    sob_no_segundo, linha_no_segundo = teclado._duplo_clique(painel, ponto)
    return sob, sob_no_segundo, linha_no_segundo


def test_a_double_click_on_a_line_accepts_nothing(app, tmp_path: Path, monkeypatch):
    """Crítico da fase 5, ciclo 8: with the scroll area at its end, a click on a line sends the
    focus to «Verdade da linha», and the follower scrolled to it right after the release -- the
    content moved under the pointer held still, and the second click of the double click (the
    Rotulagem's gesture: the line's double click takes the focus to the truth) fell on «Aceitar
    leitura», which marked the line done with the engine's reading: a label nobody accepted (line
    4 at 1280x641 in the Clássica and the Foco).  The tab alone, 1000x710, twelve lines; the line
    whose point the old scroll brings «Aceitar leitura» under is found with the sabotage on, and
    double-clicked: the second click lands on the table again, no line is accepted, the table
    stays on the clicked line, and once the mouse is calm the truth is whole.  The sabotage: the
    scroll right after the release (the double-click interval at 0) -- the line accepted.  The
    deciding buttons' own defence (``um_clique_por_vez``: the second click of a double click that
    falls on «Aceitar leitura» decides nothing, cycle 10) is off here: this test measures the wait
    for the calm alone."""
    from PyQt6.QtWidgets import QPushButton

    from caissa.ui.audit import teclado
    from caissa.ui.views import rotulagem as vista_da_rotulagem
    from caissa.ui.widgets import foco_a_vista

    monkeypatch.setattr(vista_da_rotulagem, "um_clique_por_vez", lambda _dono, *_botoes: None)
    painel = _rotulagem_com_linhas(app, tmp_path)
    painel.resize(1000, 710)
    for _vez in range(2):
        app.processEvents()
    aceitar = next(b for b in painel.findChildren(QPushButton) if b.text() == "Aceitar leitura")
    real = foco_a_vista.intervalo_do_duplo_clique
    monkeypatch.setattr(foco_a_vista, "intervalo_do_duplo_clique", lambda: 0)
    alvo = None
    for linha in range(painel.table.rowCount()):
        achada = teclado._linha_inteira_a_vista(painel.table, -1)
        if achada is None:
            break
        sob, sob_no_segundo, _linha = _duplo_clique_na_linha(app, painel, linha)
        if sob is painel.table.viewport() and sob_no_segundo is aceitar:
            alvo = linha
            break
    assert alvo is not None, "a line whose second click the old scroll puts on «Aceitar leitura»"
    assert _linha_da_pagina(painel, alvo).done, "sabotaged: the line accepted by nobody"
    painel.close()

    (tmp_path / "de novo").mkdir()
    painel = _rotulagem_com_linhas(app, tmp_path / "de novo")
    painel.resize(1000, 710)
    for _vez in range(2):
        app.processEvents()
    monkeypatch.setattr(foco_a_vista, "intervalo_do_duplo_clique", real)
    antes = [_linha_da_pagina(painel, k).done for k in range(painel.table.rowCount())]
    sob, sob_no_segundo, linha_no_segundo = _duplo_clique_na_linha(app, painel, alvo)
    assert sob_no_segundo is sob, "the second click lands where the first did"
    assert linha_no_segundo == alvo, "on the same line"
    assert [_linha_da_pagina(painel, k).done for k in range(painel.table.rowCount())] == antes, (
        "no line accepted")
    assert painel.table.currentRow() == alvo
    assert app.focusWidget() is painel.truth
    rolagem = teclado._rolagem_que_segue(painel.truth)
    assert rolagem is not None
    assert teclado._inteiro_na_rolagem(rolagem, painel.truth), "once the mouse is calm, whole"
    painel.close()


def test_a_double_click_on_a_line_stays_on_it_while_the_card_above_grows(
        app, tmp_path: Path, monkeypatch):
    """Construtor, ciclo 9 da fase 5: the card of the line is above the table in the same scroll
    area, and its reason wraps in one line or in several, depending on the line: with the scroll
    area at its end, the click on a line with a longer reason grew the card, the table slid down
    under the pointer held still, and the second click of the double click fell on the line above
    (the Gallagher p. 51 at 1280x641 in the Clássica, line 3 -> 2).  The tab with the odd lines'
    reasons long, the table on line 0: a double click on an odd line whole in sight -- the card
    grows, the line under the pointer at the second click is still the one clicked, the table stays
    on it, and no line is accepted.  The sabotage: the Rotulagem without the anchor
    (``rotulagem.ancorar`` a no-op) -- the second click falls on another line.  The deciding
    buttons' own defence (``um_clique_por_vez``, cycle 10) is off here: the table that slides puts
    the buttons above it under the pointer, and this test measures the anchor alone."""
    from PyQt6.QtWidgets import QScrollArea

    from caissa.ui.audit import teclado
    from caissa.ui.views import rotulagem as vista_da_rotulagem

    monkeypatch.setattr(vista_da_rotulagem, "um_clique_por_vez", lambda _dono, *_botoes: None)
    painel = _rotulagem_com_linhas(app, tmp_path, desiguais=True)
    painel.resize(1000, 710)
    for _vez in range(2):
        app.processEvents()
    painel.table.setCurrentCell(0, 0)
    app.processEvents()
    for rolagem in painel.findChildren(QScrollArea):
        rolagem.verticalScrollBar().setValue(rolagem.verticalScrollBar().maximum())
    app.processEvents()
    alvo = next(linha for linha, _ponto in teclado._linhas_inteiras_a_vista(painel.table, 0)
                if linha % 2)
    altura = painel.cartao.height()
    antes = [_linha_da_pagina(painel, k).done for k in range(painel.table.rowCount())]
    sob, sob_no_segundo, linha_no_segundo = _duplo_clique_na_linha(app, painel, alvo)
    assert painel.cartao.height() > altura, "the odd line's reason grew the card"
    assert linha_no_segundo == alvo, "the table stayed under the pointer"
    assert sob_no_segundo is sob
    assert painel.table.currentRow() == alvo
    assert [_linha_da_pagina(painel, k).done for k in range(painel.table.rowCount())] == antes, (
        "no line accepted")

    monkeypatch.setattr(vista_da_rotulagem, "ancorar", lambda _rolagem, _controle: None)
    _sob, _sob_no_segundo, linha_no_segundo = _duplo_clique_na_linha(app, painel, alvo)
    assert linha_no_segundo != alvo, "sabotaged: the table slid under the pointer"
    assert painel.table.currentRow() != alvo, "sabotaged: the second click chose another line"
    painel.close()


def test_the_gate_records_the_lines_of_the_table_the_key_walked(app, tmp_path: Path):
    """Construtor, fase 5, ciclo 6: the keyboard gate recorded «linhas_na_medida» with `setdefault`
    in every area, and the first one -- not the Rotulagem -- wrote `None` for good: the JSON never
    said which table the key walked.  The areas one after the other, the Rotulagem in the middle:
    the lines are recorded when it is the area in sight, and the gate fails a pass that measured
    the tab without the page it recognised.  The sabotage: the cycle-6 record."""
    from PyQt6.QtWidgets import QLabel, QStackedWidget

    from caissa.ui.audit import teclado

    painel = _rotulagem_com_linhas(app, tmp_path)
    janela = QStackedWidget()
    outra = QLabel("Resultado")
    janela.addWidget(outra)
    janela.addWidget(painel)
    janela.show()

    def andar(anotar) -> dict:
        rotulagem = {"medida": True, "linhas": painel.table.rowCount()}
        for area in (outra, painel, outra):
            janela.setCurrentWidget(area)
            app.processEvents()
            anotar(rotulagem)
        return rotulagem

    rotulagem = andar(lambda r: teclado._anotar_as_linhas_na_medida(r, janela))
    assert rotulagem["linhas_na_medida"] == 12
    assert teclado._veredito_da_passada("PASSOU", {}, rotulagem) == "PASSOU"
    vazia = {**rotulagem, "linhas_na_medida": 0}
    assert teclado._veredito_da_passada("PASSOU", {}, vazia) == "REPROVOU"
    assert teclado._veredito_da_passada("PASSOU", {}, {"medida": False}) == "PASSOU"
    antigo = andar(lambda r: r.setdefault("linhas_na_medida",
                                          teclado._linhas_da_rotulagem_a_vista(janela)))
    assert antigo["linhas_na_medida"] is None
    assert teclado._veredito_da_passada("PASSOU", {}, antigo) == "REPROVOU"
    janela.close()


def test_the_tab_opens_a_book_and_defaults_training_to_it(app, tmp_path: Path):
    pymupdf = pytest.importorskip("pymupdf")
    from caissa.ui.views.rotulagem import DialogoDeTreino, PainelDeRotulagem, abrir_projeto

    pdf = tmp_path / "Livro X.pdf"
    doc = pymupdf.open()
    doc.new_page(width=400, height=600)
    doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    project.languages["Livro X"] = "eng"
    painel = PainelDeRotulagem(projeto=project, pdf_inicial=pdf)
    painel.show()
    app.processEvents()
    assert painel.document == "Livro X"
    assert painel.page_total.text() == "/ 1"
    assert painel.lang_box.currentText() == "eng"
    painel.go_page(5)
    assert painel.page_index == 1, "clamped to the last page"
    painel.toggle_drawing()
    assert painel.visor.desenhando and painel.page is not None
    painel._stop_drawing()
    assert not painel.visor.desenhando
    dialogo = DialogoDeTreino(painel, project, document="Livro X")
    assert dialogo.for_book.isChecked()
    assert dialogo.out_edit.text().endswith(os.path.join("livros", "livro_x"))
    assert dialogo.base_lang.currentText() == "eng"
    assert dialogo._config().documents == ("Livro X",)
    assert dialogo.negatives.value() == RECOMMENDED_NEGATIVES
    dialogo.negatives.setValue(40)
    dialogo.oversample.setValue(1.5)
    assert (dialogo._config().negatives, dialogo._config().oversample_rare) == (40, 1.5)
    dialogo.for_book.setChecked(False)
    assert not dialogo.out_edit.text().endswith("livro_x")
    dialogo.close()
    painel.close()


def test_abrir_selects_the_book_without_writing_the_project(app, tmp_path: Path):
    """OCR_UI ciclo 2, passo C7: the window opens one book and this tab follows it.
    Merely looking at a book must not enrol it in ``labeling/``: the project file is
    written only by *Abrir PDF…* (``gravar=True``) or by the first label decided."""
    pymupdf = pytest.importorskip("pymupdf")
    from caissa.ui.views.rotulagem import PainelDeRotulagem, abrir_projeto

    pdf = tmp_path / "Livro Y.pdf"
    doc = pymupdf.open()
    doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    project.save()
    arquivo = tmp_path / "proj" / "project.json"
    antes = arquivo.read_text(encoding="utf-8")
    painel = PainelDeRotulagem(projeto=project)
    painel.show()
    app.processEvents()
    assert painel.abrir(pdf) == "Livro Y"
    assert painel.document == "Livro Y"
    assert painel.doc_box.currentText() == "Livro Y"
    assert "Livro Y" in project.documents
    assert arquivo.read_text(encoding="utf-8") == antes, "looking at a book wrote the project"
    painel.abrir(pdf, gravar=True)
    assert "Livro Y" in arquivo.read_text(encoding="utf-8")
    painel.close()


class _QueueFakeService:
    """A service whose every region is ``REVIEW`` with one weak word — enough
    for the queue to have something to rank — and page 2 clean."""

    lang = "eng"

    def __init__(self) -> None:
        self.seen: list[int] = []

    def recognize_image(self, image, *, dpi, lang="", page_index=0):
        from types import SimpleNamespace

        from caissa.ocr.types import BBox

        self.seen.append(page_index)
        clean = page_index == 2
        scale = dpi / 72.0
        words = (
            SimpleNamespace(text="Olá", confidence=0.98,
                            box=BBox(50 * scale, 100 * scale, 30 * scale, 10 * scale)),
            SimpleNamespace(text="mundo", confidence=0.99 if clean else 0.4,
                            box=BBox(85 * scale, 100 * scale, 40 * scale, 10 * scale)),
        )
        line = SimpleNamespace(words=words, text="Olá mundo",
                               confidence=min(w.confidence for w in words),
                               box=BBox(50 * scale, 100 * scale, 75 * scale, 10 * scale),
                               block_index=0, paragraph_index=0)
        result = SimpleNamespace(lines=(line,))
        decision = SimpleNamespace(decision="accepted" if clean else "review", reasons_pt=())
        region = SimpleNamespace(reading_order=0, kind="paragraph",
                                 box_px=BBox(0, 0, 400 * scale, 600 * scale), result=result,
                                 decision=decision, engine="tesseract", variant="original",
                                 score=0.9 if clean else 0.5,
                                 candidates=(SimpleNamespace(variant="original", engine="tesseract",
                                                             result=result),))
        return SimpleNamespace(dpi=dpi, regions=[region], engines={"tesseract": "5.5"}, notes=[])


def test_the_queue_button_scores_the_book_in_a_thread_and_opens_the_best_page(app, tmp_path: Path):
    pymupdf = pytest.importorskip("pymupdf")
    from caissa.ui.views.rotulagem import DialogoDaFila, PainelDeRotulagem, abrir_projeto

    pdf = tmp_path / "Livro Q.pdf"
    doc = pymupdf.open()
    for _ in range(6):
        doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    project.languages["Livro Q"] = "eng"
    painel = PainelDeRotulagem(projeto=project, pdf_inicial=pdf)
    painel.show()
    app.processEvents()
    painel.service = _QueueFakeService()
    painel.dpi_spin.setValue(150)
    assert painel.queue_button.text() == "Próxima que vale"
    painel.next_valuable()
    assert painel.queue_button.text() == "Cancelar fila", "a click during scoring cancels"
    import time

    deadline = time.monotonic() + 30
    while painel.fila.busy and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert painel.ranking is not None
    assert not painel.ranking.cancelled
    assert painel.queue_button.text() == "Próxima que vale"
    # A six-page book sampled at twelve: every page but the labelled ones; page 2 is clean.
    assert painel.ranking.values[-1].page_index == 2
    dialogo = next(d for d in painel.findChildren(DialogoDaFila))
    assert dialogo.lista.count() == len(painel.ranking.values)
    assert dialogo.lista.currentRow() == 0
    dialogo.abrir()
    assert painel.page_index == painel.ranking.values[0].page_index
    assert "Fila: p." in painel.status.text()
    # The second click reopens the list without scoring again.
    seen = list(painel.service.seen)
    painel.next_valuable()
    app.processEvents()
    assert painel.service.seen == seen
    for d in painel.findChildren(DialogoDaFila):
        d.close()
    painel.close()


def test_a_double_click_on_a_deciding_button_decides_one_line(app, tmp_path: Path, monkeypatch):
    """Crítico da fase 5, ciclo 9 (não bloqueante 2): «Aceitar leitura» decides the current line and
    moves to the next; the second click of a double click, still on the button, decided the next
    line a fraction of a second after it appeared -- a reading accepted that nobody saw (2 lines in
    8 of 12 at 1280x641), and «Próxima» moved two lines.  The tab with twelve lines of the same
    card: a double click through the ``QWindow`` on «Aceitar leitura» (the second click delivered
    as Qt delivers it) decides one line, and on «Próxima» moves one line.  The sabotage: the buttons
    without the filter (``um_clique_por_vez`` a no-op) -- two lines decided, two lines moved."""
    from PyQt6.QtWidgets import QPushButton, QScrollArea

    from caissa.ui.audit import teclado
    from caissa.ui.views import rotulagem as vista_da_rotulagem

    def duplo_clique_nos_botoes(pasta: Path) -> tuple[int, int]:
        pasta.mkdir()
        painel = _rotulagem_com_linhas(app, pasta)
        painel.resize(1000, 710)
        for _vez in range(2):
            app.processEvents()

        def duplo_clique(texto: str) -> None:
            botao = next(b for b in painel.findChildren(QPushButton) if b.text() == texto)
            for rolagem in painel.findChildren(QScrollArea):
                if rolagem.widget() is not None and rolagem.widget().isAncestorOf(botao):
                    rolagem.ensureWidgetVisible(botao)
            app.processEvents()
            teclado._duplo_clique(painel, botao.mapTo(painel, botao.rect().center()))

        duplo_clique("Aceitar leitura")
        decididas = sum(_linha_da_pagina(painel, k).done for k in range(painel.table.rowCount()))
        antes = painel.table.currentRow()
        duplo_clique("Próxima")
        andou = painel.table.currentRow() - antes
        painel.close()
        return decididas, andou

    decididas, andou = duplo_clique_nos_botoes(tmp_path / "com_o_filtro")
    assert decididas == 1, "the double click on «Aceitar leitura» decides one line"
    assert andou == 1, "the double click on «Próxima» moves one line"

    monkeypatch.setattr(vista_da_rotulagem, "um_clique_por_vez", lambda _dono, *_botoes: None)
    decididas, andou = duplo_clique_nos_botoes(tmp_path / "sabotado")
    assert decididas == 2, "sabotaged: the next line decided by the second click"
    assert andou == 2, "sabotaged: «Próxima» moves two lines"


def test_a_double_click_on_a_button_stays_on_it_while_the_card_above_changes(
        app, tmp_path: Path, monkeypatch):
    """Construtor, ciclo 10 da fase 5, with the critic's probe `proxima_c9.py`: the deciding buttons
    and «Anterior»/«Próxima» are in a row below the card of the line, in the same scroll area, and
    the line a click decides or shows changes the card's height when its reason wraps otherwise --
    the row moved under the pointer held still, and the second click of a double click fell off the
    button: on the background, on the table's header, on its scroll bar (3 in 12 in the three
    skins at 1280x641, Gallagher p. 51).  The tab with the odd lines' reasons long, the scroll area
    at its end: a double click on «Próxima» from lines 0 to 3, and on «Aceitar leitura» from line
    0 -- the control under the pointer at the second click is the button, each double click moves
    one line, and «Aceitar leitura» decides one.  The sabotage: the button not anchored
    (``PainelDeRotulagem._ancorar_o_botao`` a no-op) -- the second click falls off the button."""
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QPushButton, QScrollArea

    from caissa.ui.audit import teclado
    from caissa.ui.views.rotulagem import PainelDeRotulagem
    from caissa.ui.widgets import foco_a_vista

    def duplos_cliques(pasta: Path) -> tuple[list[str], list[int], int]:
        pasta.mkdir()
        painel = _rotulagem_com_linhas(app, pasta, desiguais=True)
        painel.resize(1000, 710)
        for _vez in range(2):
            app.processEvents()
        fora: list[str] = []
        andou: list[int] = []
        for texto, partidas in (("Próxima", range(4)), ("Aceitar leitura", range(1))):
            botao = next(b for b in painel.findChildren(QPushButton) if b.text() == texto)
            rolagem = next(r for r in painel.findChildren(QScrollArea)
                           if r.widget() is not None and r.widget().isAncestorOf(botao))
            barra = rolagem.verticalScrollBar()
            for partida in partidas:
                painel.table.selectRow(partida)
                for _vez in range(3):
                    app.processEvents()
                QTest.qWait(foco_a_vista.intervalo_do_duplo_clique() + 250)
                barra.setValue(barra.maximum())
                app.processEvents()
                rolagem.ensureWidgetVisible(botao, 0, 40)
                app.processEvents()
                ponto = botao.mapTo(painel, botao.rect().center())
                assert painel.childAt(ponto) is botao, (texto, partida)
                antes = painel.table.currentRow()
                sob_no_segundo, _linha = teclado._duplo_clique(painel, ponto)
                if sob_no_segundo is not botao:
                    nome = None if sob_no_segundo is None else teclado._nome_curto(sob_no_segundo)
                    fora.append(f"{texto} {partida}: {nome}")
                andou.append(painel.table.currentRow() - antes)
        decididas = sum(_linha_da_pagina(painel, k).done for k in range(painel.table.rowCount()))
        painel.close()
        return fora, andou, decididas

    fora, andou, decididas = duplos_cliques(tmp_path / "com_a_ancora")
    assert fora == [], fora
    assert andou == [1, 1, 1, 1, 1], andou
    assert decididas == 1, "the double click on «Aceitar leitura» decides one line"

    monkeypatch.setattr(PainelDeRotulagem, "_ancorar_o_botao", lambda _self, _botao: None)
    fora, _andou, _decididas = duplos_cliques(tmp_path / "sabotado")
    assert fora, "sabotaged: the second click falls off the button"


def test_the_page_shows_each_diagram_with_what_was_read_and_counts_them(app, tmp_path: Path):
    """The boards the import's finder located are drawn on the page, numbered, with the
    position read (or «sem leitura»), and counted in the status line."""
    pymupdf = pytest.importorskip("pymupdf")
    from PyQt6.QtWidgets import QGraphicsSimpleTextItem

    from caissa.ocr.labeling import PageLabels
    from caissa.ocr.labeling.model import DiagramLabel
    from caissa.ui.views.rotulagem import (
        PainelDeRotulagem,
        abrir_projeto,
        diagrama_em,
        rotulo_do_diagrama,
    )

    pdf = tmp_path / "Livro D.pdf"
    doc = pymupdf.open()
    doc.new_page(width=400, height=600)
    doc.save(pdf)
    doc.close()
    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    lido = DiagramLabel(index=0, rect=(50, 150, 200, 300), fen="3qr1k1/8/8/8/8/8/8/6K1 w - - 0 1",
                        confidence=0.97, path="neural")
    cego = DiagramLabel(index=1, rect=(220, 150, 370, 300))
    painel = PainelDeRotulagem(projeto=project, pdf_inicial=pdf)
    painel.show()
    app.processEvents()
    page = PageLabels(document="Livro D", pdf_path=str(pdf), page_index=0, width_pt=400,
                      height_pt=600, dpi=300, lang="eng", diagrams=[lido, cego])
    project.put_page(page)
    painel.go_page(0)
    app.processEvents()
    rotulos = [i.text() for i in painel.visor.caixas if isinstance(i, QGraphicsSimpleTextItem)]
    assert "Diagrama 1 · 3qr1k1/8/8/8/8/8/8/6K1" in rotulos
    assert "Diagrama 2 · localizado, sem leitura" in rotulos
    assert "confiança 97%" in rotulo_do_diagrama(lido, completo=True)
    assert diagrama_em(page, 100, 200) is lido
    assert diagrama_em(page, 210, 200) is None
    assert "2 diagrama(s), 1 lido(s)" in painel.status.text()
    painel.close()


# --------------------------------------------------------------------------- #
# Work that ends after the reviewer moved on
# --------------------------------------------------------------------------- #


def _espera_a_fila(app, painel) -> None:
    import time

    limite = time.monotonic() + 30
    while painel.fila.busy and time.monotonic() < limite:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()


def _pdf_de_paginas(caminho: Path, paginas: int = 3, marca: str = "") -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    caminho.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for n in range(paginas):
        doc.new_page(width=400, height=600).insert_text((40, 40), f"{marca}{n}")
    doc.save(caminho)
    doc.close()
    return caminho


def _pagina_com_linha(documento: str, pdf: Path, numero: int, texto: str):
    from caissa.ocr.labeling import LineLabel, PageLabels, RegionLabel

    linha = LineLabel(index=0, box=(50, 100, 300, 112), hypothesis=texto, confidence=0.5)
    regiao = RegionLabel(index=0, rect=(50, 100, 300, 112), kind="paragraph", reading_order=0,
                         lines=[linha])
    return PageLabels(document=documento, pdf_path=str(pdf), page_index=numero, width_pt=400,
                      height_pt=600, dpi=300, lang="eng", regions=[regiao])


def _painel_de_duas_paginas(app, tmp_path: Path):
    from caissa.ui.views.rotulagem import PainelDeRotulagem, abrir_projeto

    pdf = _pdf_de_paginas(tmp_path / "Livro A.pdf")
    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    project.languages["Livro A"] = "eng"
    project.add_document(pdf)
    for n in (0, 1):
        project.put_page(_pagina_com_linha("Livro A", pdf, n, f"linha da pagina {n}"))
    painel = PainelDeRotulagem(projeto=project, pdf_inicial=pdf)
    painel.show()
    app.processEvents()
    painel.service = object()  # never called: the recognition below is the test's
    return painel, pdf


@pytest.mark.parametrize("substituir", [False, True])
def test_decisions_taken_while_f5_runs_are_not_replaced_without_asking(
        app, tmp_path: Path, monkeypatch, substituir: bool):
    import threading

    from PyQt6.QtWidgets import QMessageBox

    from caissa.ui.views import rotulagem as vista

    painel, pdf = _painel_de_duas_paginas(app, tmp_path)
    perguntas: list[str] = []
    resposta = (QMessageBox.StandardButton.Yes if substituir else QMessageBox.StandardButton.No)
    monkeypatch.setattr(vista.QMessageBox, "question",
                        lambda _p, _t, texto, *a: perguntas.append(texto) or resposta)
    solta = threading.Event()

    def reconhecer(*_a, **_k):
        solta.wait(20)
        return _pagina_com_linha("Livro A", pdf, 0, "leitura nova")

    monkeypatch.setattr(vista, "label_page", reconhecer)
    painel.recognise_page()
    assert perguntas == [], "nothing decided yet: F5 starts without asking"
    painel.truth.setPlainText("digitado pelo revisor")
    painel.decide(LineStatus.EDITED)
    solta.set()
    _espera_a_fila(app, painel)
    assert len(perguntas) == 1
    textos = [linha.text or linha.hypothesis
              for _, linha in painel.project.page("Livro A", 0).lines()]
    assert textos == (["leitura nova"] if substituir else ["digitado pelo revisor"])
    painel.close()


def test_a_drawn_region_that_ends_on_another_page_stays_on_its_own(
        app, tmp_path: Path, monkeypatch):
    import threading

    from caissa.ocr.labeling import LineLabel, RegionLabel
    from caissa.ui.views import rotulagem as vista

    painel, _pdf = _painel_de_duas_paginas(app, tmp_path)
    solta = threading.Event()

    def desenhada(_service, _page, rect, **_k):
        solta.wait(20)
        linha = LineLabel(index=0, box=rect, hypothesis="regiao da pagina 0")
        return RegionLabel(index=1, rect=rect, kind="paragraph", reading_order=1, lines=[linha])

    monkeypatch.setattr(vista, "recognise_rect", desenhada)
    painel._recognise_drawn((50, 200, 300, 230))
    painel.go_page(1)
    solta.set()
    _espera_a_fila(app, painel)
    assert painel.current[1].hypothesis == "linha da pagina 1", "the card stays on the page shown"
    assert painel.table.rowCount() == 1
    assert [r.index for r in painel.project.page("Livro A", 0).regions] == [0, 1]
    assert "página 0" in painel.status.text()
    painel.close()


def test_a_region_drawn_while_busy_says_so(app, tmp_path: Path, monkeypatch):
    import threading

    from caissa.ui.views import rotulagem as vista

    painel, pdf = _painel_de_duas_paginas(app, tmp_path)
    solta = threading.Event()

    def reconhecer(*_a, **_k):
        solta.wait(20)
        return _pagina_com_linha("Livro A", pdf, 0, "leitura nova")

    monkeypatch.setattr(vista, "label_page", reconhecer)
    painel.recognise_page()
    painel._recognise_drawn((50, 200, 300, 230))
    assert "Aguarde" in painel.status.text()
    painel.export_ground_truth()
    assert "Aguarde" in painel.status.text()
    solta.set()
    _espera_a_fila(app, painel)
    painel.close()


def test_the_queue_of_one_book_does_not_turn_the_pages_of_another(app, tmp_path: Path):
    from caissa.ocr.labeling.queue import PageValue, Ranking
    from caissa.ui.views.rotulagem import DialogoDaFila

    painel, _pdf = _painel_de_duas_paginas(app, tmp_path)
    painel.ranking = Ranking(document="Livro A", values=[
        PageValue(document="Livro A", page_index=2, score=5.0, reasons=("r",))])
    assert painel._show_ranking()
    dialogo = painel.findChildren(DialogoDaFila)[-1]
    painel.abrir(_pdf_de_paginas(tmp_path / "Livro B.pdf", marca="b"))
    dialogo.abrir()
    assert (painel.document, painel.page_index) == ("Livro B", 0)
    assert "Livro A" in painel.status.text()
    assert not dialogo.isVisible()
    painel.close()


def test_the_learning_rate_takes_a_decimal_comma_and_says_when_it_is_no_number(
        app, tmp_path: Path):
    from caissa.ui.views.rotulagem import DialogoDeTreino, PainelDeRotulagem, abrir_projeto

    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    painel = PainelDeRotulagem(projeto=project)
    dialogo = DialogoDeTreino(painel, project, document=None)
    dialogo.rate.setText("0,002")
    assert dialogo._config().learning_rate == 0.002
    (tmp_path / "gt").mkdir()
    (tmp_path / "gt" / "index.jsonl").write_text("", encoding="utf-8")
    dialogo.gt_edit.setText(str(tmp_path / "gt"))
    dialogo.rate.setText("dois")
    dialogo.run_preflight()
    dialogo.run_training()
    assert dialogo.log.toPlainText().count("Taxa de aprendizado inválida: «dois»") == 2
    assert dialogo.tuner is None
    dialogo.close()
    painel.close()


def test_two_pdfs_of_one_name_do_not_share_labels(app, tmp_path: Path):
    from caissa.ui.views.rotulagem import PainelDeRotulagem, abrir_projeto

    um = _pdf_de_paginas(tmp_path / "um" / "partidas.pdf", marca="um")
    dois = _pdf_de_paginas(tmp_path / "dois" / "partidas.pdf", marca="dois")
    project = abrir_projeto(tmp_path / "proj", revisor="ana")
    painel = PainelDeRotulagem(projeto=project)
    painel.show()
    app.processEvents()
    assert painel.abrir(um, gravar=True) == "partidas"
    project.put_page(_pagina_com_linha("partidas", um, 0, "rotulo do livro um"))
    painel.go_page(0)
    painel.decide(LineStatus.ACCEPTED)
    outro = painel.abrir(dois, gravar=True)
    assert outro != "partidas"
    assert painel.document == outro
    assert painel.doc_box.currentText() == outro
    assert painel.table.rowCount() == 0, "the second book has no labels of the first"
    assert painel.abrir(um) == "partidas"
    assert painel.table.rowCount() == 1
    assert painel.abrir(dois) == outro
    painel.close()
    # The bench opened straight on the second file shows the second book.
    painel = PainelDeRotulagem(projeto=abrir_projeto(tmp_path / "proj"), pdf_inicial=dois)
    assert painel.document == outro
    painel.close()


def test_a_book_whose_pdf_is_gone_is_closed_not_turned(app, tmp_path: Path, monkeypatch):
    from caissa.ui.views import rotulagem as vista

    caixas: list[str] = []
    monkeypatch.setattr(vista.QMessageBox, "critical",
                        lambda _p, _t, texto, *a: caixas.append(texto))
    painel, _pdf = _painel_de_duas_paginas(app, tmp_path)
    painel.project.documents["Sumiu"] = str(tmp_path / "Sumiu.pdf")
    painel._select_document("Sumiu")
    assert len(caixas) == 1
    painel.pagina_anterior()
    painel.proxima_pagina()
    assert painel.document is None
    assert painel.table.rowCount() == 0
    painel.close()


def test_mounting_the_tab_opens_no_book_until_it_is_shown(app, tmp_path: Path, monkeypatch):
    """The trunk mounts the tab before its window shows: a moved PDF held the whole program there."""
    from caissa.ui.views import rotulagem as vista

    caixas: list[str] = []
    monkeypatch.setattr(vista.QMessageBox, "critical",
                        lambda _p, _t, texto, *a: caixas.append(texto))
    project = vista.abrir_projeto(tmp_path / "proj", revisor="ana")
    project.documents["Sumiu"] = str(tmp_path / "Sumiu.pdf")
    painel = vista.PainelDeRotulagem(projeto=project)
    assert caixas == []
    assert painel.document == "Sumiu"
    painel.show()
    app.processEvents()
    assert len(caixas) == 1
    assert painel.document is None
    painel.close()
