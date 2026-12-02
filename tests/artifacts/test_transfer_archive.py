from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import struct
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
    EditedProjection,
    ExportTooLarge,
    FileRef,
    Manifest,
    PageEntry,
    RevisionEntry,
    RevisionFiles,
    SourceInfo,
    TransferLimits,
    UnsupportedSchema,
    validate_archive,
)
from src.artifacts.transfer_export import clean_name
from src.artifacts.transfer_projection import NameAllocator, safe_stem

H = ".agnes/history/home/v000001/index.html"
S = ".agnes/history/home/v000001/source.md"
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
        ),
        pages=[
            PageEntry(
                id="home",
                title="T",
                position=0,
                trashed=False,
                displayed_revision=1,
                latest_revision=1,
                head_mode="latest",
            )
        ],
        revisions=[
            RevisionEntry(
                page_id="home",
                number=1,
                title="T",
                source_type="markdown",
                files=RevisionFiles(
                    html=refs[".agnes/history/home/v000001/index.html"],
                    source=refs[".agnes/history/home/v000001/source.md"],
                ),
            )
        ],
    )
    return json.loads(manifest.dump_json())


def _craft(tmp_path, *, files=None, manifest=None, extra=(), omit=(), compression=zipfile.ZIP_DEFLATED):
    files = {
        ".agnes/history/home/v000001/index.html": HTML,
        ".agnes/history/home/v000001/source.md": SOURCE,
        **(files or {}),
    }
    body = manifest if manifest is not None else _manifest_dict(files)
    path = tmp_path / "x.zip"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(path, "w", compression) as zf:
            zf.writestr(".agnes/manifest.json", json.dumps(body))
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
        files = {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
        body = _manifest_dict(files)
        for key, value in changes.items():
            body[key] = value
        return _craft(tmp_path, manifest=body)

    return mutate


def _bad_sha(tmp_path):
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
    body["revisions"][0]["files"]["html"]["sha256"] = "0" * 64
    return _craft(tmp_path, manifest=body)


def _nul_comment(tmp_path):
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
    body["comments"] = [
        {
            "id": "c1",
            "target": {"page_id": "home", "revision": 1},
            "body": "a\x00b",
            "origin": "comment",
            "status": "open",
            "replies": [],
        }
    ]
    return _craft(tmp_path, manifest=body)


def _bad_utf8(tmp_path):
    return _craft(tmp_path, files={".agnes/history/home/v000001/source.md": b"\xff\xfe broken"})


def _oversized_manifest(tmp_path):
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
    body["artifact"]["title"] = "x" * (LIMITS.max_manifest_bytes + 10)
    return _craft(tmp_path, manifest=body)


def _bomb(tmp_path):
    return _craft(tmp_path, files={".agnes/history/home/v000001/index.html": b"\x00" * (LIMITS.max_file_bytes + 4096)})


def _unknown_key(tmp_path):
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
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
    "duplicate_name": (
        lambda p: _craft(p, extra=[(_info(".agnes/history/home/v000001/index.html"), b"other")]),
        "duplicate",
    ),
    "case_collision": (lambda p: _craft(p, extra=[(_info(H.upper()), b"x")]), "duplicate"),
    "undeclared_file": (lambda p: _craft(p, extra=[(_info(".agnes/extra.txt"), b"x")]), "undeclared_file"),
    "missing_file": (lambda p: _craft(p, omit=(".agnes/history/home/v000001/source.md",)), "missing_file"),
    "bad_checksum": (_bad_sha, "checksum_mismatch"),
    "oversized_manifest": (_oversized_manifest, "manifest_too_large"),
    "zip_bomb": (_bomb, "file_too_large"),
    "encrypted": (_encrypted, "encrypted"),
    "bzip2": (lambda p: _craft(p, extra=[(_info("b.bin", compress=zipfile.ZIP_BZIP2), b"x")]), "compression"),
    "other_schema": (_with(schema=4), "unsupported_schema"),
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
        html = writer.add_bytes(".agnes/history/home/v000001/index.html", HTML)
        source = writer.add_bytes(".agnes/history/home/v000001/source.md", SOURCE)
        body = _manifest_dict(
            {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
        )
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
        writer.add_bytes(".agnes/history/home/v000001/index.html", b"x" * 11)


def _forged_size(tmp_path):
    one = b"x"
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": one, ".agnes/history/home/v000001/source.md": SOURCE}
    )
    path = tmp_path / "x.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(".agnes/manifest.json", json.dumps(body))
        zf.writestr(".agnes/history/home/v000001/index.html", b"x" * (4 << 20))
        zf.writestr(".agnes/history/home/v000001/source.md", SOURCE)
    data = bytearray(path.read_bytes())
    pos = data.find(b"PK\x01\x02")
    while pos != -1:
        name_len = int.from_bytes(data[pos + 28 : pos + 30], "little")
        if bytes(data[pos + 46 : pos + 46 + name_len]) == b".agnes/history/home/v000001/index.html":
            data[pos + 16 : pos + 20] = zlib.crc32(one).to_bytes(4, "little")
            data[pos + 24 : pos + 28] = (1).to_bytes(4, "little")
        pos = data.find(b"PK\x01\x02", pos + 4)
    path.write_bytes(bytes(data))
    return path


def _craft_raw(tmp_path, text: str):
    path = tmp_path / "raw.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(".agnes/manifest.json", text.encode("utf-8", "surrogatepass"))
        zf.writestr(".agnes/history/home/v000001/index.html", HTML)
        zf.writestr(".agnes/history/home/v000001/source.md", SOURCE)
    return path


def _base_text() -> str:
    return json.dumps(
        _manifest_dict(
            {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
        )
    )


def _mutated(change):
    def build(tmp_path):
        body = _manifest_dict(
            {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
        )
        change(body)
        return _craft(tmp_path, manifest=body)

    return build


COMMENT = {
    "id": "c1",
    "target": {"page_id": "home", "revision": 1},
    "body": "b",
    "origin": "comment",
    "status": "open",
    "replies": [],
}
DECISION = {"id": "d1", "title": "t", "outcome": "accepted", "decided_at": "2026-01-01T00:00:00Z"}
REF = {"sha256": "0" * 64, "size": 0}


def _page(page_id="pg1", displayed=None):
    return {
        "id": page_id,
        "title": "t",
        "position": 0,
        "trashed": False,
        "displayed_revision": displayed,
    }


def _revision(page_id="pg1", number=1):
    base = f".agnes/history/{page_id}/v{number:06d}"
    return {
        "page_id": page_id,
        "number": number,
        "title": "t",
        "source_type": "markdown",
        "files": {"html": {"path": f"{base}/index.html", **REF}, "source": {"path": f"{base}/source.md", **REF}},
    }


def _set(path, key, value):
    def change(body):
        node = body
        for part in path:
            node = node[part]
        node[key] = value

    return _mutated(change)


def _append_version(body):
    body["revisions"].append(dict(body["revisions"][0]))


def _two_pages(body):
    body["pages"] += [_page(), _page()]


def _two_page_versions(body):
    body["pages"].append(_page())
    body["revisions"] += [_revision(number=1), _revision(number=1)]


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
    body["revisions"][0]["files"]["source"]["path"] = ".agnes/history/home/v000001/source.bin"


def _no_home(body):
    body["pages"][0]["id"] = "other"
    body["revisions"][0]["page_id"] = "other"


def _trashed_home(body):
    body["pages"][0]["trashed"] = True


def _orphan_revision(body):
    body["revisions"].append(_revision(page_id="ghost"))


def _comment_page(body):
    body["comments"] = [{**COMMENT, "target": {"page_id": "ghost", "revision": None}}]


def _projection_not_listed(body):
    body["pages"][0]["projection"] = {"path": "Home.md", **REF}


INCONSISTENT = {
    "duplicate_revision_number": _mutated(_append_version),
    "duplicate_page_id": _mutated(_two_pages),
    "duplicate_page_revision_number": _mutated(_two_page_versions),
    "duplicate_comment_id": _mutated(_two_comments),
    "duplicate_reply_id": _mutated(_two_replies),
    "duplicate_decision_id": _mutated(_two_decisions),
    "no_home_page": _mutated(_no_home),
    "trashed_home_page": _mutated(_trashed_home),
    "revision_of_unlisted_page": _mutated(_orphan_revision),
    "dangling_displayed_revision": _set(["pages", 0], "displayed_revision", 9),
    "dangling_base_revision": _set(["revisions", 0], "base_revision", 7),
    "dangling_comment_revision": _with_comment(target={"page_id": "home", "revision": 9}),
    "comment_on_unlisted_page": _mutated(_comment_page),
    "dangling_addressed_in": _with_comment(status="addressed", addressed_in_revision=9),
    "dangling_decision_revision": _with_decision(target={"page_id": "home", "revision": 9}),
    "dangling_supersedes": _with_decision(supersedes="nope"),
    "dangling_source_thread": _with_decision(source_thread_ids=["nope"]),
    "superseding_cycle": _mutated(_cycle),
    "page_names_an_unlisted_projection": _mutated(_projection_not_listed),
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
    "boolean_schema": (lambda: _base_text().replace('"schema": 3', '"schema": true'), "unsupported_schema"),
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
    path = _craft(tmp_path, files={".agnes/history/home/v000001/source.md": source})
    assert validate_archive(path, LIMITS).revisions[0].files.source.size == len(source)


def test_the_writer_refuses_a_manifest_over_its_budget(tmp_path):
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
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


def test_a_long_supersession_chain_is_accepted():
    from src.artifacts.transfer import check_consistency

    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
    body["decisions"] = [{**DECISION, "id": f"d{i}", "supersedes": f"d{i - 1}" if i else None} for i in range(100_000)]
    manifest = Manifest.model_validate(body)
    check_consistency(manifest)


def test_a_manifest_bigger_than_the_html_limit_fits_under_its_own_budget(tmp_path):
    limits = TransferLimits(max_transfer_bytes=512 << 20, max_file_bytes=30 << 20)
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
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
        writer.add_bytes(".agnes/history/home/v000001/index.html", HTML)
        writer.add_bytes(".agnes/history/home/v000001/source.md", SOURCE)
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


README_BYTES = b"# Reading copy\n"


def _file_ref(path: str, data: bytes) -> dict:
    return {"path": path, "sha256": _sha(data), "size": len(data)}


def _projected(tmp_path, *, files=None, omit=(), extra=(), name="Home.md"):
    body = _manifest_dict({H: HTML, S: SOURCE})
    body["projections"] = [
        {**_file_ref(name, SOURCE), "kind": "page", "page_id": "home"},
        {**_file_ref("README.md", README_BYTES), "kind": "readme"},
    ]
    body["pages"][0]["projection"] = _file_ref(name, SOURCE)
    return _craft(
        tmp_path,
        files={name: SOURCE, "README.md": README_BYTES, **(files or {})},
        manifest=body,
        omit=omit,
        extra=extra,
    )


def test_untouched_reading_files_are_accepted(tmp_path):
    checked = validate_archive(_projected(tmp_path), LIMITS)
    assert [p.path for p in checked.projections] == ["Home.md", "README.md"]
    assert checked.link_rewrite == "none" and checked.scope == "history"


@pytest.mark.parametrize(
    ("build", "paths"),
    [
        (lambda p: _projected(p, files={"Home.md": b"# Edited\n"}), ["Home.md"]),
        (lambda p: _projected(p, omit=("README.md",)), ["README.md"]),
        (lambda p: _projected(p, extra=[(_info("Notes.md"), b"mine")]), ["Notes.md"]),
        (lambda p: _projected(p, extra=[(_info("folder/Notes.md"), b"mine")]), ["folder/Notes.md"]),
    ],
    ids=["changed", "deleted", "added", "added_in_folder"],
)
def test_an_edited_reading_file_is_refused_and_named(tmp_path, build, paths):
    with pytest.raises(EditedProjection) as caught:
        validate_archive(build(tmp_path), LIMITS)
    assert caught.value.code == "edited_projection" and caught.value.status == 422
    assert caught.value.extra["paths"] == paths


def test_corrupted_history_is_archive_invalid_even_when_a_reading_file_was_edited(tmp_path):
    path = _projected(tmp_path, files={"Home.md": b"# Edited\n", S: b"# Ho\n"})
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, LIMITS)
    assert not isinstance(caught.value, EditedProjection)
    assert caught.value.code == "archive_invalid" and caught.value.reason == "checksum_mismatch"


def test_an_undeclared_file_inside_the_machine_part_is_not_an_edit(tmp_path):
    path = _projected(tmp_path, extra=[(_info(".agnes/extra.bin"), b"x")])
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(path, LIMITS)
    assert caught.value.reason == "undeclared_file" and not isinstance(caught.value, EditedProjection)


def test_a_schema_1_archive_is_refused_with_the_re_export_message(tmp_path):
    path = tmp_path / "old.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": "agnes-artifact-export", "schema": 1}))
        zf.writestr("versions/v1/index.html", HTML)
    with pytest.raises(UnsupportedSchema) as caught:
        validate_archive(path, LIMITS)
    assert caught.value.code == "unsupported_schema" and caught.value.status == 422
    assert "re-export" in caught.value.message.lower() and caught.value.hint == "re-export from the source instance"


