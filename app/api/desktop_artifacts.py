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
from app.file_response import DisconnectAwareFileResponse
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
METADATA_NAME = "Agnes-macOS.json"
VariantId = Literal["arm64", "x86_64", "lite"]
_VARIANT_IDS: tuple[VariantId, ...] = ("arm64", "x86_64", "lite")
_VARIANT_FILES = {variant: f"Agnes-macOS-{variant}.zip" for variant in _VARIANT_IDS}
_VARIANT_ARCHITECTURES = {"arm64": ["arm64"], "x86_64": ["x86_64"], "lite": ["arm64", "x86_64"]}
_VARIANT_KEYS = frozenset({"file", "sha256", "size", "architectures", "bundled_cli"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
_VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){0,2}\Z")
_BUILD_ID_RE = re.compile(r"^[0-9]{4}\.[0-9]{2}\.[0-9]+\Z")
_SOURCE_SHA_RE = re.compile(r"^[0-9a-f]{40}\Z")


class MacosAppVariant(BaseModel):
    """One downloadable package of the macOS app."""

    id: VariantId = Field(
        description="`arm64` and `x86_64` carry the CLI for that Mac; `lite` carries none and uses the CLI the person installed."
    )
    architectures: list[str] = Field(description="The Macs this package is meant to run on.")
    bundled_cli: bool
    size: int = Field(description="Size of the zip in bytes.")
    sha256: str
    filename: str
    download_path: str = Field(description="Same-origin path of this exact package.")


class MacosAppRelease(BaseModel):
    """The macOS app this server can hand out, or why it cannot.

    The top-level `sha256`, `size`, `architectures`, `filename` and
    `download_path` describe the light package, which is what a CLI that
    predates `variants` downloads."""

    available: bool
    reason: Literal["not_bundled", "invalid_metadata"] | None = Field(
        default=None, description="Why no app is available: this image carries none, or its metadata is unusable."
    )
    version: str | None = None
    build_id: str | None = None
    source_sha: str | None = None
    sha256: str | None = None
    size: int | None = Field(default=None, description="Size of the light zip in bytes.")
    architectures: list[str] = Field(default_factory=list)
    min_macos: str | None = None
    filename: str | None = None
    download_path: str | None = Field(
        default=None,
        description="Same-origin path of the light package; it answers 404 once the server runs another build.",
    )
    variants: list[MacosAppVariant] = Field(
        default_factory=list, description="Every package of this build: Apple Silicon, Intel and light."
    )


def _dist_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "desktop-dist"


def download_enabled() -> bool:
    return bool(switch_value("desktop_app_download"))


def _unavailable(reason: Literal["not_bundled", "invalid_metadata"]) -> MacosAppRelease:
    return MacosAppRelease(available=False, reason=reason)


def macos_app_release() -> MacosAppRelease:
    directory = _dist_dir()
    metadata_path = directory / METADATA_NAME
    if not metadata_path.is_file():
        return _unavailable("not_bundled")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("desktop_app_metadata_unreadable path=%s", metadata_path)
        return _unavailable("invalid_metadata")
    if not _valid_metadata(metadata) or not _files_match(directory, metadata["variants"]):
        logger.warning("desktop_app_metadata_invalid path=%s", metadata_path)
        return _unavailable("invalid_metadata")
    version = metadata["version"]
    variants = [_variant(variant, metadata["variants"][variant], version) for variant in _VARIANT_IDS]
    light = variants[-1]
    return MacosAppRelease(
        available=True,
        version=version,
        build_id=metadata["build_id"],
        source_sha=metadata["source_sha"],
        sha256=light.sha256,
        size=light.size,
        architectures=light.architectures,
        min_macos=metadata["min_macos"],
        filename=_legacy_filename(version),
        download_path=f"/desktop/macos/{light.sha256}/{_legacy_filename(version)}",
        variants=variants,
    )


def _legacy_filename(version: str) -> str:
    return f"Agnes-{version}-macOS.zip"


def _variant(variant: VariantId, entry: dict, version: str) -> MacosAppVariant:
    filename = f"Agnes-{version}-macOS-{variant}.zip"
    return MacosAppVariant(
        id=variant,
        architectures=list(entry["architectures"]),
        bundled_cli=entry["bundled_cli"],
        size=entry["size"],
        sha256=entry["sha256"],
        filename=filename,
        download_path=f"/desktop/macos/{entry['sha256']}/{filename}",
    )


def _files_match(directory: Path, variants: dict) -> bool:
    for variant, entry in variants.items():
        path = directory / _VARIANT_FILES[variant]
        if not path.is_file() or path.stat().st_size != entry["size"]:
            return False
    return True


def _valid_metadata(metadata: object) -> bool:
    if not isinstance(metadata, dict):
        return False
    variants = metadata.get("variants")
    return (
        _matches(_VERSION_RE, metadata.get("version"))
        and _matches(_BUILD_ID_RE, metadata.get("build_id"))
        and _matches(_SOURCE_SHA_RE, metadata.get("source_sha"))
        and _matches(_VERSION_RE, metadata.get("min_macos"))
        and isinstance(variants, dict)
        and set(variants) == set(_VARIANT_IDS)
        and all(_valid_variant(variant, variants[variant]) for variant in _VARIANT_IDS)
    )


def _valid_variant(variant: VariantId, entry: object) -> bool:
    if not isinstance(entry, dict) or set(entry) != _VARIANT_KEYS:
        return False
    size = entry["size"]
    return (
        entry["file"] == _VARIANT_FILES[variant]
        and _matches(_SHA256_RE, entry["sha256"])
        and isinstance(size, int)
        and not isinstance(size, bool)
        and size > 0
        and entry["architectures"] == _VARIANT_ARCHITECTURES[variant]
        and entry["bundled_cli"] is (variant != "lite")
    )


def _matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and bool(pattern.match(value))


def _servable_files(release: MacosAppRelease) -> dict[tuple[str, str], Path]:
    directory = _dist_dir()
    files = {(v.sha256, v.filename): directory / _VARIANT_FILES[v.id] for v in release.variants}
    if release.sha256 and release.filename:
        files[(release.sha256, release.filename)] = directory / _VARIANT_FILES["lite"]
    return files


def _require_enabled() -> None:
    if not download_enabled():
        raise HTTPException(status_code=404, detail="desktop_app_download_disabled")


@router.get("/api/desktop/macos/latest", response_model=MacosAppRelease)
def macos_latest(_user: dict = Depends(require_person_credential)) -> MacosAppRelease:
    """Describe the macOS app this server ships: version, minimum macOS and
    its packages (`variants`: Apple Silicon, Intel and light, each with size,
    SHA-256 and digest-qualified download path). The top-level size, SHA-256
    and path are the light package's, for CLIs that predate `variants`.

    404 `desktop_app_download_disabled` while the `desktop_app_download` switch
    is off; `available: false` with a reason when this image carries no app."""
    _require_enabled()
    return macos_app_release()


@router.get("/desktop/macos/{sha256}/{filename}", response_class=FileResponse)
def macos_download(sha256: str, filename: str, _user: dict = Depends(require_person_credential)) -> FileResponse:
    """Download one macOS app zip named by `/api/desktop/macos/latest`.

    Only a digest and file name pair of the build this server carries is
    served (the legacy `Agnes-<version>-macOS.zip` name serves the light
    package); any other pair answers 404 `desktop_app_build_not_found`, never
    a different build."""
    _require_enabled()
    release = macos_app_release()
    if not release.available:
        raise HTTPException(status_code=404, detail="desktop_app_unavailable")
    path = _servable_files(release).get((sha256, filename))
    if path is None:
        raise HTTPException(status_code=404, detail="desktop_app_build_not_found")
    return DisconnectAwareFileResponse(path=str(path), filename=filename, media_type="application/zip")
