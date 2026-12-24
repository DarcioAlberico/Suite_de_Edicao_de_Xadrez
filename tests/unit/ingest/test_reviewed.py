"""Where on the page the reviewer's text lands."""

from __future__ import annotations

import pytest

from caissa.ingest.pdf.geometry import PageFrame
from caissa.ingest.pdf.reviewed import settle_lines
from caissa.ingest.pdf.textlayer import PageText, TextLine, TextSpan
from caissa.ocr.review import Action, Decided

BOX = (100.0, 200.0, 300.0, 260.0)


def _line(text: str, top: float, *, left: float = 100.0, size: float = 9.0, block: int = 4):
    box = (left, top, left + 200.0, top + 10.0)
    return TextLine(
        box=box, block_index=block, spans=(TextSpan(text=text, box=box, size=size, baseline=top),)
    )


def _page(*lines: TextLine) -> PageText:
    return PageText(frame=PageFrame(0, 400.0, 600.0), lines=lines, source="glyph")


def _settle(page: PageText, text: str, rect=BOX, action=Action.EDIT):
    return settle_lines(page, [Decided(page_index=0, rect=rect, action=action, text=text)])


def test_as_many_rows_as_lines_keep_the_place_and_the_look_of_each_line():
    page = _page(_line("antes", 150), _line("um", 205, size=8), _line("dois", 220, size=12),
                 _line("tres", 240, size=9), _line("depois", 300))
    text, pictures, applied = _settle(page, "UM\nDOIS\n\nTRES")
    assert [line.text for line in text.lines] == ["antes", "UM", "DOIS", "TRES", "depois"]
    assert [line.box for line in text.lines] == [line.box for line in page.lines]
    settled = text.lines[1:4]
    assert [line.spans[0].size for line in settled] == [9, 9, 9]
    assert [line.spans[0].baseline for line in settled] == [215, 230, 250]
    assert {line.block_index for line in settled} == {4}
    assert all(line.spans[0].verified and line.spans[0].engine == "glyph" for line in settled)
    assert (pictures, applied) == ([], 1)


def test_other_row_counts_share_the_height_of_the_decided_box():
    text, _, _ = _settle(_page(_line("um", 205)), "a\nb\nc")
    assert [line.box for line in text.lines] == [
        (100, 200, 300, 220), (100, 220, 300, 240), (100, 240, 300, 260)]


def test_text_typed_where_nothing_was_read_goes_last_with_the_height_of_its_row():
    text, _, applied = _settle(_page(_line("antes", 150)), "novo")
    line = text.lines[-1]
    assert (line.text, line.box, line.spans[0].size, line.block_index) == ("novo", BOX, 60, 0)
    assert applied == 1


@pytest.mark.parametrize(("line", "inside"), [
    (_line("x", 195), True),  # centre on the top edge
    (_line("x", 194), False),
    (_line("x", 255), True),  # centre on the bottom edge
    (_line("x", 256), False),
    (_line("x", 220, left=0.0), True),  # centre on the left edge
    (_line("x", 220, left=-1.0), False),
    (_line("x", 220, left=200.0), True),  # centre on the right edge
    (_line("x", 220, left=201.0), False),
])
def test_a_line_belongs_to_the_box_that_holds_its_centre(line, inside):
    text, _, _ = _settle(_page(line), "novo")
    assert ("x" not in [row.text for row in text.lines]) is inside


def test_a_box_kept_as_a_picture_loses_its_lines_and_only_them():
    page = _page(_line("antes", 150), _line("um", 205), _line("dois", 220), _line("depois", 300))
    text, pictures, applied = _settle(page, "", action=Action.KEEP_IMAGE)
    assert [line.text for line in text.lines] == ["antes", "depois"]
    assert (pictures, applied) == ([BOX], 1)


@pytest.mark.parametrize(("action", "typed"), [(Action.EDIT, " \n"), (Action.ACCEPT, "")])
def test_a_decision_without_a_text_leaves_the_page_as_it_was(action, typed):
    page = _page(_line("um", 205))
    assert _settle(page, typed, action=action) == (page, [], 0)
