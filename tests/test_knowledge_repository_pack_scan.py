from __future__ import annotations

import hashlib
import os
import subprocess
import zlib
from pathlib import Path

import pytest

from src.knowledge_repository.pack_scan import PackRefused, check_pack
from src.knowledge_repository.paths import is_local_only

MB = 1024 * 1024


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _object_header(kind: int, size: int) -> bytes:
    first = (kind << 4) | (size & 0x0F)
    size >>= 4
    out = bytearray()
    while size:
        out.append(first | 0x80)
        first = size & 0x7F
        size >>= 7
    out.append(first)
    return bytes(out)


def _pack(objects: list[bytes]) -> bytes:
    body = b"PACK" + (2).to_bytes(4, "big") + len(objects).to_bytes(4, "big") + b"".join(objects)
    return body + hashlib.sha1(body).digest()


def _delta_claiming(result_size: int) -> bytes:
    delta = _varint(64) + _varint(result_size) + b"\x90\x40"
    return _object_header(7, len(delta)) + b"\x11" * 20 + zlib.compress(delta)


def _real_pack(tmp_path: Path) -> bytes:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }

    def run(*args: str, data: bytes | None = None) -> bytes:
        return subprocess.run(
            ["git", "-C", str(tmp_path), *args], input=data, capture_output=True, check=True, env=env
        ).stdout

    run("init", "-q")
    for n in range(3):
        (tmp_path / "note.md").write_text("line\n" * (200 + n))
        run("add", "-A")
        run("commit", "-q", "-m", str(n))
    return run("pack-objects", "--stdout", "-q", "--revs", data=b"HEAD\n")


def test_a_real_pack_with_deltas_passes(tmp_path):
    check_pack(_real_pack(tmp_path), max_object_bytes=MB, max_inflated_bytes=10 * MB)


def test_a_tree_larger_than_the_blob_limit_passes():
    tree = b"\0" * (2 * MB)
    check_pack(_pack([_object_header(2, len(tree)) + zlib.compress(tree)]), max_object_bytes=MB, max_inflated_bytes=10 * MB)


@pytest.mark.parametrize(
    "pack,code",
    [
        (_pack([_delta_claiming(400 * MB)]), "too_large"),
        (_pack([_object_header(3, 25 * MB) + zlib.compress(b"\0" * (25 * MB))]), "too_large"),
        (_pack([_object_header(3, 30 * MB) + zlib.compress(b"x")]), "too_large"),
        (_pack([_object_header(3, 2) + zlib.compress(b"far more than two bytes")]), "malformed"),
        (_pack([_object_header(3, 5) + b"not zlib"]), "malformed"),
        (b"JUNK" + b"\x00" * 20, "malformed"),
    ],
)
def test_a_pack_that_would_expand_past_the_limit_is_refused_before_git_reads_it(pack, code):
    with pytest.raises(PackRefused) as refused:
        check_pack(pack, max_object_bytes=20 * MB, max_inflated_bytes=100 * MB)
    assert refused.value.code == code


@pytest.mark.parametrize(
    "path,entries,expected",
    [
        (".claude", [], True),
        (".cl‌aude/settings.json", [], True),
        (".claude./settings.json", [], True),
        (".\uff43\uff4c\uff41\uff55\uff44\uff45/settings.json", [], True),
        ("Knowledge-Base/Personal/x.md", ["knowledge-base/personal/"], True),
        ("café/x.md", ["café/"], True),
        (".scout-state/schedule.yaml", [], False),
        (".scout-state/schedule.yaml", [".scout-state/schedule.yaml"], True),
        (".env.local", [], True),
        ("knowledge-base/personal/vet.md", [], False),
        ("notes/.claude/x", [], False),
    ],
)
def test_local_only_matching(path, entries, expected):
    assert is_local_only(path, entries) is expected
