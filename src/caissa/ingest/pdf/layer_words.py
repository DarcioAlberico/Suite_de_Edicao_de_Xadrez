"""The layer's words on the page the glyph reader read.

A page whose pieces were lost goes to the trunk's page reader, which reads the
moves and is a little worse than the text layer on prose: ``disldgeßlack's rcok``
where the layer of the Nunn has ``dislodge Black's rook``.  The page is in hand
twice, so each reading gives what it is good at.

The reader's line is the base -- its columns, its moves -- and a word changes only
when three things hold: the reader's is not a word, the layer's is one, and the two
look alike.  Where both are words (``bot`` and ``but``), or only the punctuation
differs, the layer has its way on a page where more of its words are words than of
the reader's.  Nothing that may be a move is touched, so no move can change here.
"""

from __future__ import annotations

import re
import unicodedata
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
#: The same where the layer is the better reading of the page.
_MIN_ALIKE_TRUSTED: Final = 0.5
#: How the trunk's reader sees letters that touch: ``r(mk`` is ``rook``, ``áe`` is ``the``.
_TOUCHING: Final = (
    ("()", "o"), ("(m", "oo"), ("∞", "oc"), ("á", "th"), ("à", "th"), ("1", "l"), ("0", "o"),
)
#: Punctuation the reader loses or takes for another, and the signs it may be.
_LOST_MARKS: Final = ("", ".", "'")
_MARKS: Final = (",", ".", ";", ":")
_SKIP_COST: Final = 0.6
_HYPHENS: Final = "-\u00ad"
_TOKEN: Final = re.compile(r"\S+")
_CORE: Final = re.compile(r"[^\W\d_](?:.*[^\W\d_])?")
#: A digit, a figurine, a check or a lost glyph: a move or part of one, never touched.
_NOT_PROSE: Final = re.compile("[\\d+#=♔-♟\ufffd]")
#: What only a move has.
_MOVE_SIGN: Final = re.compile("[+#=♔-♟\ufffd]")
#: Letters with a digit for one of them: ``f1ozen``, ``a11``.
_GARBLED: Final = re.compile(r"[^\W\d_][^\W_(∞]*(?:[\d(∞][^\W_]*)+")
_SQUARE: Final = re.compile(r"[a-h][1-8](?!\d)")
_MIN_GARBLED: Final = 4
_MIN_WORD_GARBLED: Final = 3
#: A first letter the reader took for a sign: ``()ne``, ``±aw``, ``*inning``.
_STRAY: Final = re.compile(r"(?:\(\)|[∞±*])$")
#: Shorter than this, a token may be what is left of a move.
_MIN_SOUNDED: Final = 4
#: The word in a token: an opening sign and what closes are not part of it.
_BODY: Final = re.compile(r"""["'‘“(\[]?(?!\))(.+?)[.,;:!?)\]'"’”]*$""")
#: English words no chess book has, which are ``rn`` read as one letter.
_RN_READ_AS_M: Final = {"comer": "corner", "comers": "corners", "tum": "turn", "tums": "turns"}
_WORD: Final = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")

_VOWEL: Final = re.compile("(?i)[aeiouyà-ÿаеёиоуыэюя].|.[aeiouyà-ÿаеёиоуыэюя]")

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
    trusted = _soundness([w[4] for w in words], langs) > _soundness(
        [token for line in text.lines for token in line.text.split()], langs)
    for i, (line, row) in enumerate(zip(text.lines, rows, strict=True)):
        last = i + 1 == len(rows)
        tail = "" if last else _tail(text.lines[i + 1].text, rows[i + 1])
        head = rows[i - 1][-1] if i and rows[i - 1] else ""
        head = head[:-1] if head[-1:] and head[-1:] in _HYPHENS else ""
        lines[i] = _mend(line, row, (head, tail), langs, trusted=trusted)
    return replace(text, lines=tuple(_part_rn(line, langs) for line in lines))


def _row_of(line: TextLine, words: Sequence[LayerWord]) -> list[str]:
    x0, y0, x1, y1 = line.box
    row = [w for w in words
           if y0 < (w[1] + w[3]) / 2 < y1 and x0 - 2 < (w[0] + w[2]) / 2 < x1 + 2]
    return [w[4] for w in sorted(row)]


def _soundness(tokens: Sequence[str], langs: tuple[str, ...]) -> float:
    """The share of words among the tokens that are all letters.

    What is left of a move where its piece was lost (``l:tb2``, ``'it>d5``) says
    nothing of the prose, and neither do the halves of a broken word.
    """
    cores = [core.group() for token in tokens
             if not _NOT_PROSE.search(token) and token[-1] not in _HYPHENS
             and (core := _CORE.search(token)) and len(core.group()) >= _MIN_SOUNDED
             and _WORD.fullmatch(core.group())]
    return sum(_is_prose(core, langs) for core in cores) / len(cores) if cores else 0.0


