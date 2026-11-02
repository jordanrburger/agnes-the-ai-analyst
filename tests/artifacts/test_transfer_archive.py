from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import struct
import time
import warnings
import zipfile
import zlib
from datetime import UTC, datetime

import pytest

from src.artifacts.errors import TooLarge
from src.artifacts.transfer import (
    ArchiveInvalid,
    ArchiveWriter,
    ArtifactEntry,
    ExportTooLarge,
    FileRef,
    Manifest,
    SourceInfo,
    TransferLimits,
    VersionEntry,
    VersionFiles,
    validate_archive,
)
from src.artifacts.transfer_export import clean_name

HTML = b"<h1>Hi</h1>"
SOURCE = b"# Hi\n"
LIMITS = TransferLimits(
    max_transfer_bytes=8 << 20, max_file_bytes=1 << 20, max_manifest_bytes=64 * 1024, max_entries=50
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest_dict(files: dict[str, bytes]) -> dict:
    refs = {path: FileRef(path=path, sha256=_sha(data), size=len(data)) for path, data in files.items()}
    manifest = Manifest(
        export_id="e1",
        exported_at=datetime(2026, 1, 1, tzinfo=UTC),
        source=SourceInfo(base_url="https://a.example", artifact_id="a1", agnes_version="1"),
        artifact=ArtifactEntry(
            title="T",
            status="draft",
            presentation="available",
            comments_open=True,
            comments_visible=True,
            reader_menu=True,
            form_responses=False,
            head_mode="latest",
            head_version=1,
        ),
        versions=[
            VersionEntry(
                number=1,
                title="T",
                source_type="markdown",
                files=VersionFiles(html=refs["versions/v1/index.html"], source=refs["versions/v1/source.md"]),
            )
        ],
    )
    return json.loads(manifest.dump_json())


def _craft(tmp_path, *, files=None, manifest=None, extra=(), omit=(), compression=zipfile.ZIP_DEFLATED):
    files = {"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE, **(files or {})}
    body = manifest if manifest is not None else _manifest_dict(files)
    path = tmp_path / "x.zip"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(path, "w", compression) as zf:
            zf.writestr("manifest.json", json.dumps(body))
            for name, data in files.items():
                if name not in omit:
                    zf.writestr(name, data)
            for info, data in extra:
                zf.writestr(info, data)
    return path


def _info(name: str, *, mode: int | None = None, flag_bits: int = 0, compress: int = zipfile.ZIP_DEFLATED):
    info = zipfile.ZipInfo(name)
    info.compress_type = compress
    info.flag_bits = flag_bits
    if mode is not None:
        info.external_attr = mode << 16
    return info


def _with(**changes):
    def mutate(tmp_path):
        files = {"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE}
        body = _manifest_dict(files)
        for key, value in changes.items():
            body[key] = value
        return _craft(tmp_path, manifest=body)

    return mutate


def _bad_sha(tmp_path):
    body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
    body["versions"][0]["files"]["html"]["sha256"] = "0" * 64
    return _craft(tmp_path, manifest=body)


def _nul_comment(tmp_path):
    body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
    body["comments"] = [
        {"id": "c1", "version_number": 1, "body": "a\x00b", "origin": "comment", "status": "open", "replies": []}
    ]
    return _craft(tmp_path, manifest=body)


def _bad_utf8(tmp_path):
    return _craft(tmp_path, files={"versions/v1/source.md": b"\xff\xfe broken"})


def _oversized_manifest(tmp_path):
    body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
    body["artifact"]["title"] = "x" * (LIMITS.max_manifest_bytes + 10)
    return _craft(tmp_path, manifest=body)


def _bomb(tmp_path):
    return _craft(tmp_path, files={"versions/v1/index.html": b"\x00" * (LIMITS.max_file_bytes + 4096)})


def _unknown_key(tmp_path):
    body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
    body["artifact"]["owner_user_id"] = "u1"
    return _craft(tmp_path, manifest=body)


def _encrypted(tmp_path):
    path = _craft(tmp_path, extra=[(_info("secret.bin"), b"x")])
    data = bytearray(path.read_bytes())
    pos = data.find(b"PK\x01\x02")
    while pos != -1:
        name_len = int.from_bytes(data[pos + 28 : pos + 30], "little")
        if bytes(data[pos + 46 : pos + 46 + name_len]) == b"secret.bin":
            data[pos + 8] |= 0x1
        pos = data.find(b"PK\x01\x02", pos + 4)
    path.write_bytes(bytes(data))
    return path


MALICIOUS = {
    "parent_traversal": (lambda p: _craft(p, extra=[(_info("../evil.txt"), b"x")]), "bad_path"),
    "absolute_path": (lambda p: _craft(p, extra=[(_info("/etc/passwd"), b"x")]), "bad_path"),
    "backslash": (lambda p: _craft(p, extra=[(_info("a\\b.txt"), b"x")]), "bad_path"),
    "symlink": (lambda p: _craft(p, extra=[(_info("link", mode=stat.S_IFLNK | 0o777), b"/etc")]), "special_file"),
    "duplicate_name": (lambda p: _craft(p, extra=[(_info("versions/v1/index.html"), b"other")]), "duplicate"),
    "case_collision": (lambda p: _craft(p, extra=[(_info("VERSIONS/v1/INDEX.html"), b"x")]), "duplicate"),
    "undeclared_file": (lambda p: _craft(p, extra=[(_info("extra.txt"), b"x")]), "undeclared_file"),
    "missing_file": (lambda p: _craft(p, omit=("versions/v1/source.md",)), "missing_file"),
    "bad_checksum": (_bad_sha, "checksum_mismatch"),
    "oversized_manifest": (_oversized_manifest, "manifest_too_large"),
    "zip_bomb": (_bomb, "file_too_large"),
    "encrypted": (_encrypted, "encrypted"),
    "bzip2": (lambda p: _craft(p, extra=[(_info("b.bin", compress=zipfile.ZIP_BZIP2), b"x")]), "compression"),
    "other_schema": (_with(schema=2), "unsupported_schema"),
    "other_format": (_with(format="something-else"), "wrong_format"),
    "unknown_manifest_key": (_unknown_key, "manifest_schema"),
    "nul_in_comment": (_nul_comment, "nul_character"),
    "invalid_utf8_source": (_bad_utf8, "invalid_utf8"),
}


@pytest.mark.parametrize("case", sorted(MALICIOUS))
def test_a_hostile_archive_is_refused_before_anything_is_trusted(tmp_path, case):
    build, reason = MALICIOUS[case]
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(build(tmp_path), LIMITS)
    assert caught.value.reason == reason


def test_a_file_that_is_not_a_zip_is_refused(tmp_path):
    path = tmp_path / "x.zip"
    path.write_bytes(b"not a zip")
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, LIMITS)
    assert caught.value.reason == "not_a_zip"


def test_an_archive_over_the_transfer_limit_is_refused_by_size(tmp_path):
    path = _craft(tmp_path)
    with pytest.raises(TooLarge):
        validate_archive(path, TransferLimits(max_transfer_bytes=100, max_file_bytes=100))


def test_too_many_entries_are_refused(tmp_path):
    files = {f"versions/v1/f{i}.txt": b"x" for i in range(10)}
    path = _craft(tmp_path, extra=[(_info(name), data) for name, data in files.items()])
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, TransferLimits(max_transfer_bytes=1 << 20, max_file_bytes=1 << 20, max_entries=5))
    assert caught.value.reason == "too_many_entries"


def test_a_written_archive_validates_and_reports_its_counts(tmp_path):
    path = tmp_path / "ok.zip"
    with path.open("wb") as handle, ArchiveWriter(handle, max_bytes=1 << 20, max_file_bytes=1 << 20) as writer:
        html = writer.add_bytes("versions/v1/index.html", HTML)
        source = writer.add_bytes("versions/v1/source.md", SOURCE)
        body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
        writer.add_manifest(Manifest.model_validate(body))
    assert (html.sha256, source.size) == (_sha(HTML), len(SOURCE))
    checked = validate_archive(path, LIMITS)
    assert checked.counts()["versions"] == 1 and checked.export_id == "e1"


def test_the_writer_stops_at_its_byte_budget(tmp_path):
    with (
        (tmp_path / "w.zip").open("wb") as handle,
        ArchiveWriter(handle, max_bytes=10, max_file_bytes=1 << 20) as writer,
        pytest.raises(TooLarge),
    ):
        writer.add_bytes("versions/v1/index.html", b"x" * 11)


def _forged_size(tmp_path):
    one = b"x"
    body = _manifest_dict({"versions/v1/index.html": one, "versions/v1/source.md": SOURCE})
    path = tmp_path / "x.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(body))
        zf.writestr("versions/v1/index.html", b"x" * (4 << 20))
        zf.writestr("versions/v1/source.md", SOURCE)
    data = bytearray(path.read_bytes())
    pos = data.find(b"PK\x01\x02")
    while pos != -1:
        name_len = int.from_bytes(data[pos + 28 : pos + 30], "little")
        if bytes(data[pos + 46 : pos + 46 + name_len]) == b"versions/v1/index.html":
            data[pos + 16 : pos + 20] = zlib.crc32(one).to_bytes(4, "little")
            data[pos + 24 : pos + 28] = (1).to_bytes(4, "little")
        pos = data.find(b"PK\x01\x02", pos + 4)
    path.write_bytes(bytes(data))
    return path


def _craft_raw(tmp_path, text: str):
    path = tmp_path / "raw.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", text.encode("utf-8", "surrogatepass"))
        zf.writestr("versions/v1/index.html", HTML)
        zf.writestr("versions/v1/source.md", SOURCE)
    return path