def test_a_capability_this_reader_does_not_know_is_refused(tmp_path):
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_with(required_capabilities=["tables"])(tmp_path), LIMITS)
    assert caught.value.reason == "unsupported_capability"


def test_reading_file_names_are_safe_unique_and_never_take_the_reserved_ones():
    names = NameAllocator(("Home", "README"))
    titles = ("Plan", "plan", "PLAN", "Q3/Q4 \U0001f680 plan", "CON", "con", "Home", "readme", "", "...", "a:b*c?")
    got = [names.allocate(title, ".md") for title in titles]
    assert got == [
        "Plan.md",
        "plan 2.md",
        "PLAN 3.md",
        "Q3-Q4 \U0001f680 plan.md",
        "_CON.md",
        "_con 2.md",
        "Home 2.md",
        "readme 2.md",
        "Untitled.md",
        "Untitled 2.md",
        "a-b-c-.md",
    ]
    assert len({n.casefold() for n in got}) == len(got)


def test_a_long_or_hostile_title_still_makes_a_portable_name():
    assert len(safe_stem("x" * 500).encode()) <= 120
    assert len(safe_stem("é" * 500).encode()) <= 120
    assert safe_stem("a" + chr(0x202E) + "b\x00c\n d") == "abc d"
    assert safe_stem(".hidden") == "hidden" and safe_stem("a/../b") == "a-..-b"


