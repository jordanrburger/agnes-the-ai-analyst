from __future__ import annotations

import csv
import gzip
import io
import json
import zipfile
import zlib
from xml.etree import ElementTree

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from tests.remote import _corpus
from tests.remote import _corpus_broken as broken

TOKEN = "BROKEN-71001"
DUCKDB_READERS = {"csv": "read_csv_auto", "jsonl": "read_json_auto"}
UNREADABLE = (
    duckdb.Error,
    zipfile.BadZipFile,
    ElementTree.ParseError,
    KeyError,
    OSError,
    EOFError,
    ValueError,
    pa.ArrowException,
    PdfReadError,
    UnidentifiedImageError,
)
EXACT_SIZES = (64, 65, 97, 128, 129, 1000, 4097, 65_537)
LARGE_EXACT = broken.CHUNK_BYTES * 2 + 13
TEXT_EXTRACTABLE = ("txt", "md", "html", "csv", "tsv", "json", "jsonl", "pdf", "docx", "pptx", "xlsx", "epub", "eml")
CORRUPT_CASES = [(fmt, mode) for fmt, modes in broken.CORRUPT_MODES.items() for mode in modes]
CSV_DELIMITERS = {"semicolon": ";"}
CSV_CODECS = {"cp1250": "cp1250", "bom": "utf-8-sig"}
IMPOSTOR_PREFIX = {
    "heic_as_png": b"\x00\x00\x00\x18ftypheic",
    "mz_as_pdf": b"MZ",
    "jpeg_as_png": b"\xff\xd8",
    "svg_as_png": b"<svg",
    "wave_as_webp": b"RIFF",
    "gif88a": b"GIF88a",
    "pdf_bom": broken.UTF8_BOM + b"%PDF",
    "pdf_whitespace": b"  \n%PDF",
    "pdf_no_magic": b"%XYZ",
    "tiny_webp": b"RIFF",
}
MAGIC = {
    "pdf": b"%PDF",
    "docx": b"PK",
    "pptx": b"PK",
    "xlsx": b"PK",
    "epub": b"PK",
    "zip": b"PK",
    "parquet": b"PAR1",
    "png": b"\x89PNG",
    "jpg": b"\xff\xd8",
    "gif": b"GIF8",
    "webp": b"RIFF",
}


def _zip(data: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(data))


@pytest.mark.parametrize("ext", broken.EXACT_FORMATS)
@pytest.mark.parametrize("nbytes", EXACT_SIZES)
def test_exact_bytes_hits_the_size_and_keeps_the_token(ext, nbytes):
    data = broken.exact_bytes(ext, nbytes, TOKEN)
    assert len(data) == nbytes
    assert TOKEN.encode() in data
    assert data.endswith(b"\n")


@pytest.mark.parametrize("ext", ("csv", "tsv"))
def test_exact_tabular_rows_have_two_columns(ext):
    delimiter = "," if ext == "csv" else "\t"
    rows = [
        r for r in csv.reader(io.StringIO(broken.exact_bytes(ext, 10_000, TOKEN).decode()), delimiter=delimiter) if r
    ]
    assert rows[0] == ["id", "note"]
    assert all(len(r) == 2 for r in rows)
    assert rows[1] == ["0", TOKEN]


def test_exact_jsonl_lines_are_objects():
    lines = [line for line in broken.exact_bytes("jsonl", 10_000, TOKEN).decode().splitlines() if line]
    records = [json.loads(line) for line in lines]
    assert records[0] == {"id": 0, "note": TOKEN}
    assert [r["id"] for r in records] == list(range(len(records)))


def test_write_exact_streams_the_same_bytes(tmp_path):
    path = broken.write_exact(tmp_path / "big.txt", "txt", LARGE_EXACT, TOKEN)
    assert path.stat().st_size == LARGE_EXACT
    assert path.read_bytes() == broken.exact_bytes("txt", LARGE_EXACT, TOKEN)


def test_exact_bytes_refuses_impossible_sizes():
    with pytest.raises(ValueError):
        broken.exact_bytes("csv", 3, TOKEN)
    with pytest.raises(ValueError):
        broken.exact_bytes("pdf", 1000, TOKEN)