def _base_text() -> str:
    return json.dumps(_manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE}))


def _mutated(change):
    def build(tmp_path):
        body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
        change(body)
        return _craft(tmp_path, manifest=body)

    return build


COMMENT = {"id": "c1", "version_number": 1, "body": "b", "origin": "comment", "status": "open", "replies": []}
DECISION = {"id": "d1", "title": "t", "outcome": "accepted", "decided_at": "2026-01-01T00:00:00Z"}
REF = {"sha256": "0" * 64, "size": 0}


def _page(page_id="pg1", numbers=(), head=None):
    return {
        "id": page_id,
        "title": "t",
        "position": 0,
        "trashed": False,
        "head_version": head,
        "versions": [
            {
                "number": n,
                "title": "t",
                "source_type": "markdown",
                "files": {
                    "html": {"path": f"pages/{page_id}/v{n}/index.html", **REF},
                    "source": {"path": f"pages/{page_id}/v{n}/source.md", **REF},
                },
            }
            for n in numbers
        ],
    }


def _set(path, key, value):
    def change(body):
        node = body
        for part in path:
            node = node[part]
        node[key] = value

    return _mutated(change)


def _append_version(body):
    body["versions"].append(dict(body["versions"][0]))


def _two_pages(body):
    body["pages"] = [_page(), _page()]


