"""A aba **Rotulagem** da janela do produto (PyQt6) — o ciclo do FineReader por livro.

O mesmo trabalho da bancada Tk (:mod:`caissa.ocr.labeling.app`), dentro da janela do
tronco: a página à esquerda com as regiões do layout e uma caixa por linha colorida
pelo estado; à direita o recorte da linha, a leitura do motor com as palavras fracas
em destaque, as leituras alternativas, o motivo da dúvida e o campo da verdade.
*Treinar…* ajusta o Tesseract com as linhas **deste livro** e registra o modelo para o
PDF (``livros.json``); a importação e o F5 desta aba passam a usá-lo. *Medir no livro…*
relê as páginas rotuladas sem e com o modelo.

Nada é decidido aqui: o projeto, as decisões, a partição cega, as exportações, o treino
e a medida são de :mod:`caissa.ocr.labeling` e :mod:`caissa.ocr.training`, sem toolkit.
Este módulo é o desenho — a regra que o tronco mantém entre ``ui/`` e ``qt/``.

A cena do visor está em **pontos da página**: a imagem renderizada leva ``setScale(72/dpi)``
e as caixas das linhas são desenhadas nas coordenadas dos rótulos, sem conversão; o zoom
é a transformação da vista. O trabalho longo (reconhecer, exportar, treinar, medir) roda
numa thread e volta por uma fila lida por ``QTimer`` — o mesmo desenho da bancada.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QKeySequence,
    QPainter,
    QPen,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from caissa.core.atomic import write_text_atomically
from caissa.ui.theme import pele
from caissa.ocr.labeling import LabelProject, LineLabel, LineStatus, PageLabels, RegionLabel
from caissa.ocr.labeling.model import DiagramLabel
from caissa.ocr.labeling.export import (
    calibration_pairs,
    corrections,
    manifest_items,
    merge_into_manifest,
    withheld_lines,
    write_ground_truth,
)
from caissa.ocr.labeling.helpers import (
    STATUS_COLOR,
    decimal_number,
    default_project_dir,
    fen_problem,
    review_work,
    status_pt,
)
from caissa.ocr.labeling.measure import BookMeasure, measure_book
from caissa.ocr.labeling.queue import PageValue, Ranking, default_manifest_path, rank_pages
from caissa.ocr.labeling.recognise import (
    kinds_for_menu,
    label_page,
    page_count,
    page_size,
    recognise_rect,
    render_rgb,
)
from caissa.ocr.training import (
    BookModel,
    BookRegistry,
    FineTuneConfig,
    TesseractFineTuner,
    TrainingToolsError,
    book_dir,
    download_base_model,
    find_training_tools,
    models_root,
    preflight,
    register_training,
)
from caissa.ocr.training.negatives import RECOMMENDED_NEGATIVES, RECOMMENDED_OVERSAMPLE
from caissa.ui.views.exportacao import ExportadorDeLivro
from caissa.ui.widgets.cartao_da_linha import CartaoDaLinha, pelas_setas, pixmap_de
from caissa.ui.widgets.fileira_fluida import FileiraFluida
from caissa.ui.widgets.foco_a_vista import RolagemSegueOFoco, ancorar, no_meio_do_clique
from caissa.ui.widgets.rotulo_que_encolhe import RotuloQueEncolhe
from caissa.ui.widgets.tabela_de_linhas import TabelaDeLinhas
from caissa.ui.widgets.um_clique import um_clique_por_vez

__all__ = [
    "TITULO",
    "DialogoDeMedida",
    "DialogoDeTreino",
    "PainelDeRotulagem",
    "abrir_projeto",
]

TITULO = "Rotulagem"
"""O rótulo da aba. O tronco o lê daqui para não escrever o nome duas vezes."""

#: The colours of the region boxes come from the trunk's skin when it is around
#: (:mod:`caissa.ui.theme.pele`, passo C9); these are the names the painter asks for.
REGION_COLOR = "regiao"
SELECTED_COLOR = "regiao_selecionada"
DIAGRAM_COLOR = "diagrama"
DIAGRAM_TINT_ALPHA = 40  # of 255: the board shows through
PAGE_DPI = 150  # the page image in the viewer; the crop on the right is at 300
SEM_LINHA = "Reconheça a página (F5) ou desenhe uma região (D)."
CLICK_SLOP_PX = 4
WEAK_WORDS_SHOWN = 6
LANGS = ["por+eng", "eng", "por", "spa+eng", "deu+eng", "rus+eng", "fra+eng", "ita+eng", "nld+eng"]
BASE_LANGS = ["por", "eng", "deu", "spa", "rus", "fra", "ita", "nld"]


def abrir_projeto(caminho: Path | str | None = None, *, revisor: str = "") -> LabelProject:
    """O projeto de rotulagem, criado se não existir.

    ``labeling/`` num checkout, ``rotulagem/`` ao lado do executável no bundle.
    """
    return LabelProject.open_or_create(
        Path(caminho) if caminho else default_project_dir(), reviewer=revisor
    )


_pixmap = pixmap_de  # the page viewer's pixmaps come from the shared card module


# --------------------------------------------------------------------------- #
# Background work
# --------------------------------------------------------------------------- #


class _Fila(QObject):
    """One background thread at a time; results come back on the GUI thread."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.queue: queue.Queue[tuple[Any, tuple[str, Any]]] = queue.Queue()
        self._progress: Callable[[str], None] | None = None
        self.busy = False
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._poll)
        self.timer.start()

    def run(
        self,
        fn: Callable[[], Any],
        done: Callable[[str, Any], None],
        *,
        progress: Callable[[str], None] | None = None,
    ) -> bool:
        """Run ``fn`` off the GUI thread; ``done(kind, payload)`` on it.

        ``progress`` is called on the GUI thread with every text the worker
        hands to :meth:`report` — the queue by value says which page it is
        on (R3.5: a long task shows where it is and can be cancelled).
        """
        if self.busy:
            return False
        self.busy = True
        self._progress = progress

        def target() -> None:
            try:
                self.queue.put((done, ("ok", fn())))
            except Exception as exc:  # noqa: BLE001 - surfaced to the reviewer
                self.queue.put((done, ("error", exc)))

        threading.Thread(target=target, daemon=True).start()
        return True

    def report(self, text: str) -> None:
        """From the worker thread: a line of progress for the GUI thread."""
        self.queue.put((None, ("progress", text)))

    def _poll(self) -> None:
        try:
            while True:
                done, payload = self.queue.get_nowait()
                if payload[0] == "progress":
                    if self._progress is not None:
                        self._progress(payload[1])
                    continue
                self.busy = False
                self._progress = None
                done(*payload)
        except queue.Empty:
            pass


# --------------------------------------------------------------------------- #
# The page viewer
# --------------------------------------------------------------------------- #


def rotulo_do_diagrama(diagram: DiagramLabel, *, completo: bool = False) -> str:
    """What the page says under a board: its number and the position read."""
    nome = f"Diagrama {diagram.index + 1}"
    if not diagram.fen:
        return f"{nome} · localizado, sem leitura"
    if not completo:
        return f"{nome} · {diagram.placement}"
    lado = "" if diagram.white_at_bottom else " · pretas embaixo"
    return f"{nome} · {diagram.fen} · confiança {diagram.confidence:.0%} · {diagram.path}{lado}"


def diagrama_em(page: PageLabels | None, x: float, y: float) -> DiagramLabel | None:
    """The board under a point of the page, in page points."""
    if page is None:
        return None
    for diagram in page.diagrams:
        x0, y0, x1, y1 = diagram.rect
        if x0 <= x <= x1 and y0 <= y <= y1:
            return diagram
    return None


