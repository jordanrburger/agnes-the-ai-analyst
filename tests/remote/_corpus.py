from __future__ import annotations

import ast
import copy
import csv
import functools
import io
import json
import os
import random
import re
import struct
import subprocess
import sys
import zipfile
from datetime import date, datetime, time, timedelta
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import default as email_policy
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import yaml

REMOTE_DIR = Path(__file__).resolve().parent
CORPUS_DIR = REMOTE_DIR / "corpus"
MANIFEST_PATH = CORPUS_DIR / "manifest.yaml"
AGNES_MANIFEST_PATH = CORPUS_DIR / "agnes_manifest.yaml"
REPO_ROOT = REMOTE_DIR.parents[1]
SAMPLE_SCRIPT = REPO_ROOT / "scripts" / "generate_sample_data.py"
SAMPLE_SEED = 42
SAMPLE_ERROR_TAIL = 2000
SAMPLE_FORMATS = ("csv", "parquet")
SAMPLE_CONFIG_KEYS = ("label", "months", "estimated_csv_mb")
BULK_PREFIX = "BULK"
ZIP_DATE = (2026, 10, 1, 8, 0, 0)
TEXT_FORMATS = ("txt", "md", "csv", "tsv", "json", "jsonl", "rtf", "svg")
IMAGE_FORMATS = ("png", "jpg", "jpeg", "gif", "webp")
SIZED_FORMATS = (
    "txt",
    "md",
    "html",
    "rtf",
    "csv",
    "tsv",
    "json",
    "jsonl",
    "svg",
    "xlsx",
    "parquet",
    "docx",
    "pptx",
    "epub",
    "eml",
    "pdf",
    "png",
    "jpg",
    "jpeg",
    "gif",
    "webp",
    "zip",
)
WORDS = [
    "kestrel",
    "northwind",
    "harbor",
    "ledger",
    "hopper",
    "beacon",
    "atlas",
    "pulse",
    "forecast",
    "store",
    "region",
    "order",
    "shipment",
    "planner",
    "inventory",
    "report",
    "quarter",
    "review",
    "backlog",
    "runbook",
    "feed",
    "warehouse",
    "dashboard",
    "metric",
    "customer",
    "renewal",
    "pilot",
    "catalog",
    "schedule",
    "latency",
    "release",
    "capacity",
    "footwear",
    "tent",
    "jacket",
    "trail",
    "summit",
    "alert",
    "owner",
    "team",
    "weekly",
]
NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"

_GENERATED_ROWS: dict[str, dict[str, int]] = {}


def _seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    value = float(raw) if raw else default
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {raw!r}")
    return value


SAMPLE_TIMEOUT_S = _seconds("AGNES_RC_SAMPLE_TIMEOUT_S", 1800.0)


@functools.cache
def _manifest() -> dict:
    manifest = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")) or {}
    if AGNES_MANIFEST_PATH.exists():
        manifest.update(yaml.safe_load(AGNES_MANIFEST_PATH.read_text(encoding="utf-8")) or {})
    return manifest


def load_manifest() -> dict:
    return copy.deepcopy(_manifest())


def entries(section: str, *, fmt: str | None = None, lang: str | None = None) -> list[dict]:
    rows = load_manifest().get(section) or []
    return [
        row for row in rows if (fmt is None or row.get("format") == fmt) and (lang is None or row.get("lang") == lang)
    ]


def corpus_path(rel: str) -> Path:
    path = (CORPUS_DIR / rel).resolve()
    if not path.is_relative_to(CORPUS_DIR):
        raise ValueError(f"{rel!r} is outside the corpus")
    return path


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "section", "br"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_text(markup: str) -> str:
    parser = _TextParser()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


def _xml_texts(data: bytes, tag: str) -> list[str]:
    root = ElementTree.fromstring(data)
    return [node.text or "" for node in root.iter(tag)]


def _docx_text(archive: zipfile.ZipFile) -> str:
    root = ElementTree.fromstring(archive.read("word/document.xml"))
    return "\n".join("".join(t.text or "" for t in p.iter(f"{{{NS_W}}}t")) for p in root.iter(f"{{{NS_W}}}p"))


def _pptx_text(archive: zipfile.ZipFile) -> str:
    names = sorted(n for n in archive.namelist() if re.match(r"ppt/(slides|notesSlides)/[^/]+\.xml$", n))
    return "\n".join(" ".join(_xml_texts(archive.read(n), f"{{{NS_A}}}t")) for n in names)


XLSX_EPOCH_1900 = datetime.combine(date(1899, 12, 30), time())
XLSX_EPOCH_1904 = datetime.combine(date(1904, 1, 1), time())
XLSX_BUILTIN_DATE_FORMATS = frozenset({14, 15, 16, 17})
XLSX_BUILTIN_DATETIME_FORMATS = frozenset({22})


