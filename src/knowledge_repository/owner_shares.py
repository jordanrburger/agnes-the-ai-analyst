from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import yaml

from src.knowledge_repository import privacy, storage
from src.knowledge_repository.reader import RepositoryReader
from src.knowledge_repository.search import _LiveLabels

logger = logging.getLogger(__name__)

SCOUT_CONFIG_PATH = "scout-config.yaml"
WRITE_BACK_KIND = "knowledge-repository-share-writeback"
WRITE_BACK_MESSAGE = "Stop sharing in the vault's privacy policy"
WRITE_BACK_RETRY = timedelta(minutes=2)
SERVER_EMAIL = "noreply@agnes.invalid"
SHARE_NOT_FOUND = "share_not_found"
SHARE_WIDEN = "share_widen_in_vault_only"
STOP_NOT_FOUND = "share_stop_not_found"
READ_ACTIONS = ("knowledge_repository.shared_read", "knowledge_repository.shared_searched")
MAX_READS = 500
CLEARED_DAYS = 30


class ShareRefusal(Exception):
    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


@dataclass(frozen=True)
class StopFilter:
    stops: tuple[tuple[str, str | None], ...]
    person: str | None

    def blocks_all(self, path: str) -> bool:
        return any(
            privacy.glob_match(glob, path) and (principal is None or principal == self.person)
            for glob, principal in self.stops
        )

    def scope(self, path: str, scope: Any) -> Any:
        if not self.stops or not isinstance(scope, list | tuple):
            return scope
        removed = {principal for glob, principal in self.stops if principal and privacy.glob_match(glob, path)}
        return [p for p in scope if p not in removed]

    def narrow(self, path: str, admitted: tuple[str, ...]) -> tuple[str, ...]:
        if not self.stops:
            return admitted
        if self.blocks_all(path):
            return ()
        removed = {principal for glob, principal in self.stops if principal and privacy.glob_match(glob, path)}
        return tuple(p for p in admitted if p not in removed)


def _stops_repo() -> Any:
    from src.repositories import knowledge_repository_share_stops_repo

    return knowledge_repository_share_stops_repo()


def stop_filter(reader: RepositoryReader) -> StopFilter:
    person = next((p for p in reader.principals if p.startswith("person:")), None)
    rows = _stops_repo().open_stops(reader=reader)
    return StopFilter(stops=tuple((row["glob"], row["principal"]) for row in rows), person=person)


def _users() -> Any:
    from src.repositories import users_repo

    return users_repo()


def _person(principal: str) -> dict[str, Any]:
    email = principal.partition(":")[2]
    row = _users().get_by_email_ci(email)
    active = row is not None and bool(row.get("active"))
    return {
        "principal": principal,
        "kind": "person",
        "email": email,
        "name": str(row.get("name") or row.get("email")) if row is not None and active else None,
        "known": active,
    }


def _group(principal: str, owner_id: str) -> dict[str, Any]:
    from src.repositories import user_group_members_repo, user_groups_repo

    group_id = principal.partition(":")[2]
    group = user_groups_repo().get(group_id)
    usable = group is not None and not group.get("is_system")
    members = user_group_members_repo().list_members_for_group(group_id) if usable else []
    owner_in = any(str(m.get("id")) == str(owner_id) for m in members)
    return {
        "principal": principal,
        "kind": "group",
        "name": str(group["name"]) if usable and group is not None else None,
        "known": usable and owner_in,
        "members": [
            {"name": str(m.get("name") or m.get("email") or ""), "email": str(m.get("email") or "")}
            for m in members
            if str(m.get("id")) != str(owner_id) and m.get("active", True)
        ],
    }


def _principal(principal: str, owner_id: str) -> dict[str, Any]:
    if principal.startswith("person:"):
        return _person(principal)
    if principal.startswith("group:"):
        return _group(principal, owner_id)
    return {"principal": principal, "kind": "other", "name": None, "known": False}


def _scope_list(scope: Any) -> tuple[str, ...]:
    return tuple(str(p) for p in scope) if isinstance(scope, list | tuple) else ()


