r"""Navegação só com o teclado e nome acessível em todo controle (SPEC §10.6 e §11.3).

**A promessa é "atalhos de teclado para tudo", e uma promessa dessas se quebra em silêncio.** O
mouse continua funcionando enquanto ela está quebrada: ninguém descobre que a aba Galeria tem um
botão inalcançável por `Tab` até a pessoa que não usa mouse chegar nela. Por isso este módulo não
lê o código -- ele **anda** pela janela como um teclado andaria, e reporta onde parou.

---

**Três instrumentos, e cada um responde a uma pergunta diferente.**

1. **A volta do `Tab`.** `QWidget.focusNextPrevChild(True)` é exatamente o que o Qt faz quando a
   tecla é apertada, e chamá-lo em laço percorre a cadeia de foco de verdade -- com as regras de
   `focusPolicy`, de `setTabOrder` e de proxy que a janela montou. O que se mede é: quantos
   controles focáveis existem, quantos a volta alcança, e se ela **fecha** (volta ao ponto de
   partida) em vez de parar num beco.

2. **O nome acessível, e se ele nomeia.** Um leitor de tela anuncia `accessibleName()`; quando ele
   está vazio o Qt cai no texto do widget, e quando nem isso existe o controle é anunciado como o
   tipo dele -- "botão", sem dizer qual. O instrumento aceita as três fontes na ordem em que o Qt
   as consulta, e reprova quem não tem **nenhuma**: exigir `accessibleName` explícito num botão
   escrito "Salvar PGN" seria burocracia, porque o nome já está lá.

   **E reprova, desde o ciclo 2, o nome que não nomeia.** A versão anterior media `bool(nome)`, e
   o crítico mostrou o preço exato: 34 de 256 controles (13,3 %) passavam no portão anunciando
   `"121"` (o **valor** de um spinner, que muda quando a pessoa vira a página), `"-"`, `"+"`,
   `"|◀"`, `"Escolha"` (cinco controles diferentes, três deles na mesma aba) e `"Lista"`. Uma
   pessoa cega ouve "121" e não aprende nada. `nome_vazio_de_sentido` é o portão que faltava, e
   ele reprova pelos motivos declarados em `MOTIVOS_DE_NOME_VAZIO`: eco do papel, sem letras,
   repetido na aba, o valor do próprio controle, prosa em vez de nome, e -- desde o ciclo 10 --
   **quebra de linha no nome**, que é o leiaute vazando para o anúncio. **Uma métrica que passa
   enquanto a coisa que ela mede está quebrada é pior que métrica nenhuma.**

3. **O papel.** `PyQt6` **não empacota `QAccessible`** -- conferido neste venv, o nome não existe
   em `QtGui`, `QtWidgets` nem `QtCore` --, então o papel não pode ser perguntado ao Qt daqui. Ele
   é derivado de `PAPEL_POR_CLASSE`, uma tabela do que o `QAccessibleWidget` de cada classe
   reporta ao sistema. O que ela pega é o defeito que importa: um `QLabel` que recebe foco e
   responde a clique continua sendo anunciado como **texto estático**, e um leitor de tela nunca
   diz que dá para clicar nele.

4. **A tecla** (crítico da fase 5, ciclo 4). A volta 1 mede a **cadeia**, e a cadeia não vê o
   controle que guarda a tecla: na Revisão de texto ela dizia «a tabela, o cartão, as ações», e o
   `Tab` de verdade parava no campo da verdade, escrevendo tabulações nele. `_volta_da_tecla`
   aperta a tecla (`QTest.keyClick`) em quem tem o foco, do primeiro da cadeia até voltar a ele,
   com o `Tab` e de volta com o `Shift+Tab`, e diz onde ela **empaca** -- o foco não sai, e a
   tecla escreveu no texto ou ficou num controle que não a solta -- e quem recebe o foco **sem um
   pixel à vista** (o `Shift+Tab` das ações da Revisão de texto caía numa figurina abaixo da dobra
   do cartão); uma área onde a tecla empaca, ou põe o foco onde não se vê, reprova.

**O que este módulo não afirma.** Que a ordem do `Tab` é *boa* -- que ela segue a leitura da tela.
Isso é julgamento, e um número não o substitui; o relatório lista a ordem inteira para quem quiser
julgá-la. O que ele afirma é que a ordem **existe, é completa e fecha**.

Uso:

    QT_QPA_PLATFORM=offscreen QT_QPA_FONTDIR=C:/Windows/Fonts \\
    PYTHONPATH=<tronco>/src;<suite>/src \\
    <tronco>/.venv/Scripts/python.exe -m caissa.ui.audit.teclado
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

UTC = timezone(timedelta(0))
"""`datetime.UTC` só existe no 3.11, e o venv do **tronco** -- que é onde o PyQt6 mora
(ADR-0009) -- é 3.10. O alias deixa o resto do módulo escrito na forma nova e faz o arnês rodar
nos dois interpretadores.

**Escrito como `timezone(timedelta(0))` e não como `timezone.utc`, e isso foi aprendido do jeito
caro.** O `ruff --fix` desta suíte tem alvo py311: ele reescreve `timezone.utc` como
`datetime.UTC` e acrescenta o `import` correspondente -- que é exatamente o `import` que morre no
3.10. Um `# noqa` não protege, porque a regra pega o **uso** e não a linha do alias. A forma
construída é idêntica por definição (`timezone(timedelta(0)) is timezone.utc`) e não tem por onde
ser reescrita. A regra está certa para o resto do repositório; aqui ela quebrava o arnês."""

TRONCO = Path(r"C:\Python-Chess2\ChessVisionOFF_Puro")
PASTA_DE_FONTES = r"C:\Windows\Fonts"

CONTROLES_LISTADOS = 12
"""Quantos controles a tabela do terminal lista por categoria antes de resumir o resto.

O JSON tem todos; esta é a leitura de relance, e uma lista de sessenta linhas no terminal deixa
de ser leitura de relance."""

TETO_DE_VOLTAS = 4000
"""Quantos `Tab` no máximo antes de desistir de fechar a volta.

A janela tem ~250 controles focáveis por aba; 4.000 é uma folga de mais de uma ordem de grandeza
e ainda assim termina em menos de um segundo. O teto existe porque uma cadeia de foco quebrada
**não** fecha, e um laço sem teto viraria um travamento no lugar de um defeito reportado."""

PAPEL_POR_CLASSE: dict[str, str] = {
    "QPushButton": "Button",
    "QToolButton": "Button",
    "QCheckBox": "CheckBox",
    "QRadioButton": "RadioButton",
    "QComboBox": "ComboBox",
    "QLineEdit": "EditableText",
    "QTextEdit": "EditableText",
    "QPlainTextEdit": "EditableText",
    "QSpinBox": "SpinBox",
    "QDoubleSpinBox": "SpinBox",
    "QAbstractSpinBox": "SpinBox",
    "QSlider": "Slider",
    "QProgressBar": "ProgressBar",
    "QTreeWidget": "Tree",
    "QTreeView": "Tree",
    "QTableWidget": "Table",
    "QTableView": "Table",
    "QListWidget": "List",
    "QListView": "List",
    "QTabBar": "PageTabList",
    "QTabWidget": "PageTabList",
    "QMenuBar": "MenuBar",
    "QMenu": "PopupMenu",
    "QScrollBar": "ScrollBar",
    "QSplitterHandle": "Splitter",
    "QGroupBox": "Grouping",
    "QLabel": "StaticText",
    "QScrollArea": "Pane",
    "QAbstractScrollArea": "Pane",
    "QFrame": "Pane",
    "QWidget": "Pane",
}
"""Classe de widget -> papel que o `QAccessibleWidget` do Qt reporta ao sistema.

**Existe porque `PyQt6` não empacota `QAccessible`**, e foi conferido neste venv antes de a
tabela ser escrita: o nome não está em `QtGui`, `QtWidgets` nem `QtCore`. Perguntar ao Qt seria
melhor; não perguntar seria não medir. A tabela é fato da biblioteca -- é o mapa de
`qaccessiblewidgets.cpp` --, e não uma escolha nossa.

**`StaticText` e `Pane` estão aqui de propósito, e são o que a auditoria procura.** Um controle
que recebe foco de teclado e reporta um desses dois papéis é um controle que o leitor de tela
anuncia como se não fosse clicável -- e é isso que `PAPEIS_NAO_INTERATIVOS` reprova."""

PAPEIS_NAO_INTERATIVOS: frozenset[str] = frozenset({"StaticText", "Pane", "NoRole", ""})
"""Papéis que não anunciam "isto se opera".

Um widget focável com um destes é o defeito: ou ele não devia aceitar foco, ou ele devia ser a
classe do que ele faz. As exceções declaradas em `SEM_NOME_POR_NATUREZA` também saem daqui --
uma superfície de desenho que aceita foco de teclado para receber setas é um `Pane` legítimo."""

SEM_NOME_POR_NATUREZA: tuple[str, ...] = (
    "QScrollBar",
    "QSplitterHandle",
    "QTabBar",
    "_Folha",
    "Visor",
)
"""Classes cujo nome acessível vem de outro lugar, e cobrá-lo aqui produziria ruído.

A barra de rolagem e o divisor são anunciados pelo **papel** (`ScrollBar`, `Splitter`), que já
diz tudo o que há para dizer; a `QTabBar` é anunciada pelas abas que ela contém, uma a uma; e a
folha do visor é a superfície de desenho da página, cujo conteúdo é a imagem e não um rótulo.

A lista é curta de propósito. Toda isenção aqui é um controle que um leitor de tela vai anunciar
sem nome, e a régua para entrar nela é "o papel sozinho já responde qual é este controle"."""


# ------------------------------------------------- o nome que não nomeia (portão do ciclo 2)

ECO_DO_PAPEL: dict[str, tuple[str, ...]] = {
    "List": ("lista", "list"),
    "Table": ("tabela", "table", "grade"),
    "Tree": ("tabela", "árvore", "arvore", "tree"),
    "ComboBox": ("escolha", "caixa de escolha", "seleção", "selecao", "combo", "opções", "opcoes"),
    "EditableText": ("campo", "campo de texto", "editor", "editor de texto", "texto", "edição", "edicao"),
    "Button": ("botão", "botao", "button"),
    "CheckBox": ("caixa", "caixa de seleção", "caixa de selecao", "marca"),
    "RadioButton": ("opção", "opcao", "rádio", "radio"),
    "SpinBox": ("número", "numero", "valor", "campo de número", "campo de numero"),
    "Slider": ("régua", "regua", "deslizador", "barra"),
    "PageTabList": ("abas", "aba", "guias"),
    "Pane": ("painel", "área", "area", "região", "regiao"),
}
"""Papel -> as palavras que **só repetem o papel**, em minúsculas e sem pontuação.

**Este é o motivo (a) do portão, e a régua é exata:** um nome acessível existe para dizer *qual*
controle é este, e o leitor de tela já anuncia o papel logo em seguida. `"Escolha, caixa de
escolha"` gasta duas palavras para não dizer nada; `"Filtro por conjunto, caixa de escolha"` diz.

As entradas saem de `ui/nomes_acessiveis.POR_CLASSE` do tronco -- o último degrau da cascata,
cujo próprio docstring declara que os nomes ali são "genéricos de propósito". Eles são a resposta
certa para um controle que **não tem** rótulo na tela; são a resposta errada para o portão, porque
o portão pergunta se a pessoa aprende alguma coisa ao ouvi-los. A tabela é escrita aqui, e não
importada, para que o portão seja afirmável mesmo se o tronco não estiver no caminho -- e para que
acrescentar um nome genérico lá não afrouxe o portão aqui em silêncio.

`"Régua de zoom"` e `"Página do livro"` **não** estão na lista, e a diferença é o que se aprende:
"zoom" diz o que a régua move, "livro" diz de que é a página. `"Régua"` sozinha, não."""

CLASSES_COM_VALOR: frozenset[str] = frozenset(
    {"QSpinBox", "QDoubleSpinBox", "QAbstractSpinBox", "QSlider", "QProgressBar", "QLineEdit"}
)
"""Classes cujo `text()` é o **conteúdo** e não a identidade -- o motivo (d) do portão.

`QSpinBox.text()` devolve `"121"`, e a cascata do nome acessível cai em `text()` quando não há
`accessibleName`. O resultado é pior que não ter nome: o leitor anuncia "121, campo de número", e
o **nome do controle muda quando a pessoa vira a página**. A identidade do objeto passa a ser o
conteúdo dele, que é a definição de não ter identidade.

Um `QPushButton` escrito "Salvar" **não** está aqui, e a diferença é que o texto de um botão é o
que ele faz -- ele não muda quando o documento muda."""

MOTIVOS_DE_NOME_VAZIO: tuple[str, ...] = (
    "eco do papel",
    "sem letras",
    "repetido na aba",
    "o valor do proprio controle",
    "e prosa, nao nome",
    "quebra de linha no nome",
)
"""Os motivos pelos quais um nome não nomeia. Existe para o teste afirmar a lista fechada.

**O sexto entrou porque a prova de vida do ciclo 10 o cobrou, e ele estava faltando havia dois
ciclos.** Sabotei a fita apagando o `setAccessibleName` que este ciclo pôs nela -- que é
exatamente o defeito do ciclo 9 reposto -- e o portão continuou devolvendo `PASSOU`. A razão: sem
nome próprio a cascata cai no `text()`, e o texto de um botão da fita é
`quebrar_rotulo("Abrir PDF")` = **`"Abrir\nPDF"`**. Aquilo tem letras, não é eco do papel, não é
o valor do controle, não é prosa -- e **não bate com `"Abrir PDF"`**, então nem repetido ficava.

Uma quebra de linha num nome acessível é o **leiaute vazando para o anúncio**: ela existe porque
o botão tem duas linhas de altura, e um leitor de tela lê `"Abrir, PDF"` com uma pausa no meio.
E foi ela que mascarou, até este ciclo, os onze nomes da fita que batem com os da barra do visor:
o portão comparava `"Abrir\nPDF"` com `"Abrir PDF"` e não via repetição nenhuma."""

FORA_DA_VARREDURA = (
    "fora da varredura sintatica: QDialog construido em linha (painel_de_estudo.ampliar_recorte, "
    "S-282) e toda QMessageBox; quem os prepara e' o filtro de QEvent.Show de qt/acessibilidade."
)
"""O que a lista do portão **não** alcança, publicado ao lado do número que ela alcança (F9-C14).

**A largura de um portão é uma afirmação, e esta estava maior que a medição.** A varredura de
`qt.dialogos_do_produto` lê `class X(QDialog)` da árvore sintática; um `QDialog(self)` construído
dentro de um método não tem classe para ler, e as oito formas de `QMessageBox` que o produto
levanta também não. As nove telas estão limpas -- o crítico do ciclo 13 mediu: 14 botões, 0 em
inglês, 0 sem nome --, e estão limpas **porque o remédio mora no `QEvent.Show`** e não numa
lista. Esta frase é o que impede alguém de ler o número do portão como se fosse o total."""

LETRAS_MINIMAS = 3
"""Quantos caracteres alfabéticos seguidos um nome precisa ter para ser palavra.

`"-"`, `"+"`, `"|◀"`, `"<"`, `">"` e `"121"` têm zero; `".md"` tem dois. Três é onde começa a
palavra mais curta que este produto usa (`"PGN"`, `"OCR"`, `"FEN"`) -- ou seja, o piso foi posto
onde a sigla legítima mais curta ainda passa.

**E é aqui que ele parou de valer para o que não é glifo.** Ver `PALAVRAS_CURTAS_LEGITIMAS`."""

PALAVRAS_CURTAS_LEGITIMAS: frozenset[str] = frozenset({"ok"})
"""Palavras de menos de `LETRAS_MINIMAS` letras que **nomeiam**, e por isso passam.

**A exceção que o ciclo 13 cobrou, e ela é escrita porque a régua sem ela custou 32 telas.**
`LETRAS_MINIMAS` nasceu no ciclo 1 para reprovar `-`, `+` e `◀` -- glifos que não anunciam nada.
No ciclo 12 ela foi usada como argumento para **escrever** um texto na tela: `ui/strings` trocou
o `OK` do botão único de uma caixa de aviso por `Confirmar`, em 32 chamadas de
`information`/`critical`/`warning`/`about`, incluindo a de *Sobre o produto*. Confirmar o quê?

`OK` não é um glifo: é a palavra que o Windows em pt-BR usa, que o catálogo do próprio Qt usa
(`ui/strings.TRADUZIDOS_PELO_QT`) e que todo leitor de tela pronuncia. Uma régua de **nome
acessível** aplicada a **texto desenhado** escreveu a palavra errada; a régua continua valendo
para glifo, e passa a ter uma lista curta e nomeada do que é palavra apesar de curto.

A lista é curta de propósito: cada entrada é uma palavra que alguém teve de justificar."""


def _sem_pontuacao(nome: str) -> str:
    """O nome em minúsculas, sem pontuação de leiaute nem reticências. Puro."""
    limpo = "".join(caractere for caractere in nome if caractere.isalnum() or caractere.isspace())
    return " ".join(limpo.casefold().split())


LETRAS_MAXIMAS_DE_UM_NOME = 48
"""Acima disto um nome acessível deixou de nomear e passou a explicar (F9-C3).

**O quinto motivo, e o defeito que o pediu está em seis abas.** O `QComboBox` de regime
(`qt/campo.py`) não tinha `accessibleName`, a cascata caiu na **dica**, e o leitor de tela
anunciava, no 14º lugar da ordem do `Tab` de todas as seis abas:

    "Em que condição esta página foi lida. Entra na anotação e separa as"

-- **67 caracteres terminando no meio da frase**, porque o Qt corta a dica. Os quatro motivos
anteriores do portão (eco do papel, menos de três letras, repetido na aba, o próprio valor)
aprovavam isso: é longo, tem letras, é único e não é o valor.