def test_a_reading_file_cannot_live_in_the_machine_part(tmp_path):
    def inside_history(body):
        body["projections"] = [{"path": ".agnes/history/x.md", "kind": "page", "page_id": "home", **REF}]

    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_mutated(inside_history)(tmp_path), LIMITS)
    assert caught.value.reason == "bad_path"


def test_revision_properties_are_read_through_the_shared_validator(tmp_path):
    def valid(body):
        body["revisions"][0]["properties"] = {"status": "draft", "tags": ["a"]}
        body["required_capabilities"] = ["properties"]

    def reserved(body):
        body["revisions"][0]["properties"] = {"agnes": "x"}

    validate_archive(_mutated(valid)(tmp_path), LIMITS)
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_mutated(reserved)(tmp_path), LIMITS)
    assert caught.value.reason == "manifest_schema"


def _repack(source, target, *, prefix="", directories=(), extra=(), rename=None, edit=None, clear_utf8=False):
    with zipfile.ZipFile(source) as zf:
        members = [(info.filename, zf.read(info)) for info in zf.infolist()]
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for name in directories:
            out.writestr(zipfile.ZipInfo(name), b"")
        for name, data in members:
            if edit and name in edit:
                data = edit[name]
            out.writestr(prefix + (rename or {}).get(name, name), data)
        for name, data in extra:
            out.writestr(name, data)
    if clear_utf8:
        raw = bytearray(target.read_bytes())
        for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            position = raw.find(signature)
            while position != -1:
                flags = int.from_bytes(raw[position + offset : position + offset + 2], "little") & ~0x800
                raw[position + offset : position + offset + 2] = flags.to_bytes(2, "little")
                position = raw.find(signature, position + 4)
        target.write_bytes(bytes(raw))
    return target