def _two_page_versions(body):
    body["pages"] = [_page(numbers=(1, 1))]


def _two_comments(body):
    body["comments"] = [COMMENT, COMMENT]


def _two_replies(body):
    reply = {"id": "r1", "body": "b"}
    body["comments"] = [{**COMMENT, "replies": [reply, reply]}]


def _two_decisions(body):
    body["decisions"] = [DECISION, DECISION]


def _cycle(body):
    body["decisions"] = [{**DECISION, "supersedes": "d2"}, {**DECISION, "id": "d2", "supersedes": "d1"}]


def _with_comment(**changes):
    def change(body):
        body["comments"] = [{**COMMENT, **changes}]

    return _mutated(change)


def _with_decision(**changes):
    def change(body):
        body["decisions"] = [{**DECISION, **changes}]

    return _mutated(change)


def _source_bin(body):
    body["versions"][0]["files"]["source"]["path"] = "versions/v1/source.bin"


INCONSISTENT = {
    "duplicate_version_number": _mutated(_append_version),
    "duplicate_page_id": _mutated(_two_pages),
    "duplicate_page_version_number": _mutated(_two_page_versions),
    "duplicate_comment_id": _mutated(_two_comments),
    "duplicate_reply_id": _mutated(_two_replies),
    "duplicate_decision_id": _mutated(_two_decisions),
    "dangling_artifact_head": _set(["artifact"], "head_version", 9),
    "dangling_base_version": _set(["versions", 0], "base_version", 7),
    "dangling_comment_version": _with_comment(version_number=9),
    "dangling_addressed_in": _with_comment(status="addressed", addressed_in_version=9),
    "dangling_decision_version": _with_decision(version_number=9),
    "dangling_supersedes": _with_decision(supersedes="nope"),
    "dangling_source_thread": _with_decision(source_thread_ids=["nope"]),
    "superseding_cycle": _mutated(_cycle),
    "dangling_page_head": _mutated(lambda body: body.update(pages=[_page(head=3)])),
}


