from __future__ import annotations

import binascii
import gzip
import io
import json
import random
import struct
import unicodedata
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from tests.remote import _corpus

ROW_WIDTH = 64
CHUNK_BYTES = 1024 * 1024
EXACT_FORMATS = ("txt", "md", "csv", "tsv", "jsonl")
VALID_FORMATS = (
    "txt",
    "md",
    "html",
    "csv",
    "tsv",
    "json",
    "jsonl",
    "pdf",
    "docx",
    "pptx",
    "xlsx",
    "epub",
    "eml",
    "zip",
    "parquet",
    "png",
    "jpg",
    "gif",
    "webp",
)
ZIP_CONTAINER_FORMATS = ("docx", "pptx", "xlsx", "epub", "zip")
MAIN_PART = {
    "docx": "word/document.xml",
    "pptx": "ppt/slides/slide1.xml",
    "xlsx": "xl/workbook.xml",
    "epub": "META-INF/container.xml",
}
CORRUPT_MODES: dict[str, tuple[str, ...]] = {
    "pdf": ("truncate", "garbage", "empty"),
    "docx": ("truncate", "garbage", "xml", "missing_part", "plain_text", "empty"),
    "pptx": ("truncate", "garbage", "xml", "missing_part", "plain_text", "empty"),
    "xlsx": ("truncate", "garbage", "xml", "missing_part", "plain_text", "empty"),
    "epub": ("truncate", "garbage", "xml", "missing_part", "plain_text", "empty"),
    "zip": ("truncate", "garbage", "empty"),
    "parquet": ("truncate", "garbage", "footer", "empty"),
    "png": ("truncate", "garbage", "png", "empty"),
    "csv": ("truncate", "garbage", "empty"),
    "jsonl": ("truncate", "garbage", "empty"),
}
ENCODINGS = ("utf-8", "utf-8-sig", "cp1250", "latin-1", "utf-16le", "utf-16", "mixed")
ACCENTED_WORD = {
    "utf-8": "Žluťoučký",
    "utf-8-sig": "Žluťoučký",
    "cp1250": "Žluťoučký",
    "latin-1": "Größenordnung",
    "utf-16le": "Žluťoučký",
    "utf-16": "Žluťoučký",
    "mixed": "Café",
}
SPLIT_CHAR = "Ž"
CSV_KINDS = (
    "header_only",
    "one_row",
    "bom",
    "cp1250",
    "semicolon",
    "quoted_newline",
    "ragged",
    "crlf",
    "dup_header",
    "only_newline",
)
JSON_KINDS = ("empty_array", "empty_object", "scalar", "nested", "jsonl_bad_line", "jsonl_non_object")
PARQUET_KINDS = ("empty",)
ZIP_KINDS = (
    "nested",
    "junk",
    "duplicate_names",
    "empty",
    "dirs_only",
    "nothing_indexable",
    "images_only",
    "cp437_names",
    "utf8_names",
)
JUNK_ENTRIES = ("__MACOSX/._note.md", ".DS_Store", "Thumbs.db", "docs/__MACOSX/kept.md")
IMPOSTOR_KINDS = (
    "heic_as_png",
    "mz_as_pdf",
    "jpeg_as_png",
    "svg_as_png",
    "wave_as_webp",
    "gif88a",
    "pdf_bom",
    "pdf_whitespace",
    "pdf_no_magic",
    "tiny_webp",
)
ZIP_CRYPTO_HEADER = 12
ZIP_FLAG_ENCRYPTED = 0x1
ZIP_FLAG_UTF8 = 0x800
ZIP_DOS_TIME = (8 << 11) | (0 << 5)
ZIP_DOS_DATE = ((2026 - 1980) << 9) | (10 << 5) | 1
GZIP_FLAG_COMMENT = 0x10
GZIP_FIXED_OVERHEAD = 10 + 1 + 8
GZIP_STORED_SLACK = 16
PNG_PAD_KEYWORD = b"rcqa\x00"
UTF8_BOM = b"\xef\xbb\xbf"
UTF16LE_BOM = b"\xff\xfe"


@dataclass(frozen=True)
class Variant:
    name: str
    data: bytes
    rows: int | None = None
    tokens: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class Encoded:
    data: bytes
    encoding: str
    ascii_token: str
    accented_token: str