def xlsx_rows(data: bytes) -> dict[str, list[list[object]]]:
    archive = zipfile.ZipFile(io.BytesIO(data))
    shared: list[str] = []
    if "xl/sharedStrings.xml" in archive.namelist():
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
        shared = ["".join(t.text or "" for t in si.iter(f"{{{NS_S}}}t")) for si in root.iter(f"{{{NS_S}}}si")]
    date_styles = _xlsx_date_styles(archive)
    workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    properties = workbook.find(f"{{{NS_S}}}workbookPr")
    date1904 = properties is not None and properties.get("date1904", "").lower() in ("1", "true")
    epoch = XLSX_EPOCH_1904 if date1904 else XLSX_EPOCH_1900
    rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target") for rel in rels}
    sheets: dict[str, list[list[object]]] = {}
    for sheet in workbook.iter(f"{{{NS_S}}}sheet"):
        target = targets[sheet.get(f"{{{NS_R}}}id")].lstrip("/")
        part = target if target.startswith("xl/") else f"xl/{target}"
        root = ElementTree.fromstring(archive.read(part))
        rows: list[list[object]] = []
        for row in root.iter(f"{{{NS_S}}}row"):
            values: dict[int, object] = {}
            for cell in row.iter(f"{{{NS_S}}}c"):
                column = _column_index(re.sub(r"\d", "", cell.get("r", "")))
                kind = cell.get("t")
                raw = cell.find(f"{{{NS_S}}}v")
                if kind == "inlineStr":
                    values[column] = "".join(t.text or "" for t in cell.iter(f"{{{NS_S}}}t"))
                elif raw is None or raw.text is None:
                    continue
                elif kind == "s":
                    values[column] = shared[int(raw.text)]
                elif kind in ("str", "e"):
                    values[column] = raw.text
                elif kind == "b":
                    values[column] = raw.text == "1"
                elif int(cell.get("s", "0")) in date_styles:
                    moment = epoch + timedelta(seconds=round(float(raw.text) * 86400))
                    values[column] = moment if date_styles[int(cell.get("s", "0"))] else moment.date()
                else:
                    number = float(raw.text)
                    values[column] = int(number) if number.is_integer() and "." not in raw.text else number
            width = max(values) + 1 if values else 0
            rows.append([values.get(i) for i in range(width)])
        sheets[sheet.get("name")] = rows
    return sheets


def _xlsx_date_styles(archive: zipfile.ZipFile) -> dict[int, bool]:
    if "xl/styles.xml" not in archive.namelist():
        return {}
    root = ElementTree.fromstring(archive.read("xl/styles.xml"))
    has_time = dict.fromkeys(XLSX_BUILTIN_DATE_FORMATS, False) | dict.fromkeys(XLSX_BUILTIN_DATETIME_FORMATS, True)
    for fmt in root.iter(f"{{{NS_S}}}numFmt"):
        code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", fmt.get("formatCode", "")).lower()
        if re.search(r"[yd]", code):
            has_time[int(fmt.get("numFmtId", "0"))] = bool(re.search(r"[hs]", code))
    xfs = root.find(f"{{{NS_S}}}cellXfs")
    if xfs is None:
        return {}
    return {
        i: has_time[int(xf.get("numFmtId", "0"))]
        for i, xf in enumerate(xfs.iter(f"{{{NS_S}}}xf"))
        if int(xf.get("numFmtId", "0")) in has_time
    }


def _column_index(letters: str) -> int:
    value = 0
    for char in letters:
        value = value * 26 + ord(char) - 64
    return value - 1


def _cfb_stream(data: bytes, name: str) -> bytes:
    if data[:8] != bytes.fromhex("D0CF11E0A1B11AE1"):
        raise ValueError("not a compound file")
    sector = 1 << struct.unpack_from("<H", data, 30)[0]
    fat_count, dir_start = struct.unpack_from("<II", data, 44)
    difat = struct.unpack_from("<109I", data, 76)[:fat_count]

    def read_sector(index: int) -> bytes:
        offset = (index + 1) * sector
        return data[offset : offset + sector]

    fat: list[int] = []
    for index in difat:
        fat.extend(struct.unpack(f"<{sector // 4}I", read_sector(index)))

    def chain(start: int) -> bytes:
        out = bytearray()
        while start < 0xFFFFFFFA:
            out += read_sector(start)
            start = fat[start]
        return bytes(out)

    directory = chain(dir_start)
    for offset in range(0, len(directory), 128):
        raw = directory[offset : offset + 128]
        length = struct.unpack_from("<H", raw, 64)[0]
        if raw[:length].decode("utf-16-le").rstrip("\0") == name:
            start, size = struct.unpack_from("<II", raw, 116)
            return chain(start)[:size]
    raise KeyError(name)


def xls_rows(data: bytes) -> list[list[object]]:
    stream = _cfb_stream(data, "Workbook")
    strings: list[str] = []
    cells: dict[tuple[int, int], object] = {}
    offset = 0
    while offset + 4 <= len(stream):
        kind, length = struct.unpack_from("<HH", stream, offset)
        body = stream[offset + 4 : offset + 4 + length]
        offset += 4 + length
        if kind == 0x00FC:
            position = 8
            while position < len(body):
                count, flags = struct.unpack_from("<HB", body, position)
                position += 3
                width = 2 if flags & 1 else 1
                raw = body[position : position + count * width]
                strings.append(raw.decode("utf-16-le" if width == 2 else "latin-1"))
                position += count * width
        elif kind == 0x00FD:
            row, col, _, index = struct.unpack_from("<HHHI", body)
            cells[(row, col)] = strings[index]
        elif kind == 0x0203:
            row, col, _, number = struct.unpack_from("<HHHd", body)
            cells[(row, col)] = int(number) if number.is_integer() else number
    if not cells:
        return []
    height = max(r for r, _ in cells) + 1
    width = max(c for _, c in cells) + 1
    return [[cells.get((r, c)) for c in range(width)] for r in range(height)]


def extract_text(path: Path) -> str:
    return extract_bytes(path.name, path.read_bytes())


