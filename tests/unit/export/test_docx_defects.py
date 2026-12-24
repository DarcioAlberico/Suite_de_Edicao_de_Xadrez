"""Lists, notes, links, definition terms and row spans, as Word would see them.

Word is not on the test machine, so each test exports a document and then reads
the package the way Word does: numbers are counted from ``w:numPr`` and
``numbering.xml``, an ``r:id`` is looked up in the ``.rels`` of its own part, a
``w:anchor`` is looked up among the bookmarks, a cell's column is counted from
the left edge of its row.
"""

# S314: every XML parsed here was written by the module under test.
# ruff: noqa: S314

from __future__ import annotations

import posixpath
import re
import struct
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from caissa.core.model import (
    Alignment,
    Anchor,
    Block,
    Color,
    Diagram,
    Document,
    Endnote,
    Figure,
    Footnote,
    GameHeaders,
    GameRenderOptions,
    GameScore,
    Group,
    Heading,
    ImageBlock,
    Link,
    LinkKind,
    ListBlock,
    ListItem,
    ListKind,
    MoveNode,
    NoteRef,
    NumberingRef,
    Paragraph,
    ParagraphProps,
    ParagraphStyle,
    Quote,
    Resource,
    ResourceKind,
    StyleSheet,
    Table,
    TableCell,
    TableColumn,
    TableRow,
    Text,
)
from caissa.export.docx import _PPR_ORDER, DocxExporter, DocxOptions, read_docx
from caissa.export.fidelity import export_then_reimport

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
STARTING = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


