from __future__ import annotations

import argparse
import ctypes
import hashlib
import http.client
import json
import os
import stat
import sys
import tarfile
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO, TypedDict
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, OpenerDirector, ProxyHandler, Request, build_opener

_LOCK_PATH = Path(__file__).with_name("docling_cpu_bundle.lock.json")
_HOSTS = frozenset({"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"})
_BLOCK_BYTES = 1024 * 1024
_DOWNLOAD_SECONDS = 180
_SOCKET_TIMEOUT = 15
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1
_RENAME_EXCL = 4
_PUBLIC_READ = stat.S_IROTH
_PUBLIC_EXECUTE = stat.S_IXOTH
_SHARED_WRITE = stat.S_IWGRP | stat.S_IWOTH


class _Asset(TypedDict):
    size: int
    sha256: str


class _Archive(_Asset):
    name: str


class _Architecture(TypedDict):
    archive: _Archive
    binary: _Asset


class _BundleLock(TypedDict):
    version: str
    release: str
    model_snapshot: str
    model_notices: str
    architectures: dict[str, _Architecture]
    licenses: dict[str, _Asset]
    models: dict[str, _Asset]


class BundleError(Exception):
    pass


def _assert_release_url(url: str) -> None:
    endpoint = urlsplit(url)
    if (
        endpoint.scheme != "https"
        or endpoint.hostname not in _HOSTS
        or endpoint.port not in (None, 443)
        or endpoint.username is not None
        or endpoint.password is not None
    ):
        raise BundleError("Docling downloads must use the official HTTPS release endpoint")


class _ReleaseRedirects(HTTPRedirectHandler):
    max_redirections = 3
    max_repeats = 1

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _assert_release_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _copy_verified(
    read: Callable[[int], bytes],
    target: BinaryIO | None,
    asset: _Asset,
    name: str,
    deadline: float | None = None,
) -> None:
    digest = hashlib.sha256()
    remaining = asset["size"]
    while True:
        if deadline is not None and monotonic() >= deadline:
            raise BundleError(f"Download timed out for {name}")
        block = read(min(_BLOCK_BYTES, remaining + 1))
        if not block:
            break
        remaining -= len(block)
        if remaining < 0:
            raise BundleError(f"Unexpected size for {name}")
        digest.update(block)
        if target is not None:
            target.write(block)
    if remaining != 0:
        raise BundleError(f"Unexpected size for {name}")
    if digest.hexdigest() != asset["sha256"]:
        raise BundleError(f"SHA-256 mismatch for {name}")


def _download(opener: OpenerDirector, url: str, target: Path, asset: _Asset) -> None:
    _assert_release_url(url)
    request = Request(url, headers={"Accept-Encoding": "identity", "User-Agent": "Agnes Docling bundle"})
    deadline = monotonic() + _DOWNLOAD_SECONDS
    try:
        with opener.open(request, timeout=_SOCKET_TIMEOUT) as response:
            length = response.headers.get("Content-Length")
            if response.status != 200 or (length is not None and length != str(asset["size"])):
                raise BundleError(f"Unexpected HTTP response for {target.name}")
            with target.open("xb") as output:
                _copy_verified(response.read1, output, asset, target.name, deadline)
    except HTTPError as exc:
        raise BundleError(f"Download failed for {target.name} with HTTP {exc.code}") from None
    except (URLError, TimeoutError, http.client.HTTPException):
        raise BundleError(f"Download failed for {target.name}") from None
    target.chmod(0o644)


def _extract_archive(archive_file: Path, output: Path, files: dict[str, _Asset]) -> None:
    with tarfile.open(archive_file, mode="r:gz") as archive:
        for name, asset in files.items():
            member = archive.getmember(name)
            if not member.isfile() or member.size != asset["size"]:
                raise BundleError(f"Unexpected archived member {name}")
            source = archive.extractfile(member)
            if source is None:
                raise BundleError(f"Cannot read archived member {name}")
            target = output / name
            with source, target.open("xb") as destination:
                _copy_verified(source.read, destination, asset, name)
            target.chmod(0o755 if name == "docling-rs" else 0o644)


