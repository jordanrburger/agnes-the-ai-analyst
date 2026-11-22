from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Callable, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException

from app.api.data_apps import (
    _effective_config,
    _feature_gate,
    _get_row_or_404,
    _reject_linked,
    _require_app_editor,
    _require_owner_can_author,
    is_reserved_draft_branch,
    require_data_app_authoring,
)
from app.auth.data_app_viewer import can_view_data_app
from app.auth.dependencies import get_current_user, reject_keboola_header_credential
from app.services.data_app_code import reload_draft
from src.audit_helpers import log_safe
from src.data_apps import code_store
from src.data_apps.git_repos import LIVE_REF, resolve_ref
from src.repositories import RequiresPostgresBackend, data_apps_repo

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_MAIN_REF = "refs/heads/main"

RefKind = Literal["draft", "live", "main", "deployment", "sha"]


@dataclass
class ResolvedRef:
    repo_slug: str
    sha: str
    kind: RefKind
    label: str


class CodeLimitsOut(BaseModel):
    open_max_bytes: int
    upload_max_file_bytes: int
    upload_max_bytes: int
    upload_max_files: int


class CodeEntryOut(BaseModel):
    path: str
    size: int
    binary: bool
    status: Literal["A", "M", "D"] | None = None


class CodeTreeOut(BaseModel):
    ref: str
    sha: str
    base_sha: str | None = None
    entries: list[CodeEntryOut]
    truncated: bool
    limits: CodeLimitsOut


class CodeFileOut(BaseModel):
    path: str
    sha: str
    size: int
    binary: bool
    too_large: bool
    text: str | None = None


class CommitOut(BaseModel):
    sha: str
    author_name: str
    at: datetime
    message: str
    files: list[str]
    agent: bool


class CodeFileChangeOut(BaseModel):
    path: str
    status: Literal["A", "M", "D", "R"]
    added: int
    removed: int
    binary: bool
    old_path: str | None = None
    authors: list[str]
    agent: bool


class BehindOut(BaseModel):
    count: int
    deployed_at: datetime | None = None
    deployed_by: str | None = None
    live_sha: str
    commits: list[CommitOut]


class CodeChangesOut(BaseModel):
    base_sha: str
    head_sha: str
    files: list[CodeFileChangeOut]
    commits: list[CommitOut]
    undeployed_main: list[CommitOut]
    behind: BehindOut | None = None


def _ref_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="ref_not_found")


def _repo_slug(row: dict) -> str:
    if row.get("is_draft") and row.get("parent_app_id"):
        parent = data_apps_repo().get(row["parent_app_id"])
        if not parent:
            raise HTTPException(status_code=404, detail="data_app_not_found")
        return parent["slug"]
    return row["slug"]


def _app_row(row: dict) -> dict:
    if row.get("is_draft") and row.get("parent_app_id"):
        parent = data_apps_repo().get(row["parent_app_id"])
        if not parent:
            raise HTTPException(status_code=404, detail="data_app_not_found")
        return parent
    return row


def _live_or_main(repo_slug: str) -> tuple[str, str] | None:
    live = resolve_ref(repo_slug, LIVE_REF)
    if live:
        return live, "live"
    main = resolve_ref(repo_slug, _MAIN_REF)
    if main:
        return main, "main"
    return None