# --------------------------------------------------------------------------- #
# The package, read the way Word reads it
# --------------------------------------------------------------------------- #
class Package:
    """An exported ``.docx``, opened and checked for what makes Word refuse it."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with zipfile.ZipFile(path) as archive:
            self.data = {name: archive.read(name) for name in archive.namelist()}
        self.parts = {
            name: ET.fromstring(data)
            for name, data in self.data.items()
            if name.endswith((".xml", ".rels"))
        }
        self.body = self.parts["word/document.xml"].find(f"{W}body")

    def rels(self, part: str) -> dict[str, ET.Element]:
        """The relationships of one part, by id."""
        folder, name = posixpath.split(part)
        root = self.parts.get(f"{folder}/_rels/{name}.rels")
        return {} if root is None else {item.get("Id"): item for item in root}

    def bookmarks(self) -> list[str]:
        """Every bookmark name of the package."""
        return [
            item.get(f"{W}name")
            for root in self.parts.values()
            for item in root.iter(f"{W}bookmarkStart")
        ]

    def check(self) -> None:
        """Assert the mechanical preconditions for Word to open the file."""
        types = self.parts["[Content_Types].xml"]
        known = {item.get("Extension") for item in types.findall(f"{TYPES}Default")}
        parts = {item.get("PartName") for item in types.findall(f"{TYPES}Override")}
        for name in self.data:
            assert f"/{name}" in parts or name.rsplit(".", 1)[-1] in known or name.startswith("[")

        self._check_references()

    def _check_references(self) -> None:
        identifiers = [
            item.get(f"{W}id")
            for root in self.parts.values()
            for item in root.iter(f"{W}bookmarkStart")
        ]
        assert len(identifiers) == len(set(identifiers)), "dois bookmarks com o mesmo id"
        assert all(len(name) <= 40 for name in self.bookmarks())

        nums = {item.get(f"{W}numId") for item in self.parts["word/numbering.xml"]}
        styles = {
            item.get(f"{W}styleId") for item in self.parts["word/styles.xml"].iter(f"{W}style")
        }
        for name, root in self.parts.items():
            if not name.startswith("word/") or name.endswith(".rels"):
                continue
            rels = self.rels(name)
            for element in root.iter():
                for key, value in element.attrib.items():
                    if key.startswith(R):
                        assert value in rels, f"{name}: {value} nao existe no .rels da parte"
            for relation in rels.values():
                target = f"word/{relation.get('Target')}"
                assert relation.get("TargetMode") == "External" or target in self.data
            anchors = {link.get(f"{W}anchor") for link in root.iter(f"{W}hyperlink")}
            assert anchors - {None} <= set(self.bookmarks())
            for number in root.iter(f"{W}numId"):
                assert number.get(f"{W}val") in nums
            for style in root.iter(f"{W}pStyle"):
                assert style.get(f"{W}val") in styles
            for properties in root.iter(f"{W}pPr"):
                order = [_PPR_ORDER.index(child.tag.removeprefix(W)) for child in properties]
                assert order == sorted(set(order)), f"w:pPr fora de ordem: {order}"
            for cell in root.iter(f"{W}tc"):
                blocks = [child.tag for child in cell if not child.tag.startswith(f"{W}bookmark")]
                assert blocks[-1] == f"{W}p", "uma celula tem de terminar em paragrafo"

    def lines(self) -> list[str]:
        """Each paragraph of the body as ``"<marker> <text>"``, counted like Word.

        A ``w:num`` with a ``w:startOverride`` restarts its level the first time
        it is used; every ``w:num`` over one ``w:abstractNum`` shares counters.
        """
        numbering = self.parts["word/numbering.xml"]
        abstracts = {
            item.get(f"{W}abstractNumId"): item for item in numbering.findall(f"{W}abstractNum")
        }
        nums = {item.get(f"{W}numId"): item for item in numbering.findall(f"{W}num")}
        counters: dict[tuple[str, int], int] = {}
        used: set[tuple[str, int]] = set()
        lines: list[str] = []
        for paragraph in self.body.iter(f"{W}p"):
            text = _text(paragraph)
            reference = paragraph.find(f"{W}pPr/{W}numPr")
            if reference is None:
                lines.append(text)
                continue
            number = reference.find(f"{W}numId").get(f"{W}val")
            level = int(reference.find(f"{W}ilvl").get(f"{W}val"))
            abstract = nums[number].find(f"{W}abstractNumId").get(f"{W}val")
            definition = abstracts[abstract].findall(f"{W}lvl")[level]
            start = None
            for override in nums[number].findall(f"{W}lvlOverride"):
                if override.get(f"{W}ilvl") == str(level) and (number, level) not in used:
                    start = int(override.find(f"{W}startOverride").get(f"{W}val"))
            used.add((number, level))
            counters[abstract, level] = (
                start if start is not None else counters.get((abstract, level), 0) + 1
            )
            for deeper in range(level + 1, 9):
                counters.pop((abstract, deeper), None)
            marker = re.sub(
                r"%(\d)",
                lambda found, key=abstract: str(counters.get((key, int(found[1]) - 1), 1)),
                definition.find(f"{W}lvlText").get(f"{W}val"),
            )
            lines.append(f"{'  ' * level}{marker} {text}")
        return lines

    def grid(self) -> list[list[str]]:
        """The first table as its rows of ``"column:text"``, ``^`` for a merged cell."""
        rows: list[list[str]] = []
        for row in self.body.find(f"{W}tbl").findall(f"{W}tr"):
            column = 0
            cells: list[str] = []
            for cell in row.findall(f"{W}tc"):
                merge = cell.find(f"{W}tcPr/{W}vMerge")
                covered = merge is not None and merge.get(f"{W}val") != "restart"
                span = cell.find(f"{W}tcPr/{W}gridSpan")
                cells.append(f"{column}:{'^' if covered else _text(cell)}")
                column += int(span.get(f"{W}val")) if span is not None else 1
            rows.append(cells)
        return rows


def _text(element: ET.Element) -> str:
    return "".join(item.text or "" for item in element.iter(f"{W}t"))


def _export(tmp_path: Path, *body: Block, identity: bool = True, **fields: object) -> Package:
    target = tmp_path / "livro.docx"
    DocxExporter().export(
        Document(body=body, **fields), target, DocxOptions(track_identity=identity)
    )
    package = Package(target)
    package.check()
    return package


def _p(*content: object) -> Paragraph:
    return Paragraph(
        content=tuple(Text(content=item) if isinstance(item, str) else item for item in content)
    )


def _item(*content: object) -> ListItem:
    return ListItem(content=tuple(_p(item) if isinstance(item, str) else item for item in content))


def _ordered(*items: ListItem, **fields: object) -> ListBlock:
    return ListBlock(kind=ListKind.ORDERED, items=items, **fields)


def _bullets(*items: ListItem) -> ListBlock:
    return ListBlock(kind=ListKind.UNORDERED, items=items)


def _cell(text: str, **fields: object) -> TableCell:
    return TableCell(content=(_p(text),), **fields)


def _rows(*rows: tuple[TableCell, ...], columns: int = 0) -> Table:
    return Table(
        columns=tuple(TableColumn() for _ in range(columns)),
        rows=tuple(TableRow(cells=cells) for cells in rows),
    )


# --------------------------------------------------------------------------- #
# Lists
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("identity", [True, False])
def test_every_item_carries_its_marker(tmp_path: Path, identity: bool) -> None:
    """The identity bookmark around the paragraph must not cost it its bullet."""
    package = _export(
        tmp_path,
        _bullets(_item("alfa"), _item("beta", "segundo paragrafo")),
        _ordered(_item("um"), _item("dois")),
        identity=identity,
    )
    assert package.lines() == [
        "• alfa", "• beta", "segundo paragrafo", "1. um", "2. dois",
    ]


@pytest.mark.parametrize("identity", [True, False])
def test_nested_lists_take_their_level_and_each_list_its_own_count(
    tmp_path: Path, identity: bool
) -> None:
    """A nested list goes one level in; a new list does not continue the last."""
    package = _export(
        tmp_path,
        _ordered(
            _item("um", _ordered(_item("a"), _item("b"))),
            _item("dois", _ordered(_item("c"), _item("d", _bullets(_item("fundo"))))),
            _item("tres"),
        ),
        _p("prosa"),
        _ordered(_item("cinco"), _item("seis"), start=5),
        _ordered(_item("de novo")),
        identity=identity,
    )
    assert package.lines() == [
        "1. um", "  1. a", "  2. b",
        "2. dois", "  1. c", "  2. d", "    • fundo",
        "3. tres",
        "prosa",
        "5. cinco", "6. seis",
        "1. de novo",
    ]


def test_an_item_that_does_not_open_with_a_paragraph_is_still_counted(tmp_path: Path) -> None:
    """A list or a table opening the item cannot take its number, nor lose it."""
    package = _export(
        tmp_path,
        _ordered(
            _item(_ordered(_item("dentro"))),
            _item(_rows((_cell("celula"),))),
            _item(),
            _item(Quote(content=(_p("citado"),))),
            _item("ultimo"),
        ),
    )
    assert [line.rstrip() for line in package.lines() if line] == [
        "1.", "  1. dentro", "2.", "celula", "3.", "4. citado", "5. ultimo",
    ]


def test_the_number_goes_in_schema_order_and_respects_the_paragraph(tmp_path: Path) -> None:
    """``w:numPr`` follows the style and the keeps; an own numbering wins."""
    own = NumberingRef(definition="Notacao", level=0, start_override=7)
    styled = Paragraph(
        content=(Text(content="com estilo"),),
        props=ParagraphProps(style="Quote", keep_with_next=True, keep_together=True),
    )
    numbered = Paragraph(
        content=(Text(content="com numero"),), props=ParagraphProps(numbering=own)
    )
    package = _export(tmp_path, _ordered(_item(styled), _item(numbered), _item("fim")))
    assert package.lines() == ["1. com estilo", "7. com numero", "2. fim"]
    back = [block for block in read_docx(package.path).body if isinstance(block, Paragraph)]
    assert back[1].props.numbering == own
    assert back[0].props.numbering is None
    assert back[2].props.numbering is None


def test_a_list_in_a_note_is_numbered_too(tmp_path: Path) -> None:
    """``numbering.xml`` has to know the lists the note parts use."""
    _export(
        tmp_path,
        _p("texto", NoteRef(ref="n")),
        Footnote(ref="n", content=(_ordered(_item("na nota"), start=4),)),
    )


# --------------------------------------------------------------------------- #
# Notes
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("kind", "tag"), [(Footnote, "footnote"), (Endnote, "endnote")])
def test_a_note_is_referenced_and_shows_its_number(
    tmp_path: Path, kind: type, tag: str
) -> None:
    """The call is Word's own element, and the note opens with its number."""
    note = kind(ref="e-77", content=(_p("corpo da nota"), _p("segundo")))
    package = _export(tmp_path, _p("texto", NoteRef(ref="e-77")), note)

    assert _text(package.body) == "texto", "a chave interna da nota foi impressa"
    (reference,) = package.body.iter(f"{W}{tag}Reference")
    root = package.parts[f"word/{tag}s.xml"]
    (written,) = [
        item for item in root if item.get(f"{W}id") == reference.get(f"{W}id")
    ]
    assert _text(written).strip() == "corpo da notasegundo"
    first, second = written.findall(f"{W}p")
    assert len(list(first.iter(f"{W}{tag}Ref"))) == 1
    assert not list(second.iter(f"{W}{tag}Ref"))

    back = read_docx(package.path)
    (found,) = [block for block in back.body if isinstance(block, kind)]
    assert found.id == note.id
    assert [item.content[0].content for item in found.content] == ["corpo da nota", "segundo"]
    assert [item.id for item in found.content] == [item.id for item in note.content]


