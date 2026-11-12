from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

import httpx
import typer

desktop_app = typer.Typer(help="Get the Agnes desktop app from this instance.")

_DOWNLOAD_PATH_RE = re.compile(
    r"^/desktop/macos/(?P<sha>[0-9a-f]{64})/"
    r"(?P<name>Agnes-[0-9]+(?:\.[0-9]+){0,2}-macOS(?:-(?:arm64|x86_64|lite))?\.zip)\Z"
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
_ARCHITECTURES = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x86_64", "amd64": "x86_64"}


class _DownloadRefused(Exception):
    pass


@desktop_app.command("download")
def download(
    to: Path | None = typer.Option(
        None, "--to", help="File or existing folder to save the zip to (default: the current folder)."
    ),
    lite: bool = typer.Option(
        False,
        "--lite",
        help="Download the light app, which has no CLI of its own and uses the one you already installed.",
    ),
    arch: str | None = typer.Option(
        None,
        "--arch",
        help="Chip to download for: arm64 (Apple Silicon) or x86_64 (Intel). Default: this computer.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Download the macOS app this instance ships, check its SHA-256 and size, and save it.

    By default the app that carries its own CLI for this computer's chip;
    `--lite` picks the small app that uses the CLI you already have. The file
    appears at its destination only after the check passes; a failed download
    leaves any file already there untouched."""
    from cli.client import api_get, error_detail
    from cli.config import get_server_url

    architecture = _ARCHITECTURES.get(arch.lower()) if arch is not None else _host_architecture()
    if arch is not None and architecture is None:
        _fail(f"--arch must be arm64 or x86_64, not {arch}.")
    resp = api_get("/api/desktop/macos/latest")
    if resp.status_code != 200:
        _fail(f"Could not get the macOS app from this instance: {error_detail(resp)}")
    release = resp.json()
    if not release.get("available"):
        _fail("This instance has no macOS app to download: its server image was built without one.")
    try:
        chosen, variant = _select_variant(release, lite, architecture)
        if lite and variant is None:
            typer.echo(
                "This instance predates the light app, so --lite cannot be honored: "
                "downloading the app it publishes instead.",
                err=True,
            )
        destination = _save(chosen, to)
    except _DownloadRefused as exc:
        _fail(str(exc))
    result = {
        "instance": get_server_url(),
        "version": release["version"],
        "variant": variant,
        "sha256": chosen["sha256"],
        "size": chosen["size"],
        "destination": str(destination),
    }
    if as_json:
        typer.echo(json.dumps(result))
        return
    typer.echo(f"Saved Agnes {result['version']} for macOS to {destination}")
    typer.echo(f"SHA-256 {result['sha256']} (verified)")
    typer.echo("Unzip it, move Agnes.app to Applications and open it once.")
    typer.echo("If macOS blocks it, open System Settings > Privacy & Security and choose Open Anyway for the app.")


def _proc_translated() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        completed = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "sysctl.proc_translated"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0 and completed.stdout.strip() == "1"


def _host_architecture() -> str | None:
    machine = _ARCHITECTURES.get(platform.machine().lower())
    if machine == "x86_64" and _proc_translated():
        return "arm64"
    return machine


def _select_variant(release: dict, lite: bool, architecture: str | None) -> tuple[dict, str | None]:
    if "variants" not in release:
        return release, None
    variants = release["variants"]
    if not isinstance(variants, list) or not all(_valid_variant(entry) for entry in variants):
        raise _DownloadRefused("The instance described the macOS app in a way this CLI does not accept.")
    wanted = "lite" if lite else architecture
    if wanted is None:
        raise _DownloadRefused("Could not tell which chip this computer has; pass --arch arm64 or --arch x86_64.")
    for entry in variants:
        if entry["id"] == wanted:
            return entry, wanted
    raise _DownloadRefused(f"This instance does not publish the {wanted} macOS app.")


def _valid_variant(entry: object) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and isinstance(entry.get("download_path"), str)
        and isinstance(entry.get("sha256"), str)
        and bool(_SHA256_RE.match(entry["sha256"]))
        and isinstance(entry.get("size"), int)
        and not isinstance(entry["size"], bool)
    )


def _save(chosen: dict, to: Path | None) -> Path:
    from cli.client import error_detail, stream_download

    path = chosen.get("download_path")
    match = _DOWNLOAD_PATH_RE.match(path) if isinstance(path, str) else None
    expected_size = chosen.get("size")
    if not match or match["sha"] != chosen.get("sha256") or not isinstance(expected_size, int):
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