def extract_bytes(name: str, data: bytes) -> str:
    ext = name.rsplit(".", 1)[-1].lower()
    if ext in TEXT_FORMATS:
        return data.decode("utf-8")
    if ext == "html":
        return html_text(data.decode("utf-8"))
    if ext == "pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    if ext == "docx":
        return _docx_text(zipfile.ZipFile(io.BytesIO(data)))
    if ext == "pptx":
        return _pptx_text(zipfile.ZipFile(io.BytesIO(data)))
    if ext == "xlsx":
        sheets = xlsx_rows(data)
        return "\n".join(" ".join("" if v is None else str(v) for v in row) for rows in sheets.values() for row in rows)
    if ext == "xls":
        return "\n".join(" ".join("" if v is None else str(v) for v in row) for row in xls_rows(data))
    if ext == "epub":
        archive = zipfile.ZipFile(io.BytesIO(data))
        return "\n".join(
            html_text(archive.read(n).decode("utf-8")) for n in archive.namelist() if n.endswith((".xhtml", ".html"))
        )
    if ext == "eml":
        message = message_from_bytes(data, policy=email_policy)
        parts = [str(message.get("Subject", ""))]
        for part in message.walk():
            if part.get_content_maintype() == "text":
                content = part.get_content()
                parts.append(html_text(content) if part.get_content_subtype() == "html" else content)
        return "\n".join(parts)
    if ext == "zip":
        archive = zipfile.ZipFile(io.BytesIO(data))
        return "\n".join(extract_bytes(n, archive.read(n)) for n in archive.namelist() if not n.endswith("/"))
    if ext == "parquet":
        import pyarrow.parquet as pq

        return pq.read_table(io.BytesIO(data)).to_pandas().to_csv(index=False)
    if ext in IMAGE_FORMATS:
        return ""
    raise ValueError(f"no text extractor for .{ext}")


class _Words:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)

    def words(self, count: int) -> str:
        return " ".join(self.rng.choice(WORDS) for _ in range(count))

    def sentence(self) -> str:
        text = self.words(self.rng.randint(8, 16))
        return text[0].upper() + text[1:] + "."

    def paragraph(self) -> str:
        return " ".join(self.sentence() for _ in range(self.rng.randint(4, 7)))


def _bulk_fact(seed: int, index: int, rng: random.Random) -> dict:
    token = f"{BULK_PREFIX}-{seed}X{index:05d}"
    units = rng.randint(100, 99999)
    bay = rng.randint(1, 60)
    return {
        "token": token,
        "text": f"Bulk record {token}: bay {bay} in the Northwind warehouse holds {units} units.",
        "q": f"How many units does bulk record {token} list?",
        "expect": str(units),
    }


def _write_sidecar(path: Path, mapping: dict[str, dict]) -> None:
    path.write_text(json.dumps(mapping, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def bulk_sidecar(path: Path) -> Path:
    return path.with_name(f"{path.name}.tokens.json")


def bulk_tokens(path: Path) -> dict[str, dict]:
    return json.loads(bulk_sidecar(path).read_text(encoding="utf-8"))


def bulk_documents(tmp: Path, count: int, *, seed: int) -> list[Path]:
    if count < 1:
        raise ValueError("count must be positive")
    folder = tmp / f"bulk-{seed}-{count}"
    folder.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    gen = _Words(seed)
    paths: list[Path] = []
    mapping: dict[str, dict] = {}
    for index in range(count):
        fact = _bulk_fact(seed, index, rng)
        ext = "md" if index % 2 == 0 else "txt"
        name = f"bulk-{seed}-{index:05d}.{ext}"
        paragraphs = [gen.paragraph() for _ in range(rng.randint(3, 7))]
        paragraphs.insert(rng.randint(1, len(paragraphs)), fact["text"])
        title = f"Bulk warehouse note {index + 1}"
        if ext == "md":
            body = f'---\ntitle: "{title}"\nseed: {seed}\n---\n\n# {title}\n\n' + "\n\n".join(paragraphs) + "\n"
        else:
            body = f"{title.upper()}\n\n" + "\n\n".join(paragraphs) + "\n"
        path = folder / name
        path.write_text(body, encoding="utf-8")
        paths.append(path)
        mapping[fact["token"]] = {"file": name, "text": fact["text"], "q": fact["q"], "expect": fact["expect"]}
    _write_sidecar(bulk_sidecar(folder), mapping)
    return paths


def _zip_bytes(members: list[tuple[str, bytes]], *, stored: bool = False, first_stored: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, data in members:
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.create_system = 0
            info.external_attr = 0
            plain = stored or name == first_stored
            info.compress_type = zipfile.ZIP_STORED if plain else zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return buf.getvalue()


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def docx_bytes(title: str, paragraphs: list[str], *, stored: bool = False) -> bytes:
    body = [f'<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>{_esc(title)}</w:t></w:r></w:p>']
    body += [f'<w:p><w:r><w:t xml:space="preserve">{_esc(p)}</w:t></w:r></w:p>' for p in paragraphs]
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<w:document xmlns:w="{NS_W}"><w:body>' + "".join(body) + "<w:sectPr/></w:body></w:document>"
    )
    return _zip_bytes(
        [
            (
                "[Content_Types].xml",
                (
                    f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{CT}">'
                    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                    'officedocument.wordprocessingml.document.main+xml"/></Types>'
                ).encode(),
            ),
            (
                "_rels/.rels",
                (
                    f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PKG_REL}">'
                    f'<Relationship Id="rId1" Type="{REL_TYPE}/officeDocument" Target="word/document.xml"/>'
                    "</Relationships>"
                ).encode(),
            ),
            ("word/document.xml", document.encode("utf-8")),
        ],
        stored=stored,
    )


_THEME = (
    '<?xml version="1.0" encoding="UTF-8"?><a:theme xmlns:a="' + NS_A + '" name="Plain"><a:themeElements>'
    '<a:clrScheme name="Plain"><a:dk1><a:srgbClr val="000000"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
    '<a:dk2><a:srgbClr val="1F3B5A"/></a:dk2><a:lt2><a:srgbClr val="EEEEEE"/></a:lt2>'
    + "".join(f'<a:accent{i}><a:srgbClr val="3F7CB0"/></a:accent{i}>' for i in range(1, 7))
    + '<a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink></a:clrScheme>'
    '<a:fontScheme name="Plain"><a:majorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/>'
    '</a:majorFont><a:minorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
    '</a:fontScheme><a:fmtScheme name="Plain"><a:fillStyleLst>'
    + '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>' * 3
    + "</a:fillStyleLst><a:lnStyleLst>"
    + '<a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>' * 3
    + "</a:lnStyleLst><a:effectStyleLst>"
    + "<a:effectStyle><a:effectLst/></a:effectStyle>" * 3
    + "</a:effectStyleLst><a:bgFillStyleLst>"
    + '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>' * 3
    + "</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>"
)
_P_NS = f'xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"'
_EMPTY_TREE = (
    '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
    "</p:spTree></p:cSld>"
)


def _rels(items: list[tuple[str, str, str]]) -> bytes:
    body = "".join(f'<Relationship Id="{i}" Type="{REL_TYPE}/{t}" Target="{target}"/>' for i, t, target in items)
    return f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PKG_REL}">{body}</Relationships>'.encode()


