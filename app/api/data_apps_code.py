from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.data_apps import _effective_config, _feature_gate, _get_row_or_404, _reject_linked
from app.auth.data_app_viewer import can_view_data_app
from app.auth.dependencies import get_current_user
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


def resolve_code_ref(row: dict, ref: str | None, *, user_id: str | None = None) -> ResolvedRef:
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
            record = data_app_deployments_repo().get(row["id"], deployment_id) if deployment_id else None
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
        if user_id is not None and not can_view_data_app(user_id, draft):
            break
        sha = resolve_ref(repo_slug, f"refs/heads/{draft.get('draft_branch') or ''}")
        if not sha:
            break
        return ResolvedRef(repo_slug, sha, "draft", ref)
    raise _ref_not_found()


def _gate(slug: str, user: dict) -> dict:
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _reject_linked(row)
    if row.get("repo_mode") == "external":
        raise HTTPException(status_code=409, detail="external_repo")
    if not can_view_data_app(user["id"], row):
        raise HTTPException(status_code=403, detail="forbidden")
    return row


def _audit(user: dict, slug: str, params: dict[str, Any]) -> None:
    log_safe(user_id=user["id"], action="data_app.code.read", resource=f"data_app:{slug}", params=params)


def _limits(cfg: dict) -> CodeLimitsOut:
    return CodeLimitsOut(
        open_max_bytes=int(cfg["code_open_max_bytes"]),
        upload_max_file_bytes=int(cfg["code_upload_max_file_bytes"]),
        upload_max_bytes=int(cfg["code_upload_max_bytes"]),
        upload_max_files=int(cfg["code_upload_max_files"]),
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
    elif head.kind == "draft" and row.get("is_draft"):
        found = _live_or_main(head.repo_slug)
        if found:
            base_sha = _store_call(code_store.merge_base, head.repo_slug, head.sha, found[0])
    listing = _store_call(code_store.list_tree, head.repo_slug, head.sha, max_entries=int(cfg["code_tree_max_entries"]))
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
    _audit(user, slug, {"ref": ref or ""})
    return CodeTreeOut(
        ref=head.label,
        sha=head.sha,
        base_sha=base_sha,
        entries=entries,
        truncated=listing.truncated,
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