def _publish_directory(staged: Path, final: Path) -> None:
    if sys.platform not in {"linux", "darwin"}:
        raise BundleError("Preparing an atomic directory requires Linux or macOS")
    library = ctypes.CDLL(None, use_errno=True)
    old_path, new_path = os.fsencode(staged), os.fsencode(final)
    try:
        if sys.platform == "linux":
            rename = library.renameat2
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            result = rename(_AT_FDCWD, old_path, _AT_FDCWD, new_path, _RENAME_NOREPLACE)
        else:
            rename = library.renamex_np
            rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
            result = rename(old_path, new_path, _RENAME_EXCL)
    except AttributeError:
        raise BundleError("This system cannot publish a new directory without replacing an existing one") from None
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(final))


def _bundle_files(lock: _BundleLock, arch: str) -> dict[str, _Asset]:
    return {"docling-rs": lock["architectures"][arch]["binary"], **lock["licenses"], **lock["models"]}


def _verify(bundle: Path, files: dict[str, _Asset]) -> None:
    expected_directories = {parent for file in files for parent in Path(file).parents}
    discovered: set[str] = set()

    def visit(relative: Path) -> None:
        directory = bundle / relative
        permissions = directory.lstat().st_mode
        required = _PUBLIC_READ | _PUBLIC_EXECUTE
        if not stat.S_ISDIR(permissions) or permissions & _SHARED_WRITE or permissions & required != required:
            raise BundleError(f"Unexpected directory type or permissions at {relative}")
        for entry in directory.iterdir():
            location = relative / entry.name
            if location in expected_directories:
                visit(location)
                continue
            name = location.as_posix()
            if name not in files:
                raise BundleError(f"Unexpected bundle entry {name}")
            if not stat.S_ISREG(entry.lstat().st_mode):
                raise BundleError(f"Expected an ordinary file at {name}")
            descriptor = os.open(entry, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(descriptor, "rb") as handle:
                mode = os.fstat(handle.fileno()).st_mode
                required = _PUBLIC_READ | (_PUBLIC_EXECUTE if name == "docling-rs" else 0)
                if not stat.S_ISREG(mode) or mode & _SHARED_WRITE or mode & required != required:
                    raise BundleError(f"Unexpected file type or permissions for {name}")
                _copy_verified(handle.read, None, files[name], name)
            discovered.add(name)

    visit(Path("."))
    missing = files.keys() - discovered
    if missing:
        raise BundleError(f"Missing bundle files: {', '.join(sorted(missing))}")


def _prepare(lock: _BundleLock, arch: str, output: Path) -> None:
    if os.path.lexists(output):
        raise BundleError(f"Output already exists: {output}")
    architecture = lock["architectures"][arch]
    opener = build_opener(ProxyHandler({}), _ReleaseRedirects())
    with TemporaryDirectory(prefix=".docling-build-", dir=output.parent) as scratch:
        stage = Path(scratch)
        bundle = stage / "bundle"
        for relative in (".", "models", "models/tableformer"):
            directory = bundle / relative
            directory.mkdir()
            directory.chmod(0o755)
        archive = architecture["archive"]
        archive_file = stage / archive["name"]
        _download(opener, f"{lock['release']}/{archive['name']}", archive_file, archive)
        _extract_archive(archive_file, bundle, {"docling-rs": architecture["binary"], **lock["licenses"]})
        for name, asset in lock["models"].items():
            target = bundle / name
            _download(opener, f"{lock['model_snapshot']}/{target.name}", target, asset)
        _verify(bundle, _bundle_files(lock, arch))
        _publish_directory(bundle, output)


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare or verify the locked Linux Docling CPU bundle")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="Fetch and verify the official assets, then publish a new directory")
    prepare.add_argument("--arch", choices=("amd64", "arm64"), required=True)
    prepare.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("verify", help="Verify an existing bundle offline")
    verify.add_argument("--arch", choices=("amd64", "arm64"), required=True)
    verify.add_argument("--bundle", type=Path, required=True)
    args = parser.parse_args()
    try:
        lock: _BundleLock = json.loads(_LOCK_PATH.read_text(encoding="utf-8"))
        output = (args.output if args.command == "prepare" else args.bundle).absolute()
        if args.command == "prepare":
            _prepare(lock, args.arch, output)
        else:
            _verify(output, _bundle_files(lock, args.arch))
    except (BundleError, OSError, tarfile.TarError, ValueError, KeyError) as exc:
        print(f"Docling bundle unavailable: {exc}", file=sys.stderr)
        return 1
    print(f"Verified Docling {lock['version']} Linux {args.arch} CPU bundle at {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
