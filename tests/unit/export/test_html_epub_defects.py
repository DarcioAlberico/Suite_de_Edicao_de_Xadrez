"""O que o HTML e o EPUB prometem a quem abre o arquivo: XML legível, notas e ligações que chegam.

Tudo passa pela exportação pública e pela leitura do arquivo escrito. ``_audit`` cobra de cada
saída o que vale para qualquer livro: toda página é XML bem formado, nenhum ``id`` se repete na
página e toda ligação interna chega a um arquivo e a um ``id`` que existem.
"""

from __future__ import annotations

import errno
import io
import json
import posixpath
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from caissa.core.model import (
    Anchor,
    Block,
    CodeBlock,
    Document,
    DocumentMetadata,
    Footnote,
    Heading,
    IndexEntry,
    Inline,
    Link,
    LinkKind,
    NoteRef,
    Paragraph,
    RawPassthrough,
    Resource,
    ResourceKind,
    RunProps,
    StyleSheet,
    TableOfContents,
    Text,
    document_from_payload,
)
from caissa.export.epub import EpubExporter, EpubOptions, read_epub
from caissa.export.html import HtmlExporter, HtmlOptions

XHTML = "{http://www.w3.org/1999/xhtml}"
FORMATS = ("single", "site", "epub")


def _paragraph(*parts: str | Inline) -> Paragraph:
    return Paragraph(
        content=tuple(Text(content=part) if isinstance(part, str) else part for part in parts)
    )


def _heading(title: str, *, level: int = 1, anchor: str | None = None) -> Heading:
    return Heading(level=level, anchor=anchor, content=(Text(content=title),))


def _note(ref: str, *, marker: str | None = None) -> Footnote:
    return Footnote(ref=ref, marker=marker, content=(_paragraph(f"nota {ref}"),))


def _export(document: Document, folder: Path, kind: str, **options: Any) -> Path:
    if kind == "epub":
        target = folder / "livro.epub"
        EpubExporter().export(document, target, EpubOptions(**options))
    else:
        target = folder / "index.html"
        HtmlExporter().export(document, target, HtmlOptions(mode=kind, **options))
    return target


def _parts(target: Path) -> dict[str, str]:
    """Every text part of the export, by its path inside the package or the site."""
    if target.suffix == ".epub":
        with zipfile.ZipFile(target) as archive:
            return {
                name: archive.read(name).decode("utf-8")
                for name in archive.namelist()
                if name.endswith((".xhtml", ".opf", ".ncx", ".css", ".json"))
            }
    others = sorted(path for path in target.parent.glob("*.html") if path != target)
    return {path.name: path.read_text(encoding="utf-8") for path in [target, *others]}


def _pages(target: Path) -> dict[str, ET.Element]:
    """The XML parts, parsed by a real XML parser, HTML tag names without the namespace."""
    pages: dict[str, ET.Element] = {}
    for name, text in _parts(target).items():
        if name.endswith((".css", ".json")):
            continue
        root = ET.fromstring(re.sub(r"<!DOCTYPE[^>]*>", "", text))  # noqa: S314 -- arquivo nosso
        for element in root.iter():
            element.tag = str(element.tag).removeprefix(XHTML)
        pages[name] = root
    return pages


def _audit(target: Path) -> dict[str, ET.Element]:
    pages = _pages(target)
    ids: dict[str, set[str]] = {}
    for name, root in pages.items():
        found = [element.get("id") for element in root.iter() if element.get("id")]
        assert len(found) == len(set(found)), f"id repetido em {name}: {found}"
        ids[name] = {str(item) for item in found}
    for name, root in pages.items():
        for link in root.iter("a"):
            href = link.get("href")
            if href is None or "://" in href:
                continue
            file, _, fragment = href.partition("#")
            page = posixpath.normpath(posixpath.join(posixpath.dirname(name), file))
            page = page if file else name
            assert page in pages, f"{name}: {href} aponta para um arquivo que não existe"
            assert not fragment or fragment in ids[page], f"{name}: {href} não chega a nada"
    return pages


def _texts(pages: dict[str, ET.Element], tag: str) -> list[str]:
    return ["".join(element.itertext()) for root in pages.values() for element in root.iter(tag)]


def _calls(pages: dict[str, ET.Element]) -> list[str]:
    return [
        "".join(element.itertext())
        for root in pages.values()
        for element in root.iter()
        if element.get("data-ir") == "note_ref"
    ]