def resolve_code_ref(row: dict, ref: str | None, *, user_id: str) -> ResolvedRef:
    repo_slug = _repo_slug(row)
    is_draft = bool(row.get("is_draft"))
    if not ref:
        if is_draft:
            sha = resolve_ref(repo_slug, f"refs/heads/{row.get('draft_branch') or ''}")
            if not sha:
                raise _ref_not_found()
            return ResolvedRef(repo_slug, sha, "draft", row["slug"])
        found = _live_or_main(repo_slug)
        if not found:
            raise _ref_not_found()
        return ResolvedRef(repo_slug, found[0], found[1], found[1])  # type: ignore[arg-type]
    if ref == "live":
        sha = resolve_ref(repo_slug, LIVE_REF)
        if not sha:
            raise _ref_not_found()
        return ResolvedRef(repo_slug, sha, "live", "live")
    if ref == "main":
        sha = resolve_ref(repo_slug, _MAIN_REF)
        if not sha:
            raise _ref_not_found()
        return ResolvedRef(repo_slug, sha, "main", "main")
    if ref.startswith("deployment:"):
        deployment_id = ref.split(":", 1)[1]
        from src.repositories import data_app_deployments_repo

        try:
            record = data_app_deployments_repo().get(_app_row(row)["id"], deployment_id) if deployment_id else None
        except RequiresPostgresBackend:
            record = None
        sha = (record or {}).get("sha") or ""
        if not sha or not resolve_ref(repo_slug, sha):
            raise _ref_not_found()
        return ResolvedRef(repo_slug, sha, "deployment", ref)
    if _SHA_RE.match(ref):
        if not resolve_ref(repo_slug, ref):
            raise _ref_not_found()
        return ResolvedRef(repo_slug, ref, "sha", ref)
    parent = _app_row(row)
    for draft in data_apps_repo().list_drafts(parent["id"]):
        if draft["slug"] != ref:
            continue
        if not can_view_data_app(user_id, draft):
            break
        sha = resolve_ref(repo_slug, f"refs/heads/{draft.get('draft_branch') or ''}")
        if not sha:
            break
        return ResolvedRef(repo_slug, sha, "draft", ref)
    raise _ref_not_found()


def _gate(slug: str, user: dict) -> dict:
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    if not can_view_data_app(user["id"], row):
        raise HTTPException(status_code=403, detail="forbidden")
    _reject_linked(row)
    if row.get("repo_mode") == "external":
        raise HTTPException(status_code=409, detail="external_repo")
    return row


def _audit(user: dict, slug: str, params: dict[str, Any]) -> None:
    log_safe(user_id=user["id"], action="data_app.code.read", resource=f"data_app:{slug}", params=params)


def _upload_max_files(cfg: dict) -> int:
    return min(int(cfg["code_upload_max_files"]), code_store.MAX_COMMIT_OPS)


def _limits(cfg: dict) -> CodeLimitsOut:
    return CodeLimitsOut(
        open_max_bytes=int(cfg["code_open_max_bytes"]),
        upload_max_file_bytes=int(cfg["code_upload_max_file_bytes"]),
        upload_max_bytes=int(cfg["code_upload_max_bytes"]),
        upload_max_files=_upload_max_files(cfg),
    )


def _commit_out(c: code_store.CommitInfo) -> CommitOut:
    return CommitOut(sha=c.sha, author_name=c.author_name, at=c.at, message=c.message, files=c.files, agent=c.agent)


def _store_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except code_store.CodeStoreError:
        raise HTTPException(status_code=404, detail="ref_not_found") from None


@router.get("/{slug}/code/tree", response_model=CodeTreeOut)
def get_code_tree(slug: str, ref: str | None = None, base: str | None = None, user: dict = Depends(get_current_user)):
    row = _gate(slug, user)
    cfg = _effective_config()
    head = resolve_code_ref(row, ref, user_id=user["id"])
    base_sha: str | None = None
    if base:
        base_sha = resolve_code_ref(row, base, user_id=user["id"]).sha
    elif head.kind == "draft":
        found = _live_or_main(head.repo_slug)
        if found:
            base_sha = _store_call(code_store.merge_base, head.repo_slug, head.sha, found[0])
    max_entries = int(cfg["code_tree_max_entries"])
    listing = _store_call(code_store.list_tree, head.repo_slug, head.sha, max_entries=max_entries)
    status: dict[str, str] = {}
    deleted: list[str] = []
    if base_sha:
        for change in _store_call(code_store.changes, head.repo_slug, base_sha, head.sha):
            if change.status == "D":
                deleted.append(change.path)
            elif change.status == "R":
                status[change.path] = "A"
                if change.old_path:
                    deleted.append(change.old_path)
            else:
                status[change.path] = change.status
    entries = [
        CodeEntryOut(path=e.path, size=e.size, binary=e.binary, status=status.get(e.path)) for e in listing.entries
    ]
    entries.extend(CodeEntryOut(path=p, size=0, binary=False, status="D") for p in deleted)
    truncated = listing.truncated or len(entries) > max_entries
    _audit(user, slug, {"ref": ref or ""})
    return CodeTreeOut(
        ref=head.label,
        sha=head.sha,
        base_sha=base_sha,
        entries=entries[:max_entries],
        truncated=truncated,
        limits=_limits(cfg),
    )


