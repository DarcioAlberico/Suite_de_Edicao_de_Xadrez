"""The layer's words on the page the glyph reader read.

A page whose pieces were lost goes to the trunk's page reader, which reads the
moves and is a little worse than the text layer on prose: ``disldgeßlack's rcok``
where the layer of the Nunn has ``dislodge Black's rook``.  The page is in hand
twice, so each reading gives what it is good at.

The reader's line is the base -- its columns, its moves, its punctuation -- and a
word changes only when three things hold: the reader's is not a word, the layer's
is one, and the two look alike.  Nothing with a digit or a figurine is touched, so no
move can change here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any, Final

from caissa.ingest.pdf.textlayer import PageText, TextLine, TextSpan
from caissa.ocr.lexicon import is_word

__all__ = ["layer_words", "with_layer_words"]

#: Share of letters two readings of one word have in common.
_MIN_ALIKE: Final = 0.6
#: How far apart, in tokens, the two readings of a line may drift.
_MAX_DRIFT: Final = 5
_SKIP_COST: Final = 0.6
_HYPHENS: Final = "-\u00ad"
_TOKEN: Final = re.compile(r"\S+")
_CORE: Final = re.compile(r"[^\W\d_](?:.*[^\W\d_])?")
#: A digit, a figurine, a check or a lost glyph: a move or part of one, never touched.
_NOT_PROSE: Final = re.compile("[\\d+#=♔-♟\ufffd]")
_WORD: Final = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")

LayerWord = tuple[float, float, float, float, str]


def layer_words(page: Any) -> list[LayerWord]:
    """The words of the page's text layer; a glyph with no name is U+FFFD."""
    import pymupdf

    words = page.get_text("words", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
    return [(*w[:4], w[4]) for w in words]


def with_layer_words(text: PageText, words: Sequence[LayerWord],
                     langs: tuple[str, ...] = ()) -> PageText:
    """``text`` with the words the reader missed and the layer has."""
    rows = [_row_of(line, words) for line in text.lines]
    lines = list(text.lines)
    for i, (line, row) in enumerate(zip(text.lines, rows, strict=True)):
        last = i + 1 == len(rows)
        tail = "" if last else _tail(text.lines[i + 1].text, rows[i + 1])
        lines[i] = _mend(line, row, tail, langs)
    return replace(text, lines=tuple(lines))


def _row_of(line: TextLine, words: Sequence[LayerWord]) -> list[str]:
    x0, y0, x1, y1 = line.box
    row = [w for w in words
           if y0 < (w[1] + w[3]) / 2 < y1 and x0 - 2 < (w[0] + w[2]) / 2 < x1 + 2]
    return [w[4] for w in sorted(row)]


def _mend(line: TextLine, row: list[str], tail: str, langs: tuple[str, ...]) -> TextLine:
    ours = list(_TOKEN.finditer(line.text))
    edits: list[tuple[int, int, str]] = []
    for a, b in _pairs([m.group() for m in ours], row):
        broken = tail if b[1] == len(row) else ""
        core = _better(ours[a].group(), row[b[0]:b[1]], broken, langs)
        if core is not None:
            start = ours[a].start()
            edits.append((start + core[0], start + core[1], core[2]))
    return _rewrite(line, edits) if edits else line


def _tail(ours: str, layer: list[str]) -> str:
    """The rest of a word broken at the line's end, when the reader left it on the next.

    The trunk often joins the two halves itself; then its next line starts with
    another word, and there is nothing to mend.
    """
    first = _WORD.match(layer[0]) if layer else None
    mine = _WORD.match(ours)
    if first is None or mine is None or _alike(mine.group(), first.group()) < _MIN_ALIKE:
        return ""
    return first.group()


def _better(read: str, layer: list[str], tail: str,  # noqa: PLR0911 - one return per refusal
            langs: tuple[str, ...]) -> tuple[int, int, str] | None:
    """Where in ``read`` the layer's words go, and what they are; ``None`` keeps ``read``.

    ``tail`` is the rest of the word, when the line's last one is broken.
    """
    found = _CORE.search(read)
    if found is None or _NOT_PROSE.search(read):
        return None
    joined = " ".join(layer)
    core = _CORE.search(joined)
    if core is None or _NOT_PROSE.search(joined):
        return None
    ours, word = found.group(), core.group()
    if joined[-1] in _HYPHENS and tail:
        whole = word + tail
        if (read[-1] in _HYPHENS and _plain(ours) == _plain(word)) or not (
                _is_prose(whole, langs) and _alike(ours + tail, whole) >= _MIN_ALIKE):
            return None
        return found.start(), len(read), word + "-"
    if _plain(ours) == _plain(word) or _is_prose(ours, langs) or not _is_prose(word, langs):
        return None
    if _alike(ours, word) < _MIN_ALIKE or len(ours) == 1:
        return None
    if len(layer) > 1 and abs(len(ours) - len("".join(word.split()))) > 1:
        return None  # words run together keep every letter: one of them is missing here
    return found.start(), found.end(), word


def _plain(text: str) -> str:
    return text.replace("’", "'").strip(_HYPHENS)


def _is_prose(text: str, langs: tuple[str, ...]) -> bool:
    """Every part of ``text`` is a word."""
    return all(_WORD.fullmatch(p) and (len(p) > 1 or p in "aAIoOeéàyч")
               and is_word(re.sub(r"['’]s$", "", p), langs) for p in re.split(r"\s|-(?=\S)", text))


@lru_cache(maxsize=65536)
def _alike(a: str, b: str) -> float:
    return SequenceMatcher(None, a.casefold(), b.casefold(), autojunk=False).ratio()


def _pairs(ours: list[str], row: list[str]) -> list[tuple[int, tuple[int, int]]]:
    """Each token of ours with the layer's token, or tokens, for it.

    Two of ours never answer to one of the layer's: the stray letter beside a word
    is a move number misread (``ampie l ♔e1``), and joining them would eat it.
    """
    spans = range(1, _MAX_DRIFT + 2)
    best: dict[tuple[int, int], tuple[float, tuple[int, int] | None]] = {(0, 0): (0.0, None)}
    for i in range(len(ours) + 1):
        for j in range(max(0, i - _MAX_DRIFT), min(len(row), i + _MAX_DRIFT) + 1):
            options = [best[(i, j)]] if (i, j) in best else []
            for di, dj in ((1, 0), (0, 1)):
                if (i - di, j - dj) in best:
                    options.append((best[(i - di, j - dj)][0] + _SKIP_COST, (i - di, j - dj)))
            for dj in spans:
                if dj > 1 and any(_NOT_PROSE.search(token) for token in row[max(0, j - dj):j]):
                    break
                if (i - 1, j - dj) in best:
                    a, b = ours[i - 1], "".join(row[j - dj:j])
                    cost = 0.0 if a == b else 1.0 - _alike(a, b)
                    options.append((best[(i - 1, j - dj)][0] + cost + 0.01 * (dj - 1),
                                    (i - 1, j - dj)))
            if options:
                best[(i, j)] = min(options, key=lambda o: o[0])
    at: tuple[int, int] | None = (len(ours), len(row))
    out = []
    while at is not None and at in best:
        before = best[at][1]
        if before is not None and before[0] < at[0] and before[1] < at[1]:
            out.append((before[0], (before[1], at[1])))
        at = before
    return out[::-1]


def _rewrite(line: TextLine, edits: Sequence[tuple[int, int, str]]) -> TextLine:
    """The line with each ``[start, end)`` replaced, in the style of where it starts."""
    spans: list[TextSpan] = []
    at = 0
    for span in line.spans:
        text, cursor, stop = [], at, at + len(span.text)
        for start, end, word in edits:
            if end <= at or start >= stop:
                continue
            text.append(span.text[cursor - at:max(start, at) - at])
            if start >= at:
                text.append(word)
            cursor = min(end, stop)
        text.append(span.text[cursor - at:])
        spans.append(replace(span, text="".join(text)))
        at = stop
    return replace(line, spans=tuple(s for s in spans if s.text))