def _labels(owner_id: str) -> list[dict[str, Any]]:
    from src.repositories import knowledge_repository_index_repo

    return knowledge_repository_index_repo().owner_labels(reader=RepositoryReader.owner(owner_id))


def _policy(owner_id: str) -> tuple[privacy.Policy, str | None, dict[str, tuple[str, int]]]:
    live = _LiveLabels(owner_id)
    return live.policy, live.head, live.blobs


def _excluded(label: dict[str, Any]) -> bool:
    return label.get("visibility") != "normal" or bool(label.get("local_only"))


def _note_share(label: dict[str, Any]) -> bool:
    declared = label.get("federation_scope_declared")
    return label.get("federation_source") == "frontmatter" or (
        label.get("federation_source") == "ceiling" and isinstance(declared, list) and bool(declared)
    )


def current_shares(owner_id: str) -> dict[str, Any]:
    policy, head, blobs = _policy(owner_id)
    stops = _stops_repo().open_stops(reader=RepositoryReader.owner(owner_id))
    if not policy.federation_enabled:
        return {
            "federation_enabled": False,
            "head": head,
            "mirrors_config": SCOUT_CONFIG_PATH in blobs,
            "shares": [],
            "stops_not_listed": [_stop_out(s) for s in stops],
            "cleared_stops": [
                _stop_out(s)
                for s in _stops_repo().cleared_stops(reader=RepositoryReader.owner(owner_id), days=CLEARED_DAYS)
            ],
        }
    rows = _labels(owner_id)
    folders: list[dict[str, Any]] = []
    seen: set[str] = set()
    for default in policy.federation_defaults:
        scope = _scope_list(default.scope)
        if not scope or default.glob in seen:
            continue
        seen.add(default.glob)
        folders.append({"glob": default.glob, "kind": "folder", "declared": scope, "notes": 0, "private_excluded": 0})
    for row in rows:
        path, label = row["path"], row["label"]
        first = next((d for d in policy.federation_defaults if privacy.glob_match(d.glob, path)), None)
        share = next((f for f in folders if first is not None and f["glob"] == first.glob), None)
        if share is None:
            continue
        if _excluded(label):
            share["private_excluded"] += 1
        elif not _note_share(label) and _scope_list(label.get("federation_scope")):
            share["notes"] += 1
    notes: list[dict[str, Any]] = []
    for row in rows:
        label = row["label"]
        scope = _scope_list(label.get("federation_scope"))
        if _note_share(label) and scope and not _excluded(label):
            notes.append({"glob": row["path"], "kind": "note", "declared": scope, "notes": 1, "private_excluded": 0})
    shares = []
    for share in [*folders, *notes]:
        shares.append(
            {
                "glob": share["glob"],
                "kind": share["kind"],
                "notes": share["notes"],
                "private_excluded": share["private_excluded"],
                "principals": [_principal(p, owner_id) for p in share["declared"]],
                "stops": [_stop_out(s) for s in stops if s["glob"] == share["glob"]],
            }
        )
    listed = {share["glob"] for share in shares}
    orphaned = [_stop_out(s) for s in stops if s["glob"] not in listed]
    return {
        "federation_enabled": True,
        "head": head,
        "mirrors_config": SCOUT_CONFIG_PATH in blobs,
        "shares": shares,
        "stops_not_listed": orphaned,
        "cleared_stops": [
            _stop_out(s)
            for s in _stops_repo().cleared_stops(reader=RepositoryReader.owner(owner_id), days=CLEARED_DAYS)
        ],
    }


def _stop_out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "stop_id": row["id"],
        "glob": row["glob"],
        "principal": row["principal"],
        "surface": row["surface"],
        "write_back": row["write_back"],
        "written_sha": row["written_sha"],
        "created_at": row["created_at"],
        "cleared_at": row.get("cleared_at"),
    }


def _resolve_target(person: str | None) -> str | None:
    if person is None or not person.strip():
        return None
    text = person.strip()
    if text.lower().startswith("group:"):
        return "group:" + text.partition(":")[2].strip()
    if text.lower().startswith("person:"):
        text = text.partition(":")[2]
    return "person:" + text.strip().lower()


