from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from uuid import UUID


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".migration-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_unavailable_source(approval, candidate, instance, capture_id):
    if not isinstance(approval, dict) or approval.get("accepted") is not True:
        raise ValueError("Unavailable source requires explicit operator acceptance")
    expected = {**candidate, "instance": instance, "capture_id": capture_id}
    if any(approval.get(key) != value for key, value in expected.items()):
        raise ValueError("Unavailable-source acceptance belongs to a different capture or conversation generation")
    if approval.get("reason") != "source_not_found":
        raise ValueError("Only a confirmed missing source can use retained local files")
    for key in ("accepted_by", "acceptance_reference", "evidence_reference"):
        value = approval.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 2048:
            raise ValueError("Unavailable source requires an operator, acceptance and absence evidence")


def validate_source_kind(row, receipt, candidate, instance, capture_id):
    kind = row.get("source_kind", "sandbox")
    if kind not in {"sandbox", "retained_local"} or receipt.get("source_kind", "sandbox") != kind:
        raise ValueError("Export source kind is unsupported or differs from its receipt")
    if kind == "retained_local":
        validate_unavailable_source(row.get("unavailable_source"), candidate, instance, capture_id)
    elif "unavailable_source" in row:
        raise ValueError("Unavailable-source acceptance requires a retained-local export")