def _text_shape(shape_id: int, name: str, y: int, height: int, paragraphs: list[str], size: int) -> str:
    runs = "".join(
        f'<a:p><a:r><a:rPr lang="en-US" sz="{size}"/><a:t>{_esc(text)}</a:t></a:r></a:p>' for text in paragraphs
    )
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{name}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="457200" y="{y}"/><a:ext cx="8229600" cy="{height}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        f'<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>{runs}</p:txBody></p:sp>'
    )


def pptx_bytes(slides: list[tuple[str, list[str]]], *, stored: bool = False) -> bytes:
    overrides = [
        ("/ppt/presentation.xml", "presentationml.presentation.main+xml"),
        ("/ppt/slideMasters/slideMaster1.xml", "presentationml.slideMaster+xml"),
        ("/ppt/slideLayouts/slideLayout1.xml", "presentationml.slideLayout+xml"),
        ("/ppt/theme/theme1.xml", "theme+xml"),
    ] + [(f"/ppt/slides/slide{i}.xml", "presentationml.slide+xml") for i in range(1, len(slides) + 1)]
    content_types = (
        f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{CT}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + "".join(
            f'<Override PartName="{part}" ContentType="application/vnd.openxmlformats-officedocument.{kind}"/>'
            for part, kind in overrides
        )
        + "</Types>"
    )
    slide_ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{i + 3}"/>' for i in range(len(slides)))
    presentation = (
        f'<?xml version="1.0" encoding="UTF-8"?><p:presentation {_P_NS}>'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f'<p:sldIdLst>{slide_ids}</p:sldIdLst><p:sldSz cx="9144000" cy="6858000"/>'
        '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>'
    )
    master = (
        f'<?xml version="1.0" encoding="UTF-8"?><p:sldMaster {_P_NS}>{_EMPTY_TREE}'
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" '
        'accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>'
    )
    layout_tree = _EMPTY_TREE.replace("<p:cSld>", '<p:cSld name="Blank">')
    layout = (
        f'<?xml version="1.0" encoding="UTF-8"?><p:sldLayout {_P_NS} type="blank" preserve="1">{layout_tree}'
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
    )
    members = [
        ("[Content_Types].xml", content_types.encode()),
        ("_rels/.rels", _rels([("rId1", "officeDocument", "ppt/presentation.xml")])),
        ("ppt/presentation.xml", presentation.encode()),
        (
            "ppt/_rels/presentation.xml.rels",
            _rels(
                [("rId1", "slideMaster", "slideMasters/slideMaster1.xml"), ("rId2", "theme", "theme/theme1.xml")]
                + [(f"rId{i + 3}", "slide", f"slides/slide{i + 1}.xml") for i in range(len(slides))]
            ),
        ),
        ("ppt/slideMasters/slideMaster1.xml", master.encode()),
        (
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            _rels(
                [("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"), ("rId2", "theme", "../theme/theme1.xml")]
            ),
        ),
        ("ppt/slideLayouts/slideLayout1.xml", layout.encode()),
        (
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            _rels([("rId1", "slideMaster", "../slideMasters/slideMaster1.xml")]),
        ),
        ("ppt/theme/theme1.xml", _THEME.encode()),
    ]
    for index, (title, lines) in enumerate(slides, start=1):
        tree = _EMPTY_TREE.replace(
            "</p:spTree>",
            _text_shape(2, "Title", 365760, 1143000, [title], 3200)
            + _text_shape(3, "Body", 1600200, 4800600, lines, 1600)
            + "</p:spTree>",
        )
        slide = (
            f'<?xml version="1.0" encoding="UTF-8"?><p:sld {_P_NS}>{tree}'
            "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"
        )
        members.append((f"ppt/slides/slide{index}.xml", slide.encode("utf-8")))
        members.append(
            (
                f"ppt/slides/_rels/slide{index}.xml.rels",
                _rels([("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml")]),
            )
        )
    return _zip_bytes(members, stored=stored)


def _cell_ref(row: int, col: int) -> str:
    letters = ""
    col += 1
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row + 1}"