def test_footnotes_and_endnotes_are_counted_apart(tmp_path: Path) -> None:
    """Each part numbers its own notes, so each call names its own part."""
    package = _export(
        tmp_path,
        _p(NoteRef(ref="f"), NoteRef(ref="e1"), NoteRef(ref="e2")),
        Endnote(ref="e1", content=(_p("E1"),)),
        Footnote(ref="f", content=(_p("F"),)),
        Endnote(ref="e2", content=(_p("E2"),)),
    )
    called = [
        _text(item).strip()
        for tag in ("footnote", "endnote")
        for reference in package.body.iter(f"{W}{tag}Reference")
        for item in package.parts[f"word/{tag}s.xml"]
        if item.get(f"{W}id") == reference.get(f"{W}id")
    ]
    assert called == ["F", "E1", "E2"]


def test_a_note_without_a_paragraph_gains_no_content_on_the_way_back(tmp_path: Path) -> None:
    """The paragraph that carries only the number is packaging."""
    package = _export(
        tmp_path,
        _p(NoteRef(ref="vazia"), NoteRef(ref="tabela")),
        Footnote(ref="vazia"),
        Footnote(ref="tabela", content=(_rows((_cell("x"),)),)),
    )
    marks = package.parts["word/footnotes.xml"].iter(f"{W}footnoteRef")
    assert len(list(marks)) == 2
    empty, table = [b for b in read_docx(package.path).body if isinstance(b, Footnote)]
    assert empty.content == ()
    assert [type(block) for block in table.content] == [Table]


