from __future__ import annotations

import hashlib
import json
import stat
import warnings
import zipfile
from datetime import UTC, datetime

import pytest

from src.artifacts.errors import TooLarge
from src.artifacts.transfer import (
    ArchiveInvalid,
    ArchiveWriter,
    ArtifactEntry,
    FileRef,
    Manifest,
    SourceInfo,
    TransferLimits,
    VersionEntry,
    VersionFiles,
    validate_archive,
)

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
