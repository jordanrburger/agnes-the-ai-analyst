from __future__ import annotations

import importlib.util
import json
import re
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

SERVICE_ACCOUNT_TOKEN_URI = "https://oauth2.googleapis.com/token"
DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DOCUMENT_MIME = "application/vnd.google-apps.document"
FOLDER_MIME = "application/vnd.google-apps.folder"
DOCUMENT_URL = "https://docs.google.com/document/d/{}"
LIST_PAGE_SIZE = 1000
API_RETRIES = 3
ERROR_CHARS = 200
REQUIRED_MODULES = ("googleapiclient", "google.oauth2")
DRIVE_ID = re.compile(r"[A-Za-z0-9_-]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_STATUS_REASONS = {
    401: "Google refused the service account's credentials",
    403: "the service account may not read this folder or Google Drive API access is blocked for its project",
    404: "the folder was not found, or it is not shared with the service account",
    429: "Google Drive is rate limiting this project, the next run will retry",
}


class ServiceAccountInvalid(ValueError):
    pass


class ServiceAccountMissing(RuntimeError):
    pass


class DriveListingIncomplete(RuntimeError):
    pass


class DriveFolderInvalid(RuntimeError):
    pass


@dataclass
class DriveDocument:
    page_content: str
    metadata: dict[str, Any]


def google_drive_dependencies() -> tuple[bool, str]:
    missing: list[str] = []
    for name in REQUIRED_MODULES:
        try:
            found = importlib.util.find_spec(name) is not None
        except (ModuleNotFoundError, ValueError):
            found = False
        if not found:
            missing.append(name)
    if not missing:
        return True, ""
    return False, (
        "Google Drive sync needs Google API client packages that this server does not have "
        f"({', '.join(missing)}). Install agnes[server] or use an image that includes it."
    )


def parse_service_account(value: str) -> dict[str, Any]:
    try:
        info = json.loads(value)
    except (TypeError, ValueError):
        raise ServiceAccountInvalid("the key is not valid JSON") from None
    if not isinstance(info, dict):
        raise ServiceAccountInvalid("the key must be a JSON object")
    if info.get("type") != "service_account":
        raise ServiceAccountInvalid("the key must be a service account key (type 'service_account')")
    email = info.get("client_email")
    if not isinstance(email, str) or "@" not in email:
        raise ServiceAccountInvalid("the key has no client_email")
    private_key = info.get("private_key")
    if not isinstance(private_key, str) or "BEGIN" not in private_key:
        raise ServiceAccountInvalid("the key has no private_key")
    if info.get("token_uri") != SERVICE_ACCOUNT_TOKEN_URI:
        raise ServiceAccountInvalid(f"the key's token_uri must be exactly {SERVICE_ACCOUNT_TOKEN_URI}")
    return info


def load_service_account(connection_id: str) -> dict[str, Any]:
    from src.repositories import connection_secrets_repo

    raw = connection_secrets_repo().get(connection_id)
    if not raw:
        raise ServiceAccountMissing("no service account key is stored for this connection")
    return parse_service_account(raw)


def build_credentials(info: dict[str, Any]) -> Any:
    from google.oauth2 import service_account

    return service_account.Credentials.from_service_account_info(info, scopes=[DRIVE_READONLY_SCOPE])


def build_drive_service(credentials: Any) -> Any:
    from googleapiclient.discovery import build

    return build("drive", "v3", credentials=credentials, cache_discovery=False)


def probe_folder(info: dict[str, Any], folder_id: str) -> dict[str, Any]:
    service = build_drive_service(build_credentials(info))
    return (
        service.files()
        .get(fileId=folder_id, fields="id,name,mimeType", supportsAllDrives=True)
        .execute(num_retries=API_RETRIES)
    )


def drive_error_reason(exc: Exception) -> str:
    status = getattr(getattr(exc, "resp", None), "status", None)
    reason = _STATUS_REASONS.get(status) if isinstance(status, int) else None
    if reason:
        return f"{reason} (HTTP {status})"
    text = _CONTROL.sub(" ", str(exc)).strip()[:ERROR_CHARS]
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class DriveFolderLoader:
    def __init__(self, service_account_info: dict[str, Any], folder_id: str, *, recursive: bool = False) -> None:
        if not DRIVE_ID.fullmatch(folder_id):
            raise ValueError("folder_id may hold only letters, digits, '-' and '_'")
        self._info = service_account_info
        self._folder_id = folder_id
        self._recursive = recursive
        self.unreadable: list[str] = []
        self.unreadable_sources: set[str] = set()
        self._drive_id: str | None = None

    def lazy_load(self) -> Iterator[DriveDocument]:
        self.unreadable = []
        self.unreadable_sources = set()
        service = build_drive_service(build_credentials(self._info))
        folder = (
            service.files()
            .get(fileId=self._folder_id, fields="id,mimeType,driveId", supportsAllDrives=True)
            .execute(num_retries=API_RETRIES)
        )
        if folder.get("mimeType") != FOLDER_MIME:
            raise DriveFolderInvalid("the configured id is not a folder")
        self._drive_id = folder.get("driveId")
        for entry in self._list_documents(service):
            yield DriveDocument(
                self._export(service, entry),
                {
                    "source": DOCUMENT_URL.format(entry["id"]),
                    "title": entry.get("name") or "",
                    "when": entry.get("modifiedTime"),
                },
            )

    def _export(self, service: Any, entry: dict[str, Any]) -> str:
        from googleapiclient.errors import HttpError

        try:
            data = service.files().export(fileId=entry["id"], mimeType="text/plain").execute(num_retries=API_RETRIES)
        except HttpError as exc:
            self.unreadable.append(f"{entry.get('name') or entry['id']}: {drive_error_reason(exc)}")
            self.unreadable_sources.add(DOCUMENT_URL.format(entry["id"]))
            return ""
        return data.decode("utf-8", "replace") if isinstance(data, bytes) else str(data)

    def _list_documents(self, service: Any) -> list[dict[str, Any]]:
        documents: dict[str, dict[str, Any]] = {}
        folders = deque([self._folder_id])
        visited = {self._folder_id}
        while folders:
            parent = folders.popleft()
            for entry in self._children(service, parent):
                mime = entry.get("mimeType")
                if mime == DOCUMENT_MIME:
                    documents.setdefault(entry["id"], entry)
                elif mime == FOLDER_MIME and self._recursive:
                    child = str(entry.get("id") or "")
                    if DRIVE_ID.fullmatch(child) and child not in visited:
                        visited.add(child)
                        folders.append(child)
        return list(documents.values())

    def _children(self, service: Any, parent: str) -> Iterator[dict[str, Any]]:
        token: str | None = None
        while True:
            response = (
                service.files()
                .list(
                    q=f"'{parent}' in parents and trashed=false",
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                    pageSize=LIST_PAGE_SIZE,
                    pageToken=token,
                    fields="nextPageToken, incompleteSearch, files(id,name,mimeType,modifiedTime)",
                    **({"corpora": "drive", "driveId": self._drive_id} if self._drive_id else {"corpora": "user"}),
                )
                .execute(num_retries=API_RETRIES)
            )
            if response.get("incompleteSearch"):
                raise DriveListingIncomplete("Google reported an incomplete listing of the folder")
            yield from response.get("files") or []
            token = response.get("nextPageToken")
            if not token:
                return