# --------------------------------------------------------------------------- #
# Links
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("kind", "tag"), [(Footnote, "footnote"), (Endnote, "endnote")])
def test_a_link_in_a_note_resolves_in_the_part_of_the_note(
    tmp_path: Path, kind: type, tag: str
) -> None:
    """Relationships belong to a part: the document's cannot serve a note."""
    package = _export(
        tmp_path,
        _p(Link(target="https://example.org/a", content=(Text(content="a"),)), NoteRef(ref="n")),
        kind(
            ref="n",
            content=(_p(Link(target="https://example.org/b", content=(Text(content="b"),))),),
        ),
    )
    targets = {}
    for part in ("word/document.xml", f"word/{tag}s.xml"):
        (link,) = package.parts[part].iter(f"{W}hyperlink")
        relation = package.rels(part)[link.get(f"{R}id")]
        assert relation.get("TargetMode") == "External"
        targets[part] = relation.get("Target")
    assert targets == {
        "word/document.xml": "https://example.org/a",
        f"word/{tag}s.xml": "https://example.org/b",
    }


def _png() -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        size = struct.pack(">I", len(body))
        return size + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    head = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        + chunk(b"IEND", b"")
    )


def test_a_picture_in_a_note_resolves_and_has_its_type_declared(tmp_path: Path) -> None:
    """The note parts are rendered before the package lists what it holds."""
    source = tmp_path / "ponto.png"
    source.write_bytes(_png())
    package = _export(
        tmp_path,
        _p("texto", NoteRef(ref="n")),
        Footnote(ref="n", content=(ImageBlock(resource="fig", alt_text="ponto"),)),
        resources=(Resource(key="fig", kind=ResourceKind.IMAGE, path=str(source)),),
    )
    assert list(package.rels("word/footnotes.xml"))
    back = [block for block in read_docx(package.path).body if isinstance(block, Footnote)]
    assert [type(block) for block in back[0].content] == [ImageBlock]
    assert back[0].content[0].resource == "fig"