def test_an_unedited_vault_zipped_again_with_a_wrapper_folder_and_os_junk_is_accepted(tmp_path):
    source = _projected(tmp_path)
    again = _repack(
        source,
        tmp_path / "again.zip",
        prefix="My vault/",
        directories=("My vault/", "My vault/.agnes/", "My vault/.agnes/history/", "My vault/assets/"),
        extra=(
            ("My vault/.DS_Store", b"junk"),
            ("My vault/Thumbs.db", b"junk"),
            ("My vault/desktop.ini", b"junk"),
            ("__MACOSX/My vault/._Home.md", b"junk"),
        ),
    )
    assert validate_archive(again, LIMITS).projections[0].path == "Home.md"


def test_an_edit_inside_a_re_zipped_vault_is_still_refused(tmp_path):
    source = _projected(tmp_path)
    again = _repack(
        source,
        tmp_path / "again.zip",
        prefix="vault/",
        directories=("vault/",),
        edit={"Home.md": b"# Edited\n"},
    )
    with pytest.raises(EditedProjection) as caught:
        validate_archive(again, LIMITS)
    assert caught.value.extra["paths"] == ["Home.md"]


def test_a_reading_file_name_in_another_unicode_form_is_the_same_file(tmp_path):
    import unicodedata

    nfc = unicodedata.normalize("NFC", "Caf\u00e9.md")
    nfd = unicodedata.normalize("NFD", nfc)
    assert nfc != nfd
    source = _projected(tmp_path, name=nfc)
    again = _repack(source, tmp_path / "again.zip", rename={nfc: nfd})
    assert validate_archive(again, LIMITS).projections[0].path == nfc