@pytest.mark.parametrize("case", sorted(INCONSISTENT))
def test_a_manifest_with_ambiguous_identities_or_dangling_references_is_refused(tmp_path, case):
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(INCONSISTENT[case](tmp_path), LIMITS)
    assert caught.value.reason == "inconsistent_manifest"


RAW_CASES = {
    "deeply_nested": (
        lambda: _base_text().replace('"comments": []', '"comments": [{"selector": ' + "[" * 20000 + "]" * 20000 + "}]"),
        "too_deep",
    ),
    "moderately_nested": (
        lambda: _base_text().replace('"comments": []', '"comments": [{"x": ' + "[" * 200 + "]" * 200 + "}]"),
        "too_deep",
    ),
    "not_a_number": (lambda: _base_text().replace('"comments": []', '"comments": [{"x": NaN}]'), "manifest_json"),
    "infinity": (lambda: _base_text().replace('"comments": []', '"comments": [{"x": Infinity}]'), "manifest_json"),
    "lone_surrogate": (lambda: _base_text().replace('"title": "T"', '"title": "a\\ud800b"', 1), "invalid_unicode"),
    "boolean_schema": (lambda: _base_text().replace('"schema": 1', '"schema": true'), "unsupported_schema"),
}


@pytest.mark.parametrize("case", sorted(RAW_CASES))
def test_a_manifest_that_cannot_be_stored_as_json_is_refused_without_a_crash(tmp_path, case):
    text, reason = RAW_CASES[case]
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_craft_raw(tmp_path, text()), LIMITS)
    assert caught.value.reason == reason


def test_a_forged_uncompressed_size_is_caught_by_the_actual_stream(tmp_path):
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_forged_size(tmp_path), TransferLimits(max_transfer_bytes=8 << 20, max_file_bytes=1024))
    assert caught.value.reason == "size_mismatch"


def test_a_source_declared_under_another_name_is_refused(tmp_path):
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_mutated(_source_bin)(tmp_path), LIMITS)
    assert caught.value.reason == "bad_path"


def test_the_entry_count_is_checked_before_the_directory_is_parsed(tmp_path, monkeypatch):
    count = 200
    directory = bytearray()
    for i in range(count):
        name = b"f%d" % i
        directory += struct.pack(
            "<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0x21, 0, 0, 0, len(name), 0, 0, 0, 0, 0o100644 << 16, 0
        )
        directory += name
    record = struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, count, count, len(directory), 0)
    locator = struct.pack("<IIQI", 0x07064B50, 0, len(directory), 1)
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    path = tmp_path / "many.zip"
    path.write_bytes(bytes(directory) + record + locator + eocd)

    def parsed(*args, **kwargs):
        raise AssertionError("the central directory was parsed")

    monkeypatch.setattr("src.artifacts.transfer.zipfile.ZipFile", parsed)
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, LIMITS)
    assert caught.value.reason == "too_many_entries"


def test_nul_bytes_inside_a_stored_markdown_file_are_kept(tmp_path):
    source = b"# t\x00x"
    path = _craft(tmp_path, files={"versions/v1/source.md": source})
    assert validate_archive(path, LIMITS).versions[0].files.source.size == len(source)