def xlsx_bytes(header: list[str], rows: list[list[object]], *, stored: bool = False) -> bytes:
    strings: list[str] = []
    index: dict[str, int] = {}

    def shared(text: str) -> int:
        if text not in index:
            index[text] = len(strings)
            strings.append(text)
        return index[text]

    body: list[str] = []
    for r, row in enumerate([header, *rows]):
        cells = []
        for c, value in enumerate(row):
            ref = _cell_ref(r, c)
            if value is None:
                continue
            if isinstance(value, bool):
                cells.append(f'<c r="{ref}" t="b"><v>{int(value)}</v></c>')
            elif isinstance(value, int | float):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            elif isinstance(value, date):
                cells.append(f'<c r="{ref}" s="1"><v>{(value - date(1899, 12, 30)).days}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="s"><v>{shared(str(value))}</v></c>')
        body.append(f'<row r="{r + 1}">' + "".join(cells) + "</row>")
    sst = (
        f'<?xml version="1.0" encoding="UTF-8"?><sst xmlns="{NS_S}" count="{len(strings)}" '
        f'uniqueCount="{len(strings)}">' + "".join(f"<si><t>{_esc(s)}</t></si>" for s in strings) + "</sst>"
    )
    styles = (
        f'<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="{NS_S}">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/>'
        '</fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
    )
    width = max(len(header), *(len(row) for row in rows)) if rows else len(header)
    dimension = f"A1:{_cell_ref(len(rows), max(width, 1) - 1)}"
    sheet = (
        f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{NS_S}"><dimension ref="{dimension}"/><sheetData>'
        + "".join(body)
        + "</sheetData></worksheet>"
    )
    workbook = (
        f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{NS_S}" xmlns:r="{NS_R}">'
        '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    content_types = (
        f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{CT}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.sharedStrings+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.styles+xml"/></Types>'
    )
    return _zip_bytes(
        [
            ("[Content_Types].xml", content_types.encode()),
            ("_rels/.rels", _rels([("rId1", "officeDocument", "xl/workbook.xml")])),
            ("xl/workbook.xml", workbook.encode()),
            (
                "xl/_rels/workbook.xml.rels",
                _rels(
                    [
                        ("rId1", "worksheet", "worksheets/sheet1.xml"),
                        ("rId2", "sharedStrings", "sharedStrings.xml"),
                        ("rId3", "styles", "styles.xml"),
                    ]
                ),
            ),
            ("xl/worksheets/sheet1.xml", sheet.encode("utf-8")),
            ("xl/sharedStrings.xml", sst.encode("utf-8")),
            ("xl/styles.xml", styles.encode()),
        ],
        stored=stored,
    )


def _pdf_literal(text: str) -> str:
    return (
        text.encode("latin-1", "replace")
        .decode("latin-1")
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )


def pdf_bytes(pages: list[list[str]], *, title: str = "Generated document", padding: int = 0) -> bytes:
    objects: list[bytes] = []
    page_ids = [4 + 2 * i for i in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for index, lines in enumerate(pages):
        ops = ["BT", "/F1 10 Tf", "13 TL", "50 800 Td"] + [f"({_pdf_literal(line)}) Tj T*" for line in lines]
        ops.append("ET")
        if index == len(pages) - 1 and padding > 0:
            ops.append("%" + "x" * padding)
        stream = "\n".join(ops).encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {page_ids[index] + 1} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    objects.append(
        f"<< /Title ({_pdf_literal(title)}) /Producer (Kestrel corpus generator) "
        "/CreationDate (D:20261001080000Z) /ModDate (D:20261001080000Z) >>".encode()
    )
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {len(objects)} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def epub_bytes(title: str, chapters: list[tuple[str, list[str]]], *, stored: bool = False) -> bytes:
    uid = "urn:uuid:00000000-0000-4000-8000-000000000001"
    items = []
    spine = []
    members: list[tuple[str, bytes]] = [
        ("mimetype", b"application/epub+zip"),
        (
            "META-INF/container.xml",
            (
                b'<?xml version="1.0" encoding="UTF-8"?><container version="1.0" '
                b'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile '
                b'full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
            ),
        ),
    ]
    nav = []
    for index, (heading, paragraphs) in enumerate(chapters, start=1):
        xhtml = (
            '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" lang="en">'
            f"<head><title>{_esc(heading)}</title></head><body><h1>{_esc(heading)}</h1>"
            + "".join(f"<p>{_esc(p)}</p>" for p in paragraphs)
            + "</body></html>"
        )
        members.append((f"OEBPS/ch{index}.xhtml", xhtml.encode("utf-8")))
        items.append(f'<item id="ch{index}" href="ch{index}.xhtml" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="ch{index}"/>')
        nav.append(f'<li><a href="ch{index}.xhtml">{_esc(heading)}</a></li>')
    members.append(
        (
            "OEBPS/nav.xhtml",
            (
                '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" '
                'xmlns:epub="http://www.idpf.org/2007/ops" lang="en"><head><title>Contents</title></head><body>'
                f'<nav epub:type="toc"><ol>{"".join(nav)}</ol></nav></body></html>'
            ).encode(),
        )
    )
    members.append(
        (
            "OEBPS/content.opf",
            (
                '<?xml version="1.0" encoding="UTF-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
                'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                f'<dc:identifier id="id">{uid}</dc:identifier><dc:title>{_esc(title)}</dc:title>'
                '<dc:language>en</dc:language><meta property="dcterms:modified">2026-10-01T08:00:00Z</meta>'
                '</metadata><manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" '
                f'properties="nav"/>{"".join(items)}</manifest><spine>{"".join(spine)}</spine></package>'
            ).encode(),
        )
    )
    if stored:
        return _zip_bytes(members, stored=True)
    return _zip_bytes(members, first_stored="mimetype")


def eml_bytes(subject: str, body: str, attachment: tuple[str, bytes] | None = None) -> bytes:
    message = EmailMessage(policy=email_policy)
    message["From"] = "Corpus Generator <generator@example.com>"
    message["To"] = "Analyst <analyst@example.com>"
    message["Subject"] = subject
    message["Date"] = "Thu, 01 Oct 2026 08:00:00 +0000"
    message["Message-ID"] = "<generated-0001@example.com>"
    lines = []
    for line in body.split("\n"):
        lines.extend(piece.rstrip() for piece in re.findall(r".{1,76}(?:\s|$)", line) or [""])
    message.set_content("\n".join(lines) + "\n", cte="7bit")
    if attachment:
        name, data = attachment
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    message.set_boundary("=====kestrel-generated-0001=====")
    return message.as_bytes()


def rtf_text(title: str, paragraphs: list[str]) -> str:
    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")

    lines = [r"{\rtf1\ansi\deff0{\fonttbl{\f0 Helvetica;}}\f0\fs22", r"{\pard\b " + esc(title) + r"\par}"]
    lines += [esc(p) + r"\par" for p in paragraphs]
    return "\n".join(lines) + "\n}\n"


def html_page(title: str, paragraphs: list[str]) -> str:
    return (
        f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>{_esc(title)}</title></head>'
        f"<body><h1>{_esc(title)}</h1>\n" + "\n".join(f"<p>{_esc(p)}</p>" for p in paragraphs) + "\n</body></html>\n"
    )


def _text_image(text: str, fmt: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1200, 400), (250, 250, 246))
    draw = ImageDraw.Draw(image)
    face = ImageFont.load_default(size=44)
    y = 60
    line = ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if face.getlength(candidate) > 1100 and line:
            draw.text((50, y), line, font=face, fill=(20, 20, 20))
            y += 60
            line = word
        else:
            line = candidate
    draw.text((50, y), line, font=face, fill=(20, 20, 20))
    buf = io.BytesIO()
    image.save(buf, {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "gif": "GIF", "webp": "WEBP"}[fmt])
    return buf.getvalue()