def _mend(line: TextLine, row: list[str], ends: tuple[str, str], langs: tuple[str, ...], *,
          trusted: bool) -> TextLine:
    """``ends``: what the words broken at either end of the line have beyond it."""
    ours = list(_TOKEN.finditer(line.text))
    edits: list[tuple[int, int, str]] = []
    tokens = [m.group() for m in ours]
    for a, b in _pairs(tokens, row):
        read, layer = ours[a].group(), row[b[0]:b[1]]
        start = ours[a].start()
        core = (_better(read, layer, ends[1] * (b[1] == len(row)), langs, trusted=trusted)
                or _in_its_place(tokens, a, row, b, ends[0], langs, trusted=trusted))
        if core is not None:
            end = start + core[1]
            if core[2].endswith("'s") and tokens[a + 1:a + 2] == ["s"]:
                end = ours[a + 1].end()  # "Black s": the apostrophe alone was missed
            edits.append((start + core[0], end, core[2]))
        whole = core is None or core[2][-1] not in _HYPHENS
        mark = (_mark(read, layer[0], "".join(tokens[a + 1:a + 2]))
                if trusted and len(layer) == 1 and whole else None)
        if mark is not None:
            edits.append((start + mark[0], ours[a].end(), mark[1]))
    return _rewrite(line, edits) if edits else line


def _tail(ours: str, layer: list[str]) -> str:
    """The rest of a word broken at the line's end, when the reader left it on the next.

    The trunk often joins the two halves itself; then its next line starts with
    another word, and there is nothing to mend.
    """
    first = _WORD.match(layer[0]) if layer else None
    if first is None or not ours.strip():
        return ""
    mine = (_WORD.match(ours), _CORE.search(ours.split()[0]))
    if max((_alike(m.group(), first.group()) for m in mine if m), default=0.0) < _MIN_ALIKE:
        return ""
    return first.group()


def _in_its_place(ours: list[str], a: int, row: list[str], at: tuple[int, int], head: str,
                  langs: tuple[str, ...], *, trusted: bool) -> tuple[int, int, str] | None:
    """What ``ours[a]`` is by what stands around it, where its looks did not tell."""
    b = at[0]
    if at[1] - b > 1:
        return None
    core = _rest_of_word(head, ours[a], row[b], langs) if a == b == 0 else None
    if core is None and trusted and _anchored(ours, a, row, b):
        core = _between_equals(ours[a], row[b], langs)
    return core


def _rest_of_word(head: str, read: str, layer: str,
                  langs: tuple[str, ...]) -> tuple[int, int, str] | None:
    """The end of a word broken on the line above: ``cipr∞al`` after ``re-``."""
    ours, rest = _CORE.search(read), _WORD.match(layer)
    if (not head or ours is None or rest is None or _MOVE_SIGN.search(read)
            or _NOT_PROSE.search(layer) or rest.group() in ours.group()
            or not _is_prose(head.lstrip("(\"'‘“") + rest.group(), langs)
            or _alike(_body(read)[2], rest.group()) < _MIN_ALIKE):
        return None
    return *_body(read)[:2], rest.group()


def _body(read: str) -> tuple[int, int, str]:
    found = _BODY.match(read)
    return (*found.span(1), found[1]) if found else (0, len(read), read)


def _anchored(ours: list[str], a: int, row: list[str], b: int) -> bool:
    """Do the two readings agree on what is at either side of this token?"""
    def same(i: int, j: int) -> bool:
        if not (0 <= i < len(ours) and 0 <= j < len(row)):
            return (i < 0 and j < 0) or (i == len(ours) and j == len(row))
        return ours[i].strip("().,;:!?'") == row[j].strip("().,;:!?'") != ""

    return len(ours) > 1 and same(a - 1, b - 1) and same(a + 1, b + 1)


def _between_equals(read: str, layer: str,
                    langs: tuple[str, ...]) -> tuple[int, int, str] | None:
    """The layer's word where all around it is the same, alike or not: ``fle`` for ``the``."""
    ours, word = _CORE.search(read), _CORE.search(layer)
    if (ours is None or word is None or _NOT_PROSE.search(read) or _NOT_PROSE.search(layer)
            or read[-1] in _HYPHENS or layer[-1] in _HYPHENS
            or not _VOWEL.search(word.group())
            or (word.group() in ours.group()
                and len(ours.group()) - len(word.group()) >= _MIN_SOUNDED)
            or _is_prose(ours.group(), langs)
            or not _is_prose(word.group(), langs)):
        return None
    return *_body(read)[:2], word.group()


