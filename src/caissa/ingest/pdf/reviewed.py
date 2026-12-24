"""The reviewer's decisions, applied to a page's text.

:meth:`~caissa.ocr.review.ReviewDecisions.apply` patches the regions of the suite's own OCR
service.  The trunk's glyph reader keeps no regions: its page is lines with boxes, and what
the reviewer settled is laid over the lines that fall inside the decided box.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from statistics import median

from caissa.ingest.pdf.geometry import RectT
from caissa.ingest.pdf.textlayer import PageText, TextLine, TextSpan
from caissa.ocr.review import Action, Decided

__all__ = ["settle_lines"]


def settle_lines(text: PageText, decisions: Sequence[Decided]) -> tuple[PageText, list[RectT], int]:
    """``text`` with the decisions in it, the boxes kept as pictures, and how many applied.

    An edit or an accept puts the reviewer's text in the place of the lines whose centre is in
    the decided box; ``keep_image`` takes the lines out.  A decision without a text to give
    decides nothing.
    """
    lines = list(text.lines)
    pictures: list[RectT] = []
    applied = 0
    for decided in decisions:
        typed = [row for row in decided.text.splitlines() if row.strip()]
        if decided.action is Action.KEEP_IMAGE:
            typed = []
            pictures.append(decided.rect)
        elif decided.action not in (Action.ACCEPT, Action.EDIT) or not typed:
            continue
        inside = [n for n, line in enumerate(lines) if _holds(decided.rect, line.box)]
        settled = _typed_lines(
            typed, [lines[n] for n in inside], decided.rect, engine=text.source)
        at = inside[0] if inside else len(lines)
        lines[at:at] = settled
        for n in reversed(inside):
            del lines[n + len(settled)]
        applied += 1
    return replace(text, lines=tuple(lines)), pictures, applied


def _holds(rect: RectT, box: RectT) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def _typed_lines(
    typed: list[str], read: list[TextLine], rect: RectT, *, engine: str
) -> list[TextLine]:
    """The typed rows as page lines: on the lines they replace, else stacked in the box."""
    if len(typed) == len(read):
        boxes = [line.box for line in read]
    else:
        step = (rect[3] - rect[1]) / max(1, len(typed))
        boxes = [(rect[0], rect[1] + n * step, rect[2], rect[1] + (n + 1) * step)
                 for n in range(len(typed))]
    size = median(line.size for line in read) if read else 0.0
    block = read[0].block_index if read else 0
    return [
        TextLine(box=box, block_index=block, spans=(TextSpan(
            text=row, box=box, size=size or box[3] - box[1], baseline=box[3],
            confidence=1.0, engine=engine, verified=True),))
        for row, box in zip(typed, boxes, strict=True)
    ]