@dataclass(frozen=True)
class ZipEntry:
    name: str
    data: bytes = b""
    password: bytes | None = None
    utf8_flag: bool = True
    is_dir: bool = False


@dataclass(frozen=True)
class ZipVariant:
    data: bytes
    members: tuple[str, ...]
    tokens: dict[str, str] = field(default_factory=dict)
    expect_children: int | None = None


def _rows(ext: str, token: str) -> tuple[bytes, Iterator[int]]:
    if ext == "csv":
        return f"id,note\n0,{token}\n".encode(), iter(range(1, 1 << 62))
    if ext == "tsv":
        return f"id\tnote\n0\t{token}\n".encode(), iter(range(1, 1 << 62))
    if ext == "jsonl":
        return (json.dumps({"id": 0, "note": token}) + "\n").encode(), iter(range(1, 1 << 62))
    return f"# {token}\n\nPlanted reference {token}.\n".encode(), iter(range(1, 1 << 62))


def _row(ext: str, index: int, width: int) -> bytes:
    if ext in ("csv", "tsv"):
        sep = "," if ext == "csv" else "\t"
        head = f"{index}{sep}"
        return (head + "n" * (width - len(head) - 1) + "\n").encode()
    if ext == "jsonl":
        head = json.dumps({"id": index, "note": ""})
        return (head[:-2] + "n" * (width - len(head) - 1) + '"}' + "\n").encode()
    head = f"filler line {index} "
    return (head + "x" * (width - len(head) - 1) + "\n").encode()


def _min_row(ext: str, index: int) -> int:
    return len(_row(ext, index, 0)) if ext != "jsonl" else len(json.dumps({"id": index, "note": ""})) + 1


def exact_chunks(ext: str, nbytes: int, token: str) -> Iterator[bytes]:
    if ext not in EXACT_FORMATS:
        raise ValueError(f"exact_bytes supports {EXACT_FORMATS}, got {ext!r}")
    head, indexes = _rows(ext, token)
    if nbytes < len(head):
        raise ValueError(f"{nbytes} bytes cannot hold the {len(head)}-byte head of a .{ext}")
    remaining = nbytes - len(head)
    buffer = bytearray(head)
    while remaining:
        index = next(indexes)
        minimum = max(_min_row(ext, index), 2)
        if remaining < minimum:
            buffer += (b" " * (remaining - 1) + b"\n") if ext in ("txt", "md") else b"\n" * remaining
            remaining = 0
        elif remaining < ROW_WIDTH + minimum + 1:
            buffer += _row(ext, index, remaining)
            remaining = 0
        else:
            buffer += _row(ext, index, ROW_WIDTH)
            remaining -= ROW_WIDTH
        if len(buffer) >= CHUNK_BYTES:
            yield bytes(buffer)
            buffer.clear()
    if buffer:
        yield bytes(buffer)


def exact_bytes(ext: str, nbytes: int, token: str) -> bytes:
    return b"".join(exact_chunks(ext, nbytes, token))


def write_exact(path: Path, ext: str, nbytes: int, token: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as out:
        for chunk in exact_chunks(ext, nbytes, token):
            out.write(chunk)
    return path


def tiny_texts(count: int, *, seed: int) -> list[tuple[str, bytes, str]]:
    files = []
    for index in range(count):
        token = f"TINY-{seed}-{index:04d}"
        files.append((f"tiny-{seed}-{index:04d}.txt", f"{token}\n".encode(), token))
    return files


def attachment_set(count: int, size: int, *, seed: int) -> list[tuple[str, bytes, str]]:
    files = []
    for index in range(count):
        token = f"ATTACH-{seed}-{index:02d}"
        files.append((f"attachment-{seed}-{index:02d}.txt", exact_bytes("txt", size, token), token))
    return files


def _image(fmt: str, token: str) -> bytes:
    return _corpus._text_image(f"Broken corpus image {token}", fmt)


def _parquet(rows: list[dict], schema: dict[str, str] | None = None) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    if rows:
        table = pa.Table.from_pylist(rows)
    else:
        table = pa.schema([(name, getattr(pa, kind)()) for name, kind in (schema or {}).items()]).empty_table()
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="none")
    return buf.getvalue()