@pytest.mark.parametrize(
    "destination",
    [
        Heading(level=1, anchor="alvo", content=(Text(content="C1"),)),
        Paragraph(content=(Anchor(name="alvo"), Text(content="x"))),
        Diagram(fen=STARTING, anchor="alvo"),
        Figure(content=(Paragraph(content=(Text(content="x"),)),), anchor="alvo"),
        Group(content=(Paragraph(content=(Text(content="x"),)),), anchor="alvo"),
        Table(rows=(TableRow(cells=(TableCell(),)),), anchor="alvo"),
    ],
    ids=lambda node: type(node).__name__,
)
@pytest.mark.parametrize("target", ["alvo", "#alvo"])
def test_an_internal_link_goes_to_the_bookmark_of_its_target(
    tmp_path: Path, destination: Block, target: str
) -> None:
    """Every block with an anchor is a place an internal link can reach."""
    package = _export(
        tmp_path,
        _p(Link(target=target, kind=LinkKind.INTERNAL, content=(Text(content="ver"),))),
        destination,
    )
    (link,) = package.body.iter(f"{W}hyperlink")
    assert link.get(f"{W}anchor") == "alvo"
    assert link.get(f"{R}id") is None
    assert package.bookmarks().count("alvo") == 1
    assert "hyperlink" not in package.data["word/_rels/document.xml.rels"].decode()
    back = read_docx(package.path)
    assert [type(block) for block in back.body][1:] == [
        Paragraph if isinstance(destination, (Figure, Group)) else type(destination)
    ]


def test_an_anchor_too_long_for_a_bookmark_is_shortened_on_both_ends(tmp_path: Path) -> None:
    """Word takes forty characters; the link and its target must agree on them."""
    stem = "capitulo-sobre-finais-de-torre-e-peao-contra-torre"
    package = _export(
        tmp_path,
        _p(Link(target=f"{stem}-1", kind=LinkKind.INTERNAL, content=(Text(content="1"),))),
        _p(Link(target=f"{stem}-2", kind=LinkKind.INTERNAL, content=(Text(content="2"),))),
        Heading(level=1, anchor=f"{stem}-1", content=(Text(content="A"),)),
        Heading(level=1, anchor=f"{stem}-2", content=(Text(content="B"),)),
    )
    names = [link.get(f"{W}anchor") for link in package.body.iter(f"{W}hyperlink")]
    headings = [
        [mark.get(f"{W}name") for mark in paragraph.iter(f"{W}bookmarkStart")]
        for paragraph in package.body.findall(f"{W}p")[2:]
    ]
    assert names[0] in headings[0]
    assert names[1] in headings[1]
    assert names[0] != names[1]


def test_an_internal_link_to_nowhere_is_text_and_is_reported(tmp_path: Path) -> None:
    """A dead link is not a link; the user is told which one."""
    target = tmp_path / "livro.docx"
    document = Document(
        body=(_p(Link(target="sumiu", kind=LinkKind.INTERNAL, content=(Text(content="ver"),))),)
    )
    result = DocxExporter().export(document, target)
    package = Package(target)
    package.check()
    assert _text(package.body) == "ver"
    assert not list(package.body.iter(f"{W}hyperlink"))
    assert [w.original for w in result.degradation.warnings if w.original == "sumiu"]