@router.get("/{slug}/code/file", response_model=CodeFileOut)
def get_code_file(slug: str, path: str, ref: str | None = None, user: dict = Depends(get_current_user)):
    row = _gate(slug, user)
    try:
        clean = code_store.safe_path(path)
    except code_store.UnsafePath as exc:
        raise HTTPException(status_code=400, detail=exc.code) from None
    cfg = _effective_config()
    head = resolve_code_ref(row, ref, user_id=user["id"])
    try:
        content = code_store.read_file(head.repo_slug, head.sha, clean, max_bytes=int(cfg["code_open_max_bytes"]))
    except code_store.CodeStoreError:
        content = None
    if content is None:
        raise HTTPException(status_code=404, detail="path_not_found")
    _audit(user, slug, {"ref": ref or "", "path": clean})
    return CodeFileOut(
        path=content.path,
        sha=head.sha,
        size=content.size,
        binary=content.binary,
        too_large=content.too_large,
        text=content.text,
    )


def _behind(row: dict, head: ResolvedRef, repo_slug: str) -> BehindOut | None:
    if head.kind != "draft":
        return None
    main = resolve_ref(repo_slug, _MAIN_REF)
    if not main:
        return None
    missing = _store_call(code_store.commits_between, repo_slug, head.sha, main)
    if not missing:
        return None
    live = _live_or_main(repo_slug)
    live_sha = live[0] if live else main
    deployed_at = None
    deployed_by = None
    parent = _app_row(row)
    from src.repositories import data_app_deployments_repo

    try:
        for dep in data_app_deployments_repo().list_for_app(parent["id"], limit=20):
            if dep.get("mode") == "prod" and dep.get("state") == "succeeded":
                deployed_at = dep.get("finished_at") or dep.get("started_at")
                deployed_by = dep.get("triggered_by")
                break
    except RequiresPostgresBackend:
        pass
    return BehindOut(
        count=len(missing),
        deployed_at=deployed_at,
        deployed_by=deployed_by,
        live_sha=live_sha,
        commits=[_commit_out(c) for c in missing],
    )


@router.get("/{slug}/code/changes", response_model=CodeChangesOut)
def get_code_changes(
    slug: str, base: str | None = None, head: str | None = None, user: dict = Depends(get_current_user)
):
    row = _gate(slug, user)
    head_ref = resolve_code_ref(row, head, user_id=user["id"])
    repo_slug = head_ref.repo_slug
    live = _live_or_main(repo_slug)
    if base:
        base_sha = resolve_code_ref(row, base, user_id=user["id"]).sha
    elif live:
        base_sha = _store_call(code_store.merge_base, repo_slug, head_ref.sha, live[0]) or _EMPTY_TREE
    else:
        base_sha = _EMPTY_TREE
    changed = _store_call(code_store.changes, repo_slug, base_sha, head_ref.sha)
    commits = _store_call(
        code_store.commits_between, repo_slug, None if base_sha == _EMPTY_TREE else base_sha, head_ref.sha
    )
    authors: dict[str, list[str]] = {}
    agent_paths: set[str] = set()
    for commit in commits:
        for path in commit.files:
            names = authors.setdefault(path, [])
            if commit.author_name not in names:
                names.append(commit.author_name)
            if commit.agent:
                agent_paths.add(path)
    files = [
        CodeFileChangeOut(
            path=c.path,
            status=c.status,
            added=c.added,
            removed=c.removed,
            binary=c.binary,
            old_path=c.old_path,
            authors=authors.get(c.path, []),
            agent=c.path in agent_paths,
        )
        for c in changed
    ]
    undeployed: list[CommitOut] = []
    main = resolve_ref(repo_slug, _MAIN_REF)
    live_ref = resolve_ref(repo_slug, LIVE_REF)
    if main and live_ref and main != live_ref:
        undeployed = [_commit_out(c) for c in _store_call(code_store.commits_between, repo_slug, live_ref, main)]
    _audit(user, slug, {"ref": head or ""})
    return CodeChangesOut(
        base_sha=base_sha,
        head_sha=head_ref.sha,
        files=files,
        commits=[_commit_out(c) for c in commits],
        undeployed_main=undeployed,
        behind=_behind(row, head_ref, repo_slug),
    )