def _notes(pages: dict[str, ET.Element]) -> list[tuple[str, str]]:
    """``(marker, ref)`` of each printed note, in the order they are printed."""
    return [
        ("".join(next(e for e in note.iter("span") if e.get("class") == "marker").itertext()),
         note.get("data-ref") or "")
        for root in pages.values()
        for note in root.iter("aside")
    ]


# --------------------------------------------------------------------------- #
# Notas
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kind", FORMATS)
def test_a_call_and_its_note_carry_the_same_number(tmp_path: Path, kind: str) -> None:
    document = Document(
        body=(
            _heading("Um", anchor="um"),
            _paragraph("a", NoteRef(ref="x"), " b", NoteRef(ref="y")),
            _note("x"),
            _note("y"),
            _heading("Dois", anchor="dois"),
            _paragraph("c", NoteRef(ref="z")),
            _note("z"),
        )
    )
    pages = _audit(_export(document, tmp_path, kind))
    assert _calls(pages) == ["1", "2", "3"]
    assert _notes(pages) == [("1", "x"), ("2", "y"), ("3", "z")]


@pytest.mark.parametrize("kind", FORMATS)
def test_notes_gathered_at_the_end_are_numbered_by_their_first_call(
    tmp_path: Path, kind: str
) -> None:
    document = Document(
        body=(
            _paragraph("a", NoteRef(ref="y"), " b", NoteRef(ref="x"), " c", NoteRef(ref="y")),
            _note("solta"),
            _note("x"),
            _note("y"),
        )
    )
    pages = _audit(_export(document, tmp_path, kind))
    assert _calls(pages) == ["1", "2", "1"]
    assert _notes(pages) == [("1", "y"), ("2", "x"), ("3", "solta")]


def test_a_mark_written_on_the_note_is_the_mark_of_its_call(tmp_path: Path) -> None:
    document = Document(
        body=(
            _paragraph("a", NoteRef(ref="x"), " b", NoteRef(ref="y", marker="†")),
            _note("x", marker="*"),
            _note("y"),
        )
    )
    pages = _audit(_export(document, tmp_path, "single"))
    assert _calls(pages) == ["*", "†"]
    assert _notes(pages) == [("*", "x"), ("†", "y")]


def test_a_number_the_author_fixed_is_not_given_to_another_note(tmp_path: Path) -> None:
    document = Document(
        body=(
            _paragraph("a", NoteRef(ref="x"), " b", NoteRef(ref="y")),
            _note("x"),
            _note("y", marker="1"),
        )
    )
    pages = _audit(_export(document, tmp_path, "single"))
    assert _calls(pages) == ["2", "1"]
    assert _notes(pages) == [("2", "x"), ("1", "y")]


@pytest.mark.parametrize("kind", FORMATS)
def test_a_note_called_inside_a_link_still_gets_its_way_back(
    tmp_path: Path, kind: str
) -> None:
    link = Link(
        target="https://exemplo.org/",
        kind=LinkKind.EXTERNAL,
        content=(Text(content="fora"), NoteRef(ref="x")),
    )
    document = Document(body=(_paragraph(link), _note("x")))
    pages = _audit(_export(document, tmp_path, kind))
    back = [link for root in pages.values() for link in root.iter("a")
            if link.get("class") == "backref"]
    assert [bool(link.get("href")) for link in back] == [True]


# --------------------------------------------------------------------------- #
# Caracteres que o XML não admite
# --------------------------------------------------------------------------- #
#: O que sai de um PDF (quebra de página, NUL) e o que o XML 1.0 também recusa.
ILLEGAL = {
    "quebra-de-pagina": "\x0c",
    "nul": "\x00",
    "substituto-solto": chr(0xD800),
    "nao-caractere": chr(0xFFFE) + chr(0xFFFF),
}