class _Visor(QGraphicsView):
    """The page with its boxes. Scene units are page points."""

    def __init__(
        self,
        parent: QWidget,
        *,
        ao_clicar: Callable[[float, float], None],
        ao_clicar_direito: Callable[[float, float, Any], None],
        ao_desenhar: Callable[[tuple[float, float, float, float]], None],
    ) -> None:
        super().__init__(parent)
        self.cena = QGraphicsScene(self)
        self.setScene(self.cena)
        self.setBackgroundBrush(QBrush(QColor(pele.cor("vazio_do_visor"))))
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setAccessibleName("Página com as regiões e linhas reconhecidas")
        # The keyboard walks past the page: Tab must not stop in a canvas that
        # only the mouse can use (the audit counted 20 controls behind it).
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.viewport().setAccessibleName("Imagem da página")
        self.viewport().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._ao_clicar = ao_clicar
        self._ao_clicar_direito = ao_clicar_direito
        self._ao_desenhar = ao_desenhar
        self.desenhando = False
        self._inicio: QPointF | None = None
        self._inicio_tela: Any = None
        self._rascunho: QGraphicsRectItem | None = None
        self.imagem: QGraphicsPixmapItem | None = None
        self.caixas: list[Any] = []
        self.zoom = 1.6

    # -- image and boxes ---------------------------------------------------- #

    def mostrar_pagina(self, rgb: np.ndarray | None, dpi: float) -> None:
        self.cena.clear()
        self.caixas = []
        self.imagem = None
        if rgb is None:
            return
        self.imagem = self.cena.addPixmap(_pixmap(rgb))
        self.imagem.setScale(72.0 / dpi)
        self.cena.setSceneRect(self.imagem.sceneBoundingRect())
        self.aplicar_zoom()

    def aplicar_zoom(self) -> None:
        self.resetTransform()
        self.scale(self.zoom, self.zoom)

    def ajustar_largura(self) -> None:
        if self.imagem is None:
            return
        largura = max(1.0, self.cena.sceneRect().width())
        self.zoom = max(0.4, min(6.0, (self.viewport().width() - 4) / largura))
        self.aplicar_zoom()

    def desenhar_caixas(
        self, page: PageLabels | None, *, selecionada: RegionLabel | None, atual: LineLabel | None
    ) -> None:
        for item in self.caixas:
            self.cena.removeItem(item)
        self.caixas = []
        if page is None:
            return
        for diagram in page.diagrams:
            self._desenhar_diagrama(diagram)
        for region in page.regions:
            x0, y0, x1, y1 = region.rect
            pen = QPen(QColor(pele.cor(SELECTED_COLOR if region is selecionada else REGION_COLOR)))
            pen.setCosmetic(True)
            pen.setWidth(2 if region is selecionada else 1)
            if region is not selecionada:
                pen.setStyle(Qt.PenStyle.DashLine)
            self.caixas.append(
                self.cena.addRect(QRectF(x0 - 2, y0 - 2, x1 - x0 + 4, y1 - y0 + 4), pen)
            )
            texto = QGraphicsSimpleTextItem(f"{region.index} {region.kind}")
            texto.setBrush(QBrush(QColor(pele.cor(REGION_COLOR))))
            texto.setFlag(texto.GraphicsItemFlag.ItemIgnoresTransformations)
            texto.setPos(x0 - 2, y0 - 12)
            self.cena.addItem(texto)
            self.caixas.append(texto)
            for line in region.lines:
                lx0, ly0, lx1, ly1 = line.box
                pen = QPen(QColor(STATUS_COLOR[line.status]))
                pen.setCosmetic(True)
                pen.setWidth(3 if line is atual else 1)
                self.caixas.append(self.cena.addRect(QRectF(lx0, ly0, lx1 - lx0, ly1 - ly0), pen))

    def _desenhar_diagrama(self, diagram: DiagramLabel) -> None:
        """The board where the import sees it: a tinted box and what was read.

        Tinted and thick, because a line box is neither: the token is the trunk's
        ``LIDO``, an amber near the pending line's, and the shape is what tells them apart.
        """
        x0, y0, x1, y1 = diagram.rect
        cor = QColor(pele.cor(DIAGRAM_COLOR))
        pen = QPen(cor)
        pen.setCosmetic(True)
        pen.setWidth(3)
        tinta = QColor(cor)
        tinta.setAlpha(DIAGRAM_TINT_ALPHA)
        caixa = self.cena.addRect(QRectF(x0, y0, x1 - x0, y1 - y0), pen, QBrush(tinta))
        caixa.setToolTip(rotulo_do_diagrama(diagram, completo=True))
        self.caixas.append(caixa)
        texto = QGraphicsSimpleTextItem(rotulo_do_diagrama(diagram))
        texto.setBrush(QBrush(cor))
        texto.setFlag(texto.GraphicsItemFlag.ItemIgnoresTransformations)
        texto.setPos(x0, y1 + 1)
        self.cena.addItem(texto)
        self.caixas.append(texto)

    def centralizar(self, box: tuple[float, float, float, float]) -> None:
        x0, y0, x1, y1 = box
        self.ensureVisible(QRectF(x0, y0, x1 - x0, y1 - y0), 40, 60)

    # -- mouse -------------------------------------------------------------- #

    def modo_desenho(self, ligado: bool) -> None:
        self.desenhando = ligado
        self.setDragMode(
            QGraphicsView.DragMode.NoDrag if ligado else QGraphicsView.DragMode.ScrollHandDrag
        )
        self.viewport().setCursor(
            Qt.CursorShape.CrossCursor if ligado else Qt.CursorShape.OpenHandCursor
        )

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802 - Qt name
        ponto = self.mapToScene(event.position().toPoint())
        if event.button() == Qt.MouseButton.RightButton:
            self._ao_clicar_direito(ponto.x(), ponto.y(), event.globalPosition().toPoint())
            return
        self._inicio = ponto
        self._inicio_tela = event.position().toPoint()
        if self.desenhando:
            pen = QPen(QColor(pele.cor(SELECTED_COLOR)))
            pen.setCosmetic(True)
            pen.setWidth(2)
            self._rascunho = self.cena.addRect(QRectF(ponto, ponto), pen)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802 - Qt name
        if self.desenhando and self._rascunho is not None and self._inicio is not None:
            ponto = self.mapToScene(event.position().toPoint())
            self._rascunho.setRect(QRectF(self._inicio, ponto).normalized())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802 - Qt name
        if event.button() != Qt.MouseButton.LeftButton or self._inicio is None:
            super().mouseReleaseEvent(event)
            return
        ponto = self.mapToScene(event.position().toPoint())
        tela = event.position().toPoint()
        moveu = (
            abs(tela.x() - self._inicio_tela.x()) > CLICK_SLOP_PX
            or abs(tela.y() - self._inicio_tela.y()) > CLICK_SLOP_PX
        )
        inicio, self._inicio = self._inicio, None
        if self.desenhando:
            if self._rascunho is not None:
                self.cena.removeItem(self._rascunho)
                self._rascunho = None
            self.modo_desenho(False)
            if moveu:
                rect = QRectF(inicio, ponto).normalized()
                self._ao_desenhar((rect.left(), rect.top(), rect.right(), rect.bottom()))
            return
        super().mouseReleaseEvent(event)
        if not moveu:
            self._ao_clicar(ponto.x(), ponto.y())

    def wheelEvent(self, event: Any) -> None:  # noqa: N802 - Qt name
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            fator = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.zoom = max(0.4, min(6.0, self.zoom * fator))
            self.aplicar_zoom()
            return
        super().wheelEvent(event)


# --------------------------------------------------------------------------- #
# The tab
# --------------------------------------------------------------------------- #


