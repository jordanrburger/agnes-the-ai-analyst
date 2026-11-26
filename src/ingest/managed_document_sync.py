from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Generator, Iterator, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from src.ingest.document_preparation import (
    DocumentPreparer,
    preparation_recipe,
    preparation_with_docling,
    preparation_with_table_evidence,
    prepare_document,
)
from src.ingest.document_source_config import (
    DOCUMENT_SOURCE_CONFIGS,
    ConfluenceConfig,
    DominoConfig,
    DriveConfig,
    SharePointDocumentConfig,
    available_document_source_types,
    reviewed_manifest_digest,
)
from src.ingest.reviewed_text_evidence import InvalidReviewedEvidence, load_review_manifest, reviewed_text_evidence
from src.ingest.source_sync import CollectionSink, IncomingDocument, SourceChange
from src.ingest.table_evidence import NativeTextEvidence
from src.repositories import document_reader_access_repo, source_connections_repo, system_secrets_repo, users_repo

if TYPE_CHECKING:
    from src.ingest.sharepoint_document_scope import SharePointDocumentScope

logger = logging.getLogger(__name__)
MAX_DOCUMENTS = 500
ACCESS_LIFETIME = timedelta(minutes=5)
_PROJECTED_PATH_BYTES = 2_048
_OVERFLOW_BASENAME_BYTES = 512
_MICROSOFT_DOCUMENT_SCOPES = (
    "https://graph.microsoft.com/Files.Read https://graph.microsoft.com/User.Read offline_access"
)


class ManagedDocumentSyncError(RuntimeError):
    pass


class SharePointReaderIdentityError(ManagedDocumentSyncError):
    pass


@dataclass(frozen=True)
class SharePointReaderBinding:
    subject: str
    scope: SharePointDocumentScope
    authority: dict[str, Any]


class _SnapshotSource(Protocol):
    def changes(self, cursor: str | None) -> Iterator[SourceChange]: ...
    def download(self, stable_id: str) -> IncomingDocument: ...
    def completed_checkpoint(self) -> tuple[str | None, Mapping[str, str]]: ...
    def validate_cached(self, stable_id: str) -> None: ...


class _PreparedRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    fingerprint: str
    file_id: str
    sha256: str


class _Checkpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    cursor: str | None = None
    documents: dict[str, _PreparedRevision] = Field(default_factory=dict, max_length=MAX_DOCUMENTS)
    staged: dict[str, _PreparedRevision] = Field(default_factory=dict, max_length=MAX_DOCUMENTS)

    def reusable(self) -> dict[str, _PreparedRevision]:
        return self.documents | self.staged


@dataclass
class _SnapshotProgress:
    previous: _Checkpoint
    cursor: str | None = None
    inventory: Mapping[str, str] = field(default_factory=dict)
    fingerprint: str | None = None
    reviewed_manifest_sha256: str | None = None

    def preparation_profile(self, profile: str) -> str:
        recipe = preparation_recipe(profile)
        stamp = f"{recipe}:table-evidence-v2"
        if recipe == "docling":
            stamp += ":ocr-complete-v1"
        stamp += ":folder-path-v2"
        if self.reviewed_manifest_sha256 is not None:
            return f"{stamp}:{self.reviewed_manifest_sha256}"
        return stamp