# --------------------------------------------------------------------------- #
# Definition lists
# --------------------------------------------------------------------------- #
def test_a_definition_list_prints_its_terms_once(tmp_path: Path) -> None:
    """Term, then definition, with no bullet on either."""
    first = ListItem(term=(Text(content="Zugzwang"),), content=(_p("Quem joga perde."),))
    second = ListItem(term=(Text(content="Tempo"),), content=(_p("Um lance."), _p("Ou dois.")))
    package = _export(tmp_path, ListBlock(kind=ListKind.DEFINITION, items=(first, second)))
    expected = ["Zugzwang", "Quem joga perde.", "Tempo", "Um lance.", "Ou dois."]
    assert package.lines() == expected
    styles = [item.get(f"{W}val") for item in package.body.iter(f"{W}pStyle")]
    assert styles[0] == styles[2]
    assert styles[0] != styles[1] == styles[3] == styles[4]

    back = read_docx(package.path)
    assert ["".join(run.content for run in block.content) for block in back.body] == expected
    assert back.body[0].content[0].id == first.term[0].id
    assert back.body[1].id == first.content[0].id


# --------------------------------------------------------------------------- #
# Row spans
# --------------------------------------------------------------------------- #
def test_a_row_span_keeps_later_cells_in_their_columns(tmp_path: Path) -> None:
    """The row below a tall cell starts after it, not under it."""
    table = _rows((_cell("A", row_span=2), _cell("B")), (_cell("C"),), (_cell("D"), _cell("E")))
    package = _export(tmp_path, table)
    assert package.grid() == [["0:A", "1:B"], ["0:^", "1:C"], ["0:D", "1:E"]]
    assert len(package.body.findall(f"{W}tbl/{W}tblGrid/{W}gridCol")) == 2

    (back,) = [block for block in read_docx(package.path).body if isinstance(block, Table)]
    assert [[cell.row_span for cell in row.cells] for row in back.rows] == [[2, 1], [1], [1, 1]]
    assert [[cell.id for cell in row.cells] for row in back.rows] == [
        [cell.id for cell in row.cells] for row in table.rows
    ]


def test_row_and_column_spans_combine(tmp_path: Path) -> None:
    """A block of two by two, a tall last column and a span right above another."""
    table = _rows(
        (_cell("A", row_span=2, col_span=2, shading=Color.from_hex("#FFEE00")),
         _cell("B"), _cell("C", row_span=3)),
        (_cell("D"),),
        (_cell("E", row_span=2), _cell("F", col_span=2)),
        (_cell("G"), _cell("H"), _cell("I")),
        columns=4,
    )
    package = _export(tmp_path, table)
    assert package.grid() == [
        ["0:A", "2:B", "3:C"],
        ["0:^", "2:D", "3:^"],
        ["0:E", "1:F", "3:^"],
        ["0:^", "1:G", "2:H", "3:I"],
    ]
    below = package.body.find(f"{W}tbl").findall(f"{W}tr")[1].find(f"{W}tc")
    assert below.find(f"{W}tcPr/{W}shd").get(f"{W}fill") == "FFEE00"
    assert len(package.body.findall(f"{W}tbl/{W}tblGrid/{W}gridCol")) == 4

    (back,) = [block for block in read_docx(package.path).body if isinstance(block, Table)]
    assert [[(cell.row_span, cell.col_span) for cell in row.cells] for row in back.rows] == [
        [(cell.row_span, cell.col_span) for cell in row.cells] for row in table.rows
    ]


def test_a_span_ends_with_the_table_and_reaches_an_empty_row(tmp_path: Path) -> None:
    """As in HTML: no row is invented, and a row all covered is still a row."""
    package = _export(
        tmp_path, _rows((_cell("A", row_span=2), _cell("B", row_span=9)), (), (_cell("C"),))
    )
    assert package.grid() == [["0:A", "1:B"], ["0:^", "1:^"], ["0:C", "1:^"]]


# --------------------------------------------------------------------------- #
# Styles
# --------------------------------------------------------------------------- #
def test_a_paragraph_style_is_written_in_schema_order(tmp_path: Path) -> None:
    """``w:style/w:pPr`` is a sequence too; ``Package.check`` reads its order."""
    style = ParagraphStyle(
        name="Corpo",
        paragraph=ParagraphProps(
            alignment=Alignment.JUSTIFY, keep_together=True, keep_with_next=True, outline_level=2
        ),
    )
    package = _export(tmp_path, _p("a"), styles=StyleSheet(paragraph_styles=(style,)))
    assert 'w:styleId="Corpo"' in package.data["word/styles.xml"].decode()


