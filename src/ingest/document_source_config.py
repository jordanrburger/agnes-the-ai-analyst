from __future__ import annotations

import re
from typing import Annotated, Any, Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator

from src.ingest.document_preparation import PreparationProfile

Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$")
]
DriveId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,256}$")]
SpaceId = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,32}$")]


class DocumentSourceConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    collection_id: Text
    schedule: str = ""
    preparation_profile: PreparationProfile = "default"

    @field_validator("schedule")
    @classmethod
    def _valid_schedule(cls, value: str) -> str:
        from src.scheduler import is_valid_schedule

        if value and not is_valid_schedule(value):
            raise ValueError("invalid synchronization schedule")
        return value

    @classmethod
    def validate_config(cls, config: dict[str, Any]) -> dict[str, Any]:
        try:
            return cls.model_validate(config).model_dump(exclude_unset=True, exclude_none=True)
        except ValidationError as exc:
            messages = [
                f"{'.'.join(str(k) for k in e['loc']) or 'scope'}: {e['msg']}" for e in exc.errors(include_input=False)
            ]
            raise ValueError("invalid document source config: " + "; ".join(messages)) from None


class DriveConfig(DocumentSourceConfig):
    client_id: Text
    root_id: DriveId | None = None
    drive_id: DriveId | None = None

    @model_validator(mode="after")
    def _scope(self) -> Self:
        if not (self.root_id or self.drive_id):
            raise ValueError("set root_id, drive_id, or both")
        return self


class SharePointDocumentConfig(DocumentSourceConfig):
    sharepoint_connection_id: Text
    source_scope_id: Text
    site_host: Text
    client_id: Text

    @field_validator("client_id")
    @classmethod
    def _client_id(cls, value: str) -> str:
        return str(UUID(value))

    @field_validator("site_host")
    @classmethod
    def _site_host(cls, value: str) -> str:
        host = value.lower()
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.sharepoint\.com", host):
            raise ValueError("expected a SharePoint Online site hostname")
        return host


class ConfluenceConfig(DocumentSourceConfig):
    site_url: Text
    space_ids: Annotated[list[SpaceId], Field(min_length=1, max_length=500)]
    download_hosts: Annotated[list[str], Field(max_length=50)] = Field(default_factory=list)

    @field_validator("download_hosts")
    @classmethod
    def _cdn_hosts(cls, values: list[str]) -> list[str]:
        hosts = [value.lower() for value in values]
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        if any(
            len(host) > 253 or not re.fullmatch(rf"(?:{label}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?", host)
            for host in hosts
        ):
            raise ValueError("expected exact HTTPS download hostnames")
        return list(dict.fromkeys(hosts))

    @field_validator("site_url")
    @classmethod
    def _cloud_origin(cls, value: str) -> str:
        if not re.fullmatch(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net/?", value, flags=re.ASCII):
            raise ValueError("expected a Confluence Cloud HTTPS origin")
        return value.rstrip("/")


class DominoConfig(DocumentSourceConfig):
    origin: Text
    data_source: Text
    view: Text
    form: Text
    mode: Text
    title_field: Text
    body_field: Text
    business_key_field: Text | None = None
    metadata_fields: Annotated[list[Text], Field(max_length=50)] = Field(default_factory=list)
    include_attachments: bool = True

    @field_validator("origin")
    @classmethod
    def _domino_origin(cls, value: str) -> str:
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.path not in ("", "/")
            or url.query
            or url.fragment
            or any(c.isspace() or c in "\\%?#@" for c in value)
        ):
            raise ValueError("expected an HTTPS origin without credentials, path or query")
        if url.port == 0:
            raise ValueError("invalid HTTPS port")
        return value.rstrip("/")

    @field_validator("view")
    @classmethod
    def _view_name(cls, value: str) -> str:
        if value in (".", "..") or any(c in "/\\%" for c in value):
            raise ValueError("expected a Domino REST view name")
        return value


DOCUMENT_SOURCE_CONFIGS: dict[str, type[DocumentSourceConfig]] = {
    "google_drive_documents": DriveConfig,
    "confluence": ConfluenceConfig,
    "domino": DominoConfig,
    "sharepoint_documents": SharePointDocumentConfig,
}

_REVIEWED_MANIFEST_LIMIT = 500
_CONNECTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,254}")
_MANIFEST_DIGEST = re.compile(r"[0-9a-f]{64}")

REVIEWED_MANIFESTS_HELP = (
    "Stage each reviewed manifest at ${DATA_DIR}/document-evidence/<digest>.json. "
    "Use the connection ID after source= in the Data sources detail URL and the 64-character lowercase "
    "SHA-256 digest of the file's exact bytes. Save the entire map, then use Refresh access under Reader access. "
    "Clearing or resetting revokes all approvals. Replacing a digest pauses exact results from its previous manifest."
)


def validate_available_types(value: object) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) or item not in DOCUMENT_SOURCE_CONFIGS for item in value
    ):
        raise ValueError("document_sources.available_types accepts " + ", ".join(DOCUMENT_SOURCE_CONFIGS))
    return list(dict.fromkeys(value))


def available_document_source_types() -> list[str]:
    from app.instance_config import get_value

    try:
        return validate_available_types(get_value("document_sources", "available_types", default=[]))
    except ValueError:
        return []


def validate_reviewed_manifests(value: object, *, allow_removals: bool = False) -> dict[str, str]:
    if allow_removals and value is None:
        return {}
    max_entries = _REVIEWED_MANIFEST_LIMIT * (2 if allow_removals else 1)
    if not isinstance(value, dict):
        raise ValueError("document_sources.reviewed_manifests must be an object")
    if len(value) > max_entries:
        raise ValueError(f"document_sources.reviewed_manifests must contain at most {max_entries} entries")
    manifests: dict[str, str] = {}
    for connection_id, digest in value.items():
        if not isinstance(connection_id, str) or not _CONNECTION_ID.fullmatch(connection_id):
            raise ValueError("document_sources.reviewed_manifests keys must be connection IDs")
        if allow_removals and digest is None:
            continue
        if not isinstance(digest, str) or not _MANIFEST_DIGEST.fullmatch(digest):
            raise ValueError("document_sources.reviewed_manifests values must be 64 lowercase hexadecimal characters")
        manifests[connection_id] = digest
    if len(manifests) > _REVIEWED_MANIFEST_LIMIT:
        raise ValueError(f"document_sources.reviewed_manifests allows at most {_REVIEWED_MANIFEST_LIMIT} approvals")
    if len(value) - len(manifests) > _REVIEWED_MANIFEST_LIMIT:
        raise ValueError(
            f"document_sources.reviewed_manifests allows at most {_REVIEWED_MANIFEST_LIMIT} removed entries"
        )
    return manifests


def reviewed_manifest_approvals() -> dict[str, str]:
    from app.instance_config import InstanceConfigUnreadable, get_value
    from src.overlay_merge import REVIEWED_MANIFESTS_PATH
    from src.request_memo import without_request_memo

    try:
        with without_request_memo():
            value = get_value(*REVIEWED_MANIFESTS_PATH, default={})
        return validate_reviewed_manifests(value)
    except (InstanceConfigUnreadable, OSError, ValueError):
        return {}


def reviewed_manifest_digest(connection_id: str) -> str | None:
    return reviewed_manifest_approvals().get(connection_id)