@pytest.mark.parametrize("illegal", ILLEGAL.values(), ids=ILLEGAL.keys())
@pytest.mark.parametrize("kind", FORMATS)
def test_an_illegal_character_never_reaches_the_markup(
    tmp_path: Path, kind: str, illegal: str
) -> None:
    dirty = f"for{illegal}ma\t\U0001f600"
    document = Document(
        metadata=DocumentMetadata(
            title=dirty, subtitle=dirty, description=dirty, subjects=(dirty,), publisher=dirty
        ),
        body=(
            _heading(dirty, anchor="um"),
            Paragraph(content=(Text(content=dirty, props=RunProps(font_family=dirty)),)),
            _paragraph(Link(target="um", kind=LinkKind.INTERNAL, title=dirty,
                            content=(Text(content=dirty),)),
                       IndexEntry(terms=(dirty,)),
                       NoteRef(ref="x", marker=dirty)),
            CodeBlock(text=dirty, language=dirty),
            RawPassthrough(format="html", text=f"<p>{dirty}</p>"),
            RawPassthrough(format="latex", text=dirty),
            _note("x", marker=dirty),
        ),
    )
    target = _export(document, tmp_path, kind, embed_ir=True)
    pages = _audit(target)
    for name, text in _parts(target).items():
        assert not set(text) & set(illegal), name
    assert "forma\t\U0001f600" in _texts(pages, "h1")

    if kind == "epub":
        sidecar = _parts(target)["OEBPS/caissa-ir.json"]
    else:
        sidecar = next(e.text or "" for e in pages["index.html"].iter("script")
                       if e.get("id") == "caissa-ir")
    assert document_from_payload(json.loads(sidecar))[0] == document, "o IR guardado é o exato"


# --------------------------------------------------------------------------- #
# Ligações
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kind", FORMATS)
def test_a_link_reaches_the_page_its_target_landed_on(tmp_path: Path, kind: str) -> None:
    def go(target: str) -> Link:
        return Link(target=target, kind=LinkKind.INTERNAL, content=(Text(content=target),))

    document = Document(
        body=(
            _heading("Um", anchor="um"),
            _paragraph(go("dois"), go("um"), NoteRef(ref="x"), IndexEntry(terms=("Roque",))),
            _note("x"),
            _heading("Dois", anchor="dois"),
            _paragraph(go("um"), go("dois")),
            _heading("Três", anchor="tres"),
            _paragraph(go("um")),
        )
    )
    pages = _audit(_export(document, tmp_path, kind))
    links = {
        element.get("href")
        for root in pages.values()
        for element in root.iter("a")
        if element.get("data-target") == "dois"
    }
    second = {"single": "#dois", "site": "cap001.html#dois", "epub": "s001.xhtml#dois"}[kind]
    assert links == {second, "#dois"}, "de fora pelo arquivo, de dentro só pelo fragmento"


@pytest.mark.parametrize("kind", ["site", "epub"])
def test_markup_quoted_as_text_is_not_taken_for_a_link(tmp_path: Path, kind: str) -> None:
    sample = '<a href="#dois" id="dois">href="#nada"</a>'
    document = Document(
        body=(
            _heading("Um"),
            CodeBlock(text=sample),
            _heading("Dois", anchor="dois"),
            _paragraph(Link(target="dois", kind=LinkKind.INTERNAL, content=(Text(content="v"),))),
        )
    )
    pages = _audit(_export(document, tmp_path, kind))
    assert _texts(pages, "code") == [sample]


@pytest.mark.parametrize("kind", FORMATS)
def test_an_anchor_name_the_markup_cannot_hold_is_still_reached(
    tmp_path: Path, kind: str
) -> None:
    """``três`` and ``trës`` both become ``tr-s``: each link must reach its own target."""
    names = ("três", "trës", "tr-s", "tr-s-1", "abertura 1", "#abertura 2")

    def go(name: str) -> Link:
        return Link(target=name, kind=LinkKind.INTERNAL, content=(Text(content=name),))

    document = Document(
        body=(
            _heading("Um", anchor="três"),
            _paragraph(*(go(name) for name in names), NoteRef(ref="nota 1")),
            _heading("Dois", anchor="trës"),
            _paragraph(*(Anchor(name=name.removeprefix("#")) for name in names[2:])),
            _paragraph(*(go(name) for name in names), go("note-nota 1")),
            _note("nota 1"),
        )
    )
    pages = _audit(_export(document, tmp_path, kind))
    reached: dict[str, set[str]] = {}
    for page, root in pages.items():
        for link in root.iter("a"):
            if link.get("data-target"):
                file, _, fragment = (link.get("href") or "").partition("#")
                target = pages[posixpath.join(posixpath.dirname(page), file) if file else page]
                element = next(e for e in target.iter() if e.get("id") == fragment)
                name = element.get("data-anchor") or element.get("data-name")
                name = name or f"note-{element.get('data-ref')}"
                reached.setdefault(str(link.get("data-target")).removeprefix("#"), set()).add(name)
    wanted = [name.removeprefix("#") for name in names] + ["note-nota 1"]
    assert reached == {name: {name} for name in wanted}
    ids = [e.get("id") or "" for root in pages.values() for e in root.iter()]
    assert not [item for item in ids if " " in item], "um id não admite espaço"