Quarenta e oito e não trinta: `"Varrer o livro para encher a galeria"` tem 36 e é um nome
legítimo -- ele diz o que o controle faz, com o objeto direto. O teto foi posto acima do nome
verdadeiro mais longo que a janela tem hoje, e abaixo da frase de ajuda mais curta que ela
escreve."""


def _e_prosa(nome: str, *, e_o_texto_desenhado: bool = False) -> bool:
    """O nome é uma frase de ajuda em vez de um nome. Puro. Ver `LETRAS_MAXIMAS_DE_UM_NOME`.

    Dois sinais, e cada um sozinho basta:

    - **um ponto final seguido de espaço** -- um nome não tem duas orações;
    - **comprimento** acima de `LETRAS_MAXIMAS_DE_UM_NOME`.

    A pontuação vem primeiro porque ela é o sinal forte: `"Isto faz X. Aquilo faz Y"` é prosa com
    qualquer comprimento. E o teto sozinho não bastaria: a frase que o portão deixou passar em seis
    abas **estava truncada em 67 caracteres pelo Qt**, sem ponto nenhum no fim.

    **O teto não vale quando o nome é o texto que está desenhado no controle** (F9-C12), e a
    razão é a WCAG 2.5.3. O defeito que criou este motivo era uma **dica** vazando para o
    anúncio: o rótulo na tela dizia uma coisa e o leitor de tela lia outra, mais longa. Quando o
    nome **é** o rótulo desenhado, o leitor de tela está lendo o que a pessoa vidente lê, e a
    2.5.3 exige justamente isso. O caso medido é a caixa de marcar de `DialogoDeBases`, cujo
    rótulo é um nome de arquivo de 66 caracteres
    (`Endgame_Study_Database_VI_Harold_van_der_Heijden_December_2020.pgn`): encurtá-lo tiraria
    a única coisa que distingue uma base da outra. O sinal do ponto final continua valendo para
    todo mundo -- um botão cuja legenda tem duas orações é defeito na tela também.
    """
    if ". " in nome:
        return True
    return not e_o_texto_desenhado and len(nome.strip()) > LETRAS_MAXIMAS_DE_UM_NOME


def _letras_seguidas(nome: str, quantas: int = LETRAS_MINIMAS) -> bool:
    """Se há `quantas` letras seguidas em algum ponto do nome. Puro, e Unicode.

    `str.isalpha` e não uma classe de regex ASCII: `"Revisão"`, `"Página"` e `"Ação"` são
    palavras, e um portão que as reprovasse mediria o alfabeto e não o significado."""
    seguidas = 0
    for caractere in nome:
        seguidas = seguidas + 1 if caractere.isalpha() else 0
        if seguidas >= quantas:
            return True
    return False


# ------------------------------------------------------------------ o que se acha (sem Qt)


@dataclass(frozen=True)
class Controle:
    """Um controle focável da janela, e o que a API de acessibilidade diz sobre ele."""

    classe: str
    nome: str
    """O que um leitor de tela anuncia: `accessibleName`, senão o texto, senão vazio."""

    origem_do_nome: str
    """`accessibleName`, `texto`, `dica` ou `nenhuma` -- de onde o nome saiu."""

    papel: str
    """O `QAccessible.Role`, pelo nome. `NoRole` é o defeito."""

    alcancado_pelo_tab: bool

    grupo: str = ""
    """O `accessibleName` do contêiner **nomeado** mais próximo acima deste controle.

    **É a metade do anúncio que o portão não lia** (F9-C10). O produto declara este modelo desde
    o ciclo 2, e está escrito no docstring de `qt/painel_do_pdf._bloco`: *"o nome do bloco é o que
    um leitor de tela anuncia ao entrar nele -- sem ele a pessoa ouve doze botões seguidos sem
    saber onde um grupo acaba"*. Quem entra num bloco ouve **"Navegar, grupo"** e depois
    **"Página anterior, botão"**; o portão comparava só a segunda metade.

    Vazio quando não há contêiner nomeado acima -- e isso é informação, não ausência: era o caso
    de **todos** os botões do cromo (a fita e a fila) até este ciclo, e é por isso que eles
    chegavam ao leitor de tela indistinguíveis dos botões do painel que fazem a mesma coisa."""

    posicao_no_tab: int = -1
    """Em que passo da volta ele apareceu. `-1` quando a volta não passou por ele."""

    politica: str = ""
    """A `focusPolicy` do widget, pelo nome. Decide se ele **deve** estar na volta do `Tab`."""

    por_seta: bool = False
    """Se ele é alcançado pelas **setas** e não pelo `Tab`, por estar num grupo exclusivo.

    **Não é uma desculpa, é a regra do Qt e a da plataforma.** Num grupo de escolha exclusiva
    (`autoExclusive`), só o botão marcado entra na cadeia do `Tab`; as setas movem a escolha
    dentro do grupo. É assim no Windows, no macOS e no que a WCAG 2.1.1 chama de navegação por
    teclado -- um grupo de rádio é **um** ponto de parada, não seis. Contar os cinco não marcados
    como inalcançáveis produziria um defeito por grupo de escolha da janela inteira, e enterraria
    os de verdade."""

    def nome_qualificado(self) -> str:
        """O anúncio inteiro: o grupo e o nome, como um leitor de tela os diz. Puro.

        **É contra isto que "repetido na aba" passa a ser medido**, e a mudança é de escopo e não
        de rigor: dois controles com o mesmo nome dentro do **mesmo** grupo continuam reprovando,
        e um controle que não estiver em grupo nomeado nenhum continua sendo comparado pelo nome
        cru -- que é a situação em que a repetição é de fato ambígua.

        A régua nova **cobra do produto uma coisa a mais**: nomear os grupos. Enquanto a fita não
        nomeava os dela, os vinte e quatro botões dela colidiam com os da barra do visor e o
        portão acusava; nomeados, o anúncio passa a dizer onde o botão está, que é o que faltava
        para a pessoa saber qual dos dois ela alcançou.
        """
        return f"{self.grupo}: {self.nome}" if self.grupo else self.nome

    def so_por_ponteiro(self) -> bool:
        """Região de texto que só o ponteiro foca, e é assim que o Qt e a plataforma a tratam.

        **`ClickFocus` num papel não interativo não é defeito, e a distinção importa.** O painel
        "Detalhes do diagrama" recebe foco de clique porque o texto dele é selecionável -- é de
        onde se copia a explicação de por que a posição é ilegal --, e o Qt deixa `ClickFocus`
        **fora** da cadeia do `Tab` de propósito, em toda plataforma. A WCAG 2.1.1 pede que a
        *funcionalidade* seja operável por teclado; o conteúdo de um texto estático chega ao
        leitor de tela pela árvore de acessibilidade, com o nome que ele tem, sem precisar de
        parada de tabulação. Um **botão** com `ClickFocus` continua sendo defeito -- por isso a
        isenção exige também o papel não interativo.
        """
        return self.politica == "ClickFocus" and self.papel in PAPEIS_NAO_INTERATIVOS

    def alcancavel(self) -> bool:
        return self.alcancado_pelo_tab or self.por_seta or self.so_por_ponteiro()

    def anonimo(self) -> bool:
        return not self.nome and self.classe not in SEM_NOME_POR_NATUREZA

    def nome_vazio_de_sentido(self, repetidos: Sequence[str] = ()) -> str:
        """Por que este nome não nomeia, ou `""` quando ele nomeia. Puro.

        `repetidos` são os nomes que aparecem mais de uma vez **na mesma aba** -- é a aba que
        sabe disso, e não o controle, e por isso ela chega de fora.

        A ordem dos motivos é a do quanto cada um é grave, e o primeiro que casar responde: um
        nome que é o valor do controle já é errado antes de alguém contar as letras dele.
        """
        if self.classe in SEM_NOME_POR_NATUREZA or not self.nome:
            return ""  # ausência de nome é `anonimo()`, e é outro defeito e outra linha
        if self.origem_do_nome == "texto" and self.classe in CLASSES_COM_VALOR:
            return "o valor do proprio controle"
        curta_mas_palavra = _sem_pontuacao(self.nome) in PALAVRAS_CURTAS_LEGITIMAS
        if not _letras_seguidas(self.nome) and not curta_mas_palavra:
            return "sem letras"
        if _sem_pontuacao(self.nome) in ECO_DO_PAPEL.get(self.papel, ()):
            return "eco do papel"
        if "\n" in self.nome or "\r" in self.nome:
            return "quebra de linha no nome"
        if self.nome_qualificado() in repetidos:
            return "repetido na aba"
        if _e_prosa(self.nome, e_o_texto_desenhado=self.origem_do_nome == "texto"):
            return "e prosa, nao nome"
        return ""

    def sem_papel(self) -> bool:
        """Papel que não anuncia "isto se opera" **e** sem nome que diga o que é.

        **O nome resgata o papel, e é a regra certa.** A superfície onde a página do livro é
        desenhada é um `Pane` -- é o que ela é, e é o papel que a WAI-ARIA chama de `region`. Um
        `Pane` **nomeado** ("Página do livro") é anunciado como uma região navegável, que é
        exatamente o que ela é; um `Pane` anônimo é um retângulo que o leitor de tela não sabe
        descrever. O defeito é o anonimato, não o papel.
        """
        return (
            self.papel in PAPEIS_NAO_INTERATIVOS
            and not self.nome
            and self.classe not in SEM_NOME_POR_NATUREZA
        )


@dataclass
class Aba:
    """O resultado de uma aba: os controles dela e o que a volta do `Tab` fez."""

    nome: str
    controles: list[Controle] = field(default_factory=list)
    passos_ate_fechar: int = 0
    fechou: bool = False
    """Se a volta voltou ao ponto de partida dentro do teto. Uma cadeia quebrada não fecha."""
    tecla: VoltaDaTecla = field(default_factory=lambda: VoltaDaTecla(fecha=True))
    """A volta da **tecla** `Tab` de verdade. Ver `_volta_da_tecla`."""
    tecla_de_volta: VoltaDaTecla = field(default_factory=lambda: VoltaDaTecla(fecha=True))
    """...e a do `Shift+Tab`."""
    cliques: list[dict[str, Any]] = field(default_factory=list)
    """Os cliques nos controles meio à vista das rolagens que seguem o foco. Ver
    `_cliques_meio_a_vista`."""
    cliques_com_acao: list[dict[str, Any]] = field(default_factory=list)
    """Os cliques que deixam a ação rodar, nas linhas das vistas de itens da área, e o foco que
    sobra. Ver `_cliques_com_acao`."""
    duplos_cliques: list[dict[str, Any]] = field(default_factory=list)
    """Os duplos cliques nas linhas das vistas de itens: o segundo clique cai onde o primeiro caiu,
    e o foco que sobra fica à vista. Ver `_duplos_cliques`."""

    def focaveis(self) -> int:
        return len(self.controles)

    def cliques_perdidos(self) -> list[dict[str, Any]]:
        """Os cliques que se perderam.

        A rolagem se mexeu entre o pressionar e o soltar, ou o soltar caiu fora do controle.
        """
        return [clique for clique in self.cliques if not clique["no_lugar"]]

    def focos_escondidos(self) -> list[dict[str, Any]]:
        """Os cliques com a ação depois dos quais o foco ficou fora da vista.

        E as vistas de itens que não tinham uma linha inteira à vista para clicar: o clique não
        medido não passa.
        """
        return [clique for clique in self.cliques_com_acao if clique.get("a_vista") is False]

    def duplos_fora_do_lugar(self) -> list[dict[str, Any]]:
        """Os duplos cliques fora do lugar.

        O segundo clique caiu noutro controle, ou o foco ficou fora da vista; e as vistas de itens
        sem uma linha inteira à vista para o duplo clique.
        """
        return [duplo for duplo in self.duplos_cliques
                if not duplo.get("no_lugar") or duplo.get("a_vista") is False]

    def alcancados(self) -> int:
        return sum(1 for controle in self.controles if controle.alcancavel())

    def inalcancaveis(self) -> list[Controle]:
        return [controle for controle in self.controles if not controle.alcancavel()]

    def anonimos(self) -> list[Controle]:
        return [controle for controle in self.controles if controle.anonimo()]

    def sem_papel(self) -> list[Controle]:
        return [controle for controle in self.controles if controle.sem_papel()]

    def repetidos(self) -> list[str]:
        """Os **anúncios** que dois ou mais controles visíveis nesta aba fazem. Motivo (c).

        A contagem é por aba e não pela janela: dois botões "Remover" em duas abas diferentes
        nunca são ouvidos um depois do outro, e reprová-los mediria a janela inteira contra uma
        regra que só faz sentido dentro de uma tela. Três `"Escolha"` na aba Dataset, sim.

        **E é o anúncio inteiro, e não só o nome do controle** (F9-C10). Ver
        `Controle.nome_qualificado`: um leitor de tela diz o grupo antes do controle, e o produto
        declara esses grupos desde o ciclo 2 (`qt/painel_do_pdf._bloco`). Comparar só a segunda
        metade fazia duas coisas erradas ao mesmo tempo -- deixava passar dois "Escolha" postos em
        grupos que ninguém nomeou, e acusava o botão da fita ao lado do botão do painel que o
        próprio desenho põe em dois lugares de propósito.
        """
        vistos: dict[str, int] = {}
        for controle in self.controles:
            if controle.nome and controle.classe not in SEM_NOME_POR_NATUREZA:
                anuncio = controle.nome_qualificado()
                vistos[anuncio] = vistos.get(anuncio, 0) + 1
        return sorted(nome for nome, quantos in vistos.items() if quantos > 1)

    def nomes_vazios(self) -> list[tuple[Controle, str]]:
        """Os controles cujo nome não nomeia, com o motivo. É o portão do ciclo 2."""
        repetidos = self.repetidos()
        with_motivo = ((c, c.nome_vazio_de_sentido(repetidos)) for c in self.controles)
        return [(controle, motivo) for controle, motivo in with_motivo if motivo]

    def passou(self) -> bool:
        return (
            self.fechou
            and not self.inalcancaveis()
            and not self.anonimos()
            and not self.sem_papel()
            and not self.nomes_vazios()
            and self.tecla.passou()
            and self.tecla_de_volta.passou()
            and not self.cliques_perdidos()
            and not self.focos_escondidos()
            and not self.duplos_fora_do_lugar()
        )


def _como_json(aba: Aba) -> dict[str, Any]:
    """Uma superficie medida, na forma do relatorio. Serve aba e dialogo, e e de proposito.

    **A mesma regua e o mesmo formato**: quem le o JSON nao precisa aprender duas gramaticas
    para descobrir que a paleta de comandos tinha dois controles sem nome e a aba Texto nao
    tinha nenhum."""
    return {
        "nome": aba.nome,
        "focaveis": aba.focaveis(),
        "alcancados_pelo_tab": aba.alcancados(),
        "a_volta_fecha": aba.fechou,
        "passos": aba.passos_ate_fechar,
        "tecla": asdict(aba.tecla),
        "tecla_de_volta": asdict(aba.tecla_de_volta),
        "cliques": list(aba.cliques),
        "cliques_com_acao": list(aba.cliques_com_acao),
        "duplos_cliques": list(aba.duplos_cliques),
        "sem_nome": [asdict(c) for c in aba.anonimos()],
        "sem_papel": [asdict(c) for c in aba.sem_papel()],
        "nome_vazio_de_sentido": [
            {**asdict(c), "motivo": motivo} for c, motivo in aba.nomes_vazios()
        ],
        "nomes_repetidos": aba.repetidos(),
        "inalcancaveis": [asdict(c) for c in aba.inalcancaveis()],
        "ordem_do_tab": [
            f"{c.posicao_no_tab:>4} {c.classe}: {c.nome or '(sem nome)'}"
            for c in sorted(aba.controles, key=lambda c: c.posicao_no_tab)
            if c.posicao_no_tab >= 0
        ],
        "veredito": "PASSOU" if aba.passou() else "REPROVOU",
    }


def veredito(abas: Sequence[Aba]) -> str:
    return "PASSOU" if all(aba.passou() for aba in abas) else "REPROVOU"


# ---------------------------------------------------------------------- a janela (Qt aqui)


def _preparar(caminho_do_tronco: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if Path(PASTA_DE_FONTES).is_dir():
        os.environ.setdefault("QT_QPA_FONTDIR", PASTA_DE_FONTES)
    fonte = str(caminho_do_tronco / "src")
    if fonte not in sys.path:
        sys.path.insert(0, fonte)


def _descartar(janela: Any, aplicacao: Any) -> None:
    """Fecha a janela e **destrói o C++ agora**, em vez de "quando a linha de eventos girar".

    **Sem isto a terceira pele derruba o processo, e o sintoma não é um traceback.** O portão
    passou a montar uma janela por pele (F9-C9); a segunda janela morria por coleta de lixo do
    Python enquanto o Qt ainda tinha `DeferredDelete` pendentes dela, e a terceira abortava no
    meio da aba Texto sem escrever uma linha. `processEvents` não esvazia essa fila -- a
    documentação do Qt diz que só a linha de eventos principal a esvazia --, e quem a esvazia à
    mão é `sendPostedEvents(None, DeferredDelete)`. É a mesma `descartar` de `tests/qt_app.py` do
    tronco, e pela mesma razão que ela registra: a fita deixa seguidor em
    `comandos._SEGUIDORES` enquanto o botão dela estiver vivo.
    """
    from PyQt6.QtCore import QCoreApplication, QEvent

    janela.close()
    janela.deleteLater()
    for _ in range(2):
        aplicacao.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    aplicacao.processEvents()


def _focaveis(raiz: Any) -> list[Any]:
    """Todo descendente que aceita foco de teclado, em ordem de árvore.

    `Qt.FocusPolicy.NoFocus` sai; o resto entra, inclusive o que só aceita clique
    (`ClickFocus`) -- e ele entra de propósito: um controle que o mouse pode focar e o `Tab` não
    é exatamente a assimetria que este módulo existe para achar.
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QAbstractSpinBox, QWidget

    achados: list[Any] = []
    for widget in raiz.findChildren(QWidget):
        if not widget.isVisible():
            continue
        # O poço interno de um campo de número **não é um controle**: o Qt o anuncia junto com o
        # `QSpinBox` que o contém, e contá-lo aqui inventaria um "inalcançável" por campo de
        # número da janela -- seis deles, todos falsos.
        if isinstance(widget.parentWidget(), QAbstractSpinBox):
            continue
        # **Desabilitado sai, e a razão é que ele não é um defeito de teclado.** O Qt tira o
        # controle desligado da cadeia de foco de propósito, como toda plataforma faz: "Cancelar
        # exportação" fora do `Tab` enquanto não há exportação é o comportamento certo, e
        # reportá-lo encheria a lista de falsos positivos que escondem os verdadeiros.
        if not widget.isEnabled():
            continue
        if widget.focusPolicy() == Qt.FocusPolicy.NoFocus:
            continue
        achados.append(widget)
    return achados