def test_the_writer_refuses_a_manifest_over_its_budget(tmp_path):
    body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
    with (
        (tmp_path / "w.zip").open("wb") as handle,
        ArchiveWriter(handle, max_bytes=1 << 20, max_file_bytes=1 << 20, max_manifest_bytes=100) as writer,
        pytest.raises(ExportTooLarge),
    ):
        writer.add_manifest(Manifest.model_validate(body))


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("Alice <alice@example.com>", "Alice"),
        ("alice@example.com", None),
        ("Alice (alice@example.com) Smith", "Alice Smith"),
        ("CEO", "CEO"),
        ("a@b.c, d@e.f", None),
        (None, None),
    ],
)
def test_display_names_lose_every_email_address(raw, cleaned):
    assert clean_name(raw) == cleaned


def _patched_entry_count(tmp_path, claimed: int):
    path = _craft(tmp_path, extra=[(_info(f"f{i}.txt"), b"x") for i in range(58)])
    data = bytearray(path.read_bytes())
    pos = data.rfind(b"PK\x05\x06")
    data[pos + 8 : pos + 12] = claimed.to_bytes(2, "little") * 2
    path.write_bytes(bytes(data))
    return path


def test_a_forged_entry_count_cannot_hide_a_long_directory(tmp_path, monkeypatch):
    path = _patched_entry_count(tmp_path, 1)

    def parsed(*args, **kwargs):
        raise AssertionError("the central directory was parsed")

    monkeypatch.setattr("src.artifacts.transfer.zipfile.ZipFile", parsed)
    limits = TransferLimits(max_transfer_bytes=8 << 20, max_file_bytes=1 << 20, max_entries=50)
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, limits)
    assert caught.value.reason == "too_many_entries"


def test_an_entry_count_that_disagrees_with_the_directory_is_refused(tmp_path):
    path = _patched_entry_count(tmp_path, 1)
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, TransferLimits(max_transfer_bytes=8 << 20, max_file_bytes=1 << 20, max_entries=100))
    assert caught.value.reason == "bad_directory"


def test_a_long_supersession_chain_is_checked_in_linear_time():
    from src.artifacts.transfer import check_consistency

    body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
    body["decisions"] = [{**DECISION, "id": f"d{i}", "supersedes": f"d{i - 1}" if i else None} for i in range(100_000)]
    manifest = Manifest.model_validate(body)
    started = time.perf_counter()
    check_consistency(manifest)
    assert time.perf_counter() - started < 1.0


def test_a_manifest_bigger_than_the_html_limit_fits_under_its_own_budget(tmp_path):
    limits = TransferLimits(max_transfer_bytes=512 << 20, max_file_bytes=30 << 20)
    body = _manifest_dict({"versions/v1/index.html": HTML, "versions/v1/source.md": SOURCE})
    body["comments"] = [{**COMMENT, "id": f"c{i}", "body": "x" * (200 * 1024)} for i in range(160)]
    path = tmp_path / "big.zip"
    with (
        path.open("wb") as handle,
        ArchiveWriter(
            handle,
            max_bytes=limits.max_transfer_bytes,
            max_file_bytes=limits.max_file_bytes,
            max_manifest_bytes=limits.max_manifest_bytes,
        ) as writer,
    ):
        writer.add_bytes("versions/v1/index.html", HTML)
        writer.add_bytes("versions/v1/source.md", SOURCE)
        writer.add_manifest(Manifest.model_validate(body))
    assert len(validate_archive(path, limits).comments) == 160


def test_metadata_accounting_counts_real_utf8_json_bytes():
    from src.artifacts.transfer_export import _Budget

    budget = _Budget(1 << 30)
    budget.add({"body": "\U0001f600" * 900})
    assert budget.used >= 3600