@pytest.mark.parametrize("kind", FORMATS)
def test_a_repeated_anchor_name_leads_to_the_first(tmp_path: Path, kind: str) -> None:
    link = Link(target="x", kind=LinkKind.INTERNAL, content=(Text(content="v"),))
    document = Document(
        body=(
            _paragraph(Anchor(name="x-1"), link),
            _heading("Um", anchor="x"),
            _heading("Dois", anchor="x"),
            _heading("Três", anchor="x"),
        )
    )
    pages = _audit(_export(document, tmp_path, kind))
    (href,) = (e.get("href") for root in pages.values() for e in root.iter("a")
               if e.get("data-target") == "x")
    fragment = str(href).partition("#")[2]
    (target,) = (e for root in pages.values() for e in root.iter() if e.get("id") == fragment)
    assert "".join(target.itertext()) == "Um"


# --------------------------------------------------------------------------- #
# Sumário
# --------------------------------------------------------------------------- #
def _outline(items: ET.Element) -> list[Any]:
    """The nested list as ``[title, [children]]``, refusing what EPUB's navigation refuses."""
    outline: list[Any] = []
    assert len(items), "lista vazia"
    for item in items:
        assert item.tag == "li", f"<{item.tag}> direto na lista"
        assert [child.tag for child in item] in (["a"], ["a", "ol"])
        title = "".join(item[0].itertext())
        assert title.strip(), "entrada sem título"
        outline.append([title, _outline(item[1])] if len(item) == 2 else [title])
    return outline


@pytest.mark.parametrize("kind", ["site", "epub"])
@pytest.mark.parametrize(
    ("levels", "expected"),
    [
        ((1, 2, 2, 1), [["1a", [["2b"], ["2c"]]], ["1d"]]),
        ((2, 1), [["2a"], ["1b"]]),
        ((3, 2, 1, 2), [["3a"], ["2b"], ["1c", [["2d"]]]]),
        ((1, 3, 2), [["1a", [["3b"], ["2c"]]]]),
        ((1, 3, 2, 3, 1), [["1a", [["3b"], ["2c", [["3d"]]]]], ["1e"]]),
    ],
)
def test_the_contents_nest_whatever_levels_the_book_jumps(
    tmp_path: Path, kind: str, levels: tuple[int, ...], expected: list[Any]
) -> None:
    body: tuple[Block, ...] = tuple(
        _heading(f"{level}{letter}", level=level)
        for level, letter in zip(levels, "abcde", strict=False)
    )
    pages = _audit(_export(Document(body=body), tmp_path, kind))
    page = pages["OEBPS/nav.xhtml" if kind == "epub" else "index.html"]
    toc = next(nav for nav in page.iter("nav") if "toc" in (nav.get("id"), nav.get("class")))
    lists = [child for child in toc if child.tag == "ol"]
    assert len(lists) == 1, "o EPUB aceita uma lista só no <nav>"
    assert _outline(lists[0]) == expected


@pytest.mark.parametrize("kind", FORMATS)
def test_a_contents_block_lists_the_book_under_its_title(tmp_path: Path, kind: str) -> None:
    block = TableOfContents(title=(Text(content="Conteúdo"),))
    document = Document(
        body=(block, _heading("Um"), _heading("Dentro", level=2), block, _heading("Dois"))
    )
    pages = _audit(_export(document, tmp_path, kind))
    blocks = [nav for root in pages.values() for nav in root.iter("nav")
              if nav.get("data-ir") == "table_of_contents"]
    assert len(blocks) == 2
    for nav in blocks:
        assert [child.tag for child in nav] == ["h2", "ol"]
        assert _outline(nav[1]) == [["Um", [["Dentro"]]], ["Dois"]]
        assert all(link.get("href") for link in nav.iter("a"))