def test_tiny_texts_have_unique_tokens():
    files = broken.tiny_texts(1001, seed=3)
    assert len(files) == 1001
    assert len({name for name, _, _ in files}) == 1001
    assert all(token.encode() in data and len(data) < 32 for _, data, token in files)


def test_attachment_set_is_exact_and_planted():
    files = broken.attachment_set(8, 100 * 1024, seed=5)
    assert len(files) == 8
    assert all(len(data) == 100 * 1024 and token.encode() in data for _, data, token in files)
    assert len({token for _, _, token in files}) == 8


@pytest.mark.parametrize("fmt", TEXT_EXTRACTABLE)
def test_valid_bytes_carry_the_token(fmt):
    assert TOKEN in _corpus.extract_bytes(f"x.{fmt}", broken.valid_bytes(fmt, TOKEN))


@pytest.mark.parametrize("fmt", sorted(MAGIC))
def test_valid_bytes_start_with_the_format_magic(fmt):
    assert broken.valid_bytes(fmt, TOKEN).startswith(MAGIC[fmt])


def test_valid_parquet_has_two_rows():
    assert pq.read_table(io.BytesIO(broken.valid_bytes("parquet", TOKEN))).num_rows == 2


def test_valid_bytes_refuses_unknown_formats():
    with pytest.raises(ValueError):
        broken.valid_bytes("exe", TOKEN)


def _readable(fmt: str, data: bytes, tmp_path) -> bool:
    try:
        if fmt == "parquet":
            pq.read_table(io.BytesIO(data))
        elif fmt == "png":
            with Image.open(io.BytesIO(data)) as image:
                image.load()
        elif fmt in broken.ZIP_CONTAINER_FORMATS:
            archive = _zip(data)
            if archive.testzip() is not None:
                return False
            if fmt in broken.MAIN_PART:
                ElementTree.fromstring(archive.read(broken.MAIN_PART[fmt]))
        elif fmt == "pdf":
            reader = PdfReader(io.BytesIO(data), strict=True)
            return TOKEN in "".join(page.extract_text() or "" for page in reader.pages)
        else:
            path = tmp_path / f"probe.{fmt}"
            path.write_bytes(data)
            with duckdb.connect() as conn:
                rows = conn.execute(f"SELECT COUNT(*) FROM {DUCKDB_READERS[fmt]}(?)", [str(path)]).fetchone()[0]
            return rows > 0
    except UNREADABLE:
        return False
    return True


@pytest.mark.parametrize(("fmt", "mode"), CORRUPT_CASES, ids=[f"{f}-{m}" for f, m in CORRUPT_CASES])
def test_corrupt_output_is_no_longer_a_readable_file(fmt, mode, tmp_path):
    data = broken.corrupt(fmt, mode, token=TOKEN, seed=9)
    assert data != broken.valid_bytes(fmt, TOKEN)
    assert not _readable(fmt, data, tmp_path), f"corrupt({fmt}, {mode}) still reads as a valid {fmt}"


@pytest.mark.parametrize("fmt", sorted({f for f, _ in CORRUPT_CASES}))
def test_valid_bytes_are_readable_by_the_same_reader(fmt, tmp_path):
    assert _readable(fmt, broken.valid_bytes(fmt, TOKEN), tmp_path), f"valid {fmt} must pass the readability oracle"


@pytest.mark.parametrize("fmt", sorted(DUCKDB_READERS))
@pytest.mark.parametrize("token", ["T", "TOKEN-X", TOKEN, "LONGER-TOKEN-0123456789-ABCDEFGHIJ"])
def test_truncated_table_text_is_unreadable_for_any_token(fmt, token, tmp_path):
    data = broken.corrupt(fmt, "truncate", token=token)
    path = tmp_path / f"probe.{fmt}"
    path.write_bytes(data)
    with duckdb.connect() as conn, pytest.raises(duckdb.Error):
        conn.execute(f"SELECT COUNT(*) FROM {DUCKDB_READERS[fmt]}(?)", [str(path)]).fetchone()


def test_csv_truncate_cuts_inside_a_character():
    data = broken.corrupt("csv", "truncate", token=TOKEN)
    with pytest.raises(UnicodeDecodeError):
        data.decode("utf-8")
    assert TOKEN.encode() in data


def test_corrupt_is_deterministic():
    assert broken.corrupt("pdf", "garbage", token=TOKEN, seed=4) == broken.corrupt(
        "pdf", "garbage", token=TOKEN, seed=4
    )