def _part_rn(line: TextLine, langs: tuple[str, ...]) -> TextLine:
    """``rn`` where both readings saw an ``m``: ``altemative``, and ``comer`` in English."""
    edits = []
    for found in _WORD.finditer(line.text):
        word = found.group()
        twin = _RN_READ_AS_M.get(word.lower()) if langs == ("eng",) else None
        if twin is not None:
            twin = word[0] + twin[1:]
        elif len(word) > _MIN_SOUNDED and "m" in word and not _is_prose(word, langs):
            twins = [word[:m.start()] + "rn" + word[m.end():] for m in re.finditer("m", word)]
            twin = next((w for w in twins if _is_prose(w, langs)), None)
        if twin is not None:
            edits.append((*found.span(), twin))
    return _rewrite(line, edits) if edits else line


def _mark(read: str, layer: str, after: str) -> tuple[int, str] | None:
    """Where the punctuation of ``read`` starts and what the layer has there."""
    ours, word = _CORE.search(read), _CORE.search(layer)
    if ours is None or word is None or _MOVE_SIGN.search(read) or _NOT_PROSE.search(layer):
        return None
    mine, theirs = read[ours.end():], layer[word.end():]
    if mine == theirs or mine not in _LOST_MARKS or (after and _CORE.search(after) is None
                                                     and not _NOT_PROSE.search(after)):
        return None
    if mine == "'" and "'" in read[:ours.start()]:
        return None  # it closes a quotation
    return (ours.end(), theirs) if theirs in _MARKS else None


def _readable(read: str) -> bool:
    """Is ``read`` a word, maybe garbled, and surely not a move?"""
    if not _NOT_PROSE.search(read):
        return True
    core = _CORE.search(read)
    if core is None or _MOVE_SIGN.search(read) or not _GARBLED.fullmatch(read.strip("().,;:!?'")):
        return False
    return (_SQUARE.search(read) is None
            or sum(c.isalpha() for c in read) >= _MIN_GARBLED)


def _better(read: str, layer: list[str], tail: str,  # noqa: PLR0911 - one return per refusal
            langs: tuple[str, ...], *, trusted: bool) -> tuple[int, int, str] | None:
    """Where in ``read`` the layer's words go, and what they are; ``None`` keeps ``read``.

    ``tail`` is the rest of the word, when the line's last one is broken.
    """
    found = _CORE.search(read)
    if found is None or not _readable(read):
        return None
    if _NOT_PROSE.search(read):
        if len(layer) > 1:
            return None  # the digit may be a number the layer has apart
        found = _GARBLED.search(read) or found
    joined = " ".join(layer)
    core = _CORE.search(joined)
    if core is None or _NOT_PROSE.search(joined):
        return None
    ours, word = found.group(), core.group()
    if word in ours and (_NOT_PROSE.search(read) or len(ours) - len(word) >= _MIN_SOUNDED):
        return None  # "diagram43", "darksquared": something else ran into the word
    if len(word) < _MIN_WORD_GARBLED and _NOT_PROSE.search(read):
        return None
    if joined[-1] in _HYPHENS and tail:
        whole = word + tail
        cut = ours == word and read[-1] == "." and tail[0].islower()  # a hyphen read as a stop
        if not cut and ((read[-1] in _HYPHENS and _plain(ours) == _plain(word)) or not (
                _is_prose(whole, langs) and _alike(ours + tail, whole) >= _MIN_ALIKE)):
            return None
        return found.start(), len(read), word + "-"
    if (_plain(ours) == _plain(word) or not _is_prose(word, langs)
            or (read[-1] in _HYPHENS and joined[-1] not in _HYPHENS)):
        return None  # the rest of a broken word is on the next line
    stray = _STRAY.search(read[:found.start()])
    if stray is None and _is_prose(ours, langs) and not (
            trusted and len(layer) == 1 and joined[-1] not in _HYPHENS
            and _bare(ours) != _bare(word)):
        return None
    if _alike(ours, word) < (_MIN_ALIKE_TRUSTED if trusted else _MIN_ALIKE) or len(ours) == 1:
        return None
    if len(layer) > 1 and abs(len(ours) - len("".join(word.split()))) > 1:
        return None  # words run together keep every letter: one of them is missing here
    return stray.start() if stray else found.start(), found.end(), word


def _plain(text: str) -> str:
    return text.replace("’", "'").strip(_HYPHENS)


def _is_prose(text: str, langs: tuple[str, ...]) -> bool:
    """Every part of ``text`` is a word."""
    return all(_WORD.fullmatch(p) and (len(p) > 1 or p in "aAIoOeéàyч")
               and is_word(re.sub(r"['’]s$", "", p), langs) for p in re.split(r"\s|-(?=\S)", text))


@lru_cache(maxsize=65536)
def _alike(a: str, b: str) -> float:
    a, b = a.casefold(), b.casefold()
    told = a
    for seen, meant in _TOUCHING:
        told = told.replace(seen, meant)
    return max(SequenceMatcher(None, x, b, autojunk=False).ratio() for x in {a, told})


def _bare(text: str) -> str:
    """``text`` without its accents, which a layer in the wrong language drops."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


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