# --------------------------------------------------------------------------- #
# The header of a game
# --------------------------------------------------------------------------- #
def _game(**fields: object) -> GameScore:
    return GameScore(
        headers=GameHeaders(white="Ana", black="Bia", event="Copa", result="1-0"),
        children=(MoveNode(san="e4", ply=1),),
        **fields,
    )


def _printed(tmp_path: Path, *body: Block) -> list[str]:
    """The paragraphs Word prints, hidden runs left out."""
    root = _export(tmp_path, *body).body
    shown = [
        "".join(_text(run) for run in item.iter(f"{W}r") if run.find(f"{W}rPr/{W}vanish") is None)
        for item in root.iter(f"{W}p")
    ]
    return [text.strip() for text in shown if text.strip()]


def test_a_game_says_who_played(tmp_path: Path) -> None:
    """The moves were printed with no players and no event."""
    expected = ["Titulo", "Ana \u2013 Bia", "Copa", "1. e4 1-0"]
    assert _printed(tmp_path, _game(title="Titulo")) == expected


def test_the_render_options_silence_the_header_and_the_result(tmp_path: Path) -> None:
    options = GameRenderOptions(show_headers=False, show_result=False)
    assert _printed(tmp_path, _game(render=options)) == ["1. e4"]


@pytest.mark.parametrize("identity", [True, False])
@pytest.mark.parametrize("shown", [True, False])
def test_the_header_of_a_game_does_not_come_back_as_prose(
    tmp_path: Path, identity: bool, shown: bool
) -> None:
    """It was generated from the game, alone and as the solution of a diagram."""
    options = GameRenderOptions(show_headers=shown, show_result=shown)
    game = _game(title="Titulo", render=options)
    study = Diagram(fen=STARTING, caption=(Text(content="Estudo"),), solution=_game(render=options))
    target = tmp_path / "livro.docx"
    DocxExporter().export(
        Document(body=(game, study, _p("fim"))), target, DocxOptions(track_identity=identity)
    )
    body = read_docx(target).body
    assert [type(block) for block in body] == [GameScore, Diagram, Paragraph]
    if identity:
        assert [body[0].id, body[1].id] == [game.id, study.id]
    for score in (body[0], body[1].solution):
        assert score.children[0].san == "e4"
        assert score.headers.result == "1-0"


# --------------------------------------------------------------------------- #
# Nothing silent
# --------------------------------------------------------------------------- #
def test_the_round_trip_loses_nothing_undeclared(tmp_path: Path) -> None:
    """Every node above either comes back or is declared as substituted."""
    document = Document(
        body=(
            _p(Anchor(name="alvo"), "C1"),
            _p("ver ", Link(target="alvo", kind=LinkKind.INTERNAL, content=(Text(content="C1"),))),
            _ordered(_item("um", _bullets(_item("a"))), _item(), start=3),
            ListBlock(
                kind=ListKind.DEFINITION,
                items=(ListItem(term=(Text(content="Zug"),), content=(_p("def"),)),),
            ),
            _rows((_cell("A", row_span=2), _cell("B")), (_cell("C"),), columns=2),
            _p("nota", NoteRef(ref="e")),
            Endnote(ref="e", content=(_p("fim"),)),
        )
    )
    report = export_then_reimport(document, "docx", directory=tmp_path)
    assert not report.undeclared_missing, report
    assert not report.silent_losses, report


@pytest.mark.parametrize("target", ["autor@example.org", "mailto:autor@example.org"])
def test_a_mail_link_opens_the_mail_program(tmp_path: Path, target: str) -> None:
    link = Link(target=target, kind=LinkKind.EMAIL, content=(Text(content="escreva"),))
    path = DocxExporter().export(Document(body=(_p(link),)), tmp_path / "l.docx").path
    with zipfile.ZipFile(path) as package:
        rels = ET.fromstring(package.read("word/_rels/document.xml.rels"))
    links = [rel.get("Target") for rel in rels if rel.get("Type", "").endswith("/hyperlink")]
    assert links == ["mailto:autor@example.org"]