@pytest.mark.parametrize(("fmt", "mode"), [("pdf", "xml"), ("csv", "footer"), ("rtf", "truncate")])
def test_corrupt_refuses_undefined_combinations(fmt, mode):
    with pytest.raises(ValueError):
        broken.corrupt(fmt, mode, token=TOKEN)


def test_missing_part_drops_only_the_main_part():
    names = _zip(broken.corrupt("docx", "missing_part", token=TOKEN)).namelist()
    assert broken.MAIN_PART["docx"] not in names
    assert "[Content_Types].xml" in names


def test_mismatched_keeps_the_real_bytes_under_the_wrong_extension():
    name, data = broken.mismatched("xlsx", "csv", token=TOKEN)
    assert name == "mismatch.csv"
    assert data.startswith(b"PK")
    with pytest.raises(ValueError):
        broken.mismatched("csv", "csv", token=TOKEN)


@pytest.mark.parametrize("encoding", [e for e in broken.ENCODINGS if e != "mixed"])
def test_encoded_text_round_trips_in_its_own_codec(encoding):
    encoded = broken.encoded_text(encoding, token=TOKEN)
    codec = {"utf-8-sig": "utf-8-sig", "utf-16": "utf-16"}.get(encoding, encoding)
    text = encoded.data.decode(codec)
    assert encoded.ascii_token in text
    assert encoded.accented_token in text


@pytest.mark.parametrize("encoding", ("cp1250", "latin-1", "mixed"))
def test_non_utf8_encodings_are_not_valid_utf8(encoding):
    with pytest.raises(UnicodeDecodeError):
        broken.encoded_text(encoding, token=TOKEN).data.decode("utf-8")


def test_mixed_encoding_keeps_the_ascii_token_readable():
    data = broken.encoded_text("mixed", token=TOKEN).data
    assert TOKEN in data.decode("utf-8", errors="replace")


@pytest.mark.parametrize(("encoding", "bom"), [("utf-8", True), ("utf-8-sig", False), ("utf-16le", True)])
def test_bom_is_prepended(encoding, bom):
    data = broken.encoded_text(encoding, token=TOKEN, bom=bom).data
    assert data.startswith(broken.UTF16LE_BOM if encoding == "utf-16le" else broken.UTF8_BOM)


@pytest.mark.parametrize(
    ("encoding", "bom", "offset"), [("utf-8", False, 120), ("utf-8", True, 121), ("utf-16le", False, 201)]
)
def test_split_char_straddles_the_offset(encoding, bom, offset):
    data = broken.encoded_text(encoding, token=TOKEN, bom=bom, split_at=offset).data
    char = broken.SPLIT_CHAR.encode("utf-8" if encoding.startswith("utf-8") else encoding)
    assert data[offset - 1 : offset - 1 + len(char)] == char


def test_split_refuses_single_byte_codecs_and_short_offsets():
    with pytest.raises(ValueError):
        broken.encoded_text("cp1250", token=TOKEN, split_at=200)
    with pytest.raises(ValueError):
        broken.encoded_text("utf-8", token=TOKEN, split_at=5)


@pytest.mark.parametrize("kind", broken.CSV_KINDS)
def test_csv_variant_row_count_matches_a_csv_reader(kind):
    variant = broken.csv_variant(kind, token=TOKEN)
    assert variant.name.endswith(".csv")
    text = variant.data.decode(CSV_CODECS.get(kind, "utf-8"))
    rows = [r for r in csv.reader(io.StringIO(text, newline=""), delimiter=CSV_DELIMITERS.get(kind, ",")) if r]
    assert max(len(rows) - 1, 0) == variant.rows
    assert all(t in text for t in variant.tokens)


def test_bom_csv_starts_with_the_bom():
    assert broken.csv_variant("bom", token=TOKEN).data.startswith(broken.UTF8_BOM)


