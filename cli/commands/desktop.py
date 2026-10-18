"""``agnes desktop`` — get the Agnes desktop app from this instance."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import NoReturn

import httpx
import typer

desktop_app = typer.Typer(help="Get the Agnes desktop app from this instance.")

_DOWNLOAD_PATH_RE = re.compile(
    r"^/desktop/macos/(?P<sha>[0-9a-f]{64})/(?P<name>Agnes-[0-9]+(?:\.[0-9]+){0,2}-macOS\.zip)\Z"
)


class _DownloadRefused(Exception):
    pass


@desktop_app.command("download")
def download(
    to: Path | None = typer.Option(
        None, "--to", help="File or existing folder to save the zip to (default: the current folder)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Download the macOS app this instance ships, check its SHA-256 and size, and save it.

    The file appears at its destination only after the check passes; a failed
    download leaves any file already there untouched."""
    from cli.client import api_get, error_detail
    from cli.config import get_server_url

    resp = api_get("/api/desktop/macos/latest")
    if resp.status_code != 200:
        _fail(f"Could not get the macOS app from this instance: {error_detail(resp)}")
    release = resp.json()
    if not release.get("available"):
        _fail("This instance has no macOS app to download: its server image was built without one.")
    try:
        destination = _save(release, to)
    except _DownloadRefused as exc:
        _fail(str(exc))
    result = {
        "instance": get_server_url(),
        "version": release["version"],
        "sha256": release["sha256"],
        "size": release["size"],
        "destination": str(destination),
    }
    if as_json:
        typer.echo(json.dumps(result))
        return
    typer.echo(f"Saved Agnes {result['version']} for macOS to {destination}")
    typer.echo(f"SHA-256 {result['sha256']} (verified)")
    typer.echo("Unzip it, move Agnes.app to Applications and open it once.")
    typer.echo("If macOS blocks it, open System Settings > Privacy & Security and choose Open Anyway for the app.")


def _save(release: dict, to: Path | None) -> Path:
    from cli.client import error_detail, stream_download

    path = release.get("download_path")
    match = _DOWNLOAD_PATH_RE.match(path) if isinstance(path, str) else None
    expected_size = release.get("size")
    if not match or match["sha"] != release.get("sha256") or not isinstance(expected_size, int):
        raise _DownloadRefused("The instance described the macOS app in a way this CLI does not accept.")
    destination = _destination(to, match["name"])
    staging = destination.with_name(f".{destination.name}.{os.getpid()}.partial")
    try:
        try:
            stream_download(match.group(0), str(staging))
        except httpx.HTTPStatusError as exc:
            raise _DownloadRefused(f"The download failed: {error_detail(exc.response)}") from exc
        except OSError as exc:
            raise _DownloadRefused(f"Could not write the download next to {destination}: {exc}") from exc
        if staging.stat().st_size != expected_size or _sha256(staging) != match["sha"]:
            raise _DownloadRefused(
                f"The downloaded file does not match the SHA-256 and size the instance published; "
                f"nothing was saved to {destination}."
            )
        os.replace(staging, destination)
    finally:
        staging.unlink(missing_ok=True)
    return destination


def _destination(to: Path | None, filename: str) -> Path:
    target = (to or Path.cwd()).expanduser()
    if target.is_dir():
        target = target / filename
    if not target.parent.is_dir():
        raise _DownloadRefused(f"The folder {target.parent} does not exist.")
    return target


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)