_MANIFEST_MAX_BYTES = 1024 * 1024
_MAX_OPS = code_store.MAX_COMMIT_OPS
_MESSAGE_MAX = 2000


class _PutOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["put"]
    path: str
    part: str


class _DeleteOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["delete"]
    path: str


class _MoveOp(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    op: Literal["move"]
    from_: str = Field(alias="from")
    to: str


class _RestoreOp(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    op: Literal["restore"]
    path: str
    from_: str = Field(alias="from")


class _Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: str
    message: str | None = None
    ops: list[Annotated[_PutOp | _DeleteOp | _MoveOp | _RestoreOp, Field(discriminator="op")]]


class CodeCommitOut(BaseModel):
    sha: str
    reload: Literal["restart", "none"]


def _problem(status: int, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, **extra})


class _CommitRefused(Exception):
    def __init__(self, response: JSONResponse):
        self.response = response


def _too_large(limit: int, field: str) -> _CommitRefused:
    return _CommitRefused(_problem(413, "upload_too_large", limit=limit, field=field))


class _BodyTooLarge(Exception):
    pass


def _authorize_commit(slug: str, user: dict = Depends(require_data_app_authoring)) -> tuple[dict, dict]:
    row = _gate(slug, user)
    if not row.get("is_draft") or not row.get("parent_app_id") or is_reserved_draft_branch(row.get("draft_branch")):
        raise HTTPException(status_code=409, detail="not_a_draft")
    parent = data_apps_repo().get(row["parent_app_id"])
    if not parent:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    _require_app_editor(user, parent)
    _require_owner_can_author(parent)
    return row, parent


async def _read_commit_form(
    request: Request, authorized: tuple[dict, dict] = Depends(_authorize_commit)
) -> FormData | JSONResponse:
    cfg = _effective_config()
    max_files = _upload_max_files(cfg)
    max_total = int(cfg["code_upload_max_bytes"])
    budget = max_total + _MANIFEST_MAX_BYTES + 64 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > budget:
        return _too_large(max_total, "total").response
    received = 0

    async def capped_receive():
        nonlocal received
        message = await request._receive()
        received += len(message.get("body", b""))
        if received > budget:
            raise _BodyTooLarge
        return message

    limited = Request(request.scope, capped_receive)
    try:
        return await limited.form(max_files=max_files + 1, max_fields=_MAX_OPS, max_part_size=_MANIFEST_MAX_BYTES)
    except _BodyTooLarge:
        return _too_large(max_total, "total").response
    except (HTTPException, MultiPartException) as exc:
        if "too many files" in str(getattr(exc, "detail", exc)).lower():
            return _too_large(max_files, "files").response
        raise HTTPException(status_code=400, detail="invalid_form") from None


def _manifest_from(form: FormData) -> _Manifest:
    raw = form.get("manifest")
    if isinstance(raw, UploadFile):
        text = raw.file.read(_MANIFEST_MAX_BYTES + 1)
        if len(text) > _MANIFEST_MAX_BYTES:
            raise HTTPException(status_code=400, detail="invalid_manifest")
    elif isinstance(raw, str):
        text = raw
    else:
        raise HTTPException(status_code=400, detail="invalid_manifest")
    try:
        return _Manifest.model_validate(json.loads(text))
    except (ValueError, ValidationError):
        raise HTTPException(status_code=400, detail="invalid_manifest") from None


def _clean(path: str) -> str:
    try:
        return code_store.safe_path(path)
    except code_store.UnsafePath as exc:
        raise HTTPException(status_code=400, detail=exc.code) from None


def _default_message(ops: list[Any], existing: Optional[Callable[[str], bool]] = None) -> str:
    if len(ops) == 1:
        op = ops[0]
        if isinstance(op, _PutOp):
            if existing is not None and not existing(op.path):
                return f"Added {op.path}"
            return f"Edited {op.path}"
        if isinstance(op, _DeleteOp):
            return f"Deleted {op.path}"
        if isinstance(op, _MoveOp):
            return f"Renamed {op.from_} to {op.to}"
        return f"Restored {op.path}"
    if all(isinstance(op, _PutOp) for op in ops):
        return f"Added {len(ops)} files"
    return f"Changed {len(ops)} files"


def _exists_at(repo_slug: str, base: str, path: str) -> bool:
    try:
        return code_store.read_file(repo_slug, base, path, max_bytes=0) is not None
    except code_store.CodeStoreError:
        return True


def _identity(user: dict) -> tuple[str, str]:
    email = re.sub(r"[<>\r\n\x00]", "", str(user.get("email") or "")).strip()
    name = re.sub(r"[<>\r\n\x00]", "", str(user.get("name") or "")).strip() or email or "Agnes user"
    return name, email or "user@agnes.invalid"


@router.post(
    "/{slug}/code/commit",
    response_model=CodeCommitOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
def commit_code(
    slug: str,
    form: FormData | JSONResponse = Depends(_read_commit_form),
    authorized: tuple[dict, dict] = Depends(_authorize_commit),
    user: dict = Depends(require_data_app_authoring),
):
    if isinstance(form, JSONResponse):
        return form
    try:
        return _run_commit(slug, form, user, *authorized)
    except _CommitRefused as refused:
        return refused.response


def _run_commit(slug: str, form: FormData, user: dict, row: dict, parent: dict):
    cfg = _effective_config()
    manifest = _manifest_from(form)
    if not _SHA_RE.match(manifest.base):
        raise HTTPException(status_code=400, detail="invalid_base")
    if not manifest.ops or len(manifest.ops) > _MAX_OPS:
        raise HTTPException(status_code=400, detail="invalid_manifest")
    max_file = int(cfg["code_upload_max_file_bytes"])
    max_total = int(cfg["code_upload_max_bytes"])
    max_files = _upload_max_files(cfg)
    uploads = [v for k, v in form.multi_items() if k != "manifest" and isinstance(v, UploadFile)]
    if len(uploads) > max_files:
        raise _too_large(max_files, "files")
    store_ops: list[code_store.Op] = []
    puts = deletes = moves = restores = 0
    total = 0
    for op in manifest.ops:
        if isinstance(op, _PutOp):
            op.path = _clean(op.path)
            part = form.get(op.part) if op.part != "manifest" else None
            if not isinstance(part, UploadFile):
                raise HTTPException(status_code=400, detail="missing_part")
            size = part.size if part.size is not None else 0
            if size > max_file:
                raise _too_large(max_file, "file")
            total += size
            if total > max_total:
                raise _too_large(max_total, "total")
            part.file.seek(0)
            store_ops.append(code_store.Put(op.path, part.file.read()))
            puts += 1
        elif isinstance(op, _DeleteOp):
            op.path = _clean(op.path)
            store_ops.append(code_store.Delete(op.path))
            deletes += 1
        elif isinstance(op, _MoveOp):
            op.from_, op.to = _clean(op.from_), _clean(op.to)
            store_ops.append(code_store.Move(op.from_, op.to))
            moves += 1
        else:
            op.path = _clean(op.path)
            if not _SHA_RE.match(op.from_):
                raise HTTPException(status_code=400, detail="invalid_manifest")
            store_ops.append(code_store.Restore(op.path, op.from_))
            restores += 1
    message = " ".join((manifest.message or "").split())[:_MESSAGE_MAX] or _default_message(
        list(manifest.ops), lambda path: _exists_at(parent["slug"], manifest.base, path)
    )
    name, email = _identity(user)
    try:
        sha = code_store.write_commit(
            parent["slug"],
            row.get("draft_branch") or "",
            base=manifest.base,
            ops=store_ops,
            author_name=name,
            author_email=email,
            message=message,
        )
    except code_store.StaleBase as exc:
        return _problem(409, "stale_base", paths=exc.paths)
    except code_store.BranchMoved:
        return _problem(409, "draft_moved")
    except code_store.UnsafePath as exc:
        raise HTTPException(status_code=400, detail=exc.code) from None
    except code_store.CodeStoreError:
        raise HTTPException(status_code=400, detail="invalid_commit") from None
    log_safe(
        user_id=user["id"],
        action="data_app.code.save",
        resource=f"data_app:{slug}",
        params={"puts": puts, "deletes": deletes, "moves": moves, "restores": restores, "sha": sha},
    )
    return CodeCommitOut(sha=sha, reload=reload_draft(row, actor_id=user["id"]))


class _TakeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    take: Literal["mine", "live"]


class _ContentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str


class CodeUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: str
    main: str
    resolutions: dict[str, _TakeIn | _ContentIn] = Field(default_factory=dict)


class CodeUpdateOut(BaseModel):
    sha: str
    merged: list[str]
    reload: Literal["restart", "none"]


class ConflictOut(BaseModel):
    path: str
    kind: Literal["content", "binary", "delete_modify"]
    base: str | None
    mine: str | None
    live: str | None


@router.post(
    "/{slug}/code/update",
    response_model=CodeUpdateOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
def update_code_from_live(
    slug: str,
    body: CodeUpdateIn,
    authorized: tuple[dict, dict] = Depends(_authorize_commit),
    user: dict = Depends(require_data_app_authoring),
):
    row, parent = authorized
    cfg = _effective_config()
    if not _SHA_RE.match(body.base) or not _SHA_RE.match(body.main):
        raise HTTPException(status_code=400, detail="invalid_base")
    max_file = int(cfg["code_upload_max_file_bytes"])
    resolutions: dict[str, code_store.Resolution] = {}
    for path, choice in body.resolutions.items():
        try:
            cleaned = code_store.safe_path(path, allow_env=True)
        except code_store.UnsafePath as exc:
            raise HTTPException(status_code=400, detail=exc.code) from None
        if isinstance(choice, _TakeIn):
            resolutions[cleaned] = "theirs" if choice.take == "live" else "mine"
            continue
        data = choice.content.encode("utf-8")
        if len(data) > max_file:
            return _problem(413, "upload_too_large", limit=max_file, field="file")
        resolutions[cleaned] = data
    name, email = _identity(user)
    try:
        result = code_store.merge_main(
            parent["slug"],
            row.get("draft_branch") or "",
            base=body.base,
            main=body.main,
            resolutions=resolutions,
            author_name=name,
            author_email=email,
            open_max_bytes=int(cfg["code_open_max_bytes"]),
        )
    except code_store.BranchMoved:
        return _problem(409, "draft_moved")
    except code_store.UnsafePath as exc:
        raise HTTPException(status_code=400, detail=exc.code) from None
    except code_store.CodeStoreError:
        raise HTTPException(status_code=400, detail="invalid_update") from None
    if result.sha is None:
        return _problem(
            409,
            "update_conflicts",
            conflicts=[
                ConflictOut(path=c.path, kind=c.kind, base=c.base, mine=c.mine, live=c.theirs).model_dump()
                for c in result.conflicts
            ],
            merged=result.merged,
        )
    log_safe(
        user_id=user["id"],
        action="data_app.code.update",
        resource=f"data_app:{slug}",
        params={"merged": len(result.merged), "resolved": len(resolutions), "sha": result.sha},
    )
    return CodeUpdateOut(sha=result.sha, merged=result.merged, reload=reload_draft(row, actor_id=user["id"]))
