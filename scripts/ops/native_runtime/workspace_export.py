from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import tarfile
from pathlib import Path

MAX_BYTES = 100 * 1024 * 1024
MAX_FILES = 10000
MAX_ENTRIES = 20000
MANAGED_ROOTS = frozenset(
    {
        ".claude",
        "CLAUDE.md",
        "CLAUDE.local.md",
        "snapshots",
        "scripts",
        "scaffolds",
        "uploads",
        ".agnes",
    }
)


class ExportRefused(RuntimeError):
    pass


def digest(stream, limit=128 * 1024 * 1024):
    result = hashlib.sha256()
    total = 0
    while block := stream.read(1024 * 1024):
        total += len(block)
        if total > limit:
            raise ExportRefused("Content exceeds its verified size")
        result.update(block)
    return result.hexdigest()


def scan(root_fd, archive=None):
    entries = {}
    total = 0
    files = 0

    def visit(directory_fd, prefix):
        nonlocal total, files
        for name in sorted(os.listdir(directory_fd)):
            if name in {"", ".", ".."} or "\\" in name or "\x00" in name:
                raise ExportRefused("Unsupported workspace path")
            relative = prefix + name
            observed = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            metadata = {
                "mode": stat.S_IMODE(observed.st_mode) & 0o777,
                "mtime": int(observed.st_mtime),
            }
            if len(entries) >= MAX_ENTRIES:
                raise ExportRefused("Workspace exceeds the entry limit")
            info = tarfile.TarInfo(relative)
            info.mode = metadata["mode"]
            info.mtime = metadata["mtime"]
            if stat.S_ISLNK(observed.st_mode):
                if relative.split("/")[0] not in MANAGED_ROOTS:
                    raise ExportRefused("User workspace contains a symbolic link")
                target = os.readlink(name, dir_fd=directory_fd)
                metadata.update(type="symlink", target=target)
                info.type = tarfile.SYMTYPE
                info.linkname = target
                if archive:
                    archive.addfile(info)
            elif stat.S_ISDIR(observed.st_mode):
                metadata.update(type="directory")
                info.type = tarfile.DIRTYPE
                if archive:
                    archive.addfile(info)
                entries[relative] = metadata
                child = os.open(
                    name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=directory_fd,
                )
                try:
                    actual = os.fstat(child)
                    if (actual.st_dev, actual.st_ino) != (
                        observed.st_dev,
                        observed.st_ino,
                    ):
                        raise ExportRefused("Workspace directory changed during export")
                    visit(child, relative + "/")
                finally:
                    os.close(child)
            elif stat.S_ISREG(observed.st_mode):
                if observed.st_nlink != 1:
                    raise ExportRefused("Workspace contains a hard link")
                total += observed.st_size
                files += 1
                if total > MAX_BYTES or files > MAX_FILES:
                    raise ExportRefused("Workspace exceeds the import budget")
                fd = os.open(
                    name,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=directory_fd,
                )
                with os.fdopen(fd, "rb") as stream:
                    actual = os.fstat(stream.fileno())
                    if not stat.S_ISREG(actual.st_mode) or actual != observed:
                        raise ExportRefused("Workspace file changed during export")
                    metadata.update(
                        type="file",
                        size=actual.st_size,
                        sha256=digest(stream, actual.st_size),
                    )
                    if archive:
                        stream.seek(0)
                        info.size = actual.st_size
                        archive.addfile(info, stream)
                    after = os.fstat(stream.fileno())
                    if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (
                        actual.st_size,
                        actual.st_mtime_ns,
                        actual.st_ctime_ns,
                    ):
                        raise ExportRefused("Workspace file changed during export")
            else:
                raise ExportRefused("Workspace contains an unsupported file type")
            entries[relative] = metadata

    visit(root_fd, "")
    return entries


def verify_archive(path, expected):
    actual = {}
    with tarfile.open(path, "r:") as source:
        for item in source:
            metadata = {"mode": item.mode, "mtime": int(item.mtime)}
            if item.name in actual:
                raise ExportRefused("Duplicate archive path")
            if item.isdir():
                metadata.update(type="directory")
            elif item.issym():
                metadata.update(type="symlink", target=item.linkname)
            elif item.isfile():
                with source.extractfile(item) as stream:
                    metadata.update(type="file", size=item.size, sha256=digest(stream, item.size))
            else:
                raise ExportRefused("Unexpected archive entry")
            actual[item.name] = metadata
    if actual != expected:
        raise ExportRefused("Archive does not match source manifest")


def export_workspace(workspace, destination, *, source_quiesced=False):
    if not source_quiesced:
        raise ExportRefused("Source writers must be stopped before export")
    workspace = Path(workspace)
    destination = Path(destination)
    if workspace.is_symlink() or not workspace.is_dir():
        raise ExportRefused("Source must be a real workspace directory")
    if destination.resolve().is_relative_to(workspace.resolve()):
        raise ExportRefused("Export destination must be outside the workspace")
    destination.mkdir(mode=0o700)
    root_fd = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    partial = destination / "workspace.partial"
    try:
        before = scan(root_fd)
        with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
            with tarfile.open(fileobj=output, mode="w", format=tarfile.PAX_FORMAT) as archive:
                captured = scan(root_fd, archive)
            output.flush()
            os.fsync(output.fileno())
        if before != captured or before != scan(root_fd):
            raise ExportRefused("Workspace changed during export")
        if partial.stat().st_size > 128 * 1024 * 1024:
            raise ExportRefused("Archive exceeds the input budget")
        verify_archive(partial, before)
        with partial.open("rb") as stream:
            checksum = digest(stream)
        result = {
            "format": 1,
            "source_quiesced": True,
            "archive_sha256": checksum,
            "entries": before,
        }
        with os.fdopen(
            os.open(
                destination / "manifest.json",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            ),
            "w",
        ) as output:
            json.dump(result, output, sort_keys=True)
            output.flush()
            os.fsync(output.fileno())
        partial.rename(destination / "workspace.tar")
        return result
    finally:
        os.close(root_fd)
        partial.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(
        description="Export a quiesced workspace with complete path and checksum verification"
    )
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-quiesced", action="store_true")
    args = parser.parse_args()
    try:
        result = export_workspace(args.workspace, args.output_dir, source_quiesced=args.source_quiesced)
        print(
            json.dumps(
                {
                    "exported": True,
                    "entries": len(result["entries"]),
                    "archive_sha256": result["archive_sha256"],
                }
            )
        )
        return 0
    except (OSError, ValueError, tarfile.TarError, ExportRefused) as exc:
        print(json.dumps({"exported": False, "error_type": type(exc).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