def _admitted_by_share(share: dict[str, Any], principal: str) -> bool:
    if principal in {p["principal"] for p in share["principals"]}:
        return True
    if not principal.startswith("person:"):
        return False
    email = principal.partition(":")[2]
    return any(
        str(member.get("email") or "").strip().lower() == email
        for entry in share["principals"]
        if entry["kind"] == "group" and entry["known"]
        for member in entry.get("members") or []
    )


def stop(owner_id: str, *, glob: str, person: str | None, write_back: bool, surface: str) -> tuple[dict, bool]:
    view = current_shares(owner_id)
    share = next((s for s in view["shares"] if s["glob"] == glob.strip()), None)
    if share is None:
        raise ShareRefusal(
            SHARE_NOT_FOUND,
            404,
            "Nothing you share matches that folder or note. Stop one of the shares `shares` lists, "
            "with its glob as written there; widening a share is done in your vault with scoutctl kb share",
        )
    principal = _resolve_target(person)
    if principal is not None and not _admitted_by_share(share, principal):
        raise ShareRefusal(
            SHARE_NOT_FOUND,
            404,
            "That share does not name this person or group, so there is nothing to stop",
        )
    if not write_back:
        state = "not_requested"
    elif share["kind"] != "folder":
        state = "skipped"
    elif not view["mirrors_config"]:
        state = "not_mirrored"
    else:
        state = "pending"
    row, created = _stops_repo().add(
        reader=RepositoryReader.owner(owner_id),
        glob=share["glob"],
        principal=principal,
        surface=surface,
        write_back=state,
    )
    if row["write_back"] == "pending":
        enqueue_write_back(owner_id)
    return _stop_out(row), created


def clear_stop(owner_id: str, stop_id: str) -> dict[str, Any]:
    from src.knowledge_repository.locks import writer_lock

    lock = writer_lock(owner_id)
    if not lock.acquire(timeout=30):
        raise ShareRefusal("repository_busy", 409, "Agnes is writing to your repository; try again")
    try:
        row = _stops_repo().clear(reader=RepositoryReader.owner(owner_id), stop_id=stop_id)
    finally:
        lock.release()
    if row is None:
        raise ShareRefusal(STOP_NOT_FOUND, 404, "You have no open stop with that id")
    return _stop_out(row)


def _share_since(owner_id: str, principal: str, cache: dict[str, datetime | None]) -> datetime | None:
    if principal not in cache:
        first = storage.first_commit_time_with(owner_id, principal) if storage.head(owner_id) else None
        cache[principal] = _parse_time(first)
    return cache[principal]


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _joined_after(owner_id: str, admitted_by: Any, member_since: Any, cache: dict[str, datetime | None]) -> bool:
    if not isinstance(admitted_by, str) or not admitted_by.startswith("group:") or not isinstance(member_since, dict):
        return False
    joined = _parse_time(member_since.get(admitted_by))
    shared_at = _share_since(owner_id, admitted_by, cache)
    return joined is not None and shared_at is not None and joined >= shared_at + timedelta(seconds=1)


def _params(row: dict[str, Any]) -> dict[str, Any]:
    import json

    value = row.get("params")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _cursor(value: str | None) -> tuple[datetime, str] | None:
    if value is None:
        return None
    stamp, sep, row_id = value.partition("|")
    parsed = _parse_time(stamp)
    if not sep or parsed is None or not row_id:
        raise ShareRefusal("invalid_cursor", 422, "That cursor is not one share-reads returned")
    return parsed, row_id


