from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.instance_config import with_brand
from src.data_apps import code_store
from src.data_apps.git_repos import resolve_ref
from src.knowledge_repository.receive import parse

logger = logging.getLogger(__name__)

HEADS_TTL_S = 7 * 24 * 3600
EDITS_TIMEOUT_S = 2.0
_BRANCH_REF = "refs/heads/"
_NOTE_MAX_LINES = 20
_FIELD_MAX = 200


@dataclass(frozen=True)
class PersonEdit:
    draft: str
    author: str
    path: str
    added: int
    removed: int
    head: str


def heads_key(chat_id: str) -> str:
    return f"chat-app-heads:{chat_id}"


def _load(chat_id: str) -> dict[str, str]:
    raw = coordination().kv_get(heads_key(chat_id))
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


def _store(chat_id: str, heads: dict[str, str]) -> None:
    coordination().kv_set(heads_key(chat_id), json.dumps(heads, sort_keys=True), ttl_s=HEADS_TTL_S)


def _drafts_by_branch(repo_slug: str) -> dict[str, str]:
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    parent = repo.get_by_slug(repo_slug)
    if parent is None or parent.get("is_draft"):
        return {}
    return {
        d["draft_branch"]: d["slug"]
        for d in repo.list_drafts(parent["id"])
        if d.get("draft_branch") and d.get("trashed_at") is None
    }


def _landed(repo_slug: str, ref: str, sha: str) -> bool:
    try:
        head = resolve_ref(repo_slug, ref)
        return head is not None and (head == sha or code_store.is_ancestor(repo_slug, sha, head))
    except code_store.CodeStoreError:
        return False


def landed_branches(repo_slug: str, body: bytes) -> dict[str, str]:
    try:
        commands = parse(body).commands
        return {
            c.ref[len(_BRANCH_REF) :]: c.new
            for c in commands
            if c.ref.startswith(_BRANCH_REF) and set(c.new) != {"0"} and _landed(repo_slug, c.ref, c.new)
        }
    except Exception:
        logger.debug("push body for %s could not be read for edit notes", repo_slug, exc_info=True)
        return {}


def record_agent_push(chat_id: str, repo_slug: str, pushed: dict[str, str]) -> None:
    if not pushed:
        return
    try:
        drafts = _drafts_by_branch(repo_slug)
        recorded = {f"{repo_slug}:{b}": sha for b, sha in pushed.items() if b in drafts}
        if not recorded:
            return
        heads = _load(chat_id)
        heads.update(recorded)
        _store(chat_id, heads)
    except CoordinationUnavailable:
        logger.warning("draft heads not recorded for chat %s: coordination unavailable", chat_id)
    except Exception:
        logger.warning("draft heads not recorded for chat %s", chat_id, exc_info=True)


def _names(names: list[str]) -> str:
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _edits_on(repo_slug: str, branch: str, base: str, draft: str) -> list[PersonEdit]:
    head = resolve_ref(repo_slug, _BRANCH_REF + branch)
    if head is None or head == base:
        return []
    authors: dict[str, list[str]] = {}
    for commit in reversed(code_store.commits_between(repo_slug, base, head)):
        if commit.agent:
            continue
        for path in commit.files:
            names = authors.setdefault(path, [])
            if commit.author_name not in names:
                names.append(commit.author_name)
    if not authors:
        return []
    edits = []
    for change in code_store.changes(repo_slug, base, head):
        who = authors.get(change.path) or authors.get(change.old_path or "")
        if who:
            edits.append(
                PersonEdit(
                    draft=draft,
                    author=_names(who),
                    path=change.path,
                    added=change.added,
                    removed=change.removed,
                    head=head,
                )
            )
    return edits


def edits_since(chat_id: str) -> list[PersonEdit]:
    try:
        heads = _load(chat_id)
    except CoordinationUnavailable:
        logger.warning("draft edits not read for chat %s: coordination unavailable", chat_id)
        return []
    except Exception:
        logger.warning("draft edits not read for chat %s", chat_id, exc_info=True)
        return []
    edits: list[PersonEdit] = []
    drafts: dict[str, dict[str, str]] = {}
    for key, base in heads.items():
        repo_slug, _, branch = key.partition(":")
        try:
            if repo_slug not in drafts:
                drafts[repo_slug] = _drafts_by_branch(repo_slug)
            draft = drafts[repo_slug].get(branch)
            if draft is not None:
                edits.extend(_edits_on(repo_slug, branch, base, draft))
        except Exception:
            logger.warning("draft edits not read for %s in chat %s", key, chat_id, exc_info=True)
    return edits


def _newer(repo_slug: str, recorded: str, head: str) -> bool:
    if head == recorded:
        return False
    try:
        return not code_store.is_ancestor(repo_slug, head, recorded)
    except code_store.CodeStoreError:
        return True


def mark_told(chat_id: str, edits: list[PersonEdit]) -> None:
    if not edits:
        return
    told = {e.draft: e.head for e in edits}
    try:
        heads = _load(chat_id)
        moved = False
        drafts: dict[str, dict[str, str]] = {}
        for key, recorded in heads.items():
            repo_slug, _, branch = key.partition(":")
            if repo_slug not in drafts:
                drafts[repo_slug] = _drafts_by_branch(repo_slug)
            head = told.get(drafts[repo_slug].get(branch) or "")
            if head and _newer(repo_slug, recorded, head):
                heads[key] = head
                moved = True
        if moved:
            _store(chat_id, heads)
    except CoordinationUnavailable:
        logger.warning("draft heads not moved for chat %s: coordination unavailable", chat_id)
    except Exception:
        logger.warning("draft heads not moved for chat %s", chat_id, exc_info=True)


def _plain(value: str) -> str:
    text = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    text = text.replace("[", "(").replace("]", ")")
    if len(text) > _FIELD_MAX:
        text = text[: _FIELD_MAX - 1] + "…"
    return text


def note_for(edits: list[PersonEdit]) -> str:
    lines = [
        f"- `{_plain(e.author) or 'Someone'}` saved `{_plain(e.path)}` (+{e.added} −{e.removed}) to draft {e.draft}"
        for e in edits[:_NOTE_MAX_LINES]
    ]
    if len(edits) > _NOTE_MAX_LINES:
        lines.append(f"- and {len(edits) - _NOTE_MAX_LINES} more changed files")
    return with_brand("[{brand} note, not written by the user. Since your last turn:\n") + "\n".join(lines) + "\n]\n\n"


__all__ = [
    "EDITS_TIMEOUT_S",
    "HEADS_TTL_S",
    "PersonEdit",
    "edits_since",
    "heads_key",
    "landed_branches",
    "mark_told",
    "note_for",
    "record_agent_push",
]