def test_a_name_without_the_utf8_flag_is_read_as_utf8_when_it_is_valid_utf8(tmp_path):
    source = _projected(tmp_path, name="Caf\u00e9.md")
    again = _repack(source, tmp_path / "again.zip", clear_utf8=True)
    assert all(not info.flag_bits & 0x800 for info in zipfile.ZipFile(again).infolist())
    assert validate_archive(again, LIMITS).projections[0].path == "Caf\u00e9.md"


def test_a_raw_name_that_python_would_truncate_at_a_nul_is_refused(tmp_path):
    source = _projected(tmp_path)
    again = _repack(source, tmp_path / "again.zip", rename={"Home.md": "Home.mdXevil"})
    raw = again.read_bytes().replace(b"Home.mdXevil", b"Home.md\x00evil")
    again.write_bytes(raw)
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(again, LIMITS)
    assert caught.value.reason == "bad_path"


def test_paths_are_bounded_in_bytes_and_by_component(tmp_path):
    for name in ("\u00e9" * 200 + ".md", "d/" * 3 + "x" * 300):
        source = _projected(tmp_path, extra=[(_info(name), b"x")])
        with pytest.raises(ArchiveInvalid) as caught:
            validate_archive(source, LIMITS)
        assert caught.value.reason == "bad_path"


def test_a_page_id_with_a_trailing_newline_is_not_a_plain_identifier(tmp_path):
    def change(body):
        body["pages"].append(_page("ap_x\n"))

    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_mutated(change)(tmp_path), LIMITS)
    assert caught.value.reason == "inconsistent_manifest"


def test_a_target_the_archive_lists_as_unavailable_is_accepted_in_any_scope(tmp_path):
    def change(body):
        body["scope"] = "current"
        body["comments"] = [{**COMMENT, "target": {"page_id": "home", "revision": 9}}]
        body["decisions"] = [{**DECISION, "target": {"page_id": "home", "revision": 8}}]
        body["omissions"] = [
            "unavailable_reference:comment_version:c1:9",
            "unavailable_reference:decision_version:d1:8",
        ]

    checked = validate_archive(_mutated(change)(tmp_path), LIMITS)
    assert checked.comments[0].target.revision == 9 and checked.decisions[0].target.revision == 8


def test_a_target_listed_for_another_owner_does_not_excuse_a_dangling_one(tmp_path):
    def change(body):
        body["comments"] = [{**COMMENT, "target": {"page_id": "home", "revision": 9}}]
        body["omissions"] = ["unavailable_reference:comment_version:other:9"]

    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_mutated(change)(tmp_path), LIMITS)
    assert caught.value.reason == "inconsistent_manifest"


def test_windows_device_names_are_caught_in_every_unicode_spelling():
    for title in ("COM\u00b9", "LPT\u00b3", "com1", "NUL.txt", "Con"):
        assert safe_stem(title).startswith("_")


def test_many_identical_titles_are_allocated_in_linear_time(monkeypatch):
    import src.artifacts.transfer_projection as projection

    calls = 0
    real = projection._key

    def counting(stem):
        nonlocal calls
        calls += 1
        return real(stem)

    monkeypatch.setattr(projection, "_key", counting)
    names = NameAllocator(("Home",))
    got = [names.allocate("Notes", ".md") for _ in range(600)]
    assert got[0] == "Notes.md" and got[-1] == "Notes 600.md" and len(set(got)) == 600
    assert calls < 600 * 8


def test_manifest_paths_that_collide_after_normalisation_are_refused_before_they_are_looked_up(tmp_path):
    import unicodedata

    nfc = unicodedata.normalize("NFC", "\u00e9.md")
    nfd = unicodedata.normalize("NFD", nfc)
    body = _manifest_dict({H: HTML, S: SOURCE})
    body["projections"] = [
        {**_file_ref(nfc, b"original"), "kind": "page", "page_id": "home"},
        {**_file_ref(nfd, b"changed"), "kind": "page", "page_id": "home"},
    ]
    body["pages"][0]["projection"] = _file_ref(nfc, b"original")
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_craft(tmp_path, files={nfc: b"changed"}, manifest=body), LIMITS)
    assert caught.value.reason == "duplicate"


