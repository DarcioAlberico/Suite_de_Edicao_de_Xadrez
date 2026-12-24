"""O processo termina inteiro: a saída do Python com um painel da suíte ainda montado.

A limpeza do PyQt na saída percorre a tabela de objetos dele e destrói as janelas pelo caminho;
um filtro Python na aplicação, chamado nessa destruição, faz a tabela crescer e o percurso lê a
antiga, já liberada (0xC0000005 depois do último teste). A queda depende de quantos objetos há;
com ``PYTHONMALLOC=debug`` a memória liberada vira lixo reconhecível, e ela acontece
sempre que a tabela cresce. O que não depende da conta é não sobrar janela para o PyQt.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PyQt6", reason="a saída que se mede é a de um processo com PyQt6")

PROGRAMA = """
import atexit
import sys
from pathlib import Path
from PyQt6.QtWidgets import QApplication, QMainWindow
# corre depois do que a suíte registrar e antes da limpeza do PyQt
atexit.register(lambda: print("janelas", len(QApplication.topLevelWidgets()), flush=True))
from caissa.ui.views.rotulagem import PainelDeRotulagem, abrir_projeto

app = QApplication([])
painel = PainelDeRotulagem(projeto=abrir_projeto(Path(sys.argv[2]), revisor="ana"))
if sys.argv[1] == "na janela fechada":
    janela = QMainWindow()
    janela.setCentralWidget(painel)
    janela.show()
    app.processEvents()
    janela.close()
else:
    painel.show()
    app.processEvents()
print("montou", flush=True)
"""


@pytest.mark.parametrize("onde", ["sozinho", "na janela fechada"])
def test_the_process_ends_cleanly_with_a_panel_still_mounted(onde: str, tmp_path: Path):
    ambiente = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
        "PYTHONMALLOC": "debug",
        "QT_QPA_PLATFORM": "offscreen",
    }
    saida = subprocess.run(  # noqa: S603 - o proprio Python, com o programa acima
        [sys.executable, "-c", PROGRAMA, onde, str(tmp_path / "proj")],
        env=ambiente, capture_output=True, text=True, timeout=120, check=False,
    )
    assert "montou" in saida.stdout, saida.stderr
    assert "janelas 0" in saida.stdout, "sobrou janela para a limpeza do PyQt destruir"
    assert saida.returncode == 0, f"{saida.returncode & 0xFFFFFFFF:#x}\n{saida.stderr[-800:]}"