class _ReaderSecret(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    subject: str = Field(min_length=1, max_length=256)
    binding: str = Field(min_length=64, max_length=64)
    credential: dict[str, SecretStr]


def reader_secret_name(connection_id: str, user_id: str) -> str:
    if any(not part or "/" in part for part in (connection_id, user_id)):
        raise ValueError("Invalid document reader identity")
    return f"document_sources/{connection_id}/{user_id}"


def connection_binding(source_type: str, config: Mapping[str, Any]) -> str:
    scope = {key: value for key, value in config.items() if key not in ("schedule", "preparation_profile")}
    encoded = json.dumps([source_type, scope], separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def configured_sharepoint_scope(config: SharePointDocumentConfig) -> SharePointDocumentScope:
    from src.ingest.sharepoint_document_scope import resolve_sharepoint_document_scope

    return resolve_sharepoint_document_scope(
        config.sharepoint_connection_id, config.source_scope_id, config.site_host, config.collection_id
    )


def _canonical_guid(value: object) -> str:
    if isinstance(value, str):
        try:
            return str(UUID(value.strip()))
        except ValueError:
            pass
    return ""


def sharepoint_reader_binding(config: SharePointDocumentConfig, user_id: str, subject: str) -> SharePointReaderBinding:
    from app.auth.access import can_access_collection
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.ingest.sharepoint_document_scope import SharePointDocumentScopeError
    from src.repositories import user_external_identities_repo

    scope = configured_sharepoint_scope(config)
    current = user_external_identities_repo().get_by_user_id(user_id) or {}
    linked_at = current.get("linked_at")
    canonical = _canonical_guid(subject)
    if (
        not canonical
        or current.get("provider_type") != entra_provider_type()
        or _canonical_guid(current.get("tenant_id")) != scope.tenant_id
        or _canonical_guid(current.get("subject")) != canonical
        or not isinstance(linked_at, datetime)
        or linked_at.utcoffset() is None
    ):
        raise SharePointReaderIdentityError("The reader does not have the matching linked Entra identity")
    if not can_access_collection(user_id, scope.collection_id, admin_sees_all=False):
        raise SharePointDocumentScopeError("The reader cannot access the original SharePoint Collection")
    authority = {
        "parent_connection_id": config.sharepoint_connection_id,
        "source_scope_id": config.source_scope_id,
        "tenant_id": scope.tenant_id,
        "drive_id": scope.drive_id,
        "original_collection_id": scope.collection_id,
        "scope_config": scope.scope_config,
        "policy_key": scope.policy_key,
        "linked_at": linked_at.isoformat(),
    }
    return SharePointReaderBinding(canonical, scope, authority)


def _prepare(profile: str) -> DocumentPreparer:
    if profile == "default":
        return preparation_with_table_evidence(partial(prepare_document, page_ocr=lambda *_: {}))
    if profile in ("docling-cpu", "docling-cuda"):
        return preparation_with_table_evidence(preparation_with_docling())
    raise ManagedDocumentSyncError("Unknown document preparation profile")


def _secret_fields(secret: _ReaderSecret, fields: set[str]) -> dict[str, str]:
    values = {key: value.get_secret_value() for key, value in secret.credential.items()}
    if set(values) != fields or any(not value.strip() for value in values.values()):
        raise ManagedDocumentSyncError("Incomplete delegated document reader credential")
    return values


async def _google_token(client_id: str, credential: dict[str, str]) -> str:
    from connectors.mcp.oauth_client import build_oauth_http_client, refresh_access_token

    async with build_oauth_http_client() as client:
        tokens = await refresh_access_token(
            token_endpoint="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=credential["client_secret"],
            refresh_token=credential["refresh_token"],
            client=client,
        )
    return tokens.access_token


def _sharepoint_tokens(
    config: SharePointDocumentConfig, binding: SharePointReaderBinding, credential: dict[str, str]
) -> tuple[str, str | None]:
    from connectors.sharepoint.graph_client import GRAPH_BASE, LOGIN_BASE
    from src.net.ssrf_safe_client import build_client

    tenant = binding.scope.tenant_id
    with build_client(https_only=True, follow_redirects=False) as client:
        response = client.post(
            f"{LOGIN_BASE}/{tenant}/oauth2/v2.0/token",
            data={
                "grant_type": "refresh_token",
                "client_id": config.client_id,
                "client_secret": credential["client_secret"],
                "refresh_token": credential["refresh_token"],
                "scope": _MICROSOFT_DOCUMENT_SCOPES,
            },
        )
        response.raise_for_status()
        tokens = response.json()
        access_token = tokens.get("access_token") if isinstance(tokens, dict) else None
        if (
            not isinstance(access_token, str)
            or not access_token.strip()
            or str(tokens.get("token_type")).lower() != "bearer"
        ):
            raise ManagedDocumentSyncError("Microsoft did not return a delegated reader token")
        headers = {"Authorization": f"Bearer {access_token}"}
        identity = client.get(f"{GRAPH_BASE}/me", params={"$select": "id"}, headers=headers)
        identity.raise_for_status()
        organization = client.get(f"{GRAPH_BASE}/organization", params={"$select": "id"}, headers=headers)
        organization.raise_for_status()
        person = identity.json()
        payload = organization.json()
        organizations = payload.get("value") if isinstance(payload, dict) else None
        if (
            not isinstance(person, dict)
            or _canonical_guid(person.get("id")) != binding.subject
            or not isinstance(organizations, list)
            or len(organizations) != 1
            or not isinstance(organizations[0], dict)
            or _canonical_guid(organizations[0].get("id")) != tenant
        ):
            raise SharePointReaderIdentityError("Microsoft did not confirm the linked Entra tenant and reader")
        rotated = tokens.get("refresh_token")
        if rotated is not None and (not isinstance(rotated, str) or not rotated.strip()):
            raise ManagedDocumentSyncError("Microsoft returned an invalid refresh token")
        return access_token, rotated


def _provider_documents(source: _SnapshotSource, progress: _SnapshotProgress) -> Iterator[IncomingDocument]:
    announced: dict[str, SourceChange] = {}
    downloaded: set[str] = set()
    reusable = progress.previous.reusable()
    for change in source.changes(progress.previous.cursor):
        if change.stable_id in announced:
            raise ManagedDocumentSyncError("Provider document identity was repeated")
        announced[change.stable_id] = change
        if change.deleted:
            continue
        staged = progress.previous.staged.get(change.stable_id)
        if staged is not None and staged.fingerprint == change.fingerprint:
            continue
        document = source.download(change.stable_id)
        if document.stable_id != change.stable_id:
            raise ManagedDocumentSyncError("Provider document identity changed")
        downloaded.add(change.stable_id)
        progress.fingerprint = change.fingerprint
        yield document
        progress.fingerprint = None
    cursor, inventory = source.completed_checkpoint()
    if len(inventory) > MAX_DOCUMENTS or any(
        (key in inventory if change.deleted else key not in inventory)
        or (change.fingerprint is not None and change.fingerprint != inventory.get(key))
        for key, change in announced.items()
    ):
        raise ManagedDocumentSyncError("The source inventory is oversized or inconsistent")
    for stable_id in inventory.keys() - downloaded:
        known = reusable.get(stable_id)
        if known is None or known.fingerprint != inventory[stable_id]:
            raise ManagedDocumentSyncError("The source did not report a changed document")
        source.validate_cached(stable_id)
    progress.cursor, progress.inventory = cursor, inventory


def _documents(
    connection_id: str,
    config: DriveConfig | ConfluenceConfig | DominoConfig,
    secret: _ReaderSecret,
    progress: _SnapshotProgress,
) -> Generator[IncomingDocument, None, None]:
    from src.net.ssrf_safe_client import build_client

    prepare = _prepare(config.preparation_profile)
    profile = progress.preparation_profile(config.preparation_profile)
    known = {stable_id: revision.fingerprint for stable_id, revision in progress.previous.reusable().items()}
    if isinstance(config, DriveConfig):
        from connectors.google_drive.document_source import GoogleDriveSource

        credentials = _secret_fields(secret, {"client_secret", "refresh_token"})
        token = asyncio.run(_google_token(config.client_id, credentials))
        with build_client(
            https_only=True, follow_redirects=False, headers={"Authorization": f"Bearer {token}"}
        ) as client:
            yield from _provider_documents(
                GoogleDriveSource(
                    client,
                    connection_id=connection_id,
                    reader_permission_id=secret.subject,
                    known_files=known,
                    root_id=config.root_id,
                    drive_id=config.drive_id,
                    prepare=prepare,
                    profile=profile,
                ),
                progress,
            )
    elif isinstance(config, ConfluenceConfig):
        from connectors.confluence.source import ConfluenceDocumentSource
        from src.net.ssrf_safe_client import SSRFGuardTransport

        credentials = _secret_fields(secret, {"email", "api_token"})
        with httpx.Client(
            transport=SSRFGuardTransport(https_only=True),
            auth=httpx.BasicAuth(credentials["email"], credentials["api_token"]),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            yield from _provider_documents(
                ConfluenceDocumentSource(
                    client,
                    config.site_url,
                    connection_id,
                    config.space_ids,
                    reader_account_id=secret.subject,
                    previous_inventory=known,
                    preparation_profile=profile,
                    download_hosts=getattr(config, "download_hosts", ()),
                    prepare=prepare,
                ),
                progress,
            )
    else:
        from connectors.domino.direct import DominoReader, DominoScope

        credentials = _secret_fields(secret, {"access_token"})
        scope = DominoScope(
            origin=config.origin,
            data_source=config.data_source,
            view=config.view,
            form=config.form,
            mode=config.mode,
            title_field=config.title_field,
            body_field=config.body_field,
            business_key_field=config.business_key_field,
            metadata_fields=tuple(config.metadata_fields),
            include_attachments=config.include_attachments,
        )
        yield from DominoReader(
            scope,
            credential_origin=config.origin,
            token=credentials["access_token"],
            expected_subject=secret.subject,
            prepare=prepare,
        ).documents()


def _sharepoint_documents(
    connection_id: str,
    config: SharePointDocumentConfig,
    binding: SharePointReaderBinding,
    token: str,
    progress: _SnapshotProgress,
) -> Generator[IncomingDocument, None, None]:
    from connectors.sharepoint.delegated_document_source import DelegatedSharePointSource
    from src.net.ssrf_safe_client import build_client

    scope = binding.scope
    with build_client(https_only=True, follow_redirects=False, headers={"Authorization": f"Bearer {token}"}) as client:
        yield from _provider_documents(
            DelegatedSharePointSource(
                client,
                connection_id=connection_id,
                tenant_id=scope.tenant_id,
                site_host=config.site_host,
                drive_id=scope.drive_id,
                folder_id=scope.folder_id,
                reader_object_id=binding.subject,
                known_files={key: revision.fingerprint for key, revision in progress.previous.reusable().items()},
                prepare=_prepare(config.preparation_profile),
                profile=progress.preparation_profile(config.preparation_profile),
                maximum_file_bytes=scope.maximum_file_bytes,
                unsupported_extensions=scope.unsupported_extensions,
            ),
            progress,
        )


def _project(connection_id: str, user_id: str, document: IncomingDocument) -> IncomingDocument:
    segments = document.path.split("/")
    if not all(segments) or "\\" in document.path or "\x00" in document.path:
        raise ManagedDocumentSyncError("The provider returned an invalid document path")
    segments = [segment.replace(".", "．") if segment in (".", "..") else segment for segment in segments]
    key = hashlib.sha256(f"{connection_id}\0{user_id}\0{document.stable_id}".encode()).hexdigest()
    suffix = f"~{key[:16]}"
    path = "/".join(segments)
    if len(path.encode("utf-8")) + len(suffix) > _PROJECTED_PATH_BYTES:
        basename = segments[-1].encode("utf-8")[:_OVERFLOW_BASENAME_BYTES].decode("utf-8", errors="ignore")
        remaining = _PROJECTED_PATH_BYTES - len(basename.encode("utf-8")) - len(suffix)
        folders = []
        for folder in segments[:-1]:
            size = len(folder.encode("utf-8")) + 1
            if size > remaining:
                break
            folders.append(folder)
            remaining -= size
        path = "/".join((*folders, basename))
    markdown_hash = hashlib.sha256(document.markdown.encode()).hexdigest()
    return replace(document, stable_id=key, path=f"{path}{suffix}", source_sha256=markdown_hash)


def _previous_checkpoint(encoded: str | None, collection_id: str) -> _Checkpoint:
    from src.repositories import corpus_files_repo

    if not encoded:
        return _Checkpoint()
    try:
        checkpoint = _Checkpoint.model_validate_json(encoded)
    except ValidationError:
        return _Checkpoint()
    files = corpus_files_repo()
    for revisions in (checkpoint.documents, checkpoint.staged):
        for stable_id, revision in list(revisions.items()):
            row = files.get(revision.file_id)
            if (
                row is None
                or row["corpus_id"] != collection_id
                or row["sha256"] != revision.sha256
                or row["processing_status"] != "indexed"
            ):
                del revisions[stable_id]
    return checkpoint


def run_document_reader_refresh(connection_id: str, user_id: str) -> dict[str, int | str]:
    repo = document_reader_access_repo()
    with ExitStack() as locks:
        if not locks.enter_context(repo.refresh_lock(connection_id, user_id)):
            return {"status": "already_running"}

        repo.note_refresh_attempt(connection_id, user_id)
        row = source_connections_repo().get(connection_id)
        source_type = row.get("source_type") if row else None
        if source_type == "sharepoint_documents":
            if not locks.enter_context(repo.connection_lock(connection_id, shared=True)):
                return {"status": "connection_busy"}
            row = source_connections_repo().get(connection_id)
        person = users_repo().get_by_id(user_id)
        if not row or not person or not person.get("active") or source_type not in available_document_source_types():
            repo.revoke(connection_id, user_id)
            raise ManagedDocumentSyncError("Document reader connection is unavailable")

        try:
            model = DOCUMENT_SOURCE_CONFIGS[source_type].model_validate(row["config"])
            secret_name = reader_secret_name(connection_id, user_id)
            vault = system_secrets_repo()
            value = vault.get(secret_name)
            secret = _ReaderSecret.model_validate_json(value or "")
        except (ValidationError, KeyError, ValueError):
            repo.revoke(connection_id, user_id)
            raise ManagedDocumentSyncError("Document reader connection or credential is invalid") from None

        if not isinstance(model, (DriveConfig, ConfluenceConfig, DominoConfig, SharePointDocumentConfig)):
            repo.revoke(connection_id, user_id)
            raise ManagedDocumentSyncError("Unsupported document source configuration")
        if secret.binding != connection_binding(source_type, row["config"]):
            repo.revoke(connection_id, user_id)
            raise ManagedDocumentSyncError("Document reader credential needs to be renewed for the current scope")
        if not locks.enter_context(repo.collection_lock(model.collection_id, shared=True)):
            return {"status": "collection_busy"}
        from src.repositories import corpus_files_repo, file_corpora_repo

        if file_corpora_repo().get(model.collection_id) is None:
            repo.revoke(connection_id, user_id)
            raise ManagedDocumentSyncError("Document reader collection is unavailable")
        sharepoint = None
        sharepoint_token = None
        if isinstance(model, SharePointDocumentConfig):
            from src.net.ssrf_safe_client import SSRFRejected

            try:
                sharepoint = sharepoint_reader_binding(model, user_id, secret.subject)
                if repo.configured_authority(connection_id, user_id) != sharepoint.authority:
                    raise SharePointReaderIdentityError("The SharePoint reader credential needs to be renewed")
                credential = _secret_fields(secret, {"client_secret", "refresh_token"})
                sharepoint_token, rotated = _sharepoint_tokens(model, sharepoint, credential)
                if (
                    sharepoint_reader_binding(model, user_id, secret.subject) != sharepoint
                    or vault.get(secret_name) != value
                ):
                    raise SharePointReaderIdentityError("The SharePoint reader binding changed during verification")
                if rotated is not None and rotated != credential["refresh_token"]:
                    credential["refresh_token"] = rotated
                    value = json.dumps({"subject": secret.subject, "binding": secret.binding, "credential": credential})
                    vault.upsert(secret_name, value)
            except (ManagedDocumentSyncError, ValueError, httpx.HTTPError, SSRFRejected):
                repo.revoke(connection_id, user_id)
                raise ManagedDocumentSyncError("The SharePoint reader authorization could not be verified") from None
        refresh = repo.begin_refresh(connection_id, user_id, secret.subject, credential_name=secret_name)
        if refresh is None or refresh.collection_id != model.collection_id:
            raise ManagedDocumentSyncError("Document reader has not been bound to this collection")
        if sharepoint is not None and refresh.authority != sharepoint.authority:
            repo.fail_refresh(refresh)
            raise ManagedDocumentSyncError("The SharePoint reader binding changed before preparation")

        deadline = time.monotonic() + ACCESS_LIFETIME.total_seconds()
        prepared: dict[str, tuple[str, str]] = {}
        iterator = None
        try:
            from app.utils import get_data_dir

            sink = CollectionSink(managed_connection_id=connection_id)
            files = corpus_files_repo()
            manifest_digest = reviewed_manifest_digest(connection_id)
            manifest = None
            if manifest_digest is not None:
                try:
                    manifest = load_review_manifest(
                        get_data_dir(), manifest_digest, connection_id, refresh.collection_id
                    )
                except InvalidReviewedEvidence as exc:
                    logger.warning("Reviewed evidence unavailable for connection %s: %s", connection_id, exc)
            progress = _SnapshotProgress(
                _previous_checkpoint(refresh.cursor, refresh.collection_id),
                reviewed_manifest_sha256=manifest.manifest_sha256 if manifest is not None else None,
            )
            if isinstance(model, SharePointDocumentConfig):
                assert sharepoint is not None and sharepoint_token is not None
                iterator = _sharepoint_documents(connection_id, model, sharepoint, sharepoint_token, progress)
            else:
                iterator = _documents(connection_id, model, secret, progress)
            for raw in iterator:
                if len(prepared) == MAX_DOCUMENTS:
                    raise ManagedDocumentSyncError("Reader snapshot exceeded its pilot size limit")
                evidence = raw.table_evidence
                if evidence is not None and evidence.source_sha256 != raw.source_sha256:
                    raise ManagedDocumentSyncError("The table evidence does not match the supplied revision")
                if manifest is not None and isinstance(evidence, NativeTextEvidence):
                    try:
                        evidence = reviewed_text_evidence(manifest, evidence.source_sha256, raw.markdown) or evidence
                    except InvalidReviewedEvidence as exc:
                        logger.warning(
                            "Reviewed evidence unavailable for a document in connection %s: %s", connection_id, exc
                        )
                        evidence = None
                document = _project(connection_id, user_id, raw)
                result = sink.ingest(refresh.collection_id, document)
                current = files.get(result.file_id)
                if (
                    result.outcome == "stale"
                    or current is None
                    or current["sha256"] != document.content_hash
                    or current["processing_status"] != "indexed"
                ):
                    raise ManagedDocumentSyncError("The prepared document revision was not indexed")
                repo.set_workbook_evidence(
                    connection_id,
                    result.file_id,
                    current["sha256"],
                    evidence.model_dump_json() if evidence is not None else None,
                )
                prepared[raw.stable_id] = (result.file_id, current["sha256"])
                if progress.fingerprint is not None:
                    staged = progress.previous.staged
                    if raw.stable_id not in staged and len(staged) == MAX_DOCUMENTS:
                        del staged[next(iter(staged))]
                    staged[raw.stable_id] = _PreparedRevision(
                        fingerprint=progress.fingerprint, file_id=result.file_id, sha256=current["sha256"]
                    )
                    if not repo.save_preparation_progress(refresh, progress.previous.model_dump_json()):
                        raise ManagedDocumentSyncError("The document preparation was superseded")
                if time.monotonic() >= deadline:
                    raise ManagedDocumentSyncError("Reader snapshot exceeded its pilot duration limit")
            checkpoint = _Checkpoint(cursor=progress.cursor)
            reusable = progress.previous.reusable()
            for stable_id, fingerprint in progress.inventory.items():
                if stable_id in prepared:
                    file_id, sha256 = prepared[stable_id]
                    checkpoint.documents[stable_id] = _PreparedRevision(
                        fingerprint=fingerprint, file_id=file_id, sha256=sha256
                    )
                else:
                    cached = reusable[stable_id]
                    prepared[stable_id] = (cached.file_id, cached.sha256)
                    checkpoint.documents[stable_id] = cached
            revisions = dict(prepared.values())
            current_connection = source_connections_repo().get(connection_id)
            if current_connection != row or vault.get(secret_name) != value:
                raise ManagedDocumentSyncError("Document reader configuration changed during synchronization")
            if isinstance(model, SharePointDocumentConfig) and (
                sharepoint_reader_binding(model, user_id, secret.subject) != sharepoint
            ):
                raise ManagedDocumentSyncError("The SharePoint reader binding changed during synchronization")
            if not repo.publish(
                refresh,
                revisions,
                checkpoint.model_dump_json(exclude_defaults=True),
                verified_at=refresh.started_at,
                lifetime=ACCESS_LIFETIME,
            ):
                raise ManagedDocumentSyncError("The document reader snapshot expired or was superseded")
        except Exception:
            repo.fail_refresh(refresh)
            raise ManagedDocumentSyncError("The document reader snapshot could not be verified") from None
        finally:
            if iterator is not None:
                iterator.close()
    return {"status": "ready", "indexed": len(revisions)}