def valid_bytes(fmt: str, token: str) -> bytes:
    sentence = f"The broken corpus plants {token} in this file."
    if fmt in ("txt", "md"):
        return f"# Broken corpus {token}\n\n{sentence}\n".encode()
    if fmt == "html":
        return _corpus.html_page(f"Broken corpus {token}", [sentence]).encode()
    if fmt == "csv":
        return f"id,note\n1,{token}\n2,second row\n".encode()
    if fmt == "tsv":
        return f"id\tnote\n1\t{token}\n2\tsecond row\n".encode()
    if fmt == "json":
        return json.dumps([{"id": 1, "note": token}, {"id": 2, "note": "second row"}]).encode()
    if fmt == "jsonl":
        return (
            json.dumps({"id": 1, "note": token}) + "\n" + json.dumps({"id": 2, "note": "second row"}) + "\n"
        ).encode()
    if fmt == "pdf":
        return _corpus.pdf_bytes([[f"Broken corpus {token}", sentence]], title=f"Broken corpus {token}")
    if fmt == "docx":
        return _corpus.docx_bytes(f"Broken corpus {token}", [sentence])
    if fmt == "pptx":
        return _corpus.pptx_bytes([(f"Broken corpus {token}", [sentence])])
    if fmt == "xlsx":
        return _corpus.xlsx_bytes(["id", "note"], [[1, token], [2, "second row"]])
    if fmt == "epub":
        return _corpus.epub_bytes(f"Broken corpus {token}", [("Chapter 1", [sentence])])
    if fmt == "eml":
        return _corpus.eml_bytes(f"Broken corpus {token}", sentence)
    if fmt == "zip":
        return _corpus._zip_bytes(
            [("note.md", valid_bytes("md", token)), ("rows.csv", valid_bytes("csv", f"{token}-CSV"))]
        )
    if fmt == "parquet":
        return _parquet([{"id": 1, "note": token}, {"id": 2, "note": "second row"}])
    if fmt in ("png", "jpg", "gif", "webp"):
        return _image(fmt, token)
    raise ValueError(f"valid_bytes supports {VALID_FORMATS}, got {fmt!r}")


def _replace_member(data: bytes, name: str, payload: bytes | None) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = [(i.filename, archive.read(i)) for i in archive.infolist()]
    if payload is None:
        kept = [(n, d) for n, d in members if n != name]
    else:
        kept = [(n, payload if n == name else d) for n, d in members]
    return _corpus._zip_bytes(kept)