def _grupos_alcancados(focaveis: Sequence[Any], visto: dict[int, int]) -> set[int]:
    """Os grupos de escolha exclusiva que a volta do `Tab` visitou. Ver `_por_seta`."""
    alcancados: set[int] = set()
    for widget in focaveis:
        if id(widget) in visto:
            identidade = _grupo_exclusivo(widget)
            if identidade is not None:
                alcancados.add(identidade)
    return alcancados


def _grupo_exclusivo(widget: Any) -> int | None:
    """A identidade do grupo de escolha exclusiva deste botão, ou `None` se ele não está num.

    O Qt tem dois jeitos de formar o grupo, e os dois contam: um `QButtonGroup` explícito, e --
    quando não há grupo -- **todos os botões `autoExclusive` com o mesmo pai**, que é a regra
    que o `QAbstractButton` documenta.

    **O `QButtonGroup` conta por si, sem `autoExclusive`** (OCR_UI passo 17, tarefa 3). A forma
    anterior só olhava o grupo depois de `autoExclusive()` responder sim -- e um botão dentro de
    um `QButtonGroup` **não** é `autoExclusive` (a propriedade é para botões sem grupo). É a
    regra do próprio Qt, `QAbstractButtonPrivate::fixFocusPolicy`: `if (!group && !autoExclusive)
    return;` -- um botão marcável num grupo, exclusivo ou não, vira **um** ponto de parada do
    `Tab` com os outros do grupo, e as setas andam entre eles (`moveFocus`). A barra de modos da
    aba `Livro` -- quatro `QToolButton` marcáveis num `QButtonGroup` exclusivo -- foi o primeiro
    grupo desse tipo na janela, e a régua antiga acusou três modos inalcançáveis que as setas
    alcançam.
    """
    grupo = getattr(widget, "group", None)
    achado = grupo() if callable(grupo) else None
    if achado is not None:
        return id(achado)
    exclusivo = getattr(widget, "autoExclusive", None)
    if not (exclusivo and exclusivo()):
        return None
    pai = widget.parentWidget()
    return id(pai) if pai is not None else None


def _por_seta(widget: Any, alcancados_do_grupo: set[int] | None = None) -> bool:
    """Se este controle é alcançado pelas **setas** e não pelo `Tab`, por estar em grupo exclusivo.

    **A régua passou a olhar o grupo, e não o "está marcado?"** (F9-C12). A forma anterior dizia
    "exclusivo e não marcado", o que supõe que o ponto de parada do `Tab` é sempre o botão
    marcado. O Qt não promete isso: o ponto de parada é o **último** botão do grupo que teve
    foco, e a volta deste arnês começa forçando o foco em `focaveis[0]`. Em `DialogoDeEscopo`,
    com a pasta marcada e o foco começando em "Escolher livro(s) em disco…", o botão **marcado**
    aparecia fora do `Tab` -- um defeito que descreve o arnês, não o produto.

    A pergunta certa é a da plataforma e a da WCAG 2.1.1: um grupo de escolha exclusiva é **um**
    ponto de parada, e de dentro dele as setas alcançam os outros. Então um membro não alcançado
    pelo `Tab` está alcançado desde que **algum** membro do grupo dele esteja. Um grupo inteiro
    fora da cadeia continua sendo o defeito que este ramo existe para achar.

    `alcancados_do_grupo` são as identidades de grupo que a volta do `Tab` visitou. Sem ela --
    o uso antigo, que os instrumentos do crítico ainda fazem -- vale a régua conservadora de
    antes.
    """
    identidade = _grupo_exclusivo(widget)
    if identidade is None:
        return False
    if alcancados_do_grupo is not None:
        return identidade in alcancados_do_grupo
    marcado = getattr(widget, "isChecked", None)
    return bool(marcado and not marcado())


def _nome_de(widget: Any) -> tuple[str, str]:
    """O nome anunciado e de onde ele veio, na ordem em que o Qt o procura."""
    nome = str(widget.accessibleName() or "")
    if nome:
        return nome, "accessibleName"
    texto = str(getattr(widget, "text", lambda: "")() or "")
    if texto:
        return texto, "texto"
    dica = str(widget.toolTip() or "")
    if dica:
        return dica.splitlines()[0], "dica"
    return "", "nenhuma"


def _grupo_de(widget: Any) -> str:
    """O `accessibleName` do contêiner nomeado mais próximo acima daquele controle.

    É a primeira metade do que um leitor de tela anuncia (ver `Controle.grupo`). Sobe pelos
    **pais** e não pela hierarquia de classes: quem agrupa é o widget que contém, e é nele que
    `qt/painel_do_pdf._bloco` põe o nome desde o ciclo 2.

    O próprio widget fica de fora do laço de propósito: o nome dele é a segunda metade do
    anúncio, e somá-lo às duas produziria `"Salvar: Salvar"`.

    **A subida pára na janela** (F9-C12). Um `QDialog` é filho da janela que o abriu, então sem
    esta parada o campo `Achar` de `Achar e substituir` herdaria o grupo de um contêiner da
    janela principal atrás dele -- e um leitor de tela não anuncia isso: quem entra num diálogo
    modal ouve o título do diálogo, não o painel que ficou embaixo. Na janela principal a
    parada não muda nada, porque a `QMainWindow` é o fim da subida de qualquer jeito.
    """
    pai = widget.parentWidget()
    while pai is not None:
        nome = str(pai.accessibleName() or "")
        if nome:
            return nome
        if pai.isWindow():
            break
        pai = pai.parentWidget()
    return ""


def _papel_de(widget: Any) -> str:
    """O papel de acessibilidade daquele widget, pela cadeia de classes dele.

    Sobe a hierarquia Python porque os painéis do tronco derivam das classes do Qt: um
    `PainelDoPdf(QWidget)` reporta o papel de `QWidget`, e é a primeira classe **conhecida** da
    cadeia que responde. Classe fora da tabela devolve `NoRole`, que é o que o relatório reprova.
    """
    for classe in type(widget).__mro__:
        papel = PAPEL_POR_CLASSE.get(classe.__name__)
        if papel is not None:
            return papel
    return "NoRole"


def _volta_do_tab(janela: Any, focaveis: Sequence[Any]) -> tuple[dict[int, int], int, bool]:
    """Percorre a cadeia de foco como o `Tab` faria. Devolve `(passo por widget, passos, fechou)`.

    **`focusNextPrevChild` e não um `QKeyEvent` sintético**, e a diferença é o que se está
    medindo. Um evento de tecla enfileirado passa antes por filtros de evento e por atalhos, e
    numa janela com paleta de comandos ele pode ser consumido antes de chegar ao gerenciador de
    foco -- o que mediria "a tecla foi entregue", que é outra pergunta. `focusNextPrevChild` é o
    método que o próprio `QWidget` chama quando decide mover o foco: chamá-lo mede a **cadeia**.
    """
    indice_de = {id(widget): posicao for posicao, widget in enumerate(focaveis)}
    if not focaveis:
        return {}, 0, False
    focaveis[0].setFocus()
    partida = janela.focusWidget()
    visto: dict[int, int] = {}
    passos = 0
    while passos < TETO_DE_VOLTAS:
        atual = janela.focusWidget()
        if atual is not None and id(atual) in indice_de and id(atual) not in visto:
            visto[id(atual)] = passos
        passos += 1
        if not janela.focusNextPrevChild(True):
            break
        seguinte = janela.focusWidget()
        if seguinte is partida and passos > 1:
            return visto, passos, True
        if seguinte is atual:
            break
    # **Com um controle só, a volta está fechada por definição** (F9-C12). A ordem do `Tab` é
    # uma lista circular, e uma lista de um elemento volta ao começo no primeiro passo: o Qt
    # devolve `False` de `focusNextPrevChild` (não há para onde ir) ou deixa o foco onde está,
    # e os dois são o mesmo fato. `NÃO FECHA` ali descreveria o Qt e não o produto -- e o caso
    # existe: `JanelaDeEstatisticas` é um `QPlainTextEdit` e mais nada. Com dois ou mais
    # focáveis, sair por aqui continua sendo o beco que estes dois ramos existem para achar.
    return visto, passos, len(focaveis) == 1


TECLADAS_NUMA_LISTA = 300
"""Quantas vezes a tecla pode ficar no mesmo controle sem escrever nada antes de ele contar como
beco: uma tabela com a navegação do `Tab` anda de célula em célula e sai depois da última."""


def _texto_de(widget: Any) -> str | None:
    """O texto de um controle que se escreve, ou `None`."""
    for metodo in ("toPlainText", "text"):
        if hasattr(widget, metodo) and not getattr(widget, "isReadOnly", lambda: False)():
            try:
                return str(getattr(widget, metodo)())
            except TypeError:
                return None
    return None


@dataclass
class VoltaDaTecla:
    """Uma volta da tecla de verdade numa tela, com o `Tab` ou de volta com o `Shift+Tab`."""

    alcancados: int = 0
    """Quantos controles a tecla alcança, do primeiro da cadeia até voltar a ele ou parar."""
    fecha: bool = False
    empaca_em: str = ""
    """O controle que guardou a tecla -- o foco não saiu dele --, ou `""` quando ela anda a volta
    inteira. É o defeito que a cadeia não vê: um editor que escreve a tabulação."""
    escreve: bool = False
    """Se, ao empacar, a tecla escreveu no controle (uma tabulação no texto)."""
    escondidos: list[str] = field(default_factory=list)
    """Os controles que receberam o foco pela tecla **sem um pixel à vista**, na ordem."""

    def passou(self) -> bool:
        return self.fecha and not self.empaca_em and not self.escondidos


def _nome_curto(widget: Any) -> str:
    return _nome_de(widget)[0] or type(widget).__name__


def _rolagens_no_topo(janela: Any) -> None:
    """Toda `QScrollArea` da tela no topo e à esquerda: como quem chega à área a encontra."""
    from PyQt6.QtWidgets import QApplication, QScrollArea

    for rolagem in janela.findChildren(QScrollArea):
        rolagem.verticalScrollBar().setValue(rolagem.verticalScrollBar().minimum())
        rolagem.horizontalScrollBar().setValue(rolagem.horizontalScrollBar().minimum())
    QApplication.processEvents()


LIMITE_DE_CLIQUES = 6
"""Quantos controles meio à vista o portão clica em cada rolagem que segue o foco."""

A_MOSTRA_MINIMA = 3
"""Quantos px de um controle cortado pela borda da vista o portão pede para clicá-lo."""


def _seguidores_de(rolagem: Any) -> list[Any]:
    """Os seguidores de foco da rolagem (`foco_a_vista.RolagemSegueOFoco`, suíte ou tronco)."""
    from PyQt6.QtCore import QObject

    return [o for o in rolagem.findChildren(QObject) if type(o).__name__ == "RolagemSegueOFoco"]


def _meio_a_vista(rolagem: Any) -> list[Any]:
    """Os controles da ``rolagem`` que o clique alcança e que a borda da vista corta.

    Com :data:`A_MOSTRA_MINIMA` px ou mais à mostra: onde um clique dá o foco a um controle que
    não está inteiro à vista.
    """
    from PyQt6.QtCore import QPoint, QRect, Qt

    conteudo = rolagem.widget()
    if conteudo is None:
        return []
    vista = rolagem.viewport()
    achados = []
    for controle in _focaveis(conteudo):
        if not controle.focusPolicy().value & Qt.FocusPolicy.ClickFocus.value:
            continue
        inteiro = QRect(controle.mapTo(vista, QPoint(0, 0)), controle.size())
        visivel = inteiro.intersected(vista.rect())
        if visivel.isEmpty():
            continue
        if (A_MOSTRA_MINIMA <= visivel.height() < inteiro.height() - 1
                or A_MOSTRA_MINIMA <= visivel.width() < inteiro.width() - 1):
            achados.append(controle)
    return achados


def _cliques_meio_a_vista(raiz: Any) -> list[dict[str, Any]]:
    """O mouse onde o usuário o usa: um clique em cada controle meio à vista.

    Nas rolagens que seguem o foco, até :data:`LIMITE_DE_CLIQUES` por rolagem, com as rolagens no
    topo. O crítico da fase 5 (ciclo 6) achou o seguidor rolando no clique: o Qt dá o foco no
    *pressionar*, antes de entregar o evento, e o *soltar* caía fora do controle -- 15 de 15
    cliques, um lance que ninguém jogou no Estudo, o rádio «Pretas» que não marcava. O clique é o
    dele: pressionar e soltar no mesmo ponto da janela, pelo `QWindow` (o despacho do Qt), 2 px
    para dentro da parte à vista, junto do corte. Um filtro no controle e nos filhos engole o
    pressionar e o soltar -- nenhuma ação roda -- e anota onde o soltar caiu; o foco o Qt dá antes
    dos filtros (`QApplication.notify`), e é ele que o seguidor ouve. No fim o ponteiro sai da
    janela: um controle da próxima área não nasce «sob o mouse».
    """
    from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QAbstractButton, QApplication, QScrollArea, QWidget

    alca = raiz.windowHandle()
    if alca is None:
        return []

    class _Engole(QObject):
        def __init__(self, alvo: Any) -> None:
            super().__init__()
            self.alvo = alvo
            self.soltar_dentro = False

        def eventFilter(self, objeto: Any, evento: Any) -> bool:  # noqa: N802 - assinatura do Qt
            tipo = evento.type()
            if tipo in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
                return True
            if tipo == QEvent.Type.MouseButtonRelease:
                ponto = evento.position().toPoint()
                if objeto is not self.alvo:
                    ponto = objeto.mapTo(self.alvo, ponto)
                self.soltar_dentro = self.alvo.rect().contains(ponto)
                return True
            return False

    cliques: list[dict[str, Any]] = []
    rolagens = [r for r in raiz.findChildren(QScrollArea) if r.isVisible() and _seguidores_de(r)]
    for rolagem in rolagens:
        _rolagens_no_topo(raiz)
        for controle in _meio_a_vista(rolagem)[:LIMITE_DE_CLIQUES]:
            _rolagens_no_topo(raiz)
            vista = rolagem.viewport()
            inteiro = QRect(controle.mapTo(vista, QPoint(0, 0)), controle.size())
            visivel = inteiro.intersected(vista.rect())
            if visivel.isEmpty():
                continue
            y = visivel.bottom() - 2 if inteiro.bottom() > visivel.bottom() else visivel.top() + 2
            ponto = vista.mapTo(raiz, QPoint(visivel.center().x(), y))
            barras = (rolagem.verticalScrollBar(), rolagem.horizontalScrollBar())
            # o foco longe do controle: o clique é o que o dá (a volta da tecla, ou o clique de
            # antes, pode tê-lo deixado nele, e aí o pressionar não troca o foco de ninguém)
            atual = QApplication.focusWidget()
            if atual is not None:
                atual.clearFocus()
                QApplication.processEvents()
            antes = [barra.value() for barra in barras]
            engole = _Engole(controle)
            vigiados = [controle, *controle.findChildren(QWidget)]
            for vigiado in vigiados:
                vigiado.installEventFilter(engole)
            try:
                QTest.mousePress(alca, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                 ponto)
                QApplication.processEvents()
                depois = [barra.value() for barra in barras]
                QTest.mouseRelease(alca, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                   ponto)
                QApplication.processEvents()
            finally:
                for vigiado in vigiados:
                    vigiado.removeEventFilter(engole)
            if isinstance(controle, QAbstractButton) and controle.isDown():
                controle.setDown(False)
            rolou = max(abs(d - a) for d, a in zip(depois, antes, strict=True))
            cliques.append({
                "controle": _nome_curto(controle),
                "classe": type(controle).__name__,
                "caixa_px": [inteiro.width(), inteiro.height()],
                "a_vista_px": [visivel.width(), visivel.height()],
                "rolou_px": rolou,
                "soltar_dentro": engole.soltar_dentro,
                "no_lugar": rolou == 0 and engole.soltar_dentro,
            })
    if cliques:
        QTest.mouseMove(alca, QPoint(-20, -20))
        QApplication.processEvents()
    _rolagens_no_topo(raiz)
    return cliques


def _rolagem_que_segue(controle: Any) -> Any:
    """A rolagem mais perto de ``controle`` que segue o foco (tem um seguidor), ou ``None``."""
    from PyQt6.QtWidgets import QScrollArea

    pai = controle.parentWidget()
    while pai is not None:
        if isinstance(pai, QScrollArea) and _seguidores_de(pai):
            conteudo = pai.widget()
            if conteudo is not None and conteudo.isAncestorOf(controle):
                return pai
        pai = pai.parentWidget()
    return None


def _inteiro_na_rolagem(rolagem: Any, controle: Any) -> bool:
    """O controle inteiro na vista da rolagem.

    Ou o começo dele, na direção em que ele não cabe (o que `foco_a_vista.mostrar` mostra).
    """
    from PyQt6.QtCore import QPoint, QRect

    vista = rolagem.viewport()
    ret = QRect(controle.mapTo(vista, QPoint(0, 0)), controle.size())
    visivel = ret.intersected(vista.rect())
    if visivel.isEmpty():
        return False
    alto = visivel.height() == ret.height() or (ret.height() > vista.height()
                                                 and visivel.top() == ret.top())
    largo = visivel.width() == ret.width() or (ret.width() > vista.width()
                                                and visivel.left() == ret.left())
    return alto and largo


MARGEM_DO_CLIQUE = 10
"""A quantos px da borda esquerda de uma linha à vista o clique com a ação cai."""

LINHAS_PARA_CLICAR = 2
"""Quantas linhas uma vista de itens precisa ter para o clique com a ação (uma para mudar de
linha)."""

LETRAS_DA_FILA = 3
"""Quantos caracteres uma linha da camada de texto precisa ter para entrar na fila da Revisão de
texto."""