@pytest.mark.parametrize("kind", broken.JSON_KINDS)
def test_json_variant_shapes(kind):
    variant = broken.json_variant(kind, token=TOKEN)
    if kind.startswith("jsonl"):
        lines = variant.data.decode().splitlines()
        parsed = []
        for line in lines:
            try:
                parsed.append(json.loads(line))
            except json.JSONDecodeError:
                parsed.append(None)
        assert None in parsed if kind == "jsonl_bad_line" else not all(isinstance(p, dict) for p in parsed)
        assert variant.rows is None
        return
    value = json.loads(variant.data)
    if variant.rows is not None:
        assert isinstance(value, list) and len(value) == variant.rows
    else:
        assert not isinstance(value, list)


def test_bad_jsonl_line_is_line_fifty():
    lines = broken.json_variant("jsonl_bad_line", token=TOKEN).data.decode().splitlines()
    with pytest.raises(json.JSONDecodeError):
        json.loads(lines[49])
    assert all(json.loads(line) for i, line in enumerate(lines) if i != 49)


def test_empty_parquet_has_a_schema_and_no_rows():
    table = pq.read_table(io.BytesIO(broken.parquet_variant("empty").data))
    assert table.num_rows == 0
    assert table.column_names == ["id", "note"]


def test_variant_functions_refuse_unknown_kinds():
    for build in (broken.csv_variant, broken.json_variant, broken.zip_variant):
        with pytest.raises(ValueError):
            build("nope", token=TOKEN)
    with pytest.raises(ValueError):
        broken.parquet_variant("nope")


def test_multi_sheet_xlsx_keeps_every_sheet():
    data = broken.multi_sheet_xlsx([("Empty", []), ("Data", [["id", "note"], [1, TOKEN]]), ("More", [["x"], ["y"]])])
    sheets = _corpus.xlsx_rows(data)
    assert list(sheets) == ["Empty", "Data", "More"]
    assert sheets["Empty"] == []
    assert sheets["Data"] == [["id", "note"], [1, TOKEN]]
    with pytest.raises(ValueError):
        broken.multi_sheet_xlsx([])


def test_table_name_collision_pair_differs_only_in_separator():
    first, second = broken.table_name_collision_pair(token=TOKEN)
    assert first.name.replace("-", "_") == second.name
    assert first.name != second.name
    assert first.data != second.data
    assert (first.rows, second.rows) == (3, 5)


def test_zip_members_count_and_junk():
    variant = broken.zip_members(1001, seed=2, junk=True)
    names = _zip(variant.data).namelist()
    assert len(variant.members) == 1001
    assert len(names) == 1001 + 3
    assert set(broken.JUNK_ENTRIES[:3]) <= set(names)


def test_crc_corrupt_breaks_only_the_chosen_member():
    variant = broken.zip_crc_corrupt(5, 2, seed=1)
    archive = _zip(variant.data)
    for index, info in enumerate(archive.infolist()):
        if index == 2:
            with pytest.raises(zipfile.BadZipFile):
                archive.read(info)
        else:
            assert variant.tokens[info.filename].encode() in archive.read(info)
    with pytest.raises(ValueError):
        broken.zip_crc_corrupt(3, 3, seed=1)


def test_encrypted_member_needs_its_password():
    variant = broken.zip_encrypted_member(5, 2, seed=1, password=b"secret")
    archive = _zip(variant.data)
    infos = archive.infolist()
    assert [bool(i.flag_bits & broken.ZIP_FLAG_ENCRYPTED) for i in infos] == [False, False, True, False, False]
    with pytest.raises(RuntimeError):
        archive.read(infos[2])
    assert variant.tokens[infos[2].filename].encode() in archive.read(infos[2], pwd=b"secret")
    assert variant.tokens[infos[3].filename].encode() in archive.read(infos[3])


def test_zip_of_zeros_declares_the_sizes_and_stays_small():
    sizes = [3 * broken.CHUNK_BYTES + 1, 17]
    data = broken.zip_of_zeros(sizes, extra=(("ok.md", b"# ok\n"),))
    infos = _zip(data).infolist()
    assert [i.file_size for i in infos] == [*sizes, 5]
    assert len(data) < sum(sizes) // 50


@pytest.mark.parametrize("kind", broken.ZIP_KINDS)
def test_zip_variant_is_a_readable_archive(kind):
    variant = broken.zip_variant(kind, token=TOKEN)
    archive = _zip(variant.data)
    files = [i for i in archive.infolist() if not i.is_dir()]
    assert all(archive.read(i) is not None for i in files)
    assert variant.expect_children is not None