def _png_cut_in_idat(data: bytes) -> bytes:
    start = data.index(b"IDAT")
    (length,) = struct.unpack(">I", data[start - 4 : start])
    return data[: start + 4 + max(1, length // 2)]


def _parquet_without_footer(data: bytes) -> bytes:
    (footer_len,) = struct.unpack("<I", data[-8:-4])
    body = data[: -(footer_len + 8)]
    return body + struct.pack("<I", footer_len) + b"PAR1"


def corrupt(fmt: str, mode: str, *, token: str, seed: int = 0) -> bytes:
    modes = CORRUPT_MODES.get(fmt)
    if modes is None or mode not in modes:
        raise ValueError(f"corrupt({fmt!r}, {mode!r}) is not defined; known: {CORRUPT_MODES}")
    if mode == "empty":
        return b""
    if fmt == "csv" and mode == "truncate":
        return _csv_cut_in_character(token)
    if fmt == "jsonl" and mode == "truncate":
        return _jsonl_cut_in_record(token)
    base = valid_bytes(fmt, token)
    if mode == "truncate":
        return base[: len(base) // 2]
    if mode == "garbage":
        return random.Random(seed).randbytes(len(base))
    if mode == "xml":
        return _replace_member(base, MAIN_PART[fmt], b"<?xml version='1.0'?><broken><unclosed")
    if mode == "missing_part":
        return _replace_member(base, MAIN_PART[fmt], None)
    if mode == "plain_text":
        return valid_bytes("txt", token)
    if mode == "footer":
        return _parquet_without_footer(base)
    return _png_cut_in_idat(base)


def _csv_cut_in_character(token: str) -> bytes:
    word = ACCENTED_WORD["utf-8"]
    whole = f"id,note\n1,{token}\n2,{word}\n".encode()
    return whole[: whole.rindex(word[-1].encode()) + 1]


def _jsonl_cut_in_record(token: str) -> bytes:
    whole = valid_bytes("jsonl", token)
    last = whole.rstrip(b"\n").rindex(b"\n") + 1
    return whole[: last + (len(whole) - last) // 2]


def mismatched(real_fmt: str, as_ext: str, *, token: str, stem: str = "mismatch") -> tuple[str, bytes]:
    if real_fmt == as_ext:
        raise ValueError("a mismatched file needs an extension different from its real format")
    return f"{stem}.{as_ext}", valid_bytes(real_fmt, token)


def accented_token(encoding: str, token: str) -> str:
    return f"{ACCENTED_WORD[encoding]}-{token}"


def _bom(encoding: str, bom: bool) -> bytes:
    if encoding == "utf-8-sig" or (bom and encoding == "utf-8"):
        return UTF8_BOM
    if bom and encoding == "utf-16le":
        return UTF16LE_BOM
    return b""


def encoded_text(encoding: str, *, token: str, bom: bool = False, split_at: int | None = None) -> Encoded:
    if encoding not in ENCODINGS:
        raise ValueError(f"encoded_text supports {ENCODINGS}, got {encoding!r}")
    accented = accented_token(encoding, token)
    if encoding == "mixed":
        data = (
            f"{token} opens the utf-8 part.\n".encode()
            + f"{accented} follows in cp1252.\n".encode("cp1252")
            + "Last line is utf-8 again: Žluťoučký kůň.\n".encode()
        )
        return Encoded(data, encoding, token, accented)
    codec = "utf-8" if encoding == "utf-8-sig" else encoding
    lead = _bom(encoding, bom)
    lines = f"{token} is the first word.\n{accented} carries the accents.\n"
    if split_at is not None:
        lines = _split_text(lines, codec, split_at - len(lead))
    return Encoded(lead + lines.encode(codec), encoding, token, accented)


def _split_text(lines: str, codec: str, offset: int) -> str:
    width = len(SPLIT_CHAR.encode(codec))
    if width < 2:
        raise ValueError(f"{codec} encodes {SPLIT_CHAR!r} in one byte, so nothing can straddle a byte offset")
    prefix_len = len(lines.encode(codec))
    unit = len("a".encode(codec))
    start = offset - 1
    if start < prefix_len or (start - prefix_len) % unit:
        raise ValueError(f"split_at must leave room after the {prefix_len}-byte head in {codec}")
    return lines + "a" * ((start - prefix_len) // unit) + SPLIT_CHAR + " closes the split.\n"


def csv_variant(kind: str, *, token: str) -> Variant:
    if kind == "header_only":
        return Variant("header-only.csv", b"id,note\n", 0, (), "a header and no data rows")
    if kind == "only_newline":
        return Variant("only-newline.csv", b"\n", 0, (), "a single newline")
    if kind == "one_row":
        return Variant("one-row.csv", f"id,note\n1,{token}\n".encode(), 1, (token,))
    if kind == "bom":
        return Variant("bom.csv", b"\xef\xbb\xbf" + f"id,note\n1,{token}\n2,b\n".encode(), 2, (token,))
    if kind == "cp1250":
        text = f"id,note\n1,{token}\n2,{accented_token('cp1250', token)}\n"
        return Variant("cp1250.csv", text.encode("cp1250"), 2, (token,))
    if kind == "semicolon":
        return Variant("semicolon.csv", f"id;note;amount\n1;{token};1,5\n2;b;2,5\n3;c;3,5\n".encode(), 3, (token,))
    if kind == "quoted_newline":
        text = f'id,note\n1,"{token} line one\nline two"\n2,"plain"\n3,"a, with comma"\n'
        return Variant("quoted-newline.csv", text.encode(), 3, (token,))
    if kind == "ragged":
        return Variant("ragged.csv", f"id,note,extra\n1,{token}\n2,b,x\n3\n4,d,y\n".encode(), 4, (token,))
    if kind == "crlf":
        return Variant("crlf.csv", f"id,note\r\n1,{token}\r\n2,b\r\n".encode(), 2, (token,))
    if kind == "dup_header":
        return Variant("dup-header.csv", f"a,a\n1,{token}\n2,b\n".encode(), 2, (token,))
    raise ValueError(f"csv_variant supports {CSV_KINDS}, got {kind!r}")


def json_variant(kind: str, *, token: str) -> Variant:
    if kind == "empty_array":
        return Variant("empty-array.json", b"[]", 0)
    if kind == "empty_object":
        return Variant("empty-object.json", b"{}", None, (), "object or scalar: the expected shape is an open question")
    if kind == "scalar":
        return Variant("scalar.json", b"42", None, (), "object or scalar: the expected shape is an open question")
    if kind == "nested":
        rows = [{"id": 1, "note": token, "meta": {"tags": ["a", "b"], "score": 1.5}}, {"id": 2, "meta": {}}]
        return Variant("nested.json", json.dumps(rows).encode(), 2, (token,))
    if kind == "jsonl_bad_line":
        lines = [json.dumps({"id": i, "note": token if i == 0 else f"row {i}"}) for i in range(100)]
        lines[49] = '{"id": 49, "note": "unterminated'
        return Variant("bad-line.jsonl", ("\n".join(lines) + "\n").encode(), None, (token,), "line 50 is malformed")
    if kind == "jsonl_non_object":
        lines = [json.dumps({"id": 1, "note": token}), "[1, 2]", '"text"', json.dumps({"id": 2, "note": "b"})]
        return Variant("non-object.jsonl", ("\n".join(lines) + "\n").encode(), None, (token,), "mixed line shapes")
    raise ValueError(f"json_variant supports {JSON_KINDS}, got {kind!r}")


def parquet_variant(kind: str) -> Variant:
    if kind == "empty":
        return Variant("empty.parquet", _parquet([], {"id": "int64", "note": "string"}), 0)
    raise ValueError(f"parquet_variant supports {PARQUET_KINDS}, got {kind!r}")


def _sheet_xml(rows: list[list[object]]) -> bytes:
    body = []
    for r, row in enumerate(rows):
        cells = []
        for c, value in enumerate(row):
            ref = _corpus._cell_ref(r, c)
            if isinstance(value, int | float) and not isinstance(value, bool):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{_corpus._esc(str(value))}</t></is></c>')
        body.append(f'<row r="{r + 1}">' + "".join(cells) + "</row>")
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{_corpus.NS_S}"><sheetData>'
        + "".join(body)
        + "</sheetData></worksheet>"
    ).encode()


def multi_sheet_xlsx(sheets: list[tuple[str, list[list[object]]]]) -> bytes:
    if not sheets:
        raise ValueError("multi_sheet_xlsx needs at least one sheet")
    names = "".join(
        f'<sheet name="{_corpus._esc(name)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
        for i, (name, _) in enumerate(sheets)
    )
    workbook = (
        f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{_corpus.NS_S}" xmlns:r="{_corpus.NS_R}">'
        f"<sheets>{names}</sheets></workbook>"
    )
    sheet_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="{sheet_type}"/>' for i in range(len(sheets))
    )
    content_types = (
        f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{_corpus.CT}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        f'spreadsheetml.sheet.main+xml"/>{overrides}</Types>'
    )
    rels = _corpus._rels([(f"rId{i + 1}", "worksheet", f"worksheets/sheet{i + 1}.xml") for i in range(len(sheets))])
    members = [
        ("[Content_Types].xml", content_types.encode()),
        ("_rels/.rels", _corpus._rels([("rId1", "officeDocument", "xl/workbook.xml")])),
        ("xl/workbook.xml", workbook.encode()),
        ("xl/_rels/workbook.xml.rels", rels),
    ]
    members += [(f"xl/worksheets/sheet{i + 1}.xml", _sheet_xml(rows)) for i, (_, rows) in enumerate(sheets)]
    return _corpus._zip_bytes(members)


def table_name_collision_pair(*, token: str) -> tuple[Variant, Variant]:
    first = "region,amount\n" + "\n".join(f"north-{token}-A,{i}" for i in range(1, 4)) + "\n"
    second = "region,amount\n" + "\n".join(f"south-{token}-B,{i * 100}" for i in range(1, 6)) + "\n"
    return (
        Variant("sales-2026.csv", first.encode(), 3, (f"north-{token}-A",), "total 6"),
        Variant("sales_2026.csv", second.encode(), 5, (f"south-{token}-B",), "total 1500"),
    )


def _zipcrypto_table() -> list[int]:
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xEDB88320 if crc & 1 else crc >> 1
        table.append(crc)
    return table


_CRC_TABLE = _zipcrypto_table()


def _crc_byte(crc: int, byte: int) -> int:
    return (crc >> 8) ^ _CRC_TABLE[(crc ^ byte) & 0xFF]


def zipcrypto_encrypt(plain: bytes, password: bytes, crc: int, *, seed: int = 0) -> bytes:
    keys = [0x12345678, 0x23456789, 0x34567890]

    def update(byte: int) -> None:
        keys[0] = _crc_byte(keys[0], byte)
        keys[1] = (keys[1] + (keys[0] & 0xFF)) & 0xFFFFFFFF
        keys[1] = (keys[1] * 134775813 + 1) & 0xFFFFFFFF
        keys[2] = _crc_byte(keys[2], keys[1] >> 24)

    def stream_byte() -> int:
        temp = (keys[2] | 2) & 0xFFFF
        return ((temp * (temp ^ 1)) >> 8) & 0xFF

    for byte in password:
        update(byte)
    header = random.Random(seed).randbytes(ZIP_CRYPTO_HEADER - 1) + bytes([(crc >> 24) & 0xFF])
    out = bytearray()
    for byte in header + plain:
        out.append(byte ^ stream_byte())
        update(byte)
    return bytes(out)


def raw_zip(entries: list[ZipEntry]) -> bytes:
    out = bytearray()
    central = bytearray()
    for entry in entries:
        name = entry.name + ("/" if entry.is_dir and not entry.name.endswith("/") else "")
        encoded_name = name.encode("utf-8") if entry.utf8_flag else name.encode("cp437")
        crc = binascii.crc32(entry.data) & 0xFFFFFFFF
        flags = (ZIP_FLAG_UTF8 if entry.utf8_flag else 0) | (ZIP_FLAG_ENCRYPTED if entry.password else 0)
        payload = zipcrypto_encrypt(entry.data, entry.password, crc) if entry.password else entry.data
        offset = len(out)
        out += struct.pack(
            "<IHHHHHIIIHH",
            0x04034B50,
            20,
            flags,
            0,
            ZIP_DOS_TIME,
            ZIP_DOS_DATE,
            crc,
            len(payload),
            len(entry.data),
            len(encoded_name),
            0,
        )
        out += encoded_name + payload
        central += struct.pack(
            "<IHHHHHHIIIHHHHHII",
            0x02014B50,
            20,
            20,
            flags,
            0,
            ZIP_DOS_TIME,
            ZIP_DOS_DATE,
            crc,
            len(payload),
            len(entry.data),
            len(encoded_name),
            0,
            0,
            0,
            0,
            0x10 if entry.is_dir else 0,
            offset,
        )
        central += encoded_name
    start = len(out)
    out += central
    out += struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(central), start, 0)
    return bytes(out)


def _member_tokens(count: int, *, seed: int) -> list[tuple[str, bytes, str]]:
    members = []
    for index in range(count):
        token = f"ZIPM-{seed}-{index:04d}"
        members.append((f"m{index + 1:04d}.md", f"# Member {index + 1}\n\nPlanted {token}.\n".encode(), token))
    return members


def zip_members(count: int, *, seed: int, junk: bool = False) -> ZipVariant:
    members = _member_tokens(count, seed=seed)
    entries = [ZipEntry(name, data) for name, data, _ in members]
    if junk:
        entries += [ZipEntry(name, b"junk") for name in JUNK_ENTRIES[:3]]
    return ZipVariant(
        raw_zip(entries), tuple(n for n, _, _ in members), {n: t for n, _, t in members}, expect_children=count
    )


def zip_crc_corrupt(count: int, bad_index: int, *, seed: int) -> ZipVariant:
    if not 0 <= bad_index < count:
        raise ValueError(f"bad_index {bad_index} is outside 0..{count - 1}")
    members = _member_tokens(count, seed=seed)
    data = bytearray(raw_zip([ZipEntry(name, payload) for name, payload, _ in members]))
    with zipfile.ZipFile(io.BytesIO(bytes(data))) as archive:
        info = archive.infolist()[bad_index]
    start = info.header_offset + 30 + len(info.filename.encode("utf-8"))
    data[start + info.file_size // 2] ^= 0xFF
    return ZipVariant(bytes(data), tuple(n for n, _, _ in members), {n: t for n, _, t in members}, count)


def zip_encrypted_member(count: int, encrypted_index: int, *, seed: int, password: bytes = b"rcqa") -> ZipVariant:
    if not 0 <= encrypted_index < count:
        raise ValueError(f"encrypted_index {encrypted_index} is outside 0..{count - 1}")
    members = _member_tokens(count, seed=seed)
    entries = [
        ZipEntry(name, payload, password=password if index == encrypted_index else None)
        for index, (name, payload, _) in enumerate(members)
    ]
    return ZipVariant(raw_zip(entries), tuple(n for n, _, _ in members), {n: t for n, _, t in members}, count)


def zip_of_zeros(sizes: list[int], *, extra: tuple[tuple[str, bytes], ...] = ()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        for index, size in enumerate(sizes):
            info = zipfile.ZipInfo(f"zeros-{index + 1:02d}.txt", date_time=_corpus.ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            with archive.open(info, "w", force_zip64=True) as member:
                left = size
                block = b"0" * CHUNK_BYTES
                while left:
                    step = min(left, CHUNK_BYTES)
                    member.write(block[:step])
                    left -= step
        for name, data in extra:
            archive.writestr(zipfile.ZipInfo(name, date_time=_corpus.ZIP_DATE), data)
    return buf.getvalue()


def zip_variant(kind: str, *, token: str) -> ZipVariant:
    note = (f"note-{token}.md", valid_bytes("md", token))
    if kind == "nested":
        inner = raw_zip([ZipEntry("inner.md", valid_bytes("md", f"{token}-INNER"))])
        return ZipVariant(raw_zip([ZipEntry("inner.zip", inner), ZipEntry(*note)]), ("inner.zip", note[0]), {}, 2)
    if kind == "junk":
        entries = [ZipEntry(*note)] + [ZipEntry(name, valid_bytes("md", f"{token}-JUNK")) for name in JUNK_ENTRIES]
        return ZipVariant(raw_zip(entries), (note[0], JUNK_ENTRIES[-1]), {note[0]: token}, 2)
    if kind == "duplicate_names":
        first = ZipEntry("a.md", valid_bytes("md", f"{token}-ONE"))
        second = ZipEntry("a.md", valid_bytes("md", f"{token}-TWO"))
        return ZipVariant(raw_zip([first, second]), ("a.md", "a.md"), {"a.md": f"{token}-ONE"}, 2)
    if kind == "empty":
        return ZipVariant(raw_zip([]), (), {}, 0)
    if kind == "dirs_only":
        return ZipVariant(raw_zip([ZipEntry("docs", is_dir=True), ZipEntry("docs/sub", is_dir=True)]), (), {}, 0)
    if kind == "nothing_indexable":
        inner = raw_zip([ZipEntry("x.md", b"# x\n")])
        entries = [ZipEntry("tool.exe", b"MZ\x90\x00"), ZipEntry("empty.md", b""), ZipEntry("inner.zip", inner)]
        return ZipVariant(raw_zip(entries), ("tool.exe", "empty.md", "inner.zip"), {}, 3)
    if kind == "images_only":
        entries = [ZipEntry(f"shot-{i}.png", _image("png", f"{token}-{i}")) for i in range(3)]
        return ZipVariant(raw_zip(entries), tuple(e.name for e in entries), {}, 3)
    if kind in ("cp437_names", "utf8_names"):
        names = ("Přehled.md", "naïve-café.md") if kind == "utf8_names" else ("Ñandú-ÄÖÜ.md", "résumé.md")
        entries = [
            ZipEntry(n, valid_bytes("md", f"{token}-{i}"), utf8_flag=kind == "utf8_names") for i, n in enumerate(names)
        ]
        return ZipVariant(raw_zip(entries), names, {n: f"{token}-{i}" for i, n in enumerate(names)}, 2)
    raise ValueError(f"zip_variant supports {ZIP_KINDS}, got {kind!r}")


def multi_member_gzip(parts: list[bytes]) -> bytes:
    return b"".join(gzip.compress(part, mtime=0) for part in parts)


def truncated_gzip(data: bytes, cut: int) -> bytes:
    wire = gzip.compress(data, mtime=0)
    if not 0 < cut < len(wire):
        raise ValueError(f"cut must be inside the {len(wire)}-byte gzip stream, got {cut}")
    return wire[:cut]


def not_gzip(name_hint: str = "plain") -> bytes:
    return f'{{"type": "user", "note": "{name_hint} is plain JSONL, not gzip"}}\n'.encode()


def gzip_exact_decompressed(nbytes: int, *, token: str) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, 31)
    parts = [compressor.compress(chunk) for chunk in exact_chunks("jsonl", nbytes, token)]
    parts.append(compressor.flush())
    return b"".join(parts)


def random_gzip(wire_bytes: int, *, seed: int) -> bytes:
    payload_len = max(0, wire_bytes - GZIP_FIXED_OVERHEAD - GZIP_STORED_SLACK)
    while True:
        payload = random.Random(seed).randbytes(payload_len)
        compressor = zlib.compressobj(0, zlib.DEFLATED, -15)
        body = compressor.compress(payload) + compressor.flush()
        comment = wire_bytes - GZIP_FIXED_OVERHEAD - len(body)
        if comment >= 0:
            break
        payload_len -= -comment + 8
        if payload_len < 0:
            raise ValueError(f"{wire_bytes} bytes are too few for a gzip stream")
    header = struct.pack("<BBBBIBB", 0x1F, 0x8B, 8, GZIP_FLAG_COMMENT, 0, 0, 255)
    trailer = struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload) & 0xFFFFFFFF)
    return header + b"c" * comment + b"\x00" + body + trailer


def _png_padded(nbytes: int, token: str) -> bytes:
    base = _image("png", token)
    pad = nbytes - len(base) - 12
    if pad < len(PNG_PAD_KEYWORD):
        raise ValueError(f"a {nbytes}-byte PNG leaves no room for a text chunk after the {len(base)}-byte image")
    payload = PNG_PAD_KEYWORD + b"p" * (pad - len(PNG_PAD_KEYWORD))
    chunk = struct.pack(">I", len(payload)) + b"tEXt" + payload
    chunk += struct.pack(">I", zlib.crc32(b"tEXt" + payload) & 0xFFFFFFFF)
    end = base.rindex(b"IEND") - 4
    return base[:end] + chunk + base[end:]


def png_of_size(nbytes: int, *, token: str) -> bytes:
    return _png_padded(nbytes, token)


def impostor(kind: str, *, token: str) -> tuple[str, bytes]:
    pdf = valid_bytes("pdf", token)
    if kind == "heic_as_png":
        return "photo.png", struct.pack(">I", 24) + b"ftypheic" + b"\x00\x00\x00\x00mif1heic" + b"\x00" * 64
    if kind == "mz_as_pdf":
        return "report.pdf", b"MZ\x90\x00" + pdf
    if kind == "jpeg_as_png":
        return "cover.png", _image("jpg", token)
    if kind == "svg_as_png":
        return "cover.png", b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"></svg>'
    if kind == "wave_as_webp":
        return "image.webp", b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + b"\x00" * 28
    if kind == "gif88a":
        return "anim.gif", b"GIF88a" + _image("gif", token)[6:]
    if kind == "pdf_bom":
        return "bom.pdf", b"\xef\xbb\xbf" + pdf
    if kind == "pdf_whitespace":
        return "space.pdf", b"  \n" + pdf
    if kind == "pdf_no_magic":
        return "fake.pdf", pdf.replace(b"%PDF-1.4", b"%XYZ-1.4", 1)
    if kind == "tiny_webp":
        return "tiny.webp", b"RIFF\x04\x00\x00\x00WEB"
    raise ValueError(f"impostor supports {IMPOSTOR_KINDS}, got {kind!r}")


def svg_with_tag_offset(offset: int) -> bytes:
    head = b"<?xml version='1.0'?>"
    if offset < len(head):
        raise ValueError(f"offset {offset} is inside the {len(head)}-byte XML declaration")
    return head + b" " * (offset - len(head)) + b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'


def filename_of_length(length: int, ext: str, *, first_char: str = "a") -> str:
    suffix = f".{ext}"
    stem_len = length - len(suffix)
    if stem_len < 1:
        raise ValueError(f"a {length}-character name cannot hold a stem and {suffix!r}")
    return first_char + "n" * (stem_len - 1) + suffix


def unicode_names() -> dict[str, str]:
    return {
        "nfc": unicodedata.normalize("NFC", "Přehled.md"),
        "nfd": unicodedata.normalize("NFD", "Přehled.md"),
        "emoji": "report-\U0001f4ca.md",
        "rtl": "דוח.md",
        "long_stem": "s" * 240 + ".md",
        "nested_path": "dir/sub/x.md",
        "cjk_only": "数据.csv",
    }