def _linhas_inteiras_a_vista(vista: Any, excluir: int) -> Iterator[tuple[int, Any]]:
    """As linhas de ``vista`` inteiras à vista, fora ``excluir``, cada uma com um ponto dela."""
    from PyQt6.QtCore import QPoint, QRect

    modelo = vista.model()
    porta = vista.viewport()
    area = porta.visibleRegion().boundingRect()
    for linha in range(modelo.rowCount()):
        if linha == excluir:
            continue
        ret = vista.visualRect(modelo.index(linha, 0))
        ret = QRect(ret.left(), ret.top(), max(ret.width(), 1), ret.height())
        visivel = ret.intersected(area)
        if (ret.height() > 0 and visivel.height() == ret.height()
                and visivel.width() > MARGEM_DO_CLIQUE):
            yield linha, QPoint(visivel.left() + min(MARGEM_DO_CLIQUE, visivel.width() // 2),
                                ret.center().y())


def _linha_inteira_a_vista(vista: Any, excluir: int) -> tuple[int, Any] | None:
    """Uma linha de ``vista`` inteira à vista na janela, que não é ``excluir``, e um ponto dela."""
    return next(_linhas_inteiras_a_vista(vista, excluir), None)


FOLGA_DO_SOSSEGO = 100
"""Quantos ms o portão espera além do intervalo do duplo clique, para o foco que espera o mouse
sossegar aparecer (`foco_a_vista.mouse_sossegado`)."""

ESPERA_ENTRE_OS_CLIQUES = 80
"""Quantos ms o portão espera entre os dois cliques de um duplo clique -- o de uma pessoa, bem
dentro do intervalo do duplo clique."""

LINHAS_DO_DUPLO_CLIQUE = 6
"""Quantas linhas de cada vista de itens o duplo clique do portão percorre em cada extremo das
rolagens (`_duplos_cliques`)."""

ESPERA_ENTRE_AS_LINHAS = 150
"""Quantos ms o portão espera entre o clique numa linha e o duplo clique na vizinha -- antes do
sossego (`_duplos_cliques`)."""

PARES_DO_DUPLO_CLIQUE = 3
"""Quantos pares de linhas vizinhas o clique e o duplo clique percorrem em cada extremo, nos dois
sentidos (`_duplos_cliques`)."""


def _esperar(ms: int) -> None:
    """Espera ``ms`` com o laço de eventos rodando (o `QTest.qWait`, sem o `QTest`)."""
    from PyQt6.QtCore import QEventLoop, QTimer

    laco = QEventLoop()
    QTimer.singleShot(ms, laco.quit)
    laco.exec()


def _sossego() -> None:
    """Espera o mouse sossegar, com o laço de eventos rodando.

    O intervalo do duplo clique da plataforma e a :data:`FOLGA_DO_SOSSEGO`: o foco que o painel move
    no clique aparece quando o mouse sossega (crítico da fase 5, ciclo 8, o duplo clique).
    """
    from PyQt6.QtWidgets import QApplication

    dicas = QApplication.styleHints()
    intervalo = dicas.mouseDoubleClickInterval() if dicas is not None else 400
    _esperar(intervalo + FOLGA_DO_SOSSEGO)
    QApplication.processEvents()


def _clique_com_acao(janela: Any, ponto: Any) -> None:
    """Pressionar e soltar no mesmo ponto da janela pelo `QWindow`, sem filtro: a ação roda.

    Depois, o sossego do mouse (:func:`_sossego`): o que o painel e o seguidor fazem depois dele.
    """
    _clique_sem_sossego(janela, ponto)
    _sossego()


def _clique_sem_sossego(janela: Any, ponto: Any) -> None:
    """Pressionar e soltar no mesmo ponto da janela pelo `QWindow`, sem esperar o sossego."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    alca = janela.windowHandle()
    QTest.mousePress(alca, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, ponto)
    QApplication.processEvents()
    QTest.mouseRelease(alca, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, ponto)
    QApplication.processEvents()


def _duplo_clique(janela: Any, ponto: Any) -> tuple[Any, int | None]:
    """Um duplo clique pelo `QWindow` no ``ponto``; devolve o controle e a linha sob o segundo.

    O primeiro clique, a :data:`ESPERA_ENTRE_OS_CLIQUES`, e o segundo como a plataforma o entrega
    ao controle (:func:`_segundo_clique`). Depois, o sossego do mouse.
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    alca = janela.windowHandle()
    esquerdo, nenhum = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    QTest.mousePress(alca, esquerdo, nenhum, ponto)
    QApplication.processEvents()
    QTest.mouseRelease(alca, esquerdo, nenhum, ponto)
    QApplication.processEvents()
    _esperar(ESPERA_ENTRE_OS_CLIQUES)
    sob_no_segundo = janela.childAt(ponto)
    linha_no_segundo = _linha_sob(sob_no_segundo, janela, ponto)
    _segundo_clique(janela, ponto)
    _sossego()
    return sob_no_segundo, linha_no_segundo


def _segundo_clique(janela: Any, ponto: Any) -> None:
    """O segundo clique de um duplo clique pelo `QWindow` no ``ponto``, como a plataforma o entrega.

    O `QGuiApplication` marca o segundo pressionar como duplo clique e o manda à janela com um
    `MouseButtonDblClick` logo atrás; a `QWidgetWindow` guarda o controle sob o ponteiro -- o que
    recebe o duplo clique e o soltar -- e **não repassa esse pressionar a ele** (QTBUG-25831). O
    controle recebe pressionar, soltar, duplo clique, soltar: é o que o `QTest.mouseDClick` pelo
    `QWindow`, que passa por esse caminho, entrega (`test_teclado_tecla`), mas ele manda os dois
    cliques de uma vez, sem a espera entre eles; e o `QTest` põe o intervalo do duplo clique entre
    dois cliques dele, para nunca fazer um duplo clique por acaso. Então o pressionar vai à janela
    (o estado dos botões e o controle do soltar ficam os da plataforma), um filtro posto na
    aplicação logo antes -- o primeiro a ver o evento -- o engole no controle, como a
    `QWidgetWindow`, e o duplo clique vai à mão, na hora, ao controle que estava sob o ponteiro.
    Até o ciclo 10 da fase 5 o portão (e a sonda do crítico do ciclo 8, de que ele veio) mandava
    esse pressionar também ao controle: um botão baixado por ele clicava no soltar.
    """
    from PyQt6.QtCore import QEvent, QObject, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QWidget

    class _SoAJanela(QObject):
        """Engole o pressionar que chega a um controle: a `QWidgetWindow` não o repassaria."""

        def eventFilter(self, objeto: QObject | None, evento: QEvent | None) -> bool:  # noqa: N802
            return (evento is not None and evento.type() == QEvent.Type.MouseButtonPress
                    and isinstance(objeto, QWidget))

    alca = janela.windowHandle()
    aplicacao = QApplication.instance()
    esquerdo, nenhum = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    alvo = janela.childAt(ponto)
    filtro = _SoAJanela()
    if aplicacao is not None:
        aplicacao.installEventFilter(filtro)
    try:
        QTest.mousePress(alca, esquerdo, nenhum, ponto)
    finally:
        if aplicacao is not None:
            aplicacao.removeEventFilter(filtro)
    if alvo is not None:
        duplo = QMouseEvent(QEvent.Type.MouseButtonDblClick, QPointF(alvo.mapFrom(janela, ponto)),
                            QPointF(janela.mapToGlobal(ponto)), esquerdo, esquerdo, nenhum)
        QApplication.sendEvent(alvo, duplo)
    QApplication.processEvents()
    QTest.mouseRelease(alca, esquerdo, nenhum, ponto)
    QApplication.processEvents()


def _linha_sob(widget: Any, janela: Any, ponto: Any) -> int | None:
    """A linha da vista de itens sob o ``ponto`` da janela, se ``widget`` é a porta de uma."""
    from PyQt6.QtWidgets import QAbstractItemView

    vista = widget.parentWidget() if widget is not None else None
    if not isinstance(vista, QAbstractItemView):
        return None
    porta = vista.viewport()
    if porta is None or widget is not porta:
        return None
    return int(vista.indexAt(porta.mapFrom(janela, ponto)).row())


def _vistas_de_itens(painel: Any) -> list[Any]:
    """As vistas de itens da área (`QAbstractItemView`, fora os cabeçalhos) com o que clicar."""
    from PyQt6.QtWidgets import QAbstractItemView, QHeaderView

    return [
        v for v in painel.findChildren(QAbstractItemView)
        if v.isVisible() and not isinstance(v, QHeaderView) and v.model() is not None
        and v.model().rowCount() >= LINHAS_PARA_CLICAR
    ]


def _rolagens_no(janela: Any, extremo: str) -> None:
    """Toda `QScrollArea` da janela no ``extremo`` ("topo" ou "fim")."""
    from PyQt6.QtWidgets import QApplication, QScrollArea

    for rolagem in janela.findChildren(QScrollArea):
        barra = rolagem.verticalScrollBar()
        barra.setValue(barra.minimum() if extremo == "topo" else barra.maximum())
    QApplication.processEvents()


def _o_foco_que_sobra(vista: Any, foco: Any) -> dict[str, Any]:
    """O foco depois do clique na ``vista``: o nome, os px à vista, e se está à vista.

    **Inteiro** se ele está numa rolagem que segue o foco e não é a vista clicada (ou o começo
    dele, se não cabe); com algum pixel fora delas.
    """
    if foco is None:
        return {"foco": None, "a_vista": None, "regra": "nenhum controle com o foco"}
    visivel = foco.visibleRegion().boundingRect().intersected(foco.rect())
    registro: dict[str, Any] = {"foco": _nome_curto(foco),
                                "a_vista_px": [visivel.width(), visivel.height()]}
    rolagem = _rolagem_que_segue(foco)
    if rolagem is not None and foco is not vista and not vista.isAncestorOf(foco):
        registro.update(a_vista=_inteiro_na_rolagem(rolagem, foco),
                        regra="inteiro na rolagem que segue o foco")
    else:
        registro.update(a_vista=not visivel.isEmpty(), regra="algum pixel")
    return registro


def _quem(widget: Any) -> str | None:
    """O controle sob o ponteiro: o nome dele, e os de cima até o primeiro com nome (até três)."""
    if widget is None:
        return None
    partes: list[str] = []
    atual = widget
    while atual is not None and len(partes) < 3:  # noqa: PLR2004 - três degraus bastam para achar
        partes.append(_nome_curto(atual))
        if _nome_de(atual)[0]:
            break
        atual = atual.parentWidget()
    return " < ".join(partes)


def _cliques_com_acao(janela: Any, painel: Any) -> list[dict[str, Any]]:
    """O clique que deixa a ação rodar, e o foco que sobra depois dele: tem de estar à vista.

    O crítico da fase 5 (ciclo 7) achou o que `_cliques_meio_a_vista` não vê: a linha da tabela da
    Rotulagem e da Revisão de texto manda o foco à «Verdade da linha» no *pressionar*, e a guarda do
    mouse de então calava o seguidor ali -- a verdade ficava fora da vista (0x0 px a 1280x641 nas
    três peles) e o que se digitava ia para lá. O clique daquela função engole o pressionar e o
    soltar num filtro: nenhuma ação roda, e nenhum painel move o foco. Aqui, em cada vista de itens
    da área (`QAbstractItemView`, fora os cabeçalhos) com duas linhas ou mais, com as rolagens da
    janela no topo e depois no fim, um clique pelo `QWindow` numa linha inteira à vista e diferente
    da atual -- a ação roda: a linha muda, o painel move o foco --, e o foco que sobra tem de estar
    à vista: **inteiro** se ele está numa rolagem que segue o foco e não é a vista clicada (ou o
    começo dele, se não cabe), com algum pixel fora delas. Uma vista de itens com linhas e nenhuma
    linha inteira à vista nos dois extremos também não passa: o clique não foi medido.
    """
    from PyQt6.QtWidgets import QApplication

    if painel is None or janela.windowHandle() is None:
        return []
    cliques: list[dict[str, Any]] = []
    for vista in _vistas_de_itens(painel):
        medidos = 0
        for extremo in ("topo", "fim"):
            _rolagens_no(janela, extremo)
            achada = _linha_inteira_a_vista(vista, vista.currentIndex().row())
            if achada is None:
                continue
            linha, ponto = achada
            anterior = QApplication.focusWidget()
            if anterior is not None:
                anterior.clearFocus()
                QApplication.processEvents()
            _clique_com_acao(janela, vista.viewport().mapTo(janela, ponto))
            medidos += 1
            registro: dict[str, Any] = {"controle": _nome_curto(vista), "rolagem": extremo,
                                        "linha": linha, "linha_depois": vista.currentIndex().row()}
            registro.update(_o_foco_que_sobra(vista, QApplication.focusWidget()))
            cliques.append(registro)
        if not medidos:
            cliques.append({"controle": _nome_curto(vista), "rolagem": "topo e fim", "linha": None,
                            "foco": None, "a_vista": False,
                            "regra": "nenhuma linha inteira à vista: o clique não foi medido"})
    _rolagens_no_topo(janela)
    return cliques


def _duplos_cliques(janela: Any, painel: Any) -> list[dict[str, Any]]:
    """O duplo clique numa linha: o segundo clique cai onde o primeiro caiu.

    O crítico da fase 5 (ciclo 8) achou o que o clique com a ação não vê, porque ele é um clique
    só: a rolagem que mostrava o foco que o painel moveu no clique vinha logo depois do soltar e
    mexia o conteúdo debaixo do ponteiro parado -- na Rotulagem, com a rolagem no fim, o segundo
    clique na linha 4 caía em «Aceitar leitura» e aceitava uma leitura que ninguém aceitou. Aqui, em
    cada vista de itens da área com duas linhas ou mais, com as rolagens no topo e depois no fim,
    um duplo clique (:func:`_duplo_clique`) em cada linha inteira à vista e diferente da atual, até
    :data:`LINHAS_DO_DUPLO_CLIQUE` por extremo, uma depois da outra: o controle e a linha sob o
    ponteiro no segundo clique têm de ser os do primeiro, e o foco que sobra, depois de o mouse
    sossegar, tem de estar à vista (:func:`_o_foco_que_sobra`). Uma linha só não bastava: na
    Rotulagem o cartão acima da tabela muda de altura com a linha, e a tabela deslizava uma linha
    sob o ponteiro parado só entre duas linhas de cartões de alturas diferentes (construtor, ciclo
    9). E, em cada extremo, o clique numa linha e o duplo clique na vizinha
    :data:`ESPERA_ENTRE_AS_LINHAS` ms depois, antes do sossego, em até :data:`PARES_DO_DUPLO_CLIQUE`
    pares nos dois sentidos (:func:`_um_clique_e_um_duplo`): com a barra no começo e a folga da
    âncora posta, o clique novo a tirava no pressionar, e o segundo clique caía na linha de baixo
    (crítico da fase 5, ciclo 9, o não bloqueante 1). Uma vista com linhas e nenhuma linha inteira
    à vista nos dois extremos também não passa: o duplo clique não foi medido.
    """
    if painel is None or janela.windowHandle() is None:
        return []
    duplos: list[dict[str, Any]] = []
    for vista in _vistas_de_itens(painel):
        medidos = 0
        for extremo in ("topo", "fim"):
            clicadas: set[int] = set()
            while len(clicadas) < LINHAS_DO_DUPLO_CLIQUE:
                _rolagens_no(janela, extremo)
                atual = vista.currentIndex().row()
                achada = next((a for a in _linhas_inteiras_a_vista(vista, atual)
                               if a[0] not in clicadas), None)
                if achada is None:
                    break
                linha, ponto = achada
                clicadas.add(linha)
                duplos.append(_um_duplo_clique(janela, vista, extremo, linha, ponto))
                medidos += 1
            _rolagens_no(janela, extremo)
            vistas = [linha for linha, _ponto in _linhas_inteiras_a_vista(vista, -1)]
            pares = [(a, b) for a, b in itertools.pairwise(vistas) if b == a + 1]
            for a, b in pares[:PARES_DO_DUPLO_CLIQUE]:
                for primeira, segunda in ((a, b), (b, a)):
                    registro = _um_clique_e_um_duplo(janela, vista, extremo, primeira, segunda)
                    if registro is not None:
                        duplos.append(registro)
                        medidos += 1
        if not medidos:
            duplos.append({"controle": _nome_curto(vista), "rolagem": "topo e fim", "linha": None,
                           "no_lugar": False, "foco": None, "a_vista": False,
                           "regra": "nenhuma linha inteira à vista: o duplo clique não foi medido"})
    _rolagens_no_topo(janela)
    return duplos


def _um_duplo_clique(janela: Any, vista: Any, extremo: str, linha: int, ponto: Any
                     ) -> dict[str, Any]:
    """O duplo clique na ``linha`` de ``vista`` (no ``ponto`` da porta dela), o foco antes fora."""
    from PyQt6.QtWidgets import QApplication

    anterior = QApplication.focusWidget()
    if anterior is not None:
        anterior.clearFocus()
        QApplication.processEvents()
    na_janela = vista.viewport().mapTo(janela, ponto)
    sob = janela.childAt(na_janela)
    sob_no_segundo, linha_no_segundo = _duplo_clique(janela, na_janela)
    registro: dict[str, Any] = {
        "controle": _nome_curto(vista), "rolagem": extremo, "linha": linha,
        "linha_depois": vista.currentIndex().row(), "sob_o_ponteiro": _quem(sob),
        "sob_o_ponteiro_no_segundo": _quem(sob_no_segundo),
        "linha_no_segundo": linha_no_segundo,
        "no_lugar": sob_no_segundo is sob and linha_no_segundo == linha,
    }
    registro.update(_o_foco_que_sobra(vista, QApplication.focusWidget()))
    return registro


def _um_clique_e_um_duplo(janela: Any, vista: Any, extremo: str, primeira: int, segunda: int
                          ) -> dict[str, Any] | None:
    """O clique numa linha e o duplo clique na vizinha antes do sossego, as rolagens no ``extremo``.

    O clique na ``primeira`` e, :data:`ESPERA_ENTRE_AS_LINHAS` ms depois, o duplo clique na
    ``segunda`` -- onde ela está então, que é o que uma pessoa vê. None se uma das duas não está
    inteira à vista na hora do clique dela.
    """
    from PyQt6.QtWidgets import QApplication

    _rolagens_no(janela, extremo)
    anterior = QApplication.focusWidget()
    if anterior is not None:
        anterior.clearFocus()
        QApplication.processEvents()
    achada = next((p for linha, p in _linhas_inteiras_a_vista(vista, -1) if linha == primeira),
                  None)
    if achada is None:
        return None
    _clique_sem_sossego(janela, vista.viewport().mapTo(janela, achada))
    _esperar(ESPERA_ENTRE_AS_LINHAS)
    achada = next((p for linha, p in _linhas_inteiras_a_vista(vista, -1) if linha == segunda),
                  None)
    if achada is None:
        _sossego()
        return None
    na_janela = vista.viewport().mapTo(janela, achada)
    sob = janela.childAt(na_janela)
    sob_no_segundo, linha_no_segundo = _duplo_clique(janela, na_janela)
    registro: dict[str, Any] = {
        "controle": _nome_curto(vista), "rolagem": extremo, "linha": segunda,
        "clique_antes": primeira, "linha_depois": vista.currentIndex().row(),
        "sob_o_ponteiro": _quem(sob), "sob_o_ponteiro_no_segundo": _quem(sob_no_segundo),
        "linha_no_segundo": linha_no_segundo,
        "no_lugar": sob_no_segundo is sob and linha_no_segundo == segunda,
    }
    registro.update(_o_foco_que_sobra(vista, QApplication.focusWidget()))
    return registro


LINHAS_DA_FILA = 12
"""Quantas linhas da camada de texto da página do portão a fila da Revisão de texto recebe."""


def _revisao_com_uma_fila(janela: Any, pdf: Path | None, pagina: int) -> dict[str, Any]:
    """A Revisão de texto com uma fila: a tabela «Dúvidas do livro» com linhas, como ao trabalhar.

    O portão não importa o livro (o OCR de uma importação pesa, e o que se mede aqui é a janela), e
    sem importação a fila fica vazia: nenhuma linha para o clique com a ação (`_cliques_com_acao`),
    onde o crítico da fase 5 (ciclo 7) achou a verdade fora da vista. A fila é **de mentira**, como
    as 40 bases do diálogo de bases: as primeiras :data:`LINHAS_DA_FILA` linhas da camada de texto
    da página do portão, cada uma um item em dúvida com o retângulo e o texto dela, entregues ao
    painel como a janela entrega uma importação (`_importado`).
    """
    if pdf is None or not Path(pdf).exists():
        return {"medida": False,
                "motivo": "sem livro: a Revisão de texto é medida com a fila vazia"}
    try:
        import pymupdf

        from caissa.ui.views.revisao_de_texto import PainelDeRevisaoDeTexto
    except Exception as exc:  # noqa: BLE001 - sem a suíte não há aba
        return {"medida": False, "motivo": f"a aba Revisão de texto não importa: {exc}"}
    from types import SimpleNamespace

    painel = janela.findChild(PainelDeRevisaoDeTexto)
    if painel is None:
        return {"medida": False, "motivo": "a janela não tem a aba Revisão de texto"}
    linhas: list[tuple[tuple[float, float, float, float], str]] = []
    with pymupdf.open(str(pdf)) as documento:
        for bloco in documento[pagina].get_text("dict")["blocks"]:
            for linha in bloco.get("lines", []):
                texto = " ".join(s["text"] for s in linha["spans"]).strip()
                if len(texto) >= LETRAS_DA_FILA:
                    linhas.append((tuple(linha["bbox"]), texto))
    itens = [
        SimpleNamespace(page_index=pagina, rect=rect, kind="paragraph", decision="review",
                        reasons=("portão do teclado: uma linha da camada de texto posta na fila",),
                        text=texto, engine="camada", score=0.5, alternatives=())
        for rect, texto in linhas[:LINHAS_DA_FILA]
    ]
    if painel.pdf is None:
        painel.abrir(Path(pdf))
    relatorio = SimpleNamespace(review_items=itens, ocr_traces={}, pages=[pagina])
    painel._importado(SimpleNamespace(report=relatorio))
    return {
        "medida": True,
        "pagina": pagina,
        "itens": len(itens),
        "linhas": painel.table.rowCount(),
        "fila": (f"de mentira: as primeiras {LINHAS_DA_FILA} linhas da camada de texto da página, "
                 "cada uma um item em dúvida"),
    }


def _volta_da_tecla(janela: Any, focaveis: Sequence[Any], *, de_volta: bool = False,
                    no_topo: bool = True) -> VoltaDaTecla:
    """Anda a janela com a **tecla** de verdade, como o teclado faz: o `Tab`, ou o `Shift+Tab`.

    `QTest.keyClick` no controle que tem o foco, do primeiro da cadeia até voltar a ele.

    **Cada volta começa com as rolagens no topo** (`no_topo`, :func:`_rolagens_no_topo`), como quem
    chega à área as encontra. O crítico da fase 5 (ciclo 5) mostrou o preço de não o fazer: a volta
    do `Shift+Tab` corria logo depois da do `Tab`, com as rolagens já descidas por ela, e o foco que
    entra numa rolagem vindo de fora -- a 0x0 px no Resultado e na Galeria das três peles com a
    rolagem no topo -- aparecia à vista; o portão dizia PASSOU até com o conserto do ciclo 4
    desfeito.

    **É a pergunta que `_volta_do_tab` não faz, e o crítico da fase 5 (ciclo 4) mostrou o
    preço.** A cadeia dizia «a tabela, o cartão, as ações» na Revisão de texto, e a tecla parava
    no campo da verdade, um `QPlainTextEdit` que guarda o `Tab` e escreve tabulações nele: as
    figurinas e as seis ações nunca eram alcançadas. E, de volta, o `Shift+Tab` das ações punha o
    foco numa figurina abaixo da dobra do cartão, com 0×0 px à vista: a rolagem só segue o foco
    que anda dentro dela. A tecla passa pelos filtros de evento e pelo próprio controle, e é isso
    que se quer medir aqui; à vista é ter alguma região visível na tela (`visibleRegion`). O que
    a tecla escreveu é desfeito.
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    volta = VoltaDaTecla()
    if not focaveis:
        volta.fecha = True
        return volta
    tecla, modificador = ((Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier) if de_volta
                          else (Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier))
    if no_topo:
        _rolagens_no_topo(janela)
    focaveis[0].setFocus(Qt.FocusReason.TabFocusReason)
    QApplication.processEvents()
    partida = janela.focusWidget()
    if partida is None:
        volta.empaca_em = "(nenhum foco)"
        return volta
    vistos = {id(partida)}
    parado = 0
    for _ in range(TETO_DE_VOLTAS):
        atual = janela.focusWidget()
        antes = _texto_de(atual)
        QTest.keyClick(atual, tecla, modificador)
        QApplication.processEvents()
        seguinte = janela.focusWidget()
        if seguinte is atual:
            depois = _texto_de(atual)
            if antes is not None and depois != antes:
                documento = getattr(atual, "document", None)
                if documento is not None:
                    documento().undo()
                volta.empaca_em, volta.escreve = _nome_curto(atual), True
                break
            parado += 1
            if parado >= TECLADAS_NUMA_LISTA:
                volta.empaca_em = _nome_curto(atual)
                break
            continue
        parado = 0
        if seguinte is None:
            volta.empaca_em = "(o foco saiu da janela)"
            break
        if seguinte.visibleRegion().isEmpty():
            volta.escondidos.append(_nome_curto(seguinte))
        if seguinte is partida:
            volta.fecha = True
            break
        vistos.add(id(seguinte))
    volta.alcancados = len(vistos)
    return volta


def peles_registradas(caminho_do_tronco: Path = TRONCO) -> list[str]:
    """Os nomes das peles que o produto registra, na ordem do menu. Lidos de `ui/pele.PELES`.

    **Lidos, e não escritos aqui** (F9-C9). O ciclo 9 reprovou porque este portão media **uma**
    das três peles que `Ver ▸ Aparência` oferece: ele herdava `CVOFF_SKIN` do ambiente e publicava
    `PASSOU` sem dizer de qual pele estava falando -- e o mesmo comando, na pele ao lado, devolvia
    `REPROVOU` com 36 controles anunciados como `-`, `+`, `◀`, `▶`, `|◀`, `▶|`. Uma lista escrita
    aqui teria a mesma doença um ciclo depois: quem registrasse a quarta pele não viria mexer no
    arnês. A fonte é a do produto, e é a mesma que o menu lê.
    """
    _preparar(caminho_do_tronco)
    from chess_diagram_ocr.ui import pele

    return [registro.nome for registro in pele.PELES]


# ------------------------------------------------------ os doze diálogos (portão do ciclo 12)


def dialogos_registrados(caminho_do_tronco: Path = TRONCO) -> list[str]:
    """Os `QDialog` que o produto define, em ordem alfabética. De `qt.dialogos_do_produto`.

    **Lidos, e não escritos aqui**, pela razão exata que fez `peles_registradas` existir
    (F9-C9) e que reprovou este portão no ciclo 11 (F9-C11). O portão andava por `janela.abas`
    -- as seis abas da janela principal -- e publicava `0 sem nome` sem dizer que era da janela
    principal; a mesma régua, aplicada aos diálogos, devolvia **11 controles sem nome
    acessível**, dois deles no campo da paleta de comandos (`Ctrl+Shift+P`), que é a superfície
    de quem usa o teclado. Uma lista de diálogos escrita aqui teria a mesma doença um ciclo
    depois: quem acrescentar o décimo terceiro não vem mexer no arnês.

    A varredura do produto lê a árvore sintática de `chess_diagram_ocr/qt/*.py` e **não importa
    o PyQt6**, o que faz `RECEITAS` ser comparável com ela no venv desta suíte, que não tem
    binding de Qt nenhum -- ver `tests/unit/ui/test_dialogos.py`.
    """
    _preparar(caminho_do_tronco)
    from chess_diagram_ocr import qt

    return list(qt.dialogos_do_produto())


@dataclass
class _Sala:
    """A janela viva e os painéis de onde os diálogos nascem. Só existe para as `RECEITAS`."""

    janela: Any
    texto: Any = None
    """`PainelDeTexto`: é dele que `JanelaDeBusca` é filha, e é a folha que ela procura."""

    estudo: Any = None
    """`PainelDeEstudo`: as três janelas privadas de `Estudo` são filhas dele."""

    galeria: Any = None
    """`PainelDaGaleria`: `DialogoDePartidas` recebe o `GalleryModel` que mora aqui."""


def _dialogo_de_colar(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.sala_arquivos import JanelaDeColar

    return [("JanelaDeColar (Estudo | Colar)", JanelaDeColar(sala.estudo, lambda _t: None))]


def _dialogo_de_colecao(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.sala_arquivos import _JanelaDeColecao

    return [
        (
            "_JanelaDeColecao (Estudo | Abrir PGN)",
            _JanelaDeColecao(sala.estudo, "colecao.pgn", [], lambda _e: None),
        )
    ]


def _dialogo_de_partidas_da_posicao(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr import estudo_partidas
    from chess_diagram_ocr.qt.sala_partidas import _JanelaDePartidas

    resposta = estudo_partidas.consultar(None, "")
    return [("_JanelaDePartidas (Estudo | Partidas)", _JanelaDePartidas(sala.estudo, resposta))]


def _dialogo_de_busca(sala: _Sala) -> list[tuple[str, Any]]:
    """As **duas** formas da mesma janela: achar, e achar e substituir.

    Duas linhas para uma classe porque são duas telas: a segunda acrescenta `Trocar por` ao
    lado de `Achar`, e foi esse par de `QLineEdit` sem nome, lado a lado, que o ciclo 11
    nomeou como o pior caso -- quem não vê a tela não distingue um do outro.
    """
    from chess_diagram_ocr.qt.painel_de_texto import JanelaDeBusca

    return [
        ("JanelaDeBusca (Achar no texto)", JanelaDeBusca(sala.texto)),
        ("JanelaDeBusca (substituindo)", JanelaDeBusca(sala.texto, substituindo=True)),
    ]


def _dialogo_da_paleta(sala: _Sala) -> list[tuple[str, Any]]:
    """Aberta **pelo caminho do produto** (`paleta.abrir`), que é o que `Ctrl+Shift+P` chama."""
    from chess_diagram_ocr.qt import paleta

    janela = paleta.abrir(sala.janela, sala.janela._comandos())
    return [("JanelaDaPaleta (Ctrl+Shift+P)", janela)]


def _dialogo_de_atalhos(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.legenda import JanelaDeAtalhos

    return [("JanelaDeAtalhos (Ver | Atalhos)", JanelaDeAtalhos(sala.janela))]


def _dialogo_de_configuracoes(sala: _Sala) -> list[tuple[str, Any]]:
    """Ferramentas ▸ Configurações…: uma aba por seção de `settings.Settings`.

    Sem `ao_salvar`, o botão Salvar só fecha -- o arnês não grava preferência de ninguém.
    """
    from chess_diagram_ocr.qt.dialogo_de_configuracoes import DialogoDeConfiguracoes

    return [
        (
            "DialogoDeConfiguracoes (Ferramentas | Configurações…)",
            DialogoDeConfiguracoes(sala.janela),
        )
    ]


def _dialogo_de_estatisticas(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.painel_do_dataset import JanelaDeEstatisticas

    corpo = "classes:\n  peao: 1234\nsplits:\n  treino: 100"
    return [("JanelaDeEstatisticas (Dataset)", JanelaDeEstatisticas(corpo, sala.janela))]


BASES_DE_MENTIRA = 40
"""Quantas bases o diálogo «Base de partidas» recebe na segunda tela: a lista rola, e a caixa que
recebe o foco de fora (o Shift+Tab de «Marcar todas», abaixo dela) tem de ficar à vista -- o crítico
da fase 5 (ciclo 5) disse que não o mediu «com bases bastantes para rolar»."""


def _dialogo_de_bases(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.dialogos import DialogoDeBases

    pasta = _pasta_descartavel()
    for k in range(BASES_DE_MENTIRA):
        (pasta / f"base_{k:02d}.pgn").write_bytes(b"x" * (1000 + k))
    return [
        ("DialogoDeBases (Estudo | Bases)", DialogoDeBases(sala.janela)),
        (f"DialogoDeBases com {BASES_DE_MENTIRA} bases",
         DialogoDeBases(sala.janela, folder=pasta, nota=lambda _bases: "")),
    ]


def _dialogo_de_escopo(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.dialogos import DialogoDeEscopo

    return [("DialogoDeEscopo (Galeria | Varrer)", DialogoDeEscopo(sala.janela))]


def _dialogo_de_partidas_da_base(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.dialogos import DialogoDePartidas

    modelo = getattr(sala.galeria, "model", None)
    return [
        ("DialogoDePartidas (Galeria | Partidas)", DialogoDePartidas(sala.janela, modelo=modelo))
    ]


def _dialogo_de_treino(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.dialogos import DialogoDeTreino

    return [("DialogoDeTreino (Dataset | Treinar)", DialogoDeTreino(sala.janela))]


def _controlador_de_treino(sala: _Sala) -> list[tuple[str, Any]]:
    """O `QDialog` que **nunca é mostrado** -- e é por isso que ele aparece com zero focáveis.

    O docstring dele diz o motivo: *"Um `QDialog` só para ter sinais -- ele nunca é mostrado;
    quem aparece é o `DialogoDeTreino`"*. A herança existe porque a thread do treino precisa
    falar com widget, e no Qt isso é sinal. **Ele continua na conta de propósito**: uma
    exceção calada no arnês é como a lista de peles voltaria a ter dois terços do produto. A
    linha `0 focáveis` no relatório é a resposta certa, e ela se lê sozinha.
    """
    from chess_diagram_ocr.qt.dialogos import ControladorDeTreino

    return [
        (
            "ControladorDeTreino (nunca mostrado)",
            ControladorDeTreino(sala.janela, pedido=lambda: None),
        )
    ]


def _pasta_descartavel() -> Path:
    """Onde o diálogo que grava (ou só lê) arquivo aponta: nunca os dados de quem roda o portão."""
    import atexit
    import shutil

    pasta = Path(tempfile.mkdtemp(prefix="portao_teclado_"))
    atexit.register(shutil.rmtree, pasta, ignore_errors=True)
    return pasta


def _caminhos_do_dataset(pasta: Path) -> tuple[Path, Path, Path]:
    return pasta / "labels.csv", pasta / "samples", pasta / "splits.csv"


def _dialogo_da_arvore(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.arvore_de_aberturas import DialogoDaArvore

    arvore = _pasta_descartavel() / "aberturas.sqlite"
    return [("DialogoDaArvore (Estudo | Árvore)", DialogoDaArvore(sala.janela, arvore=arvore))]


def _dialogo_da_fila(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.fila_de_livros import DialogoDaFila

    pasta = _pasta_descartavel()
    dialogo = DialogoDaFila(sala.janela, destino=pasta / "PGN", pasta_inicial=pasta)
    return [("DialogoDaFila (Fila de livros)", dialogo)]


def _dialogo_da_profundidade(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.analise_da_partida import DialogoDaProfundidade

    dialogo = DialogoDaProfundidade(sala.estudo, lances=1)
    return [("DialogoDaProfundidade (Estudo | Analisar)", dialogo)]


def _dialogo_de_busca_de_partidas(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.busca_de_partidas import DialogoDeBusca

    indice = _pasta_descartavel() / "indice.sqlite"
    dialogo = DialogoDeBusca(sala.janela, indice=indice)
    return [("DialogoDeBusca (Estudo | Buscar partidas)", dialogo)]


def _dialogo_do_lote(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.lote_de_diagramas import DialogoDoLote
    from chess_diagram_ocr.ui.lote_de_diagramas import ItemDoLote

    itens = (ItemDoLote(fen="8/8/8/8/8/8/8/K6k", livro="livro", pagina=1, diagrama=1),)
    dialogo = DialogoDoLote(sala.janela, itens=itens, pasta=_pasta_descartavel())
    return [("DialogoDoLote (Exportar em lote)", dialogo)]


def _dialogo_do_motor(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.preferencias import DialogoDoMotor

    dialogo = DialogoDoMotor(sala.estudo, memoria_mb=8192, nucleos=8)
    return [("DialogoDoMotor (Motor | Opções)", dialogo)]


def _dialogo_da_analise(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.analise_da_partida import JanelaDaAnalise

    dialogo = JanelaDaAnalise(sala.estudo, [], ir_para=lambda _p: None)
    return [("JanelaDaAnalise (Estudo | Análise)", dialogo)]


def _dialogo_de_correcao_no_livro(sala: _Sala) -> list[tuple[str, Any]]:
    """Sem caderno: ele só é lido nos botões, e o portão não aperta botão nenhum."""
    from chess_diagram_ocr.qt.correcao_no_livro import JanelaDeCorrecaoNoLivro

    dialogo = JanelaDeCorrecaoNoLivro(sala.texto, None)
    return [("JanelaDeCorrecaoNoLivro (Texto | Corrigir)", dialogo)]


def _dialogo_de_importacao(sala: _Sala) -> list[tuple[str, Any]]:
    from chess_diagram_ocr.qt.importador_de_imagens import JanelaDeImportacao

    pasta = _pasta_descartavel()
    dialogo = JanelaDeImportacao(
        sala.janela,
        caminhos=lambda: _caminhos_do_dataset(pasta),
        modelo=lambda: pasta / "modelo.pt",
        diretorio_dos_lotes=pasta / "importacao",
        arquivo_de_marcas=pasta / "marcas.json",
    )
    return [("JanelaDeImportacao (Dataset | Importar)", dialogo)]


def _dialogo_de_treino_de_taticas(sala: _Sala) -> list[tuple[str, Any]]:
    """Com um exercício, porque o produto não abre a janela sem nenhum. Sem motor."""
    from chess_diagram_ocr import taticas
    from chess_diagram_ocr.qt.painel_de_treino import JanelaDeTreino

    exercicio = taticas.Exercicio(
        fen="6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1",
        lances=("Rd8#",),
        procedencia=taticas.Procedencia(livro="livro", pagina=0, diagrama=0),
    )
    dialogo = JanelaDeTreino(sala.estudo, exercicios=[exercicio])
    return [("JanelaDeTreino (Estudo | Treinar táticas)", dialogo)]


def _dialogo_do_cabecalho(sala: _Sala) -> list[tuple[str, Any]]:
    import chess.pgn
    from chess_diagram_ocr.qt.sala_cabecalho import JanelaDoCabecalho

    dialogo = JanelaDoCabecalho(sala.estudo, chess.pgn.Game().headers, lambda _d: None)
    return [("JanelaDoCabecalho (Estudo | Cabeçalho)", dialogo)]


def _dialogo_do_modelo_de_marcas(sala: _Sala) -> list[tuple[str, Any]]:
    """Aberta por `abrir`, como o produto. Nenhum treino começa sem o botão."""
    from chess_diagram_ocr.qt.treino_de_marcas import JanelaDoModeloDeMarcas

    pasta = _pasta_descartavel()
    dialogo = JanelaDoModeloDeMarcas(
        sala.janela,
        caminhos=lambda: _caminhos_do_dataset(pasta),
        anotacoes=pasta / "marcas.json",
        teste=pasta / "teste.json",
        modelo_instalado=lambda: pasta / "marcas.pt",
        experimentos=pasta / "experimentos",
    )
    dialogo.abrir()
    return [("JanelaDoModeloDeMarcas (Modelo de marcas)", dialogo)]


def _dialogo_dos_que_faltam(sala: _Sala) -> list[tuple[str, Any]]:
    """O dono é o `LivroComPgn`; a lista só lê dele a janela-mãe e o índice do PGN."""
    from types import SimpleNamespace

    from chess_diagram_ocr import livro_com_pgn as lp
    from chess_diagram_ocr.qt.livro_com_pgn import _ListaDosQueFaltam

    dono = SimpleNamespace(_pai=sala.janela, indice=SimpleNamespace(nos=[]))
    faltam = [lp.DiagramaDoLivro(pagina=1, legenda="Diagrama 1", fen="8/8/8/8/8/8/8/K6k w - - 0 1")]
    return [("_ListaDosQueFaltam (Livro | Faltam)", _ListaDosQueFaltam(dono, faltam))]


RECEITAS: dict[str, Any] = {
    "ControladorDeTreino": _controlador_de_treino,
    "DialogoDeBases": _dialogo_de_bases,
    "DialogoDeConfiguracoes": _dialogo_de_configuracoes,
    "DialogoDeEscopo": _dialogo_de_escopo,
    "DialogoDePartidas": _dialogo_de_partidas_da_base,
    "DialogoDeTreino": _dialogo_de_treino,
    "JanelaDaPaleta": _dialogo_da_paleta,
    "JanelaDeAtalhos": _dialogo_de_atalhos,
    "JanelaDeBusca": _dialogo_de_busca,
    "JanelaDeEstatisticas": _dialogo_de_estatisticas,
    "DialogoDaArvore": _dialogo_da_arvore,
    "DialogoDaFila": _dialogo_da_fila,
    "DialogoDaProfundidade": _dialogo_da_profundidade,
    "DialogoDeBusca": _dialogo_de_busca_de_partidas,
    "DialogoDoLote": _dialogo_do_lote,
    "DialogoDoMotor": _dialogo_do_motor,
    "JanelaDaAnalise": _dialogo_da_analise,
    "JanelaDeColar": _dialogo_de_colar,
    "JanelaDeCorrecaoNoLivro": _dialogo_de_correcao_no_livro,
    "JanelaDeImportacao": _dialogo_de_importacao,
    "JanelaDeTreino": _dialogo_de_treino_de_taticas,
    "JanelaDoCabecalho": _dialogo_do_cabecalho,
    "JanelaDoModeloDeMarcas": _dialogo_do_modelo_de_marcas,
    "_JanelaDeColecao": _dialogo_de_colecao,
    "_JanelaDePartidas": _dialogo_de_partidas_da_posicao,
    "_ListaDosQueFaltam": _dialogo_dos_que_faltam,
}
"""`nome da classe -> como abri-la para medir`. **As chaves são cobradas contra o produto.**

Uma receita monta o diálogo com o mínimo que ele precisa para existir na tela, e devolve uma ou
mais telas: `JanelaDeBusca` devolve duas, porque `Achar` e `Achar e substituir` são duas telas da
mesma classe e a segunda é a que tem os dois `QLineEdit` lado a lado.

**Esta tabela não é a lista de diálogos** -- a lista é `dialogos_registrados()`, que sai do
produto. Esta é a metade que o arnês precisa saber e que ninguém consegue derivar: com que
argumentos a janela abre. Quando o décimo terceiro diálogo entrar no produto,
`_medir_os_dialogos` levanta nomeando-o e `tests/unit/ui/test_dialogos.py` cai -- por
construção, e não por alguém lembrar."""


def _sala_de_dialogos(janela: Any) -> _Sala:
    """Acha, dentro da janela viva, os painéis de onde os diálogos nascem."""
    from chess_diagram_ocr.qt.painel_da_galeria import PainelDaGaleria
    from chess_diagram_ocr.qt.painel_de_estudo import PainelDeEstudo
    from chess_diagram_ocr.qt.painel_de_texto import PainelDeTexto

    return _Sala(
        janela=janela,
        texto=janela.findChild(PainelDeTexto),
        estudo=janela.findChild(PainelDeEstudo),
        galeria=janela.findChild(PainelDaGaleria),
    )


SABOTAGENS = ("foco", "tabela", "clique", "guarda", "ponteiro", "soltar", "ancora", "folga", "piso")
"""As sabotagens do teclado, cada uma um defeito que o crítico da fase 5 achou (ciclos 4 a 7), ou o
construtor nos ciclos 8 e 9, e que o portão tem de reprovar: ``foco`` desliga todo seguidor de foco
das rolagens (`foco_a_vista`, da suíte e do tronco) -- o foco que entra numa rolagem de fora volta
a cair fora da vista; ``tabela`` devolve o Tab à tabela «Linhas da página» da Rotulagem -- com a
página reconhecida, a tecla volta a não sair do laço; ``clique`` devolve os dois seguidores ao ciclo
6, que rolava no pressionar (`veio_do_mouse` e `no_meio_do_clique` falsos) -- a rolagem volta a se
mexer entre o pressionar e o soltar, e o clique se perde; ``guarda`` os devolve ao ciclo 7, em que
todo foco com um botão apertado era do mouse -- o foco que o painel manda à «Verdade da linha» no
clique da tabela volta a ficar fora da vista; ``ponteiro`` os devolve à primeira versão do ciclo 8,
que perguntava ao ponteiro (o `underMouse`) e não à razão do foco -- a marca «sob o mouse» que os
cliques engolidos deixam na verdade (o ponteiro sai da janela sem o evento de saída) faz o foco
que o painel manda a ela parecer do clique, e ela fica meio à vista; ``soltar`` os devolve ao ciclo
8, que mostrava o foco do painel logo depois do soltar (o intervalo do duplo clique a 0) -- o
conteúdo se mexe debaixo do ponteiro antes do segundo clique de um duplo clique; ``ancora`` tira
a âncora da tabela da Rotulagem (o `foco_a_vista.ancorar` que ela chama no clique numa linha) -- o
cartão acima dela muda de altura com a linha, e a tabela desliza uma linha sob o ponteiro entre os
dois cliques. Esta só reprova numa página em que o cartão muda de altura entre as linhas à vista: a
Gallagher p. 51 (``--pagina 51``) sim; na p. 6 do Kemeri os cartões dessas linhas têm a mesma
altura, e nada desliza (medido no ciclo 9). ``folga`` devolve à âncora o `segurar` do ciclo 9, que
soltava primeiro: com a barra no começo e a folga posta, o clique numa linha antes do sossego a
tirava no pressionar, e o segundo clique do duplo clique na vizinha caía na linha de baixo (o não
bloqueante 1 do crítico, ciclo 9); ``piso`` tira o piso da âncora: com o conteúdo que cabe na vista,
o cartão que cresce desce a tabela sob o ponteiro. As duas pedem a tabela à vista com a barra no
começo -- uma janela alta (a 1280 px de largura, ~1.600 px) -- e a página da Gallagher."""

_PASSADA: dict[str, str] = {"sabotagem": ""}
"""A sabotagem desta passada (`auditar`), posta também em cada diálogo que o portão abre."""


def _sabotar(raiz: Any) -> None:
    """Aplica a sabotagem da passada em ``raiz`` (a janela, ou um diálogo recém-aberto)."""
    sabotagem = _PASSADA["sabotagem"]
    if sabotagem == "foco":
        from PyQt6.QtCore import QObject

        for objeto in raiz.findChildren(QObject):
            if type(objeto).__name__ == "RolagemSegueOFoco":
                objeto.desligar()
    elif sabotagem == "tabela":
        from PyQt6.QtWidgets import QTableWidget

        for tabela in raiz.findChildren(QTableWidget):
            if tabela.accessibleName() == "Linhas da página":
                tabela.setTabKeyNavigation(True)
    elif sabotagem in ("ancora", "folga", "piso"):
        _sabotar_a_ancora(sabotagem)
    elif trocas := _trocas_da_sabotagem(sabotagem):
        import importlib

        for nome in ("caissa.ui.widgets.foco_a_vista", "chess_diagram_ocr.qt.foco_a_vista"):
            try:
                modulo = importlib.import_module(nome)
            except ImportError:  # sem o tronco (um teste da suíte): só o seguidor da suíte
                continue
            for funcao, substituta in trocas.items():
                setattr(modulo, funcao, substituta)


def _sabotar_a_ancora(sabotagem: str) -> None:
    """As sabotagens da âncora da tabela da Rotulagem: ``ancora``, ``folga`` e ``piso``."""
    import importlib

    if sabotagem == "ancora":
        rotulagem = importlib.import_module("caissa.ui.views.rotulagem")
        rotulagem.ancorar = lambda _rolagem, _controle: None  # type: ignore[attr-defined]
        return
    foco_a_vista = importlib.import_module("caissa.ui.widgets.foco_a_vista")
    if sabotagem == "folga":
        foco_a_vista._Ancora.segurar = _segurar_do_ciclo_9
    else:
        foco_a_vista._Ancora._pisar = _sem_piso


def _segurar_do_ciclo_9(ancora: Any, controle: Any, vigiados: Any) -> None:
    """O `segurar` da âncora no ciclo 9 (a sabotagem ``folga``): soltava primeiro."""
    # a folga saía no pressionar do clique novo
    ancora.soltar()
    ancora._controle = controle
    ancora._vigiados = vigiados
    ancora._y = ancora._onde(controle)
    for vigiado in vigiados:
        vigiado.installEventFilter(ancora)
    ancora._vigia.start()


def _sem_piso(_ancora: Any, _valor: int) -> None:
    """A âncora sem o piso (a sabotagem ``piso``)."""


def _trocas_da_sabotagem(sabotagem: str) -> dict[str, Any]:
    """As funções dos dois seguidores de foco que a ``sabotagem`` troca, e pelo quê."""
    trocas: dict[str, dict[str, Any]] = {
        "clique": {"veio_do_mouse": lambda _controle: False, "no_meio_do_clique": lambda: False,
                   "mouse_sossegado": lambda: True},
        "guarda": {"veio_do_mouse": _guarda_do_ciclo_7},
        "ponteiro": {"veio_do_mouse": _guarda_do_ponteiro},
        "soltar": {"intervalo_do_duplo_clique": lambda: 0},
    }
    return trocas.get(sabotagem, {})


def _guarda_do_ciclo_7(controle: Any) -> bool:
    """A guarda do mouse do ciclo 7, para a sabotagem ``guarda``.

    Todo foco que chega com um botão apertado é do mouse -- também o que o painel manda a outro
    controle no pressionar.
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
        return True
    return bool(controle.focusPolicy() == Qt.FocusPolicy.WheelFocus and controle.underMouse())


def _guarda_do_ponteiro(controle: Any) -> bool:
    """A guarda do mouse da primeira versão do ciclo 8, para a sabotagem ``ponteiro``.

    O ponteiro, e não a razão do foco: com um botão apertado, o controle (ou quem o tem por
    procurador do foco) sob o ponteiro; sem botão, a caixa de escolha sob o ponteiro.
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    def sob(atual: Any) -> bool:
        while atual is not None:
            if atual.underMouse():
                return True
            pai = atual.parentWidget()
            if pai is None or pai.focusProxy() is not atual:
                return False
            atual = pai
        return False

    if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
        return sob(controle)
    return bool(controle.focusPolicy() == Qt.FocusPolicy.WheelFocus and controle.underMouse())


PAGINA_DA_ROTULAGEM = 6
"""A página do livro do portão que a Rotulagem reconhece, se ``--pagina`` não diz outra: a do Kemeri
é prosa em alemão, 48 linhas na camada de texto -- a tabela «Linhas da página» cheia, como o crítico
a mediu (ciclo 5). A Gallagher p. 51 (``--pagina 51``) é a da sonda do duplo clique do crítico
(ciclo 8), onde o cartão da linha muda de altura entre as linhas (`_duplos_cliques`)."""


def _rotulagem_com_uma_pagina(janela: Any, pdf: Path | None, pasta: Path,
                              pagina: int = PAGINA_DA_ROTULAGEM) -> dict[str, Any]:
    """A Rotulagem no estado de trabalho: uma página do livro reconhecida, a tabela cheia.

    A página do livro do portão é reconhecida pelo serviço do produto (o que o F5 roda), e a tabela
    «Linhas da página» sai cheia. **Num projeto temporário**, e não no `labeling/` de quem roda o
    portão: o painel reconhecido grava o projeto, e um portão não escreve no trabalho de ninguém
    (ver `capture.estado_de_medicao`). O reconhecimento roda aqui, sem a fila do painel, porque um
    erro dela abre uma caixa modal que pararia o portão; o que o F5 faz com a página depois --
    guardá-la, desenhá-la, encher a tabela, escolher a primeira linha pendente -- é o que se faz
    aqui.

    O crítico da fase 5 (ciclo 5) mediu a aba com a Gallagher p. 51 reconhecida (66 linhas) e a
    achou presa num laço de onde o Tab não saía; o portão e o teste a mediam com a tabela vazia.
    """
    if pdf is None or not Path(pdf).exists():
        return {"medida": False, "motivo": "sem livro: a Rotulagem é medida com a tabela vazia"}
    try:
        from caissa.ocr.labeling.recognise import label_page
        from caissa.ui.views.rotulagem import PainelDeRotulagem, abrir_projeto
    except Exception as exc:  # noqa: BLE001 - sem a suíte não há aba
        return {"medida": False, "motivo": f"a aba Rotulagem não importa: {exc}"}
    painel = janela.findChild(PainelDeRotulagem)
    if painel is None:
        return {"medida": False, "motivo": "a janela não tem a aba Rotulagem"}
    inicio = datetime.now(UTC)
    try:
        painel.project = abrir_projeto(pasta / "rotulagem", revisor="portao")
        painel.service = None
        nome = painel.abrir(Path(pdf))
        painel.go_page(pagina)
        lingua = painel.lang_box.currentText()
        page = label_page(painel._service(), Path(pdf), nome, painel.page_index,
                          dpi=int(painel.dpi_spin.value()), lang=lingua)
        painel.project.put_page(page)
        painel.page = page
        # o que o `done` do F5 faz com a página
        painel._render_page()
        painel._fill_table()
        painel._select_first_pending()
    except Exception as exc:  # noqa: BLE001 - o portão diz o que falhou, não cai
        return {"medida": False, "motivo": f"o reconhecimento falhou: {type(exc).__name__}: {exc}",
                "falhou": True}
    return {
        "medida": True,
        "livro": nome,
        "pagina": painel.page_index,
        "lingua": lingua,
        "linhas": painel.table.rowCount(),
        "segundos": round((datetime.now(UTC) - inicio).total_seconds(), 1),
        "projeto": "temporário (o labeling/ de quem roda o portão não é tocado)",
    }


def _rotulagem_e_sabotagem(janela: Any, aplicacao: Any, pdf: Path | None,
                           pagina: int = PAGINA_DA_ROTULAGEM) -> tuple[dict[str, Any], Path]:
    """A Rotulagem com uma página, num projeto temporário, e a sabotagem da passada na janela.

    Devolve o que a Rotulagem mediu e a pasta a apagar no fim (crítico da fase 5, ciclo 5).
    """
    pasta = Path(tempfile.mkdtemp(prefix="portao_teclado_rotulagem_"))
    rotulagem = _rotulagem_com_uma_pagina(janela, pdf, pasta, pagina)
    for _ in range(4):
        aplicacao.processEvents()
    print(f"  Rotulagem: {rotulagem}")
    _sabotar(janela)
    return rotulagem, pasta


def _veredito_da_passada(das_telas: str, tabuleiro: dict[str, Any],
                         rotulagem: dict[str, Any]) -> str:
    """O veredito das telas, o do tabuleiro, e o da Rotulagem no estado de trabalho.

    REPROVOU quando o livro foi dado e a página da Rotulagem não se reconheceu, ou se reconheceu e a
    tabela não estava cheia quando a tecla andou pela aba: o portão não diz PASSOU sobre o estado de
    trabalho que não mediu.
    """
    if rotulagem.get("falhou") or not tabuleiro.get("anuncia_a_casa", True):
        return "REPROVOU"
    if rotulagem.get("medida") and not rotulagem.get("linhas_na_medida"):
        return "REPROVOU"
    return das_telas


def _anotar_as_linhas_na_medida(rotulagem: dict[str, Any], janela: Any) -> None:
    """Grava as linhas da tabela «Linhas da página» quando a Rotulagem é a área à vista.

    As outras áreas não dizem nada da tabela. O ciclo 6 gravava com `setdefault` em toda área, e a
    primeira, o Resultado, gravava `None` para sempre: o JSON nunca disse as linhas que a tecla
    andou (o construtor, no mesmo ciclo).
    """
    linhas = _linhas_da_rotulagem_a_vista(janela)
    if linhas is not None:
        rotulagem["linhas_na_medida"] = linhas


def _linhas_da_rotulagem_a_vista(janela: Any) -> int | None:
    """As linhas da tabela «Linhas da página» quando a Rotulagem é a área à vista, senão `None`."""
    try:
        from caissa.ui.views.rotulagem import PainelDeRotulagem
    except Exception:  # noqa: BLE001 - sem a suíte não há aba
        return None
    painel = janela.findChild(PainelDeRotulagem)
    if painel is None or not painel.isVisible():
        return None
    return int(painel.table.rowCount())


def _medir_uma_tela(nome: str, raiz: Any) -> Aba:
    """A régua do portão -- a mesma dos seis painéis -- aplicada a uma janela qualquer."""
    aba = Aba(nome=nome)
    focaveis = _focaveis(raiz)
    visto, passos, fechou = _volta_do_tab(raiz, focaveis)
    aba.passos_ate_fechar, aba.fechou = passos, fechou
    aba.tecla = _volta_da_tecla(raiz, focaveis)
    aba.tecla_de_volta = _volta_da_tecla(raiz, focaveis, de_volta=True)
    # depois das voltas da tecla: o clique deixa o foco onde caiu
    aba.cliques = _cliques_meio_a_vista(raiz)
    if not focaveis:
        # Uma tela sem controle nenhum não tem volta para fechar, e `NÃO FECHA` ali seria uma
        # acusação sobre o que não existe. Ver `_controlador_de_treino`.
        aba.fechou = True
    grupos_alcancados = _grupos_alcancados(focaveis, visto)
    for widget in focaveis:
        # **O procurador de foco conta pelo procurado.** Um `QTabWidget` declara
        # `focusProxy() == tabBar`: quem o `Tab` visita é a faixa de abas, e o contêiner é
        # alcançado por definição. Sem esta linha, todo `QTabWidget` da janela apareceria
        # como inalcançável -- seis defeitos que descrevem o Qt, e não o produto.
        procurador = widget.focusProxy()
        alcancado = id(widget) in visto or (procurador is not None and id(procurador) in visto)
        nome_do_controle, origem = _nome_de(widget)
        aba.controles.append(
            Controle(
                classe=type(widget).__name__,
                nome=nome_do_controle,
                origem_do_nome=origem,
                grupo=_grupo_de(widget),
                papel=_papel_de(widget),
                alcancado_pelo_tab=alcancado,
                posicao_no_tab=visto.get(id(widget), -1),
                por_seta=_por_seta(widget, grupos_alcancados),
                politica=widget.focusPolicy().name,
            )
        )
    return aba


def _medir_os_dialogos(janela: Any, aplicacao: Any) -> list[Aba]:
    """Uma linha por diálogo do produto, com a régua das abas. Levanta quando a lista derivar.

    **A guarda é a primeira coisa que roda**, e é o que torna a largura estrutural: a lista sai
    de `qt.dialogos_do_produto()` -- a árvore sintática do produto -- e o arnês só sabe abrir o
    que está em `RECEITAS`. Um diálogo novo no produto sem receita aqui **derruba o portão**
    com o nome dele; ele não passa despercebido, que foi o que aconteceu por onze ciclos.

    Os diálogos são medidos **depois** das seis abas, e cada um é destruído antes do seguinte:
    um `QDialog` vivo é filho da janela, e `janela.findChildren` o traria para dentro da conta
    da aba -- que é como um portão passa a medir uma coisa e a publicar outra.
    """
    do_produto = set(dialogos_registrados())
    faltando = sorted(do_produto - set(RECEITAS))
    sobrando = sorted(set(RECEITAS) - do_produto)
    if faltando or sobrando:
        raise RuntimeError(
            "a lista de dialogos do arnes divergiu da do produto (qt.dialogos_do_produto): "
            f"sem receita no arnes = {faltando}; receita para quem o produto nao define = "
            f"{sobrando}."
        )

    from PyQt6.QtCore import QCoreApplication, QEvent

    sala = _sala_de_dialogos(janela)
    medidos: list[Aba] = []
    for classe in sorted(RECEITAS):
        try:
            telas = RECEITAS[classe](sala)
        except Exception as exc:  # noqa: BLE001 - um diálogo que não abre é defeito, não silêncio
            aba = Aba(nome=f"{classe} (NAO ABRIU: {type(exc).__name__})")
            medidos.append(aba)
            print(f"  {'':<9} {aba.nome:<38} NAO ABRIU: {exc}", file=sys.stderr)
            continue
        for rotulo, dialogo in telas:
            dialogo.show()
            for _ in range(4):
                aplicacao.processEvents()
            _sabotar(dialogo)
            aba = _medir_uma_tela(rotulo, dialogo)
            medidos.append(aba)
            print(
                f"  {os.environ.get('CVOFF_SKIN', '?'):<9} "
                f"{aba.nome:<38} {aba.focaveis():>4} focáveis  "
                f"{aba.alcancados():>4} pelo Tab  "
                f"{len(aba.anonimos()):>3} sem nome  {len(aba.sem_papel()):>3} sem papel  "
                f"{len(aba.nomes_vazios()):>3} nome vazio"
            )
            dialogo.close()
            dialogo.setParent(None)
            dialogo.deleteLater()
        aplicacao.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        aplicacao.processEvents()
    return medidos


def densidades_registradas(caminho_do_tronco: Path = TRONCO) -> list[str]:
    """As densidades que `Ver ▸ Aparência` oferece. Lidas de `ui/pele.DENSIDADES` (F9-C12).

    **É o terceiro eixo da mesma pergunta, e o crítico do ciclo 11 mostrou o preço de não
    percorrê-lo.** `Ver ▸ Aparência` oferece **três peles × duas densidades = seis arranjos**; o
    portão media três -- cada pele na densidade que ela sugere. Rodado o censo de ícones com
    `CVOFF_DENSITY=confortavel`, a amplitude da caixa do ícone na `fita` sai **2×17 px** contra
    os **0×11 px** publicados, e a família só-de-ícone deixa de ter caixa única. O eixo não
    escondia bloqueante -- os três arranjos não medidos devolvem 216 / 240 / 360 e `PASSOU` --,
    mas escondia um número, e um portão que publica um número de metade da superfície é o
    defeito do ciclo 9 outra vez.

    O portão de contraste já percorria as duas densidades desde o ciclo 10 (`lista =
    [CONFORTAVEL, COMPACTA]`), e o crítico registrou que ele era o modelo a copiar. Isto é a
    cópia -- com a lista saindo do produto, como a de peles sai.
    """
    _preparar(caminho_do_tronco)
    from chess_diagram_ocr.ui import pele

    return list(pele.DENSIDADES)


def auditar(
    *,
    caminho_do_tronco: Path = TRONCO,
    pdf: Path | None = None,
    largura: int = 1280,
    altura: int = 800,
    pele_pedida: str = "",
    sabotagem: str = "",
    pagina: int = PAGINA_DA_ROTULAGEM,
) -> dict[str, Any]:
    """Percorre todas as abas da janela do tronco com o teclado e devolve o relatório.

    `pele_pedida` crava a aparência desta passada. Vazio herda o ambiente, que é o que este
    módulo fazia antes do ciclo 10 -- e o que fazia a medição valer por uma pele das três.
    `sabotagem` é uma de :data:`SABOTAGENS`, declarada no JSON: o portão tem de reprovar.
    """
    if sabotagem and sabotagem not in SABOTAGENS:
        raise ValueError(f"sabotagem desconhecida: {sabotagem!r} (conheço {SABOTAGENS})")
    _PASSADA["sabotagem"] = sabotagem
    _preparar(caminho_do_tronco)
    if pele_pedida:
        from chess_diagram_ocr.ui import pele as _pele

        os.environ[_pele.PELE_ENV] = pele_pedida
        # A cor do traço é a da pele, e o cache do ícone tem a cor na chave: sem limpar, a
        # segunda pele desta passada desenharia com a tinta da primeira.
        from chess_diagram_ocr.qt import icones as _icones

        _icones.limpar_cache()
    from chess_diagram_ocr.qt.plataforma import politica_de_escala

    politica_de_escala()
    from chess_diagram_ocr.qt.janela import JanelaPrincipal
    from PyQt6.QtCore import QT_VERSION_STR
    from PyQt6.QtWidgets import QApplication

    from caissa.ui.audit.capture import aguardar_a_folha, areas_de_trabalho, estado_de_medicao

    aplicacao = QApplication.instance() or QApplication(sys.argv)
    # **Estado próprio, e não o `data/app_tkinter_state.json` do tronco** (F9-C10). Ver
    # `capture.estado_de_medicao`: sem isto o portão lê a sessão de quem abriu a janela por
    # último **e a reescreve ao sair** -- mede um estado que ninguém pediu e estraga o de quem
    # roda o portão.
    with tempfile.TemporaryDirectory() as temporaria:
        estado = estado_de_medicao(Path(temporaria))
        janela = JanelaPrincipal(caminho_do_estado=estado)
    janela.show()
    janela.resize(largura, altura)
    for _ in range(4):
        aplicacao.processEvents()
    if pdf is not None and pdf.exists():
        try:
            janela.abrir_pdf(pdf)
            aguardar_a_folha(janela)
        except Exception as exc:
            print(f"  (livro {pdf.name} não abriu: {exc})", file=sys.stderr)
        for _ in range(4):
            aplicacao.processEvents()
    rotulagem, pasta_da_rotulagem = _rotulagem_e_sabotagem(janela, aplicacao, pdf, pagina)
    revisao = _revisao_com_uma_fila(janela, pdf, int(rotulagem.get("pagina", pagina)))
    for _ in range(4):
        aplicacao.processEvents()

    abas: list[Aba] = []
    # Cada área uma vez -- as abas do acervo e os modos da aba `Livro` (OCR_UI passo 17). Ver
    # `capture.areas_de_trabalho`, o único laço do arnês sobre elas.
    for area in areas_de_trabalho(janela):
        area.mostrar()
        for _ in range(4):
            aplicacao.processEvents()
        # **A mesma régua das outras telas, e desde o ciclo 12 é literalmente a mesma função.**
        # Ver `_medir_uma_tela`: duas cópias do laço eram duas oportunidades de a aba e o
        # diálogo passarem a ser medidos por réguas que divergem sem ninguém notar.
        # a tabela que a tecla anda de fato, no momento da medida
        _anotar_as_linhas_na_medida(rotulagem, janela)
        aba = _medir_uma_tela(area.nome, janela)
        # depois do clique que não deixa a ação rodar, o que deixa: o foco que sobra
        aba.cliques_com_acao = _cliques_com_acao(janela, area.widget())
        # e o duplo clique: o segundo clique cai onde o primeiro caiu
        aba.duplos_cliques = _duplos_cliques(janela, area.widget())
        abas.append(aba)
        print(
            f"  {os.environ.get('CVOFF_SKIN', '?'):<9} "
            f"{aba.nome:<12} {aba.focaveis():>4} focáveis  {aba.alcancados():>4} pelo Tab  "
            f"{'fecha' if aba.fechou else 'NÃO FECHA':<10} "
            f"{len(aba.anonimos()):>3} sem nome  {len(aba.sem_papel()):>3} sem papel  "
            f"{len(aba.nomes_vazios()):>3} nome vazio  {_a_tecla(_como_json(aba))}"
        )
    if rotulagem.get("medida"):
        print(f"  Rotulagem medida com {rotulagem.get('linhas_na_medida')} linhas na tabela "
              f"(reconhecidas: {rotulagem.get('linhas')})")
    # **Os diálogos depois das abas, e é a metade que faltava** (F9-C12). Ver
    # `_medir_os_dialogos`: por onze ciclos este portão publicou `0 sem nome` sobre a janela
    # principal e nunca abriu um dos doze `QDialog` do produto.
    dialogos = _medir_os_dialogos(janela, aplicacao)
    # C14 do ciclo 2: o tabuleiro fala ao leitor de tela -- o nome acessível diz a casa
    # selecionada. Medido na janela de verdade, com o gesto que a fila e o recorte fazem.
    tabuleiro = _medir_o_tabuleiro(janela, aplicacao)
    _descartar(janela, aplicacao)
    shutil.rmtree(pasta_da_rotulagem, ignore_errors=True)

    return {
        "portao": "SPEC 10.6/11.3 -- navegação inteira por teclado, nome e papel em todo controle; "
                  "C14: o tabuleiro anuncia a casa selecionada",
        "quando": datetime.now(UTC).isoformat(timespec="seconds"),
        "ambiente": {
            "qt": QT_VERSION_STR,
            "python": sys.version.split()[0],
            "plataforma_qpa": os.environ.get("QT_QPA_PLATFORM", ""),
            "janela_px": [largura, altura],
            "pele": os.environ.get("CVOFF_SKIN", ""),
            # **A densidade entra no carimbo** (F9-C12): sem ela o JSON de `fita/compacta` e o
            # de `fita/confortavel` são indistinguíveis, que é como um portão publica um número
            # sem dizer de qual arranjo ele é.
            "densidade": os.environ.get("CVOFF_DENSITY", ""),
        },
        "metodo": {
            "volta": "QWidget.focusNextPrevChild(True) em laço, que é o que a tecla Tab chama",
            "tecla": (
                "QTest.keyClick(Tab), e de volta QTest.keyClick(Backtab, Shift), no controle que "
                "tem o foco, do primeiro da cadeia até voltar a ele, cada sentido com toda "
                "QScrollArea no topo (como quem chega à área a encontra): onde o foco não sai, a "
                "tecla empaca (e o que ela escreveu é desfeito); quem recebe o foco com "
                "visibleRegion() vazia está fora da vista"
            ),
            "rotulagem": (
                f"com um livro, a p. {PAGINA_DA_ROTULAGEM} dele reconhecida pelo serviço do "
                "produto num projeto temporário: a tabela «Linhas da página» cheia"
            ),
            "clique": (
                "depois das voltas da tecla, com as rolagens no topo: em cada rolagem que segue o "
                f"foco, até {LIMITE_DE_CLIQUES} controles meio à vista, cada um com pressionar e "
                "soltar no mesmo ponto da janela pelo QWindow, 2 px para dentro do corte; um "
                "filtro engole os dois (nenhuma ação roda); o clique se perde quando a rolagem se "
                "mexe entre eles ou o soltar cai fora do controle"
            ),
            "clique_com_acao": (
                "depois dele, em cada vista de itens da área com duas linhas ou mais, com as "
                "rolagens no topo e depois no fim: um clique pelo QWindow numa linha inteira à "
                "vista e diferente da atual, sem filtro (a ação roda); o foco que sobra tem de "
                "estar inteiro na rolagem que segue o foco (ou com algum pixel fora delas); a "
                f"Revisão de texto com uma fila de {LINHAS_DA_FILA} linhas da camada de texto da "
                "página do portão; o foco medido depois de o mouse sossegar (o intervalo do duplo "
                f"clique e {FOLGA_DO_SOSSEGO} ms)"
            ),
            "duplo_clique": (
                "depois dele, nas mesmas vistas e extremos: um duplo clique pelo QWindow numa "
                f"linha inteira à vista e diferente da atual ({ESPERA_ENTRE_OS_CLIQUES} ms entre "
                "os dois cliques; o segundo como a plataforma o entrega ao controle: o pressionar "
                "vai à janela e não ao controle -- a QWidgetWindow o retém --, e o "
                "MouseButtonDblClick e o soltar vão ao controle sob o ponteiro); o controle e a "
                "linha sob o ponteiro no segundo clique têm de ser os do primeiro, e o foco que "
                "sobra, à vista como no clique com a ação"
            ),
            "nome": "accessibleName, senão text(), senão a 1a linha da dica -- a ordem do Qt",
            "grupo": (
                "o accessibleName do conteiner nomeado mais proximo -- a primeira metade do que "
                "um leitor de tela anuncia; 'repetido na aba' compara as duas juntas"
            ),
            "nome_informativo": (
                "e o nome tem de nomear: reprova eco do papel, menos de "
                f"{LETRAS_MINIMAS} letras seguidas, nome repetido na mesma aba, "
                "e nome que é o valor do próprio controle"
            ),
            "papel": "QAccessible.queryAccessibleInterface(w).role()",
            "isentos_de_nome": list(SEM_NOME_POR_NATUREZA),
            "motivos_de_nome_vazio": list(MOTIVOS_DE_NOME_VAZIO),
            "teto_de_voltas": TETO_DE_VOLTAS,
        },
        "abas": [_como_json(aba) for aba in abas],
        "dialogos": [_como_json(aba) for aba in dialogos],
        "dialogos_do_produto": dialogos_registrados(caminho_do_tronco),
        "tabuleiro": tabuleiro,
        "rotulagem": rotulagem,
        "revisao_de_texto": revisao,
        "sabotagem": sabotagem,
        "veredito": _veredito_da_passada(veredito([*abas, *dialogos]), tabuleiro, rotulagem),
    }


SABOTAGEM_DO_ANUNCIO = "CAISSA_SABOTAR_ANUNCIO"
"""`1` cala o `_anunciar` do tabuleiro antes de a janela nascer: a sabotagem do C14, que tem de
fazer este portão reprovar."""


def _medir_o_tabuleiro(janela: Any, aplicacao: Any) -> dict[str, Any]:
    """Seleciona uma casa no tabuleiro editável e lê o nome acessível (C14)."""
    painel = getattr(janela, "painel", None)
    tabuleiro = getattr(painel, "tabuleiro", None)
    if tabuleiro is None:
        return {"medido": False, "motivo": "a janela não tem tabuleiro editável"}
    if os.environ.get(SABOTAGEM_DO_ANUNCIO, "").strip() == "1":
        tabuleiro._anunciar = lambda: None  # noqa: SLF001 - a sabotagem, declarada no JSON
    antes = str(tabuleiro.accessibleName() or "")
    try:
        tabuleiro.mostrar("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR")
        tabuleiro.selecionar_casa(52)  # e2, um peão branco
        for _ in range(2):
            aplicacao.processEvents()
        nome = str(tabuleiro.accessibleName() or "")
    except Exception as exc:  # noqa: BLE001 - o portão diz o que falhou, não cai
        return {"medido": True, "anuncia_a_casa": False, "motivo": f"{exc}"}
    return {
        "medido": True,
        "sabotagem": os.environ.get(SABOTAGEM_DO_ANUNCIO, "").strip() == "1",
        "nome_antes": antes,
        "nome_depois": nome,
        "anuncia_a_casa": "e2" in nome and "selecionada" in nome,
        "diz_a_peca": "peão branco" in nome,
    }


def auditar_as_peles(
    *,
    caminho_do_tronco: Path = TRONCO,
    pdf: Path | None = None,
    largura: int = 1280,
    altura: int = 800,
    saida: Path | None = None,
    sabotagem: str = "",
    pagina: int = PAGINA_DA_ROTULAGEM,
) -> dict[str, Any]:
    """O portão inteiro: uma passada por **cada** pele registrada, e um veredito só no fim.

    **É o `for` que faltava, e a falta dele reprovou o ciclo 9.** O portão media a pele que
    estivesse em `CVOFF_SKIN` -- na prática a clássica -- e publicava `216 focáveis, 0 sem nome,
    PASSOU`. Rodado na `foco` ele devolvia 2 defeitos e na `fita`, **36**. Nenhuma regra estava
    errada: a medição cobria **um terço da superfície**, e a largura da medição é tão carregada
    quanto a profundidade dela.

    A lista de peles vem de `ui/pele.PELES` (ver `peles_registradas`), então uma pele nova entra
    neste portão no mesmo commit em que ela entra no menu.

    **Uma pele por processo, e isso foi medido e não escolhido.** A primeira forma deste laço
    montava as três janelas no mesmo processo; a terceira **abortava o interpretador** no meio da
    aba Texto, sem traceback nenhum -- a `JanelaPrincipal` anterior morria por coleta de lixo do
    Python com `DeferredDelete` ainda pendentes no Qt. Destruir à mão
    (`sendPostedEvents(..., DeferredDelete)`, como `tests/qt_app.descartar`) adiou o aborto sem o
    apagar. Um processo por pele também é a medição mais limpa: nenhuma pele herda o cache de
    ícone, o tema aplicado nem os seguidores de `comandos._SEGUIDORES` da anterior -- que é
    exatamente a contaminação que faria uma pele passar por causa da outra.

    **E um subprocesso que morre não vira uma pele que some**: sem o JSON dela este método
    levanta, nomeando a pele. Uma pele perdida em silêncio é o defeito do ciclo 9 outra vez.
    """
    nomes = peles_registradas(caminho_do_tronco)
    densidades = densidades_registradas(caminho_do_tronco)
    por_arranjo: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as temporaria:
        destino = Path(saida) if saida is not None else Path(temporaria)
        destino.mkdir(parents=True, exist_ok=True)
        for nome in nomes:
            for densidade in densidades:
                arranjo = f"{nome}/{densidade}"
                carimbo = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
                alvo = destino / f"teclado_{nome}_{densidade}_{carimbo}.json"
                ambiente = dict(os.environ)
                ambiente["CVOFF_SKIN"] = nome
                ambiente["CVOFF_DENSITY"] = densidade
                argumentos = [
                    sys.executable,
                    "-m",
                    "caissa.ui.audit.teclado",
                    "--pele",
                    nome,
                    "--densidade",
                    densidade,
                    "--tronco",
                    str(caminho_do_tronco),
                    "--largura",
                    str(largura),
                    "--altura",
                    str(altura),
                    "--json",
                    str(alvo),
                ]
                if pdf is not None:
                    argumentos += ["--pdf", str(pdf)]
                if sabotagem:
                    argumentos += ["--sabotar", sabotagem]
                if pagina != PAGINA_DA_ROTULAGEM:
                    argumentos += ["--pagina", str(pagina)]
                subprocess.run(argumentos, env=ambiente, check=False)  # noqa: S603 - argv nosso
                if not alvo.exists():
                    raise RuntimeError(
                        f"o arranjo {arranjo!r} nao produziu relatorio: o subprocesso morreu "
                        f"antes de escrever {alvo}."
                    )
                por_arranjo[arranjo] = json.loads(alvo.read_text(encoding="utf-8"))
    return {
        "portao": (
            "SPEC 10.6/11.3 -- teclado, nome e papel, em TODOS os arranjos registrados "
            "(pele x densidade) e em TODO dialogo do produto"
        ),
        "quando": datetime.now(UTC).isoformat(timespec="seconds"),
        # A mesma tabela sob os dois nomes: `arranjos` é o certo desde o ciclo 12 (a chave é
        # `pele/densidade`), e `peles` fica para não quebrar quem lê o JSON do ciclo passado.
        "arranjos": por_arranjo,
        "peles": por_arranjo,
        "veredito": (
            "PASSOU"
            if all(r["veredito"] == "PASSOU" for r in por_arranjo.values())
            else "REPROVOU"
        ),
    }


def tabela_das_peles(relatorio: dict[str, Any]) -> str:
    """Uma linha por pele, e o detalhe de cada uma embaixo. O placar não fica sem dizer de quem."""
    linhas = [relatorio["portao"], ""]
    for nome, por_pele in relatorio.get("arranjos", relatorio["peles"]).items():
        for rotulo, chave in (("abas", "abas"), ("diálogos", "dialogos")):
            telas = por_pele.get(chave, [])
            focaveis = sum(aba["focaveis"] for aba in telas)
            vazios = sum(len(aba["nome_vazio_de_sentido"]) for aba in telas)
            sem_nome = sum(len(aba["sem_nome"]) for aba in telas)
            sem_papel = sum(len(aba["sem_papel"]) for aba in telas)
            fora = sum(len(aba["inalcancaveis"]) for aba in telas)
            reprovou = [aba for aba in telas if aba["veredito"] != "PASSOU"]
            linhas.append(
                f"  {nome:<20} {len(telas):>2} {rotulo:<9} {focaveis:>4} focáveis  "
                f"{sem_nome:>3} sem nome  {sem_papel:>3} sem papel  {vazios:>3} nome vazio  "
                f"{fora:>3} fora do Tab  {'REPROVOU' if reprovou else 'PASSOU'}"
            )
    linhas.append("")
    for nome, por_pele in relatorio.get("arranjos", relatorio["peles"]).items():
        linhas.append(f"--- arranjo {nome} " + "-" * 48)
        linhas.append(tabela(por_pele))
    linhas.append("")
    linhas.append(f"  Veredito de TODOS os arranjos: {relatorio['veredito']}")
    return "\n".join(linhas)


def _a_tecla(aba: dict[str, Any]) -> str:
    """As duas voltas da tecla numa coluna: quanto alcançam, onde empacam, o foco fora da vista."""
    partes = []
    for chave, rotulo in (("tecla", "Tab"), ("tecla_de_volta", "Shift+Tab")):
        volta = aba.get(chave) or {}
        texto = f"{rotulo} {volta.get('alcancados', 0):>3} "
        if volta.get("empaca_em"):
            escreve = ", escreve" if volta.get("escreve") else ""
            texto += f"EMPACA em {volta['empaca_em']!r}{escreve}"
        else:
            texto += "fecha" if volta.get("fecha") else "NÃO FECHA"
        if volta.get("escondidos"):
            texto += f", foco FORA DA VISTA em {volta['escondidos'][:3]!r}"
        partes.append(texto)
    return " · ".join([*partes, *_os_cliques(aba)])


def _os_cliques(aba: dict[str, Any]) -> list[str]:
    """Os cliques numa coluna: os meio à vista, os com a ação e os duplos."""
    partes = []
    cliques = aba.get("cliques") or []
    if cliques:
        perdidos = [c for c in cliques if not c.get("no_lugar")]
        if perdidos:
            partes.append(f"clique PERDIDO em {len(perdidos)} de {len(cliques)} "
                          f"{[c['controle'] for c in perdidos][:3]!r}")
        else:
            partes.append(f"clique {len(cliques)} no lugar")
    com_acao = aba.get("cliques_com_acao") or []
    if com_acao:
        escondidos = [c for c in com_acao if c.get("a_vista") is False]
        if escondidos:
            onde = [(c["controle"], c.get("foco")) for c in escondidos][:3]
            partes.append(f"FOCO FORA DA VISTA depois do clique com a ação em {len(escondidos)} de "
                          f"{len(com_acao)} {onde!r}")
        else:
            partes.append(f"clique com a ação {len(com_acao)}, foco à vista")
    duplos = aba.get("duplos_cliques") or []
    if duplos:
        fora = [d for d in duplos if not d.get("no_lugar") or d.get("a_vista") is False]
        if fora:
            onde = [(d["controle"], d.get("sob_o_ponteiro_no_segundo")) for d in fora][:3]
            partes.append(f"DUPLO CLIQUE FORA DO LUGAR em {len(fora)} de {len(duplos)} {onde!r}")
        else:
            partes.append(f"duplo clique {len(duplos)} no lugar")
    return partes


def tabela(relatorio: dict[str, Any]) -> str:
    linhas = [relatorio["portao"], ""]
    dialogos = relatorio.get("dialogos", [])
    for aba in relatorio["abas"]:
        linhas.append(
            f"  {aba['nome']:<38} {aba['focaveis']:>4} focáveis  "
            f"{aba['alcancados_pelo_tab']:>4} pelo Tab  "
            f"{'fecha' if aba['a_volta_fecha'] else 'NÃO FECHA':<10} "
            f"{len(aba['sem_nome']):>3} sem nome  {len(aba['sem_papel']):>3} sem papel  "
            f"{len(aba['nome_vazio_de_sentido']):>3} nome vazio  {_a_tecla(aba)}  "
            f"{aba['veredito']}"
        )
    if dialogos:
        # **Uma linha por diálogo, e é o item 1 do §7 do ciclo 11.** O portão publicava
        # `0 sem nome` sobre seis abas e nunca abria uma das doze janelas de diálogo.
        registrados = relatorio.get("dialogos_do_produto", [])
        linhas.append("")
        # **A frase diz o que a varredura alcança, e não mais do que isso** (F9-C14, item 6 do
        # §7 do ciclo 13). Ela dizia "os 12 QDialog que o produto declara", e o produto tem uma
        # **14ª** tela: o `QDialog(self)` construído em linha em `painel_de_estudo.py:1339`
        # (S-282, `ampliar_recorte`), que não é classe e que nenhuma varredura sintática pode
        # achar. Um portão que afirma mais largura do que tem é a terceira cegueira por largura
        # desta frente, dita em voz alta antes de virar a quarta.
        linhas.append(
            f"  --- os {len(registrados)} QDialog que o produto declara COMO CLASSE, "
            f"em {len(dialogos)} telas " + "-" * 12
        )
        linhas.append(f"      {FORA_DA_VARREDURA}")
        for aba in dialogos:
            linhas.append(
                f"  {aba['nome']:<38} {aba['focaveis']:>4} focáveis  "
                f"{aba['alcancados_pelo_tab']:>4} pelo Tab  "
                f"{'fecha' if aba['a_volta_fecha'] else 'NÃO FECHA':<10} "
                f"{len(aba['sem_nome']):>3} sem nome  {len(aba['sem_papel']):>3} sem papel  "
                f"{len(aba['nome_vazio_de_sentido']):>3} nome vazio  {_a_tecla(aba)}  "
                f"{aba['veredito']}"
            )
    for aba in [*relatorio["abas"], *dialogos]:
        for chave, titulo in (
            ("sem_nome", "sem nome acessível"),
            ("nome_vazio_de_sentido", "nome que não nomeia"),
            ("sem_papel", "sem papel de acessibilidade"),
            ("inalcancaveis", "inalcançáveis pelo Tab"),
        ):
            if aba[chave]:
                linhas.append(f"\n  {aba['nome']} -- {titulo}:")
                for controle in aba[chave][:CONTROLES_LISTADOS]:
                    motivo = f"  <- {controle['motivo']}" if controle.get("motivo") else ""
                    grupo = f"[{controle['grupo']}] " if controle.get("grupo") else ""
                    linhas.append(
                        f"    {controle['classe']}: {grupo}{controle['nome'] or '(vazio)'}{motivo}"
                    )
                if len(aba[chave]) > CONTROLES_LISTADOS:
                    restantes = len(aba[chave]) - CONTROLES_LISTADOS
                    linhas.append(f"    ... e mais {restantes}")
    linhas.append("")
    linhas.append(f"  Veredito: {relatorio['veredito']}")
    return "\n".join(linhas)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tronco", type=Path, default=TRONCO)
    parser.add_argument("--pdf", type=Path, default=None)
    parser.add_argument(
        "--pagina",
        type=int,
        default=PAGINA_DA_ROTULAGEM,
        help=f"a pagina do livro que a Rotulagem reconhece (padrao: {PAGINA_DA_ROTULAGEM}).",
    )
    parser.add_argument(
        "--saida",
        type=Path,
        default=None,
        # **Sem padrão, e isto é um conserto de higiene** (F9-C12, item 16 do ciclo 11). O
        # padrão era `benchmarks/reports/ui/` -- a pasta do construtor --, e o crítico do
        # ciclo 11 rodou uma sabotagem sem `--saida`: o JSON foi gravar na pasta que ele não
        # pode tocar, e ele teve de movê-lo à mão. Um padrão que escreve na pasta de outro
        # agente é uma armadilha; quem roda um portão diz onde quer o relatório.
        help="onde gravar o relatorio. Obrigatorio: este portao nao escolhe pasta por voce.",
    )
    parser.add_argument("--largura", type=int, default=1280)
    parser.add_argument("--altura", type=int, default=800)
    parser.add_argument(
        "--pele",
        default="",
        help="mede UMA pele. Sem isto o portao percorre todos os arranjos registrados.",
    )
    parser.add_argument(
        "--densidade",
        default="",
        help=(
            "crava a densidade desta passada. Sem isto o portao percorre todas as de "
            "ui/pele.DENSIDADES, cruzadas com as peles -- seis arranjos, e nao tres."
        ),
    )
    parser.add_argument(
        "--json",
        type=Path,
        default=None,
        help="onde gravar o JSON desta passada; o laco de uma pele por processo o usa.",
    )
    parser.add_argument(
        "--sabotar",
        default="",
        choices=("", *SABOTAGENS),
        help="um defeito posto de proposito, declarado no JSON: o portao tem de reprovar.",
    )
    args = parser.parse_args(argv)
    if args.saida is None and args.json is None:
        # **Sem padrão, e sem escolher pasta por quem chama** (F9-C12). O `--json` é a saída de
        # uma passada só -- é o que o laço de um arranjo por processo usa --, e ele já diz onde
        # gravar; fora disso, o caminho é obrigatório.
        parser.error("diga onde gravar: --saida <pasta> (ou --json <arquivo>, numa passada so).")

    if args.pele:
        if args.densidade:
            _preparar(args.tronco)
            from chess_diagram_ocr.ui import pele as _pele

            os.environ[_pele.DENSIDADE_ENV] = args.densidade
        relatorio = auditar(
            caminho_do_tronco=args.tronco,
            pdf=args.pdf,
            largura=args.largura,
            altura=args.altura,
            pele_pedida=args.pele,
            sabotagem=args.sabotar,
            pagina=args.pagina,
        )
        alvo = args.json
        if alvo is None:
            args.saida.mkdir(parents=True, exist_ok=True)
            carimbo = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
            alvo = args.saida / f"teclado_{args.pele}_{carimbo}.json"
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_text(json.dumps(relatorio, indent=2, ensure_ascii=False), encoding="utf-8")
        print(tabela(relatorio))
        print(f"\nRelatorio: {alvo}")
        return 0 if relatorio["veredito"] == "PASSOU" else 1

    args.saida.mkdir(parents=True, exist_ok=True)
    relatorio = auditar_as_peles(
        caminho_do_tronco=args.tronco,
        pdf=args.pdf,
        largura=args.largura,
        altura=args.altura,
        saida=args.saida,
        sabotagem=args.sabotar,
        pagina=args.pagina,
    )
    # **Carimbado, pelo mesmo motivo de `contraste.py`** (F9-C5, §7.10): um nome fixo apaga a
    # medição do ciclo anterior sem aviso, e este defeito de família já custou 17 capturas em
    # dois ciclos e por pouco não custou o `contraste.json` na sessão do próprio crítico.
    alvo = args.saida / f"teclado_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"
    alvo.write_text(json.dumps(relatorio, indent=2, ensure_ascii=False), encoding="utf-8")
    print(tabela_das_peles(relatorio))
    print(f"\nRelatorio: {alvo}")
    return 0 if relatorio["veredito"] == "PASSOU" else 1


if __name__ == "__main__":
    raise SystemExit(main())
