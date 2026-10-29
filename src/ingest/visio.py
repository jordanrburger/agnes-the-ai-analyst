from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

__all__ = ["VisioUnreadable", "visio_to_markdown"]

_PAGES_PART = "visio/pages/pages.xml"
_PAGES_RELS_PART = "visio/pages/_rels/pages.xml.rels"
_PAGE_PART = re.compile(r"^visio/pages/page(\d+)\.xml$")
_MAX_PART_BYTES = 64 * 1024 * 1024
_CONNECTOR_CELLS = {"BeginX": "begin", "EndX": "end"}
_PROLOG_ITEM = re.compile(rb"\s+|<\?.*?\?>|<!--.*?-->", re.DOTALL)
_UTF8_BOM = b"\xef\xbb\xbf"


class VisioUnreadable(Exception):
    pass


@dataclass
class _Page:
    name: str
    part: str
    background: bool = False


@dataclass
class _PageContent:
    texts: dict[str, str] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    ends: dict[str, dict[str, str]] = field(default_factory=dict)


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]


def _attr(element: ElementTree.Element, name: str) -> str:
    for key, value in element.attrib.items():
        if _local(key) == name:
            return value
    return ""


def _declares_dtd(data: bytes) -> bool:
    pos = len(_UTF8_BOM) if data.startswith(_UTF8_BOM) else 0
    while (item := _PROLOG_ITEM.match(data, pos)) is not None:
        pos = item.end()
    return data[pos : pos + 9].upper() == b"<!DOCTYPE"


def _parse(archive: zipfile.ZipFile, part: str) -> ElementTree.Element:
    try:
        info = archive.getinfo(part)
    except KeyError as exc:
        raise VisioUnreadable(f"missing part {part}") from exc
    if info.file_size > _MAX_PART_BYTES:
        raise VisioUnreadable(f"part {part} is larger than {_MAX_PART_BYTES // (1024 * 1024)} MiB")
    data = archive.read(info)
    if _declares_dtd(data):
        raise VisioUnreadable(f"part {part} declares a DTD, which a Visio diagram never does")
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise VisioUnreadable(f"part {part} is not well-formed XML: {exc}") from exc


def _page_targets(archive: zipfile.ZipFile, names: set[str]) -> dict[str, str]:
    if _PAGES_RELS_PART not in names:
        return {}
    targets: dict[str, str] = {}
    for relationship in _parse(archive, _PAGES_RELS_PART).iter():
        if _local(relationship.tag) != "Relationship" or relationship.get("TargetMode", "").lower() == "external":
            continue
        target = posixpath.normpath(posixpath.join("visio/pages", relationship.get("Target", "")))
        if target in names:
            targets[relationship.get("Id", "")] = target
    return targets


def _pages(archive: zipfile.ZipFile) -> list[_Page]:
    names = set(archive.namelist())
    pages: list[_Page] = []
    if _PAGES_PART in names:
        targets = _page_targets(archive, names)
        for page in _parse(archive, _PAGES_PART):
            if _local(page.tag) != "Page":
                continue
            rel = next((child for child in page if _local(child.tag) == "Rel"), None)
            part = targets.get(_attr(rel, "id")) if rel is not None else None
            if part is None:
                continue
            name = page.get("Name") or page.get("NameU") or f"Page {len(pages) + 1}"
            pages.append(_Page(name=name, part=part, background=page.get("Background") == "1"))
    if pages:
        return pages
    numbered = sorted((int(match.group(1)), name) for name in names if (match := _PAGE_PART.match(name)))
    return [_Page(name=f"Page {number}", part=name) for number, name in numbered]


def _shape_text(shape: ElementTree.Element) -> str:
    text = next((child for child in shape if _local(child.tag) == "Text"), None)
    if text is None:
        return ""
    lines = (" ".join(line.split()) for line in "".join(text.itertext()).splitlines())
    return " / ".join(line for line in lines if line)


def _walk_shapes(container: ElementTree.Element, content: _PageContent) -> None:
    for shapes in container:
        if _local(shapes.tag) != "Shapes":
            continue
        for shape in shapes:
            if _local(shape.tag) != "Shape":
                continue
            shape_id = shape.get("ID", "")
            text = _shape_text(shape)
            if shape_id and text:
                content.texts[shape_id] = text
                content.order.append(shape_id)
            _walk_shapes(shape, content)


def _page_content(root: ElementTree.Element) -> _PageContent:
    content = _PageContent()
    _walk_shapes(root, content)
    for connects in root:
        if _local(connects.tag) != "Connects":
            continue
        for connect in connects:
            end = _CONNECTOR_CELLS.get(connect.get("FromCell", ""))
            if end is None or _local(connect.tag) != "Connect":
                continue
            content.ends.setdefault(connect.get("FromSheet", ""), {})[end] = connect.get("ToSheet", "")
    return content


def _connection_lines(content: _PageContent) -> tuple[list[str], set[str]]:
    lines: list[str] = []
    drawn: set[str] = set()
    for connector, ends in content.ends.items():
        begin = content.texts.get(ends.get("begin", ""))
        end = content.texts.get(ends.get("end", ""))
        if not begin or not end:
            continue
        label = content.texts.get(connector)
        lines.append(f"- {begin} → {end}" + (f" ({label})" if label else ""))
        drawn.add(connector)
    return lines, drawn


def _render_page(page: _Page, content: _PageContent) -> str:
    connection_lines, drawn = _connection_lines(content)
    shape_lines = [f"- {content.texts[sid]}" for sid in content.order if sid not in drawn]
    if not shape_lines and not connection_lines:
        return ""
    heading = f"## {page.name}" + (" (background page)" if page.background else "")
    blocks = [heading]
    if shape_lines:
        blocks.append("\n".join(shape_lines))
    if connection_lines:
        blocks.append("Connections:\n\n" + "\n".join(connection_lines))
    return "\n\n".join(blocks)


def visio_to_markdown(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            pages = _pages(archive)
            if not pages:
                raise VisioUnreadable("no diagram pages in the package")
            rendered = (_render_page(page, _page_content(_parse(archive, page.part))) for page in pages)
            return "\n\n".join(block for block in rendered if block)
    except (zipfile.BadZipFile, OSError) as exc:
        raise VisioUnreadable(f"not a readable Visio package: {exc}") from exc