def share_reads(
    owner_id: str, *, since: datetime | None, cursor: str | None = None, person: str | None, limit: int
) -> dict[str, Any]:
    from src.repositories import audit_repo

    reader_id: str | None = None
    if person:
        row = _users().get_by_email_ci(person.strip()) if "@" in person else _users().get_by_id(person.strip())
        if row is None:
            return {"reads": [], "truncated": False, "next_cursor": None}
        reader_id = str(row["id"])
    rows, more = audit_repo().query(
        action_in=list(READ_ACTIONS),
        resource=f"knowledge_repository:{owner_id}",
        user_id=reader_id,
        since=since,
        cursor=_cursor(cursor),
        limit=max(1, min(int(limit), MAX_READS)),
    )
    names: dict[str, dict[str, Any] | None] = {}
    cache: dict[str, datetime | None] = {}
    out: list[dict[str, Any]] = []
    for row in rows:
        params = _params(row)
        if str(params.get("owner_user_id") or "") != str(owner_id):
            continue
        who = str(params.get("reader_user_id") or row.get("user_id") or "")
        if who == str(owner_id) or not who:
            continue
        if who not in names:
            names[who] = _users().get_by_id(who)
        user = names[who] or {}
        member_since = params.get("member_since")
        base = {
            "at": row.get("timestamp"),
            "reader_name": str(user.get("name") or user.get("email") or ""),
            "reader_email": str(user.get("email") or ""),
            "surface": str(params.get("surface") or ""),
        }
        if row.get("action") == "knowledge_repository.shared_read":
            if not isinstance(params.get("path"), str):
                continue
            out.append(
                {
                    **base,
                    "path": params["path"],
                    "how": "read",
                    "admitted_by": params.get("admitted_by"),
                    "commit": params.get("commit"),
                    "joined_after_share": _joined_after(owner_id, params.get("admitted_by"), member_since, cache),
                }
            )
            continue
        for hit in params.get("hits") or []:
            if not isinstance(hit, dict) or not isinstance(hit.get("path"), str):
                continue
            out.append(
                {
                    **base,
                    "path": hit["path"],
                    "how": "shown_in_search",
                    "admitted_by": hit.get("admitted_by"),
                    "commit": hit.get("commit"),
                    "joined_after_share": _joined_after(owner_id, hit.get("admitted_by"), member_since, cache),
                }
            )
    next_cursor = f"{more[0].isoformat()}|{more[1]}" if more is not None else None
    return {"reads": out, "truncated": more is not None, "next_cursor": next_cursor}


def pending_server_commits(owner_id: str) -> int:
    return storage.server_commits_on_top(owner_id) if storage.head(owner_id) else 0


def enqueue_write_back(owner_id: str, *, run_after: datetime | None = None) -> None:
    from app.worker.registry import job_max_attempts
    from src.repositories import jobs_repo

    try:
        jobs_repo().enqueue(
            WRITE_BACK_KIND,
            {"user_id": owner_id},
            idempotency_key=f"{WRITE_BACK_KIND}:{owner_id}",
            max_attempts=job_max_attempts(WRITE_BACK_KIND),
            run_after=run_after,
        )
    except Exception:
        logger.exception("could not enqueue the share write-back job")


def _block_bounds(lines: list[str]) -> tuple[int, int, str] | None:
    privacy_at = next((i for i, line in enumerate(lines) if line.rstrip() == "privacy:"), None)
    if privacy_at is None:
        return None
    start = None
    indent = ""
    end = len(lines)
    for i in range(privacy_at + 1, len(lines)):
        line = lines[i]
        stripped = line.strip()
        if stripped and not line.startswith((" ", "\t")):
            end = i
            break
        if stripped.startswith("federation_defaults:") and start is None:
            indent = line[: len(line) - len(line.lstrip())]
            start = i
            continue
        if start is not None and stripped and not stripped.startswith("#"):
            current = line[: len(line) - len(line.lstrip())]
            if len(current) < len(indent) or (len(current) == len(indent) and not stripped.startswith("- ")):
                end = i
                break
    if start is None:
        return None
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return start, end, indent


def narrowed_defaults(entries: list[Any], stops: Iterable[tuple[str, str | None]]) -> list[Any]:
    out: list[Any] = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("glob"), str):
            out.append(entry)
            continue
        glob = entry["glob"]
        scope = entry.get("scope")
        matching = [principal for g, principal in stops if g == glob]
        if not matching:
            out.append(entry)
            continue
        if None in matching or not isinstance(scope, list):
            continue
        dropped = {str(p).lower() if str(p).lower().startswith("person:") else str(p) for p in matching}
        kept = [p for p in scope if (str(p).lower() if str(p).lower().startswith("person:") else str(p)) not in dropped]
        if kept:
            out.append({**entry, "scope": kept})
    return out