def validate_exports(current, manifest, root, instance, capture_id):
    from workspace_export import verify_archive

    if manifest.get("format") not in (1, 2) or manifest.get("instance") != instance:
        raise ValueError("Expected an instance-scoped export manifest")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", manifest.get("capture_id", "")):
        raise ValueError("Invalid capture identity")
    if manifest["capture_id"] != capture_id:
        raise ValueError("Export manifest belongs to a different maintenance capture")
    rows = manifest.get("sessions", [])
    if len({row["chat_id"] for row in rows}) != len(rows):
        raise ValueError("Duplicate conversation export")
    expected = {row["chat_id"]: row for row in current}
    if {row["chat_id"] for row in rows} != set(expected):
        raise ValueError("Every migration candidate must have exactly one export")
    paths = {}
    for row in rows:
        chat_id = row["chat_id"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", chat_id):
            raise ValueError("Invalid conversation identity")
        for key in ("engine_chat_id", "history_sha256"):
            if row.get(key) != expected[chat_id][key]:
                raise ValueError("Conversation changed or export belongs to a different runtime generation")
        if row.get("archive") != chat_id + "/workspace.tar":
            raise ValueError("Unexpected archive path")
        directory = root / chat_id
        path = directory / "workspace.tar"
        if root.is_symlink() or directory.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError("Unsafe or missing workspace archive")
        if path.resolve().parent.parent != root.resolve():
            raise ValueError("Archive is outside the export directory")
        if path.stat().st_size > 128 * 1024 * 1024 or sha256(path) != row.get("archive_sha256"):
            raise ValueError("Workspace archive differs from its export manifest")
        evidence = {}
        for name in ("source.json", "manifest.json"):
            evidence_path = directory / name
            if evidence_path.is_symlink() or not evidence_path.is_file():
                raise ValueError("Unsafe or missing export evidence")
            evidence[name] = json.loads(evidence_path.read_text())
        receipt, archive_manifest = evidence["source.json"], evidence["manifest.json"]
        validate_source_kind(row, receipt, expected[chat_id], instance, capture_id)
        if row.get("source_kind", "sandbox") != "sandbox" and manifest["format"] != 2:
            raise ValueError("Unavailable sources require export manifest format 2")
        if any(receipt.get(key) != expected[chat_id][key] for key in ("chat_id", "engine_chat_id", "history_sha256")):
            raise ValueError("Export receipt belongs to a different conversation generation")
        if receipt.get("source_quiesced") is not True or archive_manifest.get("source_quiesced") is not True:
            raise ValueError("Export source was not quiesced")
        if not receipt.get("recovery_reference") or receipt["recovery_reference"] != row.get("recovery_reference"):
            raise ValueError("A matching retained recovery reference is required")
        if archive_manifest.get("format") != 1 or archive_manifest.get("archive_sha256") != row["archive_sha256"]:
            raise ValueError("Archive evidence differs from the sealed index")
        verify_archive(path, archive_manifest["entries"])
        paths[chat_id] = path
    return paths


def candidates(repo):
    from app.chat.runtime_handoff import (
        ENGINE_REF_PREFIX,
        engine_chat_key,
        runtime_state,
    )
    from app.chat.runtime_workspace import revision

    result = []
    for session in repo.list_runtime_migration_sessions():
        state = runtime_state(session.id)
        try:
            UUID(session.id)
            engine_born = True
        except ValueError:
            engine_born = False
        if (
            str(session.sandbox_id or "").startswith(ENGINE_REF_PREFIX)
            or state.get("runtime") == "kai-agent"
            or (engine_born and state.get("runtime") != "docker")
        ):
            result.append(
                {
                    "chat_id": session.id,
                    "engine_chat_id": engine_chat_key(session.id),
                    "history_sha256": revision(repo, session),
                }
            )
    return sorted(result, key=lambda row: row["chat_id"])


def main():
    parser = argparse.ArgumentParser(
        description="Inventory or import all stopped conversations with complete export coverage"
    )
    parser.add_argument("--instance", required=True)
    parser.add_argument("--capture-id", required=True)
    parser.add_argument("--inventory", action="store_true")
    parser.add_argument("--exports", type=Path)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--writers-stopped", action="store_true")
    args = parser.parse_args()
    from app.chat.persistence import ChatRepository
    from app.chat.runtime_workspace import (
        import_workspace_archive,
        prepared_revision,
        revision,
    )
    from app.coordination.factory import coordination
    from src.repositories import use_pg

    if not use_pg():
        raise ValueError("Preparation requires Postgres persistence")
    repo = ChatRepository(None)
    if repo._sessions_pg is None:
        raise ValueError("Postgres persistence is unavailable")
    current = candidates(repo)
    if args.inventory:
        print(json.dumps(current))
        return
    if not args.exports or not args.journal or not args.writers_stopped:
        raise ValueError("Import requires an export directory, journal and stopped writers")
    manifest_path = args.exports / "index.json"
    manifest = json.loads(manifest_path.read_text())
    paths = validate_exports(current, manifest, args.exports, args.instance, args.capture_id)
    identity = sha256(manifest_path)
    state = (
        json.loads(args.journal.read_text())
        if args.journal.exists()
        else {"manifest_sha256": identity, "completed": {}}
    )
    if state.get("manifest_sha256") != identity:
        raise ValueError("Resume requires the original immutable export manifest")
    for row in current:
        chat_id = row["chat_id"]
        session = repo.get_session(chat_id)
        if coordination().lease_owner("chat:" + chat_id) is not None:
            raise ValueError("A conversation still has an active owner")
        if revision(repo, session) != row["history_sha256"]:
            raise ValueError("A conversation changed after validation")
        if chat_id in state["completed"]:
            prepared_revision(repo, session)
            continue
        state["in_progress"] = chat_id
        atomic_json(args.journal, state)
        files = import_workspace_archive(session, repo, paths[chat_id])
        prepared_revision(repo, session)
        if revision(repo, session) != row["history_sha256"]:
            raise ValueError("Conversation history changed during import")
        exported = next(item for item in manifest["sessions"] if item["chat_id"] == chat_id)
        state["completed"][chat_id] = {
            "files": files,
            "archive_sha256": sha256(paths[chat_id]),
            "source_kind": exported.get("source_kind", "sandbox"),
        }
        if "unavailable_source" in exported:
            state["completed"][chat_id]["unavailable_source"] = exported["unavailable_source"]
        state.pop("in_progress", None)
        atomic_json(args.journal, state)
    if candidates(repo) != current:
        raise ValueError("Conversation inventory changed during import")
    state["accepted_unavailable_sources"] = [
        row["chat_id"] for row in manifest["sessions"] if "unavailable_source" in row
    ]
    state["verified_complete"] = True
    state["history_inventory_sha256"] = hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()
    atomic_json(args.journal, state)
    print(
        json.dumps(
            {
                "verified_complete": True,
                "conversations": len(current),
                "accepted_unavailable_sources": state["accepted_unavailable_sources"],
                "manifest_sha256": identity,
                "history_inventory_sha256": state["history_inventory_sha256"],
            }
        )
    )


if __name__ == "__main__":
    main()