@pytest.mark.parametrize("kind", FORMATS)
def test_each_contents_block_keeps_to_its_own_levels(tmp_path: Path, kind: str) -> None:
    document = Document(
        body=(
            TableOfContents(min_level=1, max_level=1),
            TableOfContents(min_level=2, max_level=3),
            TableOfContents(min_level=5, max_level=6),
            *(_heading(f"H{level}", level=level) for level in (1, 2, 3, 4)),
        )
    )
    pages = _audit(_export(document, tmp_path, kind))
    navs = [nav for root in pages.values() for nav in root.iter("nav")]
    blocks = [nav for nav in navs if nav.get("data-ir") == "table_of_contents"]
    assert [[_outline(child) for child in nav if child.tag == "ol"] for nav in blocks] == [
        [[["H1"]]],
        [[["H2", [["H3"]]]]],
        [],
    ]
    whole = [["H1", [["H2", [["H3", [["H4"]]]]]]]]
    automatic = [nav for nav in navs if nav not in blocks and "toc" in (nav.get("id"),
                                                                       nav.get("class"))]
    lists = [_outline(child) for nav in automatic for child in nav if child.tag == "ol"]
    assert lists == ([] if kind == "single" else [whole])


@pytest.mark.parametrize("kind", FORMATS)
def test_the_levels_of_an_index_entry_are_told_apart_by_a_dash(tmp_path: Path, kind: str) -> None:
    entry = IndexEntry(terms=("Defesa", "Índia & Grünfeld"))
    pages = _audit(_export(Document(body=(_paragraph("a", entry),)), tmp_path, kind))
    items = [item for root in pages.values() for item in root.iter("li")
             if (item.get("class") or "").startswith("index-level")]
    assert [item.text for item in items] == ["Defesa — Índia & Grünfeld "]