def test_a_sweep_leaves_an_old_export_whose_lock_is_held(tmp_path, monkeypatch):
    import tempfile

    from src.artifacts.transfer_export import sweep_stale_exports

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    held, free = tmp_path / "agnes-export-held.zip", tmp_path / "agnes-export-free.zip"
    for path in (held, free):
        path.write_bytes(b"x")
        os.utime(path, (1, 1))
    fd = os.open(held, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert sweep_stale_exports() == 1
        assert held.exists() and not free.exists()
    finally:
        os.close(fd)
    assert sweep_stale_exports() == 1 and not held.exists()


def _with_zip64_end(path, *, zero_ordinary: bool, extension: int = 0):
    data = path.read_bytes()
    pos = data.rfind(b"PK\x05\x06")
    entries, cd_size, cd_offset = struct.unpack("<HLL", data[pos + 10 : pos + 20])
    directory = data[cd_offset : cd_offset + cd_size]
    record_offset = cd_offset + cd_size
    record = struct.pack("<IQHHIIQQQQ", 0x06064B50, 44 + extension, 45, 45, 0, 0, entries, entries, cd_size, cd_offset)
    record += b"\x00" * extension
    locator = struct.pack("<IIQI", 0x07064B50, 0, record_offset, 1)
    if zero_ordinary:
        end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 0, 0, 0, 0, 0)
    else:
        end = data[pos : pos + 22]
    path.write_bytes(data[:cd_offset] + directory + record + locator + end)
    return path


def test_zip64_end_records_with_zeroed_ordinary_fields_cannot_hide_a_long_directory(tmp_path, monkeypatch):
    path = _with_zip64_end(_craft(tmp_path, extra=[(_info(f"f{i}.txt"), b"x") for i in range(58)]), zero_ordinary=True)

    def parsed(*args, **kwargs):
        raise AssertionError("the central directory was parsed")

    monkeypatch.setattr("src.artifacts.transfer.zipfile.ZipFile", parsed)
    limits = TransferLimits(max_transfer_bytes=8 << 20, max_file_bytes=1 << 20, max_entries=50)
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, limits)
    assert caught.value.reason == "too_many_entries"


def test_optional_zip64_end_records_beside_correct_ordinary_fields_are_accepted(tmp_path):
    path = _with_zip64_end(_craft(tmp_path), zero_ordinary=False)
    assert validate_archive(path, LIMITS).counts()["versions"] == 1


def test_the_export_temp_file_is_locked_through_its_own_descriptor_and_cleaned_on_failure(tmp_path, monkeypatch):
    import tempfile

    from src.artifacts import transfer_export

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    path, handle = transfer_export.create_locked_temp()
    other = os.open(path, os.O_RDONLY)
    try:
        with pytest.raises(OSError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(other)
    transfer_export.remove_export(path, handle)
    assert handle.closed and not os.path.exists(path)


@pytest.mark.parametrize("failing", ["flock", "fdopen"])
def test_a_failure_while_locking_a_new_export_file_leaks_nothing(tmp_path, monkeypatch, failing):
    import tempfile

    from src.artifacts import transfer_export

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    opened: list[int] = []
    real_mkstemp = tempfile.mkstemp

    def tracking(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        opened.append(fd)
        return fd, path

    def boom(*args, **kwargs):
        raise OSError("injected")

    monkeypatch.setattr(transfer_export.tempfile, "mkstemp", tracking)
    monkeypatch.setattr(transfer_export.fcntl if failing == "flock" else transfer_export.os, failing, boom)
    with pytest.raises(OSError):
        transfer_export.create_locked_temp()
    monkeypatch.undo()
    with pytest.raises(OSError):
        os.fstat(opened[0])
    assert list(tmp_path.iterdir()) == []


def test_a_zip64_record_with_extensible_data_is_refused_before_parsing(tmp_path, monkeypatch):
    path = _with_zip64_end(
        _craft(tmp_path, extra=[(_info(f"f{i}.txt"), b"x") for i in range(57)]), zero_ordinary=True, extension=52
    )

    def parsed(*args, **kwargs):
        raise AssertionError("the central directory was parsed")

    monkeypatch.setattr("src.artifacts.transfer.zipfile.ZipFile", parsed)
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, LIMITS)
    assert caught.value.reason == "bad_directory"


def test_the_zip64_output_of_our_own_writer_is_accepted(tmp_path, monkeypatch):
    monkeypatch.setattr(zipfile, "ZIP_FILECOUNT_LIMIT", 1)
    path = _craft(tmp_path)
    assert b"PK\x06\x07" in path.read_bytes()
    assert validate_archive(path, LIMITS).counts()["versions"] == 1