class PainelDeRotulagem(QWidget):
    """A aba: o projeto, o livro aberto, a página e a linha atual."""

    folhas_para: Callable[[Path, Sequence[int] | None], Sequence[Mapping[str, Any]]] | None = None
    """``folhas_para(pdf, paginas)``: as folhas corrigidas no caderno da aba Texto do tronco, que
    *Livro para EPUB/DOCX…* leva ao livro (R7 do tronco).  O tronco a dá ao montar a aba; sozinha,
    a aba exporta a leitura da importação."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        projeto: LabelProject | None = None,
        revisor: str = "",
        pdf_inicial: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.project = projeto or abrir_projeto(revisor=revisor)
        if revisor and not self.project.reviewer:
            self.project.reviewer = revisor
        self.fila = _Fila(self)
        self.exportador_de_livro = ExportadorDeLivro(self)
        self.exportador_de_livro.estado.connect(self._set_status)
        self.service: Any = None
        self.book: BookModel | None = None
        self.document: str | None = None
        self.page_index = 0
        self.page: PageLabels | None = None
        self.current: tuple[RegionLabel, LineLabel] | None = None
        self.selected_region: RegionLabel | None = None
        self.opened_at = 0.0
        #: The queue by value of the open book (OCR_UI_ROADMAP passo 5) and
        #: the event that stops its scoring between pages.
        self.ranking: Ranking | None = None
        self._ranking_cancel: threading.Event | None = None
        self._montar()
        self._atalhos()
        if pdf_inicial is not None:
            inicial = self.project.add_document(pdf_inicial)
            self.project.save()
            self.doc_box.clear()
            self.doc_box.addItems(sorted(self.project.documents))
        docs = sorted(self.project.documents)
        if pdf_inicial is not None:
            self._select_document(inicial)
        elif docs:
            # Nobody asked for this book: it opens when the tab is shown (``showEvent``).  Opening it
            # here put a message box in front of the trunk's window, before the window itself, when
            # the PDF had been moved since.
            self._abrir_pendente = docs[0]
            self.document = docs[0]
            self.doc_box.setCurrentText(docs[0])
        self._refresh_status()

    # -- widgets ------------------------------------------------------------ #

    def _montar(self) -> None:  # noqa: PLR0915 - one widget tree, top to bottom
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(4, 4, 4, 4)
        # Two fluid rows (C18, crítico da fase 5): the pane the trunk gives a tab
        # is ~800 px wide and one row of everything truncated every label; two
        # `QHBoxLayout` rows still summed more than the tab has with the window
        # at its minimum of 1248x640, and Qt squeezed fifteen controls under
        # their text («Adicionar PDF…» at 57 of 107 px).  Fluid rows wrap.
        linha1 = FileiraFluida(self)
        raiz.addWidget(linha1)
        barra = FileiraFluida(self)
        raiz.addWidget(barra)

        def botao(
            texto: str, acao: Callable[[], Any], *, dica: str = "", em: FileiraFluida | None = None
        ) -> QPushButton:
            b = QPushButton(texto, self)
            b.clicked.connect(lambda _c=False: acao())
            if dica:
                b.setToolTip(dica)
            (em if em is not None else barra).adicionar(b)
            return b

        botao("Adicionar PDF…", self.add_pdf, em=linha1)
        self.doc_box = QComboBox(self)
        self.doc_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.doc_box.setMinimumContentsLength(24)
        self.doc_box.addItems(sorted(self.project.documents))
        self.doc_box.setAccessibleName("Documento aberto")
        self.doc_box.activated.connect(lambda _i: self._select_document(self.doc_box.currentText()))
        linha1.adicionar(self.doc_box)
        b = botao(
            "◀",
            lambda: self.go_page(self.page_index - 1),
            dica="Página anterior (PageUp)",
            em=linha1,
        )
        b.setAccessibleName("Página anterior")
        b.setFixedWidth(28)
        self.page_spin = QSpinBox(self)
        self.page_spin.setAccessibleName("Página")
        self.page_spin.setRange(0, 0)
        # ``editingFinished`` also fires when Tab leaves the field: only a
        # changed number turns the page (turning it moves the focus to the
        # truth field, which broke the keyboard's walk through the toolbar).
        self.page_spin.editingFinished.connect(
            lambda: self.page_spin.value() != self.page_index
            and self.go_page(self.page_spin.value())
        )
        linha1.adicionar(self.page_spin)
        self.page_total = QLabel("/ 0", self)
        linha1.adicionar(self.page_total)
        b = botao(
            "▶",
            lambda: self.go_page(self.page_index + 1),
            dica="Próxima página (PageDown)",
            em=linha1,
        )
        b.setAccessibleName("Próxima página")
        b.setFixedWidth(28)
        botao("Salvar", self.save, dica="Ctrl+S", em=linha1)
        exportar = QToolButton(self)
        exportar.setText("Exportar")
        exportar.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(exportar)
        # O livro aberto como EPUB ou DOCX, inteiro ou por intervalo de páginas
        # (caissa.ui.views.exportacao): é o fim do ciclo desta aba -- rotular,
        # treinar, importar melhor -- e sai daqui porque é aqui que o PDF está.
        menu.addAction("Livro para EPUB…", lambda: self.export_book("epub"))
        menu.addAction("Livro para DOCX…", lambda: self.export_book("docx"))
        menu.addSeparator()
        menu.addAction("Verdade para treino (ground_truth/)", self.export_ground_truth)
        menu.addAction("Fundir no manifesto dourado…", self.export_manifest)
        menu.addAction("Correções e pares de calibração", self.export_corrections)
        menu.addSeparator()
        menu.addAction("Idioma do documento = caixa «idioma»", self.apply_language)
        menu.addAction("Resumo do projeto", self.show_summary)
        exportar.setMenu(menu)
        linha1.adicionar(exportar)
        botao("Medir no livro…", self.open_measure, em=linha1)
        botao("Treinar…", self.open_training, em=linha1)
        self.queue_button = botao(
            "Próxima que vale",
            self.next_valuable,
            dica="Pontua uma amostra do livro pelo que um rótulo mudaria e abre a lista; "
            "clicar de novo durante a pontuação cancela",
        )
        barra.adicionar(QLabel("DPI", self))
        self.dpi_spin = QSpinBox(self)
        self.dpi_spin.setAccessibleName("Resolução do reconhecimento")
        self.dpi_spin.setRange(150, 600)
        self.dpi_spin.setSingleStep(50)
        self.dpi_spin.setValue(300)
        barra.adicionar(self.dpi_spin)
        barra.adicionar(QLabel("idioma", self))
        self.lang_box = QComboBox(self)
        self.lang_box.setEditable(True)
        self.lang_box.addItems(LANGS)
        self.lang_box.setAccessibleName("Idioma do reconhecimento")
        if self.lang_box.lineEdit() is not None:
            self.lang_box.lineEdit().setAccessibleName("Idioma do reconhecimento, escrito")
        barra.adicionar(self.lang_box)
        botao(
            "Reconhecer (F5)",
            self.recognise_page,
            dica="Reconhecer a página com o serviço do produto",
        )
        self.draw_button = botao("Desenhar região (D)", self.toggle_drawing)
        self.only_doubtful = QCheckBox("só duvidosas", self)
        self.only_doubtful.toggled.connect(lambda _v: self._fill_table())
        barra.adicionar(self.only_doubtful)
        botao(
            "Aceitar confiáveis",
            lambda: self.accept_confident(),
            dica="Aceita toda linha da página sem palavra fraca nem candidato discordante",
        )

        # Page above, line below: the pane is narrow and tall, so a side-by-side
        # split left the page 180 px wide.
        corpo = QSplitter(Qt.Orientation.Vertical, self)
        raiz.addWidget(corpo, 1)
        esquerda = QWidget(corpo)
        esq = QVBoxLayout(esquerda)
        esq.setContentsMargins(0, 0, 0, 0)
        zoom_bar = QHBoxLayout()
        esq.addLayout(zoom_bar)
        for texto, nome, acao in (
            ("−", "Menos zoom", lambda: self.zoom(1 / 1.25)),
            ("+", "Mais zoom", lambda: self.zoom(1.25)),
        ):
            b = QPushButton(texto, esquerda)
            b.setAccessibleName(nome)
            b.setFixedWidth(28)
            b.clicked.connect(lambda _c=False, a=acao: a())
            zoom_bar.addWidget(b)
        ajustar = QPushButton("Ajustar largura", esquerda)
        ajustar.clicked.connect(lambda _c=False: self.fit_width())
        zoom_bar.addWidget(ajustar)
        self.zoom_label = QLabel("", esquerda)
        zoom_bar.addWidget(self.zoom_label)
        zoom_bar.addStretch(1)
        self.visor = _Visor(
            esquerda,
            ao_clicar=self._click_at,
            ao_clicar_direito=self._right_click,
            ao_desenhar=self._recognise_drawn,
        )
        esq.addWidget(self.visor, 1)
        corpo.addWidget(esquerda)

        # The card, its buttons and the table live inside a scroll area (OCR_UI passo 16):
        # stacked, they asked 496 px of minimum height, which put the whole window at 827 px
        # and made it refuse a 1366x768 screen -- the declared floor of the product. Inside a
        # scroll area the minimum is two lines; the form scrolls when the window is short and
        # fills the pane when it is not (`setWidgetResizable`).
        rolagem = QScrollArea(corpo)
        rolagem.setWidgetResizable(True)
        rolagem.setFrameShape(QFrame.Shape.NoFrame)
        # The frame is not a control: Tab visits the fields inside it. Without this the
        # `teclado` gate counts one focusable widget with neither name nor role.
        rolagem.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        direita = QWidget(rolagem)
        rolagem.setWidget(direita)
        dir_ = QVBoxLayout(direita)
        dir_.setContentsMargins(4, 0, 0, 0)
        # The card is shared with the text-review window (passo 14); the
        # names below are the ones the rest of this file has always used.
        self.cartao = CartaoDaLinha(direita, vazio=SEM_LINHA)
        self.crop_label = self.cartao.recorte
        self.context_label = self.cartao.contexto
        self.reading = self.cartao.leitura
        self.alternatives = self.cartao.alternativas
        self.reason_label = self.cartao.motivo
        self.truth = self.cartao.verdade
        self.cartao.aceitar.connect(self._on_enter)
        self.cartao.gravar.connect(lambda: self.decide(LineStatus.EDITED))
        self.cartao.rejeitar.connect(lambda: self.decide(LineStatus.REJECTED))
        self.cartao.andar.connect(self.step)
        self.cartao.alternativa_pedida.connect(lambda i: self._use_alternative(index=i))
        dir_.addWidget(self.cartao)
        botoes = QHBoxLayout()
        decidem: list[QPushButton] = []
        for texto, acao in (
            ("Aceitar leitura", lambda: self.decide(LineStatus.ACCEPTED)),
            ("Gravar edição", lambda: self.decide(LineStatus.EDITED)),
            ("Rejeitar (imagem)", lambda: self.decide(LineStatus.REJECTED)),
            ("Desfazer decisão", self._undo_line),
        ):
            b = QPushButton(texto, direita)
            b.clicked.connect(lambda _c=False, a=acao: a())
            botoes.addWidget(b)
            decidem.append(b)
        botoes.addStretch(1)
        paginador = []
        for texto, delta in (("Anterior", -1), ("Próxima", 1)):
            b = QPushButton(texto, direita)
            b.clicked.connect(lambda _c=False, d=delta: self.step(d))
            botoes.addWidget(b)
            paginador.append(b)
        pele.vestir_paginador(*paginador)   # o desenho do tronco ao lado da palavra (C9)
        # O segundo clique de um duplo clique num botão que decide e anda não decide a linha
        # seguinte, que ninguém viu (crítico da fase 5, ciclo 9: 2 linhas em 8 de 12).
        self._um_clique_por_vez = um_clique_por_vez(self, *decidem, *paginador)
        # E o botão apertado fica sob o ponteiro até o mouse sossegar: a linha que ele decide ou
        # mostra muda a altura do cartão acima desta fileira, e o segundo clique de um duplo clique
        # caía fora dele -- no fundo, no cabeçalho ou na barra da tabela (construtor, ciclo 10 da
        # fase 5, com a sonda `proxima_c9.py` do crítico: 3 em 12 nas três peles).
        for da_fileira in (*decidem, *paginador):
            da_fileira.pressed.connect(lambda b=da_fileira: self._ancorar_o_botao(b))
        dir_.addLayout(botoes)
        # PgUp, PgDn, Home e End andam pelas linhas com o foco na tabela, e não viram a página do
        # livro (`TabelaDeLinhas`; crítico da fase 5, ciclo 6: o PgDn esvaziava a tabela)
        self.table = TabelaDeLinhas(0, 5, direita)
        self.table.setHorizontalHeaderLabels(["#", "reg.", "estado", "conf.", "texto"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAccessibleName("Linhas da página")
        # As setas andam pelas linhas e o Enter leva ao campo da verdade; o Tab sai da tabela.
        # Com a navegação do Tab ligada (o padrão do Qt), o Tab andava de célula em célula, e cada
        # troca de linha mandava o foco à verdade: com uma página reconhecida, a tecla não saía do
        # laço, e de volta o Shift+Tab nunca chegava às figurinas nem às ações (crítico da fase 5,
        # ciclo 5: 23 de 37 controles).
        self.table.setTabKeyNavigation(False)
        self.table.itemSelectionChanged.connect(self._on_table_select)
        self.table.activated.connect(lambda _indice: self.truth.setFocus())
        dir_.addWidget(self.table, 1)
        corpo.addWidget(rolagem)
        corpo.setStretchFactor(0, 3)
        corpo.setStretchFactor(1, 2)
        corpo.setSizes([560, 440])
        # The control that takes the focus inside the scroll area is scrolled into view, also
        # when the focus comes from outside it (OCR_UI ciclo 2, fase 5, crítico do ciclo 4: the
        # `teclado` gate with the real key put the focus on «Leitura do motor» with 0 px on screen
        # at 1280x641 -- the scroll area only follows the focus that moves inside it).
        self._segue_o_foco = RolagemSegueOFoco(rolagem)
        self._rolagem_do_cartao = rolagem

        # C18: a linha de estado pedia 2.868 px de largura mínima (o texto inteiro).
        self.status = RotuloQueEncolhe("", self)
        self.status.setStyleSheet(f"padding:3px 6px; border-top:1px solid {pele.cor('moldura')};")
        raiz.addWidget(self.status)

    def _atalhos(self) -> None:
        """Só o que não colide com a janela do tronco (passo C8): ``Escape`` para o desenho e
        ``D`` no visor. ``Ctrl+S``, ``F5``, ``PgUp``/``PgDn`` eram ambíguos com os globais da
        janela e não disparavam com a aba à frente; hoje são comandos do catálogo
        (:data:`caissa.ui.views.declarados.COMANDOS_DA_ROTULAGEM`), e a janela roteia o
        ``Ctrl+S``/``Ctrl+R``/``PgUp``/``PgDn`` globais para esta aba quando ela está à frente."""
        contexto = Qt.ShortcutContext.WidgetWithChildrenShortcut
        escape = QShortcut(QKeySequence("Escape"), self)
        escape.setContext(contexto)
        escape.activated.connect(self._stop_drawing)
        desenhar = QShortcut(QKeySequence("D"), self.visor)
        desenhar.setContext(contexto)
        desenhar.activated.connect(self.toggle_drawing)

    def pagina_anterior(self) -> None:
        """A página anterior desta aba -- o ``PgUp`` global, quando ela está à frente (C8)."""
        self.go_page(self.page_index - 1)

    def proxima_pagina(self) -> None:
        self.go_page(self.page_index + 1)

    # -- service ------------------------------------------------------------ #

    def _service(self) -> Any:
        if self.service is None:
            self.service = self._build_service(with_book=True)
        return self.service

    def _build_service(self, *, with_book: bool, anchor: bool = True) -> Any:
        """The product's service for the open book.

        ``anchor=False`` keeps the book's model a candidate (the §4c path)
        so «Medir no livro…» can show both sides.
        """
        from caissa.ingest.pdf.ocr_service import OcrService, OcrServiceConfig

        config = OcrServiceConfig()
        if with_book and self.book is not None:
            config.figurine_tessdata = self.book.tessdata_dir
            config.book_model_anchors = anchor
        else:
            config.figurine_candidates = with_book
        return OcrService(lang=self.lang_box.currentText(), config=config)

    def _refresh_book(self) -> None:
        self.book = None
        if self.document is not None:
            try:
                self.book = BookRegistry.default().for_pdf(self.project.pdf_for(self.document))
            except Exception as exc:  # noqa: BLE001 - a broken registry is a status line
                self._set_status(f"registro de modelos por livro ilegível: {exc}")
        self.service = None

    # -- documents ---------------------------------------------------------- #

    def add_pdf(self) -> None:
        caminho, _f = QFileDialog.getOpenFileName(self, "PDF digitalizado", "", "PDF (*.pdf)")
        if not caminho:
            return
        self.abrir(Path(caminho), gravar=True)

    def abrir(self, pdf: Path | str, *, gravar: bool = False, page_count: int | None = None) -> str:  # noqa: ARG002 - the window's count; this bench reads its own
        """Open ``pdf`` in the bench: add it to the project (if new) and select it.

        OCR_UI ciclo 2, passo C7: the window opens one book and every tab follows
        it; this is what the trunk calls from ``_abriu_livro``. The project is
        **not** written unless ``gravar`` is set (the *Abrir PDF…* button does):
        merely looking at a book must not enrol it in ``labeling/`` -- the first
        label decided on it saves the project, and the book with it.
        """
        caminho = Path(pdf)
        antes = set(self.project.documents)
        book = self.project.add_document(caminho)
        novo = book not in antes
        if gravar:
            self.project.save()
        if novo or self.doc_box.count() != len(self.project.documents):
            self.doc_box.clear()
            self.doc_box.addItems(sorted(self.project.documents))
        if not self.isVisible():
            # Selecting the document fingerprints the whole PDF (SHA-256) and
            # renders a page -- 150-200 ms on the window thread, measured by
            # ``caissa.ui.audit.bloqueio`` when the window's *abrir PDF* landed
            # here.  A hidden tab defers that until it is shown.
            self._abrir_pendente = book
            self.document = book
            self.doc_box.setCurrentText(book)
            return book
        self._abrir_pendente = None
        self._select_document(book)
        return book

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt name
        super().showEvent(event)
        pendente = getattr(self, "_abrir_pendente", None)
        if pendente is not None:
            self._abrir_pendente = None
            self._select_document(pendente)

    def _select_document(self, book: str) -> None:
        if book not in self.project.documents:
            return
        self.document = book
        self.doc_box.setCurrentText(book)
        try:
            total = page_count(self.project.pdf_for(book))
        except Exception as exc:  # noqa: BLE001 - a missing PDF is a message, not a crash
            QMessageBox.critical(
                self, "PDF", f"Não foi possível abrir {self.project.documents[book]}:\n{exc}"
            )
            self._fechar_o_livro()
            self._set_status(f"Não foi possível abrir «{book}».")
            return
        self.page_spin.setRange(0, max(0, total - 1))
        self.page_total.setText(f"/ {total - 1}")
        remembered = self.project.languages.get(book)
        if remembered:
            self.lang_box.setCurrentText(remembered)
        self._refresh_book()
        labelled = self.project.pages_of(book)
        self.go_page(labelled[0].page_index if labelled else 0)

    def _fechar_o_livro(self) -> None:
        """Nenhum livro aberto: virar a página ou reconhecer não vai a um PDF que não abre."""
        self._flush_timer()
        self.document = None
        self.page = None
        self.current = None
        self.selected_region = None
        self.book = None
        self.service = None
        self.page_spin.setRange(0, 0)
        self.page_total.setText("/ 0")
        self.visor.mostrar_pagina(None, PAGE_DPI)
        self._fill_table()
        self._show_line(None)

    def go_page(self, index: int) -> None:
        if self.document is None:
            return
        total = page_count(self.project.pdf_for(self.document))
        index = max(0, min(total - 1, index))
        self._flush_timer()
        self.page_index = index
        self.page_spin.setValue(index)
        self.page = self.project.page(self.document, index)
        self.current = None
        self.selected_region = None
        self._render_page()
        self._fill_table()
        if self.page and self.page.regions:
            self._select_first_pending()
        else:
            self._show_line(None)
        self._refresh_status()

    # -- recognition -------------------------------------------------------- #

    def recognise_page(self) -> None:
        if self.document is None:
            QMessageBox.information(self, TITULO, "Adicione um PDF primeiro.")
            return
        decided = self.page is not None and any(line.done for _, line in self.page.lines())
        if (
            decided
            and QMessageBox.question(
                self,
                "Reconhecer de novo",
                "Esta página já tem decisões. Reconhecer de novo descarta todas. Continuar?",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        pdf, book, index = self.project.pdf_for(self.document), self.document, self.page_index
        dpi, lang = int(self.dpi_spin.value()), self.lang_box.currentText()
        if self.project.languages.get(book) != lang:
            self.project.set_language(book, lang)
        self._set_status(f"Reconhecendo página {index} a {dpi} DPI ({lang})…")
        service = self._service()
        trabalho = review_work(self.project.page(book, index))

        def done(kind: str, payload: Any) -> None:
            if kind == "error":
                QMessageBox.critical(self, "OCR", str(payload))
                self._refresh_status()
                return
            page: PageLabels = payload
            if review_work(self.project.page(book, index)) != trabalho and (
                QMessageBox.question(
                    self,
                    "Reconhecer de novo",
                    f"A página {index} recebeu alterações enquanto era reconhecida. "
                    "Substituir pela leitura nova descarta todas. Substituir?",
                )
                != QMessageBox.StandardButton.Yes
            ):
                self._set_status(f"Leitura nova descartada; a página {index} ficou como estava.")
                return
            self.project.put_page(page)
            self.project.save()
            if self.page_index == page.page_index and self.document == page.document:
                self.page = page
                self._render_page()
                self._fill_table()
                self._select_first_pending()
            self._refresh_status()

        if not self.fila.run(
            lambda: label_page(service, pdf, book, index, dpi=dpi, lang=lang), done
        ):
            self._set_status("Aguarde: há uma tarefa em andamento.")

    def toggle_drawing(self) -> None:
        if self.page is None:
            self._ensure_page()
        ligado = not self.visor.desenhando
        self.visor.modo_desenho(ligado)
        self.draw_button.setText("Desenhando… (Esc)" if ligado else "Desenhar região (D)")

    def _stop_drawing(self) -> None:
        if self.visor.desenhando:
            self.toggle_drawing()

    def _ensure_page(self) -> PageLabels | None:
        if self.page is not None or self.document is None:
            return self.page
        pdf = self.project.pdf_for(self.document)
        width, height = page_size(pdf, self.page_index)
        self.page = PageLabels(
            document=self.document,
            pdf_path=str(pdf),
            page_index=self.page_index,
            width_pt=width,
            height_pt=height,
            dpi=float(self.dpi_spin.value()),
            lang=self.lang_box.currentText(),
        )
        self.project.put_page(self.page)
        return self.page

    def _recognise_drawn(self, rect: tuple[float, float, float, float]) -> None:
        self.draw_button.setText("Desenhar região (D)")
        page = self._ensure_page()
        if page is None:
            return
        service = self._service()
        lang = self.lang_box.currentText()
        self._set_status("Reconhecendo a região desenhada…")

        def done(kind: str, payload: Any) -> None:
            if kind == "error":
                QMessageBox.critical(self, "OCR", str(payload))
                return
            region: RegionLabel = payload
            page.regions.append(region)
            self.project.save()
            if page is not self.page:
                self._set_status(
                    f"Região acrescentada à página {page.page_index} de «{page.document}»."
                )
                return
            self._draw_boxes()
            self._fill_table()
            if region.lines:
                self._select_line(region, region.lines[0])
            self._refresh_status()

        if not self.fila.run(lambda: recognise_rect(service, page, rect, lang=lang), done):
            self._set_status("Aguarde: há uma tarefa em andamento.")

    # -- page view ---------------------------------------------------------- #

    def _render_page(self) -> None:
        if self.document is None:
            self.visor.mostrar_pagina(None, PAGE_DPI)
            return
        rgb = render_rgb(self.project.pdf_for(self.document), self.page_index, PAGE_DPI)
        self.visor.mostrar_pagina(rgb, PAGE_DPI)
        self.zoom_label.setText(f"{self.visor.zoom * 100 / 1.6:.0f} %")
        self._draw_boxes()

    def _draw_boxes(self) -> None:
        self.visor.desenhar_caixas(
            self.page,
            selecionada=self.selected_region,
            atual=self.current[1] if self.current else None,
        )

    def zoom(self, factor: float) -> None:
        self.visor.zoom = max(0.4, min(6.0, self.visor.zoom * factor))
        self.visor.aplicar_zoom()
        self.zoom_label.setText(f"{self.visor.zoom * 100 / 1.6:.0f} %")

    def fit_width(self) -> None:
        self.visor.ajustar_largura()
        self.zoom_label.setText(f"{self.visor.zoom * 100 / 1.6:.0f} %")

    def _click_at(self, x: float, y: float) -> None:
        if self.page is None:
            return
        best: tuple[float, RegionLabel, LineLabel | None] | None = None
        for region in self.page.regions:
            for line in region.lines:
                bx0, by0, bx1, by1 = line.box
                if bx0 <= x <= bx1 and by0 <= y <= by1:
                    area = (bx1 - bx0) * (by1 - by0)
                    if best is None or area < best[0]:
                        best = (area, region, line)
            rx0, ry0, rx1, ry1 = region.rect
            if best is None and rx0 <= x <= rx1 and ry0 <= y <= ry1:
                best = ((rx1 - rx0) * (ry1 - ry0) + 1e9, region, None)
        if best is None:
            return
        _, region, line = best
        if line is not None:
            self._select_line(region, line)
        else:
            self.selected_region = region
            self._draw_boxes()

    def _right_click(self, x: float, y: float, onde: Any) -> None:
        if self.page is None:
            return
        region = next(
            (
                r
                for r in self.page.regions
                if r.rect[0] <= x <= r.rect[2] and r.rect[1] <= y <= r.rect[3]
            ),
            None,
        )
        if region is None:
            diagram = diagrama_em(self.page, x, y)
            if diagram is not None:
                self._menu_do_diagrama(diagram, onde)
            return
        self.selected_region = region
        self._draw_boxes()
        menu = QMenu(self)
        tipos = menu.addMenu(f"Tipo da região {region.index} ({region.kind})")
        for kind in kinds_for_menu():
            tipos.addAction(kind, lambda k=kind, r=region: self._set_kind(r, k))
        menu.addAction(
            "Aceitar linhas confiáveis desta região", lambda r=region: self.accept_confident(r)
        )
        menu.addAction(
            "Rejeitar todas as linhas (não é texto)", lambda r=region: self._reject_region(r)
        )
        menu.addAction(
            f"FEN inicial dos lances… ({region.start_fen or 'sem FEN'})",
            lambda r=region: self._set_start_fen(r),
        )
        menu.addSeparator()
        menu.addAction("Remover região", lambda r=region: self._remove_region(r))
        menu.exec(onde)

    def _menu_do_diagrama(self, diagram: DiagramLabel, onde: Any) -> None:
        menu = QMenu(self)
        titulo = menu.addAction(rotulo_do_diagrama(diagram, completo=True))
        titulo.setEnabled(False)
        copiar = menu.addAction(
            "Copiar a FEN", lambda d=diagram: QApplication.clipboard().setText(d.fen)
        )
        copiar.setEnabled(bool(diagram.fen))
        menu.exec(onde)

    def _set_kind(self, region: RegionLabel, kind: str) -> None:
        region.kind = kind
        self.project.save()
        self._draw_boxes()
        self._fill_table()

    def _set_start_fen(self, region: RegionLabel) -> None:
        fen, ok = QInputDialog.getText(
            self,
            "FEN inicial",
            "FEN da posição antes do primeiro lance desta região (vazio remove):",
            QLineEdit.EchoMode.Normal,
            region.start_fen,
        )
        if not ok:
            return
        fen = fen.strip()
        if fen:
            problem = fen_problem(fen)
            if problem:
                QMessageBox.critical(self, "FEN", problem)
                return
        region.start_fen = fen
        self.project.save()
        self._fill_table()

    def _remove_region(self, region: RegionLabel) -> None:
        if self.page is None:
            return
        if (
            any(line.done for line in region.lines)
            and QMessageBox.question(
                self, "Remover região", "A região tem decisões gravadas. Remover mesmo assim?"
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        self.page.regions.remove(region)
        if self.current and self.current[0] is region:
            self.current = None
        self.selected_region = None
        self.project.save()
        self._draw_boxes()
        self._fill_table()
        self._select_first_pending()

    def _reject_region(self, region: RegionLabel) -> None:
        if self.page is None:
            return
        for line in region.lines:
            self.project.decide(self.page, line, LineStatus.REJECTED, note="região rejeitada")
        self.project.save()
        self._after_decision()

    # -- lines -------------------------------------------------------------- #

    def _visible_lines(self) -> list[tuple[RegionLabel, LineLabel]]:
        if self.page is None:
            return []
        threshold = self.project.doubt_threshold
        pairs = list(self.page.lines())
        if self.only_doubtful.isChecked():
            pairs = [(r, line) for r, line in pairs if not line.done and line.doubtful(threshold)]
        return pairs

    def _fill_table(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        threshold = self.project.doubt_threshold
        selecionar = -1
        for row, (region, line) in enumerate(self._visible_lines()):
            self.table.insertRow(row)
            text = line.text if line.done else line.hypothesis
            valores = (
                str(line.index),
                str(region.index),
                status_pt(line.status),
                f"{line.confidence:.2f}",
                text.replace("\n", " "),
            )
            for col, valor in enumerate(valores):
                item = QTableWidgetItem(valor)
                item.setForeground(QBrush(QColor(STATUS_COLOR[line.status])))
                if not line.done and line.doubtful(threshold):
                    fonte = item.font()
                    fonte.setBold(True)
                    item.setFont(fonte)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, (region.index, line.index))
                self.table.setItem(row, col, item)
            if self.current is not None and line is self.current[1]:
                selecionar = row
        self.table.resizeColumnsToContents()
        if selecionar >= 0:
            self.table.selectRow(selecionar)
            self.table.scrollToItem(self.table.item(selecionar, 0))
        self.table.blockSignals(False)

    def _on_table_select(self) -> None:
        linhas = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not linhas or self.page is None:
            return
        item = self.table.item(linhas[0].row(), 0)
        if item is None:
            return
        region_index, line_index = item.data(Qt.ItemDataRole.UserRole)
        region = next((r for r in self.page.regions if r.index == region_index), None)
        if region is None:
            return
        line = next((c for c in region.lines if c.index == line_index), None)
        if line is not None and (self.current is None or line is not self.current[1]):
            if no_meio_do_clique():
                # O cartão acima da tabela muda de altura com a linha (o motivo quebra em uma ou
                # duas linhas): sem a âncora, a tabela deslizava sob o ponteiro parado, e o segundo
                # clique do duplo clique caía na linha vizinha (ciclo 9 da fase 5).
                ancorar(self._rolagem_do_cartao, self.table)
            self._select_line(region, line, from_table=True, focar=not pelas_setas(self.table))

    def _ancorar_o_botao(self, botao: QPushButton) -> None:
        """O botão que o mouse aperta fica no mesmo lugar da vista até o mouse sossegar (`ancorar`).

        O `pressed` vem antes da ação, que vem no soltar: a âncora guarda onde o botão estava antes
        de o cartão mudar de altura. O Espaço também emite o `pressed`, mas sem um botão do mouse
        apertado não há ponteiro a respeitar.
        """
        if no_meio_do_clique():
            ancorar(self._rolagem_do_cartao, botao)

    def _select_first_pending(self) -> None:
        pairs = self._visible_lines()
        pending = next(((r, line) for r, line in pairs if not line.done), None) or (
            pairs[0] if pairs else None
        )
        if pending:
            self._select_line(*pending)
        else:
            self._show_line(None)

    def _select_line(
        self, region: RegionLabel, line: LineLabel, *, from_table: bool = False, focar: bool = True
    ) -> None:
        self._flush_timer()
        self.current = (region, line)
        self.selected_region = region
        self.opened_at = time.perf_counter()
        self._draw_boxes()
        self._show_line(line, focar=focar)
        self.visor.centralizar(line.box)
        if not from_table:
            self._fill_table()

    def _show_line(self, line: LineLabel | None, *, focar: bool = True) -> None:
        if line is None or self.page is None:
            self.cartao.limpar()
            return
        region = self.current[0] if self.current else None
        pad = 3.0
        x0, y0, x1, y1 = line.box
        self.cartao.mostrar_recorte(
            render_rgb(
                self.page.pdf_path,
                self.page.page_index,
                300,
                clip=(x0 - pad, y0 - pad, x1 + pad, y1 + pad),
            )
        )
        threshold = self.project.doubt_threshold
        self.cartao.mostrar_leitura(
            [(w.text, w.confidence) for w in line.words], threshold, fallback=line.hypothesis
        )
        self.cartao.mostrar_alternativas(line.alternatives)
        partition = self.page.region_partition(region).value if region else ""
        if partition == "blind":
            partition = "blind (cega: não treina)"
        weak = line.low_confidence_words(threshold)
        parts = [
            f"linha {line.index} · região {region.index} ({region.kind})" if region else "",
            f"conf. {line.confidence:.2f}",
            f"partição {partition}",
        ]
        if line.done:
            parts.append(
                f"{status_pt(line.status)} por {line.reviewer or '?'} em {line.seconds:.0f}s"
            )
        self.context_label.setText(" · ".join(p for p in parts if p))
        reasons = []
        if weak:
            reasons.append("palavras fracas: " + ", ".join(weak[:WEAK_WORDS_SHOWN]))
        if region and region.reasons:
            reasons.append("; ".join(region.reasons[:2]))
        if line.alternatives:
            reasons.append(
                f"{len(line.alternatives)} leitura(s) alternativa(s) — Alt+1/Alt+2 copia"
            )
        self.reason_label.setText(" · ".join(reasons))
        self.cartao.mostrar_verdade(line.text if line.done else line.hypothesis, focar=focar)

    def _use_alternative(self, *, index: int | None = None) -> None:
        if index is None:
            index = max(0, self.alternatives.currentRow())
        texto = self.cartao.alternativa(index)
        if self.current and texto is not None:
            self.truth.setPlainText(texto)

    def insert_figurine(self, glyph: str) -> None:
        self.cartao.inserir_figurina(glyph)

    def letters_to_figurines(self) -> None:
        self.cartao.letras_para_figurinas()

    def _on_enter(self) -> None:
        typed = self.truth.toPlainText().strip()
        if self.current and typed and typed != self.current[1].hypothesis.strip():
            self.decide(LineStatus.EDITED)
        else:
            self.decide(LineStatus.ACCEPTED)

    def decide(self, status: LineStatus) -> None:
        if self.current is None or self.page is None:
            return
        _, line = self.current
        typed = self.truth.toPlainText().strip()
        seconds = time.perf_counter() - self.opened_at if self.opened_at else 0.0
        self.opened_at = 0.0
        if status is LineStatus.EDITED and not typed:
            status = LineStatus.REJECTED
        if status is LineStatus.EDITED and typed == line.hypothesis.strip():
            status = LineStatus.ACCEPTED
        self.project.decide(
            self.page,
            line,
            status,
            text=typed if status is LineStatus.EDITED else None,
            seconds=seconds,
        )
        self._after_decision(advance=True)

    def _undo_line(self) -> None:
        if self.current and self.page:
            self.project.reset(self.page, self.current[1])
            self._after_decision()

    def _after_decision(self, *, advance: bool = False) -> None:
        self.project.save()
        self._fill_table()
        self._draw_boxes()
        self._refresh_status()
        if advance:
            self.step(1, pending_only=True)
        elif self.current:
            self._show_line(self.current[1])

    def step(self, delta: int, *, pending_only: bool = False) -> None:
        pairs = self._visible_lines()
        if not pairs:
            return
        if self.current is None:
            self._select_line(*pairs[0])
            return
        position = next((i for i, (_r, line) in enumerate(pairs) if line is self.current[1]), -1)
        if pending_only:
            after = pairs[position + 1 :] + pairs[: position + 1]
            target = next(((r, line) for r, line in after if not line.done), None)
            if target is None:
                self._flush_timer()
                self._show_line(self.current[1])
                self._set_status("Página concluída: todas as linhas decididas.")
                return
        else:
            target = pairs[(position + delta) % len(pairs)]
        self._select_line(*target)

    def accept_confident(self, region: RegionLabel | None = None) -> None:
        if self.page is None:
            return
        threshold = self.project.doubt_threshold
        count = 0
        for reg in [region] if region else self.page.regions:
            for line in reg.lines:
                if not line.done and not line.doubtful(threshold):
                    self.project.decide(
                        self.page, line, LineStatus.ACCEPTED, note="aceita em lote (confiante)"
                    )
                    count += 1
        self._after_decision()
        self._set_status(f"{count} linha(s) confiantes aceitas; as duvidosas continuam pendentes.")

    def _flush_timer(self) -> None:
        if self.opened_at and self.page is not None:
            self.page.seconds += time.perf_counter() - self.opened_at
        self.opened_at = 0.0

    # -- status ------------------------------------------------------------- #

    def _set_status(self, text: str) -> None:
        self.status.setText(text)

    def _book_status(self) -> str:
        if self.book is None:
            return ""
        return f" · modelo do livro: {', '.join(self.book.models)} ({self.book.trained_at[:10]})"

    def _refresh_status(self) -> None:
        if self.page is None:
            self._set_status(
                "Sem reconhecimento nesta página. F5 reconhece; D desenha uma região."
                + self._book_status()
            )
            return
        counts = self.page.counts()
        threshold = self.project.doubt_threshold
        doubtful = sum(
            1 for _, line in self.page.lines() if not line.done and line.doubtful(threshold)
        )
        blind = (
            f" · {self.page.blind_regions} região(ões) na partição cega: entram no manifesto, "
            f"ficam fora do treino e da calibração"
            if self.page.blind_regions
            else ""
        )
        minutes, seconds = divmod(int(self.page.seconds), 60)
        boards = self.page.diagrams
        diagramas = (
            f" · {len(boards)} diagrama(s), {sum(1 for d in boards if d.fen)} lido(s)"
            if boards
            else ""
        )
        self._set_status(
            f"{counts['total']} linhas · {counts['pending']} pendentes ({doubtful} duvidosas) · "
            f"{counts['accepted']} aceitas · {counts['edited']} editadas · "
            f"{counts['rejected']} rejeitadas{diagramas} · "
            f"tempo na página {minutes:02d}:{seconds:02d}{blind}"
            + self._book_status()
        )

    # -- exports ------------------------------------------------------------ #

    def export_book(self, formato: str) -> bool:
        """*Livro para EPUB…* / *Livro para DOCX…*: o diálogo, depois a thread.

        O progresso e o fim vão para a linha de status; só a falha abre caixa.
        """
        if self.document is None:
            self._set_status("Abra um PDF antes de exportar o livro.")
            return False
        pdf = self.project.pdf_for(self.document)
        try:
            total = page_count(pdf)
        except Exception as exc:  # noqa: BLE001 - a missing PDF is a message, not a crash
            QMessageBox.critical(
                self, "Exportar livro", f"Não foi possível abrir {pdf}:\n{exc}"
            )
            return False
        folhas = self.folhas_para
        return self.exportador_de_livro.comecar(
            pdf, total, formato=formato, pagina_atual=self.page_index,
            folhas_para=None if folhas is None else partial(folhas, Path(pdf)),
        )

    def save(self) -> None:
        self._flush_timer()
        self.project.save()
        self._set_status(f"Projeto salvo em {self.project.root}")

    def export_ground_truth(self) -> None:
        self.save()
        out = self.project.root / "ground_truth"
        self._set_status("Gerando a verdade por linha…")

        def done(kind: str, payload: Any) -> None:
            if kind == "error":
                QMessageBox.critical(self, "Exportar", str(payload))
                return
            QMessageBox.information(
                self,
                "Verdade para treino",
                f"{payload.written} linhas escritas em {out}"
                f"\npor partição: {payload.by_partition}"
                f"\nretidas (regiões cegas): {payload.withheld_blind}"
                f" · minúsculas: {payload.skipped_tiny}",
            )
            self._refresh_status()

        if not self.fila.run(lambda: write_ground_truth(self.project, out), done):
            self._set_status("Aguarde: há uma tarefa em andamento.")

    def export_manifest(self) -> None:
        self.save()
        items = manifest_items(self.project)
        if not items:
            QMessageBox.information(
                self,
                "Manifesto",
                "Nenhuma região completa (todas as linhas decididas e ao menos uma mantida).",
            )
            return
        sugestao = (
            models_root().parents[1] / "benchmarks" / "corpus" / "golden" / "manifest.private.json"
        )
        caminho, _f = QFileDialog.getSaveFileName(
            self,
            "Manifesto dourado",
            str(sugestao),
            "JSON (*.json)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not caminho:
            return
        try:
            added, replaced = merge_into_manifest(caminho, items)
        except Exception as exc:  # noqa: BLE001 - shown to the reviewer
            QMessageBox.critical(self, "Manifesto", str(exc))
            return
        QMessageBox.information(
            self, "Manifesto", f"{added} itens novos, {replaced} substituídos em {caminho}"
        )

    def export_corrections(self) -> None:
        self.save()
        rows = corrections(self.project)
        pairs = calibration_pairs(self.project)
        write_text_atomically(
            self.project.root / "corrections.json", json.dumps(rows, ensure_ascii=False, indent=1)
        )
        write_text_atomically(
            self.project.root / "calibration_pairs.json",
            json.dumps(pairs, ensure_ascii=False, indent=1),
        )
        QMessageBox.information(
            self,
            "Correções",
            f"{len(rows)} correções e {len(pairs)} linhas de pares gravadas em "
            f"{self.project.root}\n"
            f"(retidas por região cega: {withheld_lines(self.project)})",
        )

    def apply_language(self) -> None:
        if self.document is None:
            return
        lang = self.lang_box.currentText().strip()
        changed = self.project.set_language(self.document, lang)
        self.project.save()
        QMessageBox.information(
            self,
            "Idioma",
            f"{self.document}: idioma {lang}; {changed} página(s) rotulada(s) re-marcadas "
            f"(faceta prose_lang = {lang.split('+')[0]}). Refaça «Fundir no manifesto» para o "
            "corpus refletir.",
        )
        self._refresh_status()

    def show_summary(self) -> None:
        summary = self.project.summary()
        lines = summary.pop("lines")
        text = "\n".join(f"{k}: {v}" for k, v in summary.items())
        text += "\nlinhas: " + ", ".join(f"{k} {v}" for k, v in lines.items())
        QMessageBox.information(self, "Resumo do projeto", text)

    # -- training and measuring --------------------------------------------- #

    def open_training(self) -> None:
        self.save()
        dialogo = DialogoDeTreino(
            self, self.project, document=self.document, on_trained=self._trained
        )
        dialogo.show()

    def _trained(self, book: BookModel | None) -> None:
        self._refresh_book()
        self._refresh_status()
        if book is not None:
            QMessageBox.information(
                self,
                "Modelo do livro",
                f"{', '.join(book.models)} registrado para\n{book.pdf_path}\n\n"
                "A importação deste PDF e o F5 desta aba passam a usá-lo como segunda opinião "
                "nas regiões de lances. «Medir no livro…» diz quanto mudou.",
            )

    def next_valuable(self) -> None:
        """«Próxima que vale»: the queue by value of the open book.

        First click scores a spaced sample of the unlabelled pages with the
        production service (in a thread, cancellable by clicking again);
        every click after that reopens the list, minus the pages labelled
        since, until «Recalcular».
        """
        if self.document is None:
            QMessageBox.information(self, TITULO, "Adicione um PDF primeiro.")
            return
        if self._ranking_cancel is not None:
            self._ranking_cancel.set()
            self._set_status("Cancelando a pontuação… termina na página atual.")
            return
        cached = self.ranking is not None and self.ranking.document == self.document
        if cached and self._show_ranking():
            return
        self._score_pages()

    def _score_pages(self) -> None:
        if self.document is None:
            return
        project, document = self.project, self.document
        dpi, lang = int(self.dpi_spin.value()), self.lang_box.currentText()
        service = self._service()
        cancel = threading.Event()
        self._ranking_cancel = cancel
        self.queue_button.setText("Cancelar fila")
        self._set_status("Pontuando uma amostra do livro…")

        def work() -> Ranking:
            return rank_pages(
                service,
                project,
                document,
                dpi=dpi,
                lang=lang,
                manifest=default_manifest_path(),
                cancel=cancel,
                progress=self.fila.report,
            )

        def done(kind: str, payload: Any) -> None:
            self._ranking_cancel = None
            self.queue_button.setText("Próxima que vale")
            if kind == "error":
                QMessageBox.critical(self, "Próxima que vale", str(payload))
                self._refresh_status()
                return
            self.ranking = payload
            if not self._show_ranking():
                self._set_status(self.ranking.describe_pt())

        if not self.fila.run(work, done, progress=self._set_status):
            self._ranking_cancel = None
            self.queue_button.setText("Próxima que vale")
            self._set_status("Aguarde: há uma tarefa em andamento.")

    def _unlabelled_ranking(self) -> list[PageValue]:
        if self.ranking is None or self.document is None:
            return []
        return [
            v for v in self.ranking.values if self.project.page(self.document, v.page_index) is None
        ]

    def _show_ranking(self) -> bool:
        """Open the list of the ranking; ``False`` when nothing is left in it."""
        values = self._unlabelled_ranking()
        if not values or self.ranking is None:
            return False
        dialogo = DialogoDaFila(self, self.ranking, values)
        dialogo.show()
        return True

    def open_measure(self) -> None:
        if self.document is None:
            QMessageBox.information(self, "Medir no livro", "Adicione um PDF primeiro.")
            return
        self.save()
        self._refresh_book()
        if self.book is None:
            QMessageBox.information(
                self,
                "Medir no livro",
                "Este livro ainda não tem modelo registrado: treine primeiro (Treinar…, com "
                "«modelo deste livro» marcado).",
            )
            return
        dialogo = DialogoDeMedida(
            self,
            self.project,
            self.document,
            services={
                "sem modelo": self._build_service(with_book=False),
                "modelo candidato": self._build_service(with_book=True, anchor=False),
                "modelo na âncora": self._build_service(with_book=True),
            },
        )
        dialogo.show()


# --------------------------------------------------------------------------- #
# Dialogs
# --------------------------------------------------------------------------- #


class DialogoDaFila(QDialog):
    """The queue by value: the sampled pages, best first, with why."""

    def __init__(
        self, painel: PainelDeRotulagem, ranking: Ranking, values: list[PageValue]
    ) -> None:
        super().__init__(painel)
        self.painel = painel
        self.values = values
        self.documento = ranking.document
        self.setWindowTitle("Próxima que vale")
        raiz = QVBoxLayout(self)
        raiz.addWidget(QLabel(ranking.heading_pt(), self))
        self.lista = QListWidget(self)
        self.lista.setAccessibleName("Páginas por valor de rótulo")
        for value in values:
            self.lista.addItem(value.describe_pt())
        self.lista.setCurrentRow(0)
        self.lista.itemDoubleClicked.connect(lambda _i: self.abrir())
        raiz.addWidget(self.lista, 1)
        botoes = QHBoxLayout()
        raiz.addLayout(botoes)
        abrir = QPushButton("Abrir página", self)
        abrir.setDefault(True)
        abrir.clicked.connect(lambda _c=False: self.abrir())
        botoes.addWidget(abrir)
        recalcular = QPushButton("Recalcular", self)
        recalcular.setToolTip("Pontua a amostra de novo com o DPI e o idioma atuais")
        recalcular.clicked.connect(lambda _c=False: self.recalcular())
        botoes.addWidget(recalcular)
        botoes.addStretch(1)
        fechar = QPushButton("Fechar", self)
        fechar.clicked.connect(self.close)
        botoes.addWidget(fechar)
        self.resize(640, 320)

    def selecionada(self) -> PageValue | None:
        row = self.lista.currentRow()
        return self.values[row] if 0 <= row < len(self.values) else None

    def abrir(self) -> None:
        value = self.selecionada()
        if value is None:
            return
        if self.painel.document != self.documento:
            self.painel._set_status(f"A fila era de «{self.documento}»; o livro aberto mudou.")
            self.close()
            return
        self.painel.go_page(value.page_index)
        self.painel._set_status(f"Fila: {value.describe_pt()}")
        self.close()

    def recalcular(self) -> None:
        self.painel.ranking = None
        self.close()
        self.painel._score_pages()


def _preferencias_de_treino() -> Any:
    """`settings.training` do tronco, ou os padrões da suíte quando o tronco não está ao alcance.

    Devolve um objeto com `ocr_iterations`, `ocr_learning_rate` e `ocr_negatives`. O tronco
    é opcional para este módulo (a vista roda nos testes da suíte sem ele), e os números de
    fallback são os mesmos que `TrainingSettings` declara -- o diálogo abre igual nos dois casos.
    """
    try:
        from chess_diagram_ocr.settings import load_settings
    except ImportError:
        return SimpleNamespace(
            ocr_iterations=2000, ocr_learning_rate=0.001, ocr_negatives=RECOMMENDED_NEGATIVES
        )
    return load_settings().training


class DialogoDeTreino(QDialog):
    """*Treinar…* — o ajuste fino, por padrão para o livro aberto (ROTULAGEM.md §7a)."""

    def __init__(  # noqa: PLR0915 - one form, row by row
        self,
        parent: QWidget,
        project: LabelProject,
        *,
        document: str | None = None,
        on_trained: Callable[[BookModel | None], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.project = project
        self.document = document
        self.on_trained = on_trained
        self.setWindowTitle("Ajuste fino do Tesseract")
        self.resize(900, 680)
        self.tuner: TesseractFineTuner | None = None
        self.queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        raiz = QVBoxLayout(self)
        form = QGridLayout()
        raiz.addLayout(form)
        modelos = models_root()
        best = modelos.parent / "tessdata_best"
        book_lang = (project.languages.get(document or "") or "por").split("+")[0] or "por"
        self.gt_edit = QLineEdit(str(project.root / "ground_truth"), self)
        self.out_edit = QLineEdit(str(modelos), self)
        candidato = best / f"{book_lang}.traineddata"
        self.base_edit = QLineEdit(str(candidato) if candidato.is_file() else "", self)
        for n, (rotulo, edit, pasta) in enumerate(
            (
                ("Verdade (ground_truth/)", self.gt_edit, True),
                ("Pasta de saída (tessdata)", self.out_edit, True),
                ("Modelo base float (tessdata_best)", self.base_edit, False),
            )
        ):
            form.addWidget(QLabel(rotulo, self), n, 0)
            edit.setAccessibleName(rotulo)
            form.addWidget(edit, n, 1)
            b = QPushButton("…", self)
            b.setFixedWidth(28)
            b.clicked.connect(lambda _c=False, e=edit, p=pasta: self._pick(e, pasta=p))
            form.addWidget(b, n, 2)
        linha = QHBoxLayout()
        linha.addWidget(QLabel("Idioma base", self))
        self.base_lang = QComboBox(self)
        self.base_lang.setEditable(True)
        self.base_lang.addItems(BASE_LANGS)
        self.base_lang.setCurrentText(book_lang)
        linha.addWidget(self.base_lang)
        linha.addWidget(QLabel("nome do modelo", self))
        self.name_edit = QLineEdit("", self)
        self.name_edit.setAccessibleName("Nome do modelo")
        linha.addWidget(self.name_edit)
        linha.addWidget(QLabel("iterações", self))
        self.iterations = QSpinBox(self)
        self.iterations.setRange(100, 50000)
        self.iterations.setSingleStep(100)
        # Os padrões dos três controles vêm de `data/settings.json` do tronco (Ferramentas ▸
        # Configurações…): o que a pessoa fixa lá é o que este diálogo abre mostrando; mudar
        # aqui vale só para este treino.
        treino = _preferencias_de_treino()
        self.iterations.setValue(treino.ocr_iterations)
        self.iterations.setAccessibleName("Iterações")
        linha.addWidget(self.iterations)
        linha.addWidget(QLabel("taxa", self))
        self.rate = QLineEdit(f"{treino.ocr_learning_rate:g}", self)
        self.rate.setAccessibleName("Taxa de aprendizado")
        self.rate.setFixedWidth(70)
        linha.addWidget(self.rate)
        self.extend = QCheckBox("estender alfabeto (figurinas)", self)
        self.extend.setChecked(True)
        linha.addWidget(self.extend)
        linha.addStretch(1)
        form.addLayout(linha, 3, 0, 1, 3)
        # OCR_UI_ROADMAP passo 4: prose lines degraded under the control
        # textures, and the rare pieces' lines repeated (training/negatives.py).
        linha2 = QHBoxLayout()
        linha2.addWidget(QLabel("negativos (prosa degradada)", self))
        self.negatives = QSpinBox(self)
        self.negatives.setRange(0, 5000)
        self.negatives.setSingleStep(20)
        self.negatives.setValue(treino.ocr_negatives)
        self.negatives.setAccessibleName("Negativos")
        self.negatives.setToolTip(
            "Linhas de prosa do livro re-renderizadas sob foto, ruído, manchas e fax, "
            "com a mesma verdade — para o modelo não ver figurinas no ruído"
        )
        linha2.addWidget(self.negatives)
        linha2.addWidget(QLabel("peças raras até (× mediana)", self))
        self.oversample = QDoubleSpinBox(self)
        self.oversample.setRange(0.0, 5.0)
        self.oversample.setSingleStep(0.25)
        self.oversample.setDecimals(2)
        self.oversample.setValue(RECOMMENDED_OVERSAMPLE)
        self.oversample.setAccessibleName("Reamostragem das peças raras")
        self.oversample.setToolTip(
            "Repete as linhas de cada peça com menos linhas que a mediana até esta fração "
            "da mediana (1 = até a mediana; 0 = desligado)"
        )
        linha2.addWidget(self.oversample)
        linha2.addStretch(1)
        form.addLayout(linha2, 4, 0, 1, 3)
        self.for_book = QCheckBox(self._book_label(), self)
        self.for_book.setChecked(document is not None)
        self.for_book.setEnabled(document is not None)
        self.for_book.toggled.connect(lambda _v: self._apply_book_choice())
        form.addWidget(self.for_book, 5, 0, 1, 3)
        self._apply_book_choice()
        botoes = QHBoxLayout()
        raiz.addLayout(botoes)
        for texto, acao in (
            ("Baixar base (tessdata_best)…", self.download_base),
            ("Verificar (preflight)", self.run_preflight),
        ):
            b = QPushButton(texto, self)
            b.clicked.connect(lambda _c=False, a=acao: a())
            botoes.addWidget(b)
        self.train_button = QPushButton("Treinar", self)
        self.train_button.clicked.connect(lambda _c=False: self.run_training())
        botoes.addWidget(self.train_button)
        cancelar = QPushButton("Cancelar", self)
        cancelar.clicked.connect(lambda _c=False: self.cancel())
        botoes.addWidget(cancelar)
        botoes.addStretch(1)
        self.progress_label = QLabel("", self)
        botoes.addWidget(self.progress_label)
        self.progress = QProgressBar(self)
        self.progress.setFixedWidth(260)
        botoes.addWidget(self.progress)
        self.log = QPlainTextEdit(self)
        self.log.setReadOnly(True)
        self.log.setStyleSheet(f"background:{pele.cor('log_fundo')}; color:{pele.cor('log_texto')};")
        self.log.setFont(pele.fonte_monoespacada())
        self.log.setAccessibleName("Registro do treino")
        raiz.addWidget(self.log, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        self._hint()

    def _book_label(self) -> str:
        if self.document is None:
            return "modelo deste livro (abra um PDF primeiro)"
        return (
            f"modelo deste livro: só as linhas de «{self.document}», salvo em "
            f"{book_dir(models_root(), self.document)} e usado ao importar este PDF"
        )

    def _apply_book_choice(self) -> None:
        if self.for_book.isChecked() and self.document is not None:
            self.out_edit.setText(str(book_dir(models_root(), self.document)))
        elif self.out_edit.text() == str(book_dir(models_root(), self.document or "")):
            self.out_edit.setText(str(models_root()))

    def _hint(self) -> None:
        try:
            tools = find_training_tools()
            self._append(f"ferramentas: {tools.lstmtraining}\ntessdata: {tools.tessdata_dir}")
            self._append(
                "Atenção: o instalador do Windows traz modelos inteiros (tessdata_fast); "
                "o ajuste fino exige o modelo float de tessdata_best — indique-o em "
                "«Modelo base float»."
            )
        except TrainingToolsError as exc:
            self._append(f"ERRO: {exc}")
            self.train_button.setEnabled(False)

    def _pick(self, edit: QLineEdit, *, pasta: bool) -> None:
        if pasta:
            caminho = QFileDialog.getExistingDirectory(self, "Pasta", edit.text())
        else:
            caminho, _f = QFileDialog.getOpenFileName(
                self, "Modelo base", "", "traineddata (*.traineddata)"
            )
        if caminho:
            edit.setText(caminho)

    def _config(self) -> FineTuneConfig:
        for_book = self.for_book.isChecked() and self.document is not None
        return FineTuneConfig(
            base_lang=self.base_lang.currentText().strip() or "por",
            base_model=Path(self.base_edit.text()) if self.base_edit.text().strip() else None,
            model_name=self.name_edit.text().strip(),
            max_iterations=int(self.iterations.value()),
            learning_rate=decimal_number(self.rate.text(), 0.001),
            extend_charset=self.extend.isChecked(),
            documents=(self.document,) if for_book and self.document else (),
            negatives=int(self.negatives.value()),
            oversample_rare=float(self.oversample.value()),
        )

    def _config_ou_aviso(self) -> FineTuneConfig | None:
        try:
            return self._config()
        except ValueError:
            self._append(f"Taxa de aprendizado inválida: «{self.rate.text()}».")
            return None

    def _append(self, text: str) -> None:
        self.log.appendPlainText(text)

    def download_base(self) -> None:
        lang = self.base_lang.currentText().strip() or "por"
        best = models_root().parent / "tessdata_best"
        if (
            QMessageBox.question(
                self,
                "Baixar modelo base",
                f"Baixar tessdata_best/{lang}.traineddata (Apache-2.0, ~10–30 MB) de\n"
                f"github.com/tesseract-ocr/tessdata_best para {best}?",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def work() -> None:
            try:
                path = download_base_model(lang, best, log=lambda t: self.queue.put(("log", t)))
                self.queue.put(("base", str(path)))
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("log", f"ERRO no download: {exc}"))

        threading.Thread(target=work, daemon=True).start()

    def run_preflight(self) -> None:
        gt_dir = Path(self.gt_edit.text())
        if not (gt_dir / "index.jsonl").is_file():
            self._append(
                f"Sem {gt_dir / 'index.jsonl'}: exporte a verdade para treino primeiro "
                "(menu Exportar)."
            )
            return
        config = self._config_ou_aviso()
        if config is None:
            return

        def work() -> None:
            try:
                self.queue.put(
                    ("log", json.dumps(preflight(gt_dir, config), ensure_ascii=False, indent=1))
                )
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("log", f"ERRO: {exc}"))

        threading.Thread(target=work, daemon=True).start()

    def run_training(self) -> None:
        if self.tuner is not None:
            self._append("Já há um treino em andamento.")
            return
        gt_dir, out_dir = Path(self.gt_edit.text()), Path(self.out_edit.text())
        if not (gt_dir / "index.jsonl").is_file():
            self._append("Exporte a verdade para treino primeiro (menu Exportar).")
            return
        config = self._config_ou_aviso()
        if config is None:
            return
        self.train_button.setEnabled(False)
        self.progress.setRange(0, config.max_iterations)
        self.progress.setValue(0)

        def work() -> None:
            try:
                self.tuner = TesseractFineTuner(
                    gt_dir,
                    out_dir,
                    config,
                    log=lambda line: self.queue.put(("log", line)),
                    progress=lambda info: self.queue.put(("progress", info)),
                )
                self.queue.put(("done", self.tuner.run()))
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("done_error", exc))

        threading.Thread(target=work, daemon=True).start()

    def cancel(self) -> None:
        if self.tuner is not None:
            self.tuner.cancel()
            self._append(
                "Cancelado: a ferramenta em execução foi encerrada; o relatório registra a falha."
            )

    def _finish(self, report: Any) -> None:
        book: BookModel | None = None
        if report.status == "trained" and self.for_book.isChecked() and self.document is not None:
            try:
                registry = BookRegistry.default()
                book = register_training(
                    registry,
                    self.project.pdf_for(self.document),
                    self.document,
                    report,
                    base_lang=self.base_lang.currentText().strip(),
                )
                self._append(
                    f"registrado em {registry.path}: ao importar {book.pdf_path} o caissa "
                    f"usa {', '.join(book.models)}."
                )
            except Exception as exc:  # noqa: BLE001 - the model exists; only the binding failed
                self._append(f"ERRO ao registrar o modelo do livro: {exc}")
        if self.on_trained is not None:
            self.on_trained(book)

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self._append(str(payload))
                elif kind == "base":
                    self.base_edit.setText(str(payload))
                elif kind == "progress":
                    if "iteration" in payload:
                        self.progress.setValue(int(payload["iteration"]))
                        self.progress_label.setText(
                            f"iteração {payload['iteration']} · erro de treino "
                            f"{payload['char_train']:.2f} %"
                        )
                    elif "lstmf" in payload:
                        self.progress_label.setText(
                            f"lstmf {payload['lstmf']}/{payload['lstmf_total']}"
                        )
                elif kind == "done":
                    self.tuner = None
                    self.train_button.setEnabled(True)
                    self._append(payload.markdown())
                    self._finish(payload)
                elif kind == "done_error":
                    self.tuner = None
                    self.train_button.setEnabled(True)
                    self._append(f"ERRO: {payload}")
        except queue.Empty:
            pass


class DialogoDeMedida(QDialog):
    """*Medir no livro…* — as páginas rotuladas relidas sem e com o modelo (ROTULAGEM.md §7c)."""

    def __init__(
        self, parent: QWidget, project: LabelProject, document: str, *, services: dict[str, Any]
    ) -> None:
        super().__init__(parent)
        self.project = project
        self.document = document
        self.services = services
        self.cancelled = False
        self.queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.setWindowTitle(f"Medir no livro — {document}")
        self.resize(860, 560)
        raiz = QVBoxLayout(self)
        barra = QHBoxLayout()
        raiz.addLayout(barra)
        pages = [p.page_index for p in project.pages_of(document) if p.regions]
        barra.addWidget(
            QLabel(
                f"{len(pages)} página(s) rotulada(s) serão lidas de novo, sem e "
                "com o modelo, e comparadas com a verdade.",
                self,
            )
        )
        barra.addStretch(1)
        cancelar = QPushButton("Cancelar", self)
        cancelar.clicked.connect(lambda _c=False: self.cancel())
        barra.addWidget(cancelar)
        self.run_button = QPushButton("Medir", self)
        self.run_button.clicked.connect(lambda _c=False: self.run())
        barra.addWidget(self.run_button)
        self.progress_label = QLabel("", self)
        raiz.addWidget(self.progress_label)
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setFont(pele.fonte_monoespacada())
        self.text.setAccessibleName("Resultado da medição")
        raiz.addWidget(self.text, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll)
        self.timer.start()

    def run(self) -> None:
        self.run_button.setEnabled(False)
        self.cancelled = False

        def work() -> None:
            try:
                measure = measure_book(
                    self.project,
                    self.document,
                    self.services,
                    progress=lambda t: self.queue.put(("progress", t)),
                    should_cancel=lambda: self.cancelled,
                )
                self.queue.put(("done", measure))
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("error", exc))

        threading.Thread(target=work, daemon=True).start()

    def cancel(self) -> None:
        self.cancelled = True

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "progress":
                    self.progress_label.setText(str(payload))
                elif kind == "done":
                    self.run_button.setEnabled(True)
                    self._show(payload)
                elif kind == "error":
                    self.run_button.setEnabled(True)
                    self.progress_label.setText(f"ERRO: {payload}")
        except queue.Empty:
            pass

    def _show(self, measure: BookMeasure) -> None:
        json_path, md_path = measure.save(self.project.root / "medidas")
        self.progress_label.setText(f"gravado em {md_path} e {json_path.name}")
        self.text.setPlainText(measure.markdown())