BUNDLE_FORMATS = ("md", "txt", "html", "docx", "pdf", "csv", "json", "pptx", "rtf", "xlsx", "epub", "png")


def _member(fmt: str, fact: dict, gen: _Words, index: int) -> bytes:
    paragraphs = [gen.paragraph(), fact["text"], gen.paragraph()]
    title = f"Bundle member {index + 1}"
    if fmt == "md":
        return (f"# {title}\n\n" + "\n\n".join(paragraphs) + "\n").encode()
    if fmt == "txt":
        return (title + "\n\n" + "\n\n".join(paragraphs) + "\n").encode()
    if fmt == "html":
        return html_page(title, paragraphs).encode()
    if fmt == "rtf":
        return rtf_text(title, paragraphs).encode()
    if fmt == "docx":
        return docx_bytes(title, paragraphs)
    if fmt == "pptx":
        return pptx_bytes([(title, paragraphs[:1]), ("Record", [fact["text"]])])
    if fmt == "epub":
        return epub_bytes(title, [(title, paragraphs)])
    if fmt == "pdf":
        return pdf_bytes([_wrap_lines(" ".join(paragraphs), 90)], title=title)
    if fmt == "csv":
        rows = [["record", "note"]] + [[f"r{i}", gen.words(6)] for i in range(20)] + [["planted", fact["text"]]]
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows(rows)
        return buf.getvalue().encode()
    if fmt == "json":
        records = [{"record": f"r{i}", "note": gen.words(6)} for i in range(20)] + [
            {"record": "planted", "note": fact["text"]}
        ]
        return (json.dumps(records, indent=2) + "\n").encode()
    if fmt == "xlsx":
        return xlsx_bytes(
            ["record", "note"], [[f"r{i}", gen.words(6)] for i in range(20)] + [["planted", fact["text"]]]
        )
    if fmt == "png":
        return _text_image(fact["text"], "png")
    raise ValueError(fmt)


def _wrap_lines(text: str, width: int) -> list[str]:
    return [piece.rstrip() for piece in re.findall(rf".{{1,{width}}}(?:\s|$)", text)]


def bulk_zip(tmp: Path, count: int, *, seed: int) -> Path:
    if count < 1:
        raise ValueError("count must be positive")
    tmp.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    gen = _Words(seed + 1)
    members: list[tuple[str, bytes]] = []
    mapping: dict[str, dict] = {}
    for index in range(count):
        fmt = BUNDLE_FORMATS[index % len(BUNDLE_FORMATS)]
        fact = _bulk_fact(seed, index, rng)
        name = f"bundle-{seed}/{fmt}/member-{index:05d}.{fmt}"
        members.append((name, _member(fmt, fact, gen, index)))
        mapping[fact["token"]] = {
            "file": name,
            "format": fmt,
            "text": fact["text"],
            "q": fact["q"],
            "expect": fact["expect"],
            "visual": fmt in IMAGE_FORMATS,
        }
    path = tmp / f"bundle-{seed}-{count}.zip"
    path.write_bytes(_zip_bytes(members))
    _write_sidecar(bulk_sidecar(path), mapping)
    return path


