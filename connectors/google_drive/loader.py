from __future__ import annotations

import importlib.util
import json
import re
import tempfile
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

SERVICE_ACCOUNT_TOKEN_URI = "https://oauth2.googleapis.com/token"
DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DOCUMENT_MIME = "application/vnd.google-apps.document"
FOLDER_MIME = "application/vnd.google-apps.folder"
DOCUMENT_URL = "https://docs.google.com/document/d/{}"
LIST_PAGE_SIZE = 1000
DOCUMENTS_PER_BATCH = 50
API_RETRIES = 3
ERROR_CHARS = 200
REQUIRED_MODULES = (
    "langchain_core",
    "langchain_google_community",
    "googleapiclient",
    "google_auth_oauthlib",
    "google.oauth2",
)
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


class DriveListingMismatch(RuntimeError):
    pass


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
        "Google Drive sync needs optional packages that this server does not have "
        f"({', '.join(missing)}). Install agnes[gdrive] or use an image that includes it."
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
    def __init__(
        self,
        service_account_info: dict[str, Any],
        folder_id: str,
        *,
        recursive: bool = False,
        batch_size: int = DOCUMENTS_PER_BATCH,
    ) -> None:
        if not DRIVE_ID.fullmatch(folder_id):
            raise ValueError("folder_id may hold only letters, digits, '-' and '_'")
        self._info = service_account_info
        self._folder_id = folder_id
        self._recursive = recursive
        self._batch_size = batch_size

    def lazy_load(self) -> Iterator[Any]:
        credentials = build_credentials(self._info)
        listed = self._list_documents(build_drive_service(credentials))
        for start in range(0, len(listed), self._batch_size):
            batch = listed[start : start + self._batch_size]
            loaded = self._load_batch(credentials, [entry["id"] for entry in batch])
            if len(loaded) != len(batch):
                raise DriveListingMismatch(f"asked for {len(batch)} documents and received {len(loaded)}")
            for entry, document in zip(batch, loaded):
                document.metadata["source"] = DOCUMENT_URL.format(entry["id"])
                document.metadata["title"] = entry.get("name") or ""
                document.metadata["when"] = entry.get("modifiedTime")
                yield document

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
                    corpora="allDrives",
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                    pageSize=LIST_PAGE_SIZE,
                    pageToken=token,
                    fields="nextPageToken, files(id,name,mimeType,modifiedTime)",
                )
                .execute(num_retries=API_RETRIES)
            )
            yield from response.get("files") or []
            token = response.get("nextPageToken")
            if not token:
                return

    def _load_batch(self, credentials: Any, document_ids: list[str]) -> list[Any]:
        from langchain_google_community import GoogleDriveLoader

        absent = Path(tempfile.gettempdir()) / f"agnes-gdrive-absent-{uuid4().hex}"
        loader = GoogleDriveLoader(
            document_ids=document_ids,
            credentials=credentials,
            service_account_key=absent / "service-account.json",
            token_path=absent / "token.json",
        )
        return list(loader.load())