def test_zip_variant_specifics():
    nested = _zip(broken.zip_variant("nested", token=TOKEN).data)
    assert zipfile.is_zipfile(io.BytesIO(nested.read("inner.zip")))
    assert [i.filename for i in _zip(broken.zip_variant("duplicate_names", token=TOKEN).data).infolist()] == [
        "a.md",
        "a.md",
    ]
    assert _zip(broken.zip_variant("empty", token=TOKEN).data).namelist() == []
    assert all(i.is_dir() for i in _zip(broken.zip_variant("dirs_only", token=TOKEN).data).infolist())
    cp437 = _zip(broken.zip_variant("cp437_names", token=TOKEN).data).infolist()
    utf8 = _zip(broken.zip_variant("utf8_names", token=TOKEN).data).infolist()
    assert not any(i.flag_bits & broken.ZIP_FLAG_UTF8 for i in cp437)
    assert all(i.flag_bits & broken.ZIP_FLAG_UTF8 for i in utf8)
    assert [i.filename for i in cp437] == list(broken.zip_variant("cp437_names", token=TOKEN).members)
    assert [i.filename for i in utf8] == list(broken.zip_variant("utf8_names", token=TOKEN).members)


def test_multi_member_gzip_hides_later_members_from_a_single_stream_reader():
    data = broken.multi_member_gzip([b'{"a": 1}\n', b'{"b": 2}\n'])
    assert gzip.decompress(data) == b'{"a": 1}\n{"b": 2}\n'
    single = zlib.decompressobj(31)
    assert single.decompress(data) == b'{"a": 1}\n'
    assert single.unused_data


def test_truncated_and_not_gzip_fail_to_decompress():
    with pytest.raises(EOFError):
        gzip.decompress(broken.truncated_gzip(b"x" * 1000, 15))
    with pytest.raises(gzip.BadGzipFile):
        gzip.decompress(broken.not_gzip())
    with pytest.raises(ValueError):
        broken.truncated_gzip(b"x", 0)


@pytest.mark.parametrize("nbytes", (100, 65_536, broken.CHUNK_BYTES + 7))
def test_gzip_exact_decompressed_size(nbytes):
    assert len(gzip.decompress(broken.gzip_exact_decompressed(nbytes, token=TOKEN))) == nbytes


@pytest.mark.parametrize("wire", (64, 5000, 70_000, 300_001))
def test_random_gzip_hits_the_wire_size(wire):
    data = broken.random_gzip(wire, seed=6)
    assert len(data) == wire
    assert len(gzip.decompress(data)) > 0


@pytest.mark.parametrize("kind", broken.IMPOSTOR_KINDS)
def test_impostor_bytes_do_not_match_the_extension(kind):
    name, data = broken.impostor(kind, token=TOKEN)
    assert data.startswith(IMPOSTOR_PREFIX[kind])
    ext = name.rsplit(".", 1)[1]
    if ext == "webp":
        assert data[8:12] != b"WEBP"
    elif ext == "gif":
        assert data[:6] not in (b"GIF87a", b"GIF89a")
    else:
        assert not data.startswith(MAGIC[ext])


def test_jpeg_as_png_is_a_real_jpeg():
    _, data = broken.impostor("jpeg_as_png", token=TOKEN)
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "JPEG"


def test_png_of_size_is_exact_and_valid():
    data = broken.png_of_size(80_000, token=TOKEN)
    assert len(data) == 80_000
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        assert image.format == "PNG"
    with pytest.raises(ValueError):
        broken.png_of_size(100, token=TOKEN)


@pytest.mark.parametrize("offset", (21, 100, 1024))
def test_svg_tag_sits_at_the_offset(offset):
    assert broken.svg_with_tag_offset(offset).index(b"<svg") == offset


@pytest.mark.parametrize("length", (5, 200, 201, 255))
def test_filename_of_length(length):
    name = broken.filename_of_length(length, "md", first_char="-")
    assert len(name) == length and name.startswith("-") and name.endswith(".md")


def test_filename_of_length_refuses_too_short():
    with pytest.raises(ValueError):
        broken.filename_of_length(3, "md")


def test_unicode_names_cover_normalisation_and_length():
    names = broken.unicode_names()
    assert names["nfc"] != names["nfd"]
    assert len(names["long_stem"]) == 243
    assert "/" in names["nested_path"]
