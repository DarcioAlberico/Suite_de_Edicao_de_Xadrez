"""A saída do processo: as janelas saem antes de o PyQt limpar o que sobrou.

Ao terminar, o PyQt percorre a tabela dos objetos dele e destrói, pelo caminho, as janelas que
ainda existem. Um filtro Python na aplicação é chamado em cada passo dessa destruição, cada
chamada registra objetos novos na mesma tabela, e quando ela cresce o percurso segue pela antiga,
já liberada: violação de acesso depois da última linha do programa, conforme a conta de objetos.
Destruídas antes, as janelas podem chamar quem quiserem.
"""

from __future__ import annotations

import atexit

from PyQt6 import sip
from PyQt6.QtWidgets import QApplication


def destruir_as_janelas() -> None:
    """Destrói agora as janelas que ainda existem; sem aplicação, não há nenhuma."""
    if QApplication.instance() is None:
        return
    for janela in QApplication.topLevelWidgets():
        # destruir uma leva as filhas dela, que podem estar nesta mesma lista
        if not sip.isdeleted(janela):
            sip.delete(janela)


def desmontar_ao_sair() -> None:
    """Põe a destruição na saída do Python. Chamar de novo não a repete.

    O ``atexit`` roda do último registro ao primeiro, e o PyQt fez o dele ao ser importado, acima.
    """
    atexit.unregister(destruir_as_janelas)
    atexit.register(destruir_as_janelas)