# --------------------------------------------------------------------------- #
# Fontes
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def faces(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Two tiny TrueType files, so the test does not depend on what Windows has installed."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    paths = []
    for name in ("normal", "negrito"):
        pen = TTGlyphPen(None)
        pen.moveTo((0, 0))
        for point in ((0, 500), (500, 500), (500, 0)):
            pen.lineTo(point)
        pen.closePath()
        box = pen.glyph()
        builder = FontBuilder(1000, isTTF=True)
        builder.setupGlyphOrder([".notdef", "a", "b"])
        builder.setupCharacterMap({ord("a"): "a", ord("b"): "b"})
        builder.setupGlyf({".notdef": box, "a": box, "b": box})
        builder.setupHorizontalMetrics(dict.fromkeys((".notdef", "a", "b"), (600, 0)))
        builder.setupHorizontalHeader(ascent=800, descent=-200)
        builder.setupNameTable({"familyName": "Dupla", "styleName": name})
        builder.setupOS2()
        builder.setupPost()
        path = tmp_path_factory.mktemp("fontes") / f"{name}.ttf"
        builder.save(path)
        paths.append(path)
    return paths[0], paths[1]


def _font_book(faces: tuple[Path, Path], *, subset: bool) -> Document:
    return Document(
        body=(_paragraph("ab"),),
        styles=StyleSheet(default_run=RunProps(font_family="Dupla")),
        resources=tuple(
            Resource(key=path.stem, kind=ResourceKind.FONT, path=str(path), family="Dupla",
                     weight=weight, embed=True, subset=subset)
            for path, weight in zip(faces, (400, 700), strict=True)
        ),
    )


def _embedded(target: Path) -> list[tuple[str, str, str, bytes]]:
    """``(name, media type, CSS format, first bytes)`` of each face the manifest declares."""
    with zipfile.ZipFile(target) as archive:
        opf = ET.fromstring(archive.read("OEBPS/content.opf"))  # noqa: S314 -- arquivo nosso
        css = archive.read("OEBPS/Styles/fonts.css").decode("utf-8")
        declared = dict(re.findall(r'url\("\.\./([^"]+)"\) format\("([^"]+)"\)', css))
        items = [
            (str(item.get("href")), str(item.get("media-type")))
            for item in opf.iter("{http://www.idpf.org/2007/opf}item")
            if str(item.get("href")).startswith("Fonts/")
        ]
        packaged = [name for name in archive.namelist() if name.startswith("OEBPS/Fonts/")]
        assert sorted(packaged) == sorted(f"OEBPS/{href}" for href, _ in items)
        return [
            (href, media, declared[href], archive.read(f"OEBPS/{href}")[:4])
            for href, media in items
        ]


@pytest.mark.parametrize("subset", [True, False])
def test_two_faces_of_one_family_are_two_files(
    tmp_path: Path, faces: tuple[Path, Path], subset: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("caissa.typeset.fonts._brotli_available", lambda: False)
    target = _export(_font_book(faces, subset=subset), tmp_path, "epub")
    embedded = _embedded(target)
    assert len({name.lower() for name, *_ in embedded}) == 2
    assert {row[1:] for row in embedded} == {("font/ttf", "truetype", b"\x00\x01\x00\x00")}
    assert all(name.endswith(".ttf") for name, *_ in embedded)


def test_with_the_compressor_the_face_is_woff2_in_name_type_and_bytes(
    tmp_path: Path, faces: tuple[Path, Path]
) -> None:
    """In a child process with a stand-in ``brotli``: fontTools decides on it at import time."""
    (tmp_path / "brotli.py").write_text(
        "MODE_FONT = 2\ndef compress(data, mode=0, **_): return bytes(data)\n", encoding="utf-8"
    )
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "here = str(Path(sys.argv[1]))\n"
        "sys.path[:0] = [here, sys.argv[2]]\n"
        "from test_html_epub_defects import _export, _font_book\n"
        "_export(_font_book((Path(sys.argv[3]), Path(sys.argv[4])), subset=True),"
        " Path(here), 'epub')\n"
    )
    subprocess.run(  # noqa: S603 -- comando do próprio teste
        [sys.executable, "-c", script, tmp_path, Path(__file__).parent, *faces],
        check=True, capture_output=True, text=True,
    )
    embedded = _embedded(tmp_path / "livro.epub")
    assert {row[1:] for row in embedded} == {("font/woff2", "woff2", b"wOF2")}
    assert len(embedded) == 2
    assert all(name.endswith(".woff2") for name, *_ in embedded)


# --------------------------------------------------------------------------- #
# Uma exportação que falha não leva o arquivo bom
# --------------------------------------------------------------------------- #
class _FullDisk:
    """A stream that opens and then has no room for the first byte."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def __enter__(self) -> _FullDisk:
        return self

    def __exit__(self, *_: object) -> None:
        self._stream.close()

    def write(self, _data: object) -> int:
        raise OSError(errno.ENOSPC, "disco cheio")


@pytest.mark.parametrize("kind", FORMATS)
def test_a_full_disk_leaves_the_previous_export_whole(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = Document(body=(_heading("Um"), _paragraph("a"), _heading("Dois")))
    _export(before, tmp_path, kind)
    kept = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    real = io.open

    def full(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        stream = real(file, mode, *args, **kwargs)
        return _FullDisk(stream) if "w" in mode else stream

    after = Document(body=(_heading("Outro"), _paragraph("b"), _heading("Mais")))
    with monkeypatch.context() as patch:
        patch.setattr(io, "open", full)
        with pytest.raises(OSError, match="disco cheio"):
            _export(after, tmp_path, kind)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == kept


def test_a_site_page_that_cannot_be_written_leaves_the_index_alone(tmp_path: Path) -> None:
    one = Document(body=(_heading("Um"),))
    index = _export(one, tmp_path, "site")
    kept = index.read_bytes()
    (tmp_path / "cap001.html").mkdir()
    with pytest.raises(OSError):  # noqa: PT011 -- o tipo exato muda de plataforma
        _export(Document(body=(_heading("A"), _heading("B"))), tmp_path, "site")
    assert index.read_bytes() == kept


def test_pages_a_shorter_site_no_longer_uses_are_named_and_kept(tmp_path: Path) -> None:
    """Nothing on disk proves who wrote ``cap002.html``: it may be the user's own."""
    long = Document(body=(_heading("A"), _heading("B"), _heading("C")))
    target = tmp_path / "index.html"
    options = HtmlOptions(mode="site")
    first = HtmlExporter().export(long, target, options)
    kept = (tmp_path / "cap002.html").read_bytes()
    second = HtmlExporter().export(Document(body=long.body[:2]), target, options)

    assert not [note for note in first.notes if "cap" in note]
    (note,) = (note for note in second.notes if "cap" in note)
    assert "cap002.html" in note
    assert "cap001.html" not in note
    assert (tmp_path / "cap002.html").read_bytes() == kept
    assert tmp_path / "cap002.html" not in second.artifacts


def test_the_notes_come_back_where_the_author_wrote_them(tmp_path: Path) -> None:
    """Printing the notes by first call must not reorder the tree that is read back."""
    body = (_paragraph("a", NoteRef(ref="y"), NoteRef(ref="x")), _note("x"), _note("y"))
    back = read_epub(_export(Document(body=body), tmp_path, "epub"))
    assert [block.ref for block in back.body if isinstance(block, Footnote)] == ["x", "y"]