def test_titles_that_differ_only_beyond_the_name_cut_still_allocate_in_linear_time(monkeypatch):
    import src.artifacts.transfer_projection as projection

    calls = 0
    real = projection._key

    def counting(stem):
        nonlocal calls
        calls += 1
        return real(stem)

    monkeypatch.setattr(projection, "_key", counting)
    names = NameAllocator()
    count = 400
    got = [names.allocate("x" * 117 + chr(0x4E00 + i), ".md") for i in range(count) for _ in range(2)]
    assert len({n.casefold() for n in got}) == len(got)
    assert calls < count * 2 * 12


def _schema2(body):
    body["schema"] = 2
    if "space" in body["artifact"]:
        body["artifact"]["collection"] = body["artifact"].pop("space")
    for link in body.get("links", []):
        link["kind"] = {"space_member": "collection_member", "space_member_of": "collection_member_of"}.get(
            link["kind"], link["kind"]
        )
    return body


def _space_body():
    body = _manifest_dict({H: HTML, S: SOURCE})
    body["artifact"]["space"] = {
        "home_mode": "page",
        "index_layout": "list",
        "navigation_enabled": True,
        "map_initially_open": False,
    }
    body["links"] = [
        {"target_id": "a2", "title": "B", "url": "https://a.example/a2", "kind": "space_member"},
        {"target_id": "a3", "title": "C", "url": "https://a.example/a3", "kind": "space_member_of"},
    ]
    return body


def test_a_schema_2_archive_reads_like_its_schema_3_twin(tmp_path):
    current = validate_archive(_craft(tmp_path, manifest=_space_body()), LIMITS)
    (tmp_path / "old").mkdir()
    legacy = validate_archive(_craft(tmp_path / "old", manifest=_schema2(_space_body())), LIMITS)
    assert legacy.schema_version == 3
    assert legacy.model_dump() == current.model_dump()
    assert legacy.artifact.space is not None
    assert [link.kind for link in legacy.links] == ["space_member", "space_member_of"]


def test_a_schema_2_archive_with_an_edited_reading_file_is_still_refused(tmp_path):
    body = _manifest_dict({H: HTML, S: SOURCE})
    body["projections"] = [
        {**_file_ref("Home.md", SOURCE), "kind": "page", "page_id": "home"},
        {**_file_ref("README.md", README_BYTES), "kind": "readme"},
    ]
    body["pages"][0]["projection"] = _file_ref("Home.md", SOURCE)
    path = _craft(
        tmp_path,
        files={"Home.md": b"# Edited\n", "README.md": README_BYTES},
        manifest=_schema2(body),
    )
    with pytest.raises(EditedProjection):
        validate_archive(path, LIMITS)


@pytest.mark.parametrize("schema", [1, 99])
def test_other_schemas_stay_refused(tmp_path, schema):
    with pytest.raises(ArchiveInvalid) as caught:
        validate_archive(_with(schema=schema)(tmp_path), LIMITS)
    assert caught.value.reason == "unsupported_schema"


@pytest.mark.parametrize("kind", [[], {}])
def test_a_schema_2_link_with_a_malformed_kind_is_an_invalid_archive(tmp_path, kind):
    body = _schema2(_space_body())
    body["links"][0]["kind"] = kind
    with pytest.raises(ArchiveInvalid):
        validate_archive(_craft(tmp_path, manifest=body), LIMITS)


def test_a_default_open_as_stays_out_of_the_archive_so_older_instances_can_import_it(tmp_path):
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
    assert "open_as" not in body["artifact"]
    assert "open_as" not in body["required_capabilities"]
    validate_archive(_craft(tmp_path, manifest=body), LIMITS)


def test_a_full_page_artifact_declares_open_as_and_an_undeclared_one_is_refused(tmp_path):
    body = _manifest_dict(
        {".agnes/history/home/v000001/index.html": HTML, ".agnes/history/home/v000001/source.md": SOURCE}
    )
    body["artifact"]["open_as"] = "full_page"
    body["required_capabilities"] = ["open_as"]
    assert validate_archive(_craft(tmp_path, manifest=body), LIMITS).export_id == "e1"
    body["required_capabilities"] = []
    with pytest.raises(ArchiveInvalid):
        validate_archive(_craft(tmp_path, manifest=body), LIMITS)
