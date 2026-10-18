"""Download of the prebuilt macOS app baked into this server's image."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth.dependencies import require_person_credential
from app.switches import switch_value

logger = logging.getLogger(__name__)

NO_STORE = {"Cache-Control": "private, no-store"}


class _NoStoreRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def no_store_handler(request: Request) -> Response:
            try:
                response = await handler(request)
            except StarletteHTTPException as exc:
                exc.headers = {**(exc.headers or {}), **NO_STORE}
                raise
            response.headers.update(NO_STORE)
            return response

        return no_store_handler


router = APIRouter(tags=["desktop"], route_class=_NoStoreRoute)
ZIP_NAME = "Agnes-macOS.zip"
METADATA_NAME = "Agnes-macOS.json"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
_VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){0,2}\Z")
_BUILD_ID_RE = re.compile(r"^[0-9]{4}\.[0-9]{2}\.[0-9]+\Z")
_SOURCE_SHA_RE = re.compile(r"^[0-9a-f]{40}\Z")
_ARCHITECTURES = frozenset({"arm64", "x86_64"})


class MacosAppRelease(BaseModel):
    """The macOS app this server can hand out, or why it cannot."""

    available: bool
    reason: Literal["not_bundled", "invalid_metadata"] | None = Field(
        default=None, description="Why no app is available: this image carries none, or its metadata is unusable."
    )
    version: str | None = None
    build_id: str | None = None
    source_sha: str | None = None
    sha256: str | None = None
    size: int | None = Field(default=None, description="Size of the zip in bytes.")
    architectures: list[str] = Field(default_factory=list)
    min_macos: str | None = None
    filename: str | None = None
    download_path: str | None = Field(
        default=None, description="Same-origin path of this exact build; it answers 404 once the server runs another."
    )


def _dist_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "desktop-dist"


def download_enabled() -> bool:
    return bool(switch_value("desktop_app_download"))


def _unavailable(reason: Literal["not_bundled", "invalid_metadata"]) -> MacosAppRelease:
    return MacosAppRelease(available=False, reason=reason)


def macos_app_release() -> MacosAppRelease:
    directory = _dist_dir()
    zip_path = directory / ZIP_NAME
    metadata_path = directory / METADATA_NAME
    if not zip_path.is_file() or not metadata_path.is_file():
        return _unavailable("not_bundled")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("desktop_app_metadata_unreadable path=%s", metadata_path)
        return _unavailable("invalid_metadata")
    if not _valid_metadata(metadata) or zip_path.stat().st_size != metadata["size"]:
        logger.warning("desktop_app_metadata_invalid path=%s", metadata_path)
        return _unavailable("invalid_metadata")
    version = metadata["version"]
    sha256 = metadata["sha256"]
    filename = f"Agnes-{version}-macOS.zip"
    return MacosAppRelease(
        available=True,
        version=version,
        build_id=metadata["build_id"],
        source_sha=metadata["source_sha"],
        sha256=sha256,
        size=metadata["size"],
        architectures=sorted(metadata["architectures"]),
        min_macos=metadata["min_macos"],
        filename=filename,
        download_path=f"/desktop/macos/{sha256}/{filename}",
    )


def _valid_metadata(metadata: object) -> bool:
    if not isinstance(metadata, dict):
        return False
    architectures = metadata.get("architectures")
    size = metadata.get("size")
    return (
        _matches(_VERSION_RE, metadata.get("version"))
        and _matches(_BUILD_ID_RE, metadata.get("build_id"))
        and _matches(_SOURCE_SHA_RE, metadata.get("source_sha"))
        and _matches(_SHA256_RE, metadata.get("sha256"))
        and _matches(_VERSION_RE, metadata.get("min_macos"))
        and isinstance(size, int)
        and not isinstance(size, bool)
        and size > 0
        and isinstance(architectures, list)
        and bool(architectures)
        and all(isinstance(a, str) and a in _ARCHITECTURES for a in architectures)
    )


def _matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and bool(pattern.match(value))


def _require_enabled() -> None:
    if not download_enabled():
        raise HTTPException(status_code=404, detail="desktop_app_download_disabled")


@router.get("/api/desktop/macos/latest", response_model=MacosAppRelease)
def macos_latest(_user: dict = Depends(require_person_credential)) -> MacosAppRelease:
    """Describe the macOS app this server ships: version, size, architectures,
    minimum macOS, SHA-256 and the digest-qualified download path.

    404 `desktop_app_download_disabled` while the `desktop_app_download` switch
    is off; `available: false` with a reason when this image carries no app."""
    _require_enabled()
    return macos_app_release()


@router.get("/desktop/macos/{sha256}/{filename}", response_class=FileResponse)
def macos_download(sha256: str, filename: str, _user: dict = Depends(require_person_credential)) -> FileResponse:
    """Download the macOS app zip named by `/api/desktop/macos/latest`.

    Only the digest and file name of the build this server carries are served;
    any other digest answers 404 `desktop_app_build_not_found`, never a
    different build."""
    _require_enabled()
    release = macos_app_release()
    if not release.available:
        raise HTTPException(status_code=404, detail="desktop_app_unavailable")
    if sha256 != release.sha256 or filename != release.filename:
        raise HTTPException(status_code=404, detail="desktop_app_build_not_found")
    return FileResponse(
        path=str(_dist_dir() / ZIP_NAME),
        filename=release.filename,
        media_type="application/zip",
    )