def _sample_size_configs() -> dict[str, dict]:
    tree = ast.parse(SAMPLE_SCRIPT.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "SIZE_CONFIGS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise LookupError(f"SIZE_CONFIGS not found in {SAMPLE_SCRIPT}")


def expected_rows(size: str, table: str) -> int:
    configs = _sample_size_configs()
    if size not in configs:
        raise KeyError(f"unknown sample size {size!r}; known: {sorted(configs)}")
    config = configs[size]
    if table in config and table not in SAMPLE_CONFIG_KEYS:
        return int(config[table])
    generated = _GENERATED_ROWS.get(size, {})
    if table in generated:
        return generated[table]
    raise KeyError(f"{table!r} has no fixed row count for size {size!r}; call sample_tables({size!r}, ...) first")


def sample_tables(tmp: Path, size: str, *, fmt: str) -> dict[str, Path]:
    if fmt not in SAMPLE_FORMATS:
        raise ValueError(f"fmt must be one of {SAMPLE_FORMATS}, got {fmt!r}")
    if size not in _sample_size_configs():
        raise ValueError(f"unknown sample size {size!r}")
    out = tmp / f"sample-{size}-{fmt}"
    manifest = out / "_manifest.json"
    if not manifest.exists():
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(REPO_ROOT), env.get("PYTHONPATH", "")) if p)
        command = [
            sys.executable,
            str(SAMPLE_SCRIPT),
            "--size",
            size,
            "--format",
            fmt,
            "--seed",
            str(SAMPLE_SEED),
            "--output",
            str(out),
        ]
        result = subprocess.run(
            command, cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=SAMPLE_TIMEOUT_S, check=False
        )
        if result.returncode != 0:
            tail = (result.stderr or result.stdout or "").strip()[-SAMPLE_ERROR_TAIL:]
            raise RuntimeError(f"generate_sample_data.py failed with exit code {result.returncode}: {tail}")
    counts = json.loads(manifest.read_text(encoding="utf-8"))["tables"]
    _GENERATED_ROWS[size] = {name: int(rows) for name, rows in counts.items()}
    return {path.stem: path for path in sorted(out.glob(f"*.{fmt}"))}


def _filler_until(limit: int, unit, head: str = "", tail: str = "") -> str:
    parts = [head]
    size = len(head.encode()) + len(tail.encode())
    while size < limit:
        chunk = unit()
        parts.append(chunk)
        size += len(chunk.encode())
    return "".join(parts) + tail


def _sized_text(ext: str, nbytes: int, gen: _Words, token: str) -> bytes:
    stamp = f"Sized file {token} generated for volume tests."
    if ext in ("txt", "md"):
        head = f"# {stamp}\n\n" if ext == "md" else f"{stamp}\n\n"
        text = _filler_until(nbytes, lambda: gen.paragraph() + "\n\n", head)
    elif ext == "html":
        text = _filler_until(
            nbytes - 30,
            lambda: f"<p>{gen.paragraph()}</p>\n",
            f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>{stamp}</title></head><body>\n',
            "</body></html>\n",
        )
    elif ext == "rtf":
        text = _filler_until(
            nbytes, lambda: gen.paragraph() + "\\par\n", r"{\rtf1\ansi\deff0 " + stamp + "\\par\n", "}\n"
        )
    elif ext in ("csv", "tsv"):
        sep = "," if ext == "csv" else "\t"
        counter = iter(range(10**9))
        text = _filler_until(
            nbytes,
            lambda: (
                sep.join(
                    [str(next(counter)), gen.words(3), str(gen.rng.randint(0, 99999)), f"{gen.rng.random() * 1000:.2f}"]
                )
                + "\n"
            ),
            sep.join(["row_id", "label", "units", "amount"]) + "\n",
        )
    elif ext == "json":
        counter = iter(range(10**9))
        text = _filler_until(
            nbytes - 4,
            lambda: (
                json.dumps({"row_id": next(counter), "label": gen.words(3), "units": gen.rng.randint(0, 99999)}) + ",\n"
            ),
            "[\n",
        )
        text = text.rstrip(",\n") + "\n]\n"
    elif ext == "jsonl":
        counter = iter(range(10**9))
        text = _filler_until(
            nbytes,
            lambda: (
                json.dumps({"row_id": next(counter), "label": gen.words(3), "units": gen.rng.randint(0, 99999)}) + "\n"
            ),
        )
    elif ext == "svg":
        counter = iter(range(10**9))
        text = _filler_until(
            nbytes - 10,
            lambda: f'<text x="10" y="{20 + next(counter) * 16}" font-size="12">{gen.words(8)}</text>\n',
            f'<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="800" '
            f'height="600"><title>{stamp}</title>\n',
            "</svg>\n",
        )
    else:
        raise ValueError(ext)
    return text.encode("utf-8")