def rewrite_config(text: str, stops: Iterable[tuple[str, str | None]]) -> str | None:
    try:
        before = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if not isinstance(before, dict) or not isinstance(before.get("privacy"), dict):
        return None
    entries = before["privacy"].get("federation_defaults")
    if not isinstance(entries, list):
        return None
    wanted = narrowed_defaults(entries, list(stops))
    if wanted == entries:
        return text
    lines = text.splitlines(keepends=True)
    bounds = _block_bounds(lines)
    if bounds is None:
        return None
    start, end, indent = bounds
    newline = "\r\n" if lines[start].endswith("\r\n") else "\n"
    if wanted:
        items = [
            f"{indent}  - {yaml.safe_dump(entry, default_flow_style=True, sort_keys=False, width=10_000).strip()}{newline}"
            for entry in wanted
        ]
        block = [f"{indent}federation_defaults:{newline}", *items]
    else:
        block = [f"{indent}federation_defaults: []{newline}"]
    after_text = "".join([*lines[:start], *block, *lines[end:]])
    try:
        after = yaml.safe_load(after_text)
    except yaml.YAMLError:
        return None
    expected = {**before, "privacy": {**before["privacy"], "federation_defaults": wanted}}
    return after_text if after == expected else None


def _take_lease(owner_id: str, holder: str) -> bool | None:
    from src.knowledge_repository import lease, service

    try:
        if not lease.status(owner_id).get("enforced"):
            return False
        lease.hold_for_server(owner_id, holder_ref=holder, holder_label="Agnes: stop sharing")
    except service.RepositoryRefusal:
        return None
    return True


def run_write_back(payload: dict) -> dict:
    from src.knowledge_repository import lease, service
    from src.knowledge_repository.locks import writer_lock
    from src.repositories import knowledge_repositories_repo

    owner_id = str(payload.get("user_id") or "")
    if not owner_id:
        raise RuntimeError(f"{WRITE_BACK_KIND}: payload needs a user_id")
    repo = _stops_repo()
    pending = repo.pending_write_back(owner_id)
    if not pending:
        return {"written": 0}
    ids = [s["id"] for s in pending]
    holder = f"{lease.SERVER_HOLDER_PREFIX}share-writeback"
    held = _take_lease(owner_id, holder)
    if held is None:
        return {"written": 0, "retry": True}
    lock = writer_lock(owner_id)
    sha: str | None = None
    try:
        if not lock.acquire(timeout=30):
            return {"written": 0, "retry": True}
        try:
            pending = repo.pending_write_back(owner_id)
            ids = [s["id"] for s in pending]
            if not pending:
                return {"written": 0}
            head = storage.head(owner_id)
            entry = storage.tree_blobs(owner_id, head).get(SCOUT_CONFIG_PATH) if head else None
            if head is None or entry is None:
                repo.mark_write_back(owner_id, ids, "not_mirrored", None)
                return {"written": 0, "not_mirrored": len(ids)}
            text = storage.read_blob(owner_id, entry[0]).decode("utf-8", errors="strict")
            new_text = rewrite_config(text, [(s["glob"], s["principal"]) for s in pending])
            if new_text is None:
                repo.mark_write_back(owner_id, ids, "skipped", None)
                return {"written": 0, "skipped": len(ids)}
            if new_text == text:
                repo.mark_write_back(owner_id, ids, "written", head)
                return {"written": len(ids), "commit": head}
            sha = storage.replace_in_head(
                owner_id, SCOUT_CONFIG_PATH, new_text.encode("utf-8"), WRITE_BACK_MESSAGE, head
            )
            knowledge_repositories_repo().set_head(
                owner_id, head_sha=storage.head(owner_id), size_bytes=storage.size_bytes(owner_id)
            )
        finally:
            lock.release()
    except UnicodeDecodeError:
        repo.mark_write_back(owner_id, ids, "skipped", None)
        return {"written": 0, "skipped": len(ids)}
    finally:
        if held:
            lease.release_for_server(owner_id, holder_ref=holder)
    repo.mark_write_back(owner_id, ids, "written", sha)
    service.head_moved(owner_id)
    return {"written": len(ids), "commit": sha}