def _noise_image(ext: str, nbytes: int, seed: int) -> bytes:
    from PIL import Image

    fmt = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "gif": "GIF", "webp": "WEBP"}[ext]
    per_pixel = {"png": 3.0, "jpg": 1.1, "jpeg": 1.1, "gif": 1.3, "webp": 1.0}[ext]
    rng = random.Random(seed)
    best = b""
    for _ in range(6):
        pixels = max(64, int(nbytes / per_pixel))
        side = max(8, int(pixels**0.5))
        height = max(8, pixels // side)
        if ext == "webp":
            side, height = min(side, 16383), min(height, 16383)
        mode = "P" if ext == "gif" else "RGB"
        channels = 1 if mode == "P" else 3
        image = Image.frombytes(mode, (side, height), random.Random(rng.random()).randbytes(side * height * channels))
        if mode == "P":
            image.putpalette(bytes(i % 256 for i in range(768)))
        buf = io.BytesIO()
        options = {"quality": 90} if fmt in ("JPEG", "WEBP") else {}
        image.save(buf, fmt, **options)
        best = buf.getvalue()
        if abs(len(best) - nbytes) <= nbytes * 0.03:
            break
        per_pixel = len(best) / (side * height)
    return best


def _fit(build, nbytes: int, first: int) -> bytes:
    count = max(1, first)
    best = build(count)
    for _ in range(8):
        if abs(len(best) - nbytes) <= nbytes * 0.02:
            break
        count = max(1, int(count * nbytes / len(best)))
        candidate = build(count)
        if abs(len(candidate) - nbytes) < abs(len(best) - nbytes):
            best = candidate
    return best


def _sized_zip_part(ext: str, nbytes: int, gen: _Words, token: str) -> bytes:
    stamp = f"Sized file {token} generated for volume tests."
    items: list[str] = []
    rows: list[list[object]] = []

    def take(count: int) -> list[str]:
        while len(items) < count:
            items.append(gen.paragraph())
        return [stamp, *items[:count]]

    def take_rows(count: int) -> list[list[object]]:
        while len(rows) < count:
            rows.append(
                [
                    len(rows) + 1,
                    gen.rng.randint(0, 999999),
                    round(gen.rng.random() * 10000, 4),
                    f"{token}-{len(rows) % 50}",
                ]
            )
        return rows[:count]

    if ext == "docx":
        return _fit(lambda k: docx_bytes(stamp, take(k), stored=True), nbytes, nbytes // 600)
    if ext == "pptx":

        def deck(k: int) -> bytes:
            paragraphs = take(k)
            return pptx_bytes(
                [(f"Slide {i // 8 + 1}", paragraphs[i : i + 8]) for i in range(0, len(paragraphs), 8)], stored=True
            )

        return _fit(deck, nbytes, nbytes // 700)
    if ext == "epub":

        def book(k: int) -> bytes:
            paragraphs = take(k)
            chapters = [(f"Chapter {i // 40 + 1}", paragraphs[i : i + 40]) for i in range(0, len(paragraphs), 40)]
            return epub_bytes(stamp, chapters, stored=True)

        return _fit(book, nbytes, nbytes // 600)
    if ext == "xlsx":
        return _fit(
            lambda k: xlsx_bytes(["row_id", "units", "amount", "label"], take_rows(k), stored=True),
            nbytes,
            nbytes // 130,
        )
    if ext == "zip":
        payload = _sized_text("txt", max(0, nbytes - 400), gen, token)
        return _zip_bytes([("sized/README.txt", (stamp + "\n").encode()), ("sized/payload.txt", payload)], stored=True)
    raise ValueError(ext)


def _sized_pdf(nbytes: int, gen: _Words, token: str) -> bytes:
    pages: list[list[str]] = []
    lines = [f"Sized file {token} generated for volume tests."]
    size = 900
    while size < nbytes * 0.97:
        line = gen.words(14)
        lines.append(line)
        size += len(line) + 8
        if len(lines) == 58:
            pages.append(lines)
            lines = []
            size += 180
    pages.append(lines or [gen.words(4)])
    data = pdf_bytes(pages, title=f"Sized {token}")
    if len(data) < nbytes:
        data = pdf_bytes(pages, title=f"Sized {token}", padding=nbytes - len(data) - 2)
    return data


def _sized_parquet(nbytes: int, seed: int) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rng = random.Random(seed)
    rows = max(1, nbytes // 24)
    data = b""
    for _ in range(4):
        table = pa.table(
            {
                "row_id": pa.array(range(rows), pa.int64()),
                "units": pa.array([rng.getrandbits(62) for _ in range(rows)], pa.int64()),
                "amount": pa.array([rng.random() for _ in range(rows)], pa.float64()),
            }
        )
        buf = io.BytesIO()
        pq.write_table(table, buf, compression="none")
        data = buf.getvalue()
        if abs(len(data) - nbytes) <= nbytes * 0.03:
            break
        rows = max(1, int(rows * nbytes / len(data)))
    return data


def sized_file(tmp: Path, ext: str, nbytes: int, *, seed: int) -> Path:
    ext = ext.lower().lstrip(".")
    if ext not in SIZED_FORMATS:
        raise ValueError(f"unsupported format {ext!r}; supported: {SIZED_FORMATS}")
    if nbytes < 4096:
        raise ValueError("nbytes must be at least 4096")
    tmp.mkdir(parents=True, exist_ok=True)
    gen = _Words(seed)
    token = f"SIZED-{seed}X{nbytes}"
    if ext in IMAGE_FORMATS:
        data = _noise_image(ext, nbytes, seed)
    elif ext == "pdf":
        data = _sized_pdf(nbytes, gen, token)
    elif ext == "parquet":
        data = _sized_parquet(nbytes, seed)
    elif ext in ("docx", "pptx", "epub", "xlsx", "zip"):
        data = _sized_zip_part(ext, nbytes, gen, token)
    elif ext == "eml":
        body = _sized_text("txt", nbytes // 4, gen, token).decode()
        attachment = random.Random(seed).randbytes(max(0, int((nbytes - len(body)) * 0.74)))
        data = eml_bytes(f"Sized message {token}", body, ("payload.bin", attachment))
    else:
        data = _sized_text(ext, nbytes, gen, token)
    if abs(len(data) - nbytes) > sized_tolerance(nbytes):
        raise ValueError(f"a {ext} file cannot be made {nbytes} bytes; the closest is {len(data)}")
    path = tmp / f"sized-{seed}-{nbytes}.{ext}"
    path.write_bytes(data)
    return path


def sized_tolerance(nbytes: int) -> int:
    return max(4096, int(nbytes * 0.05))
