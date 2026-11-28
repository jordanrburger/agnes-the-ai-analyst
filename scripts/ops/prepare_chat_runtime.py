from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare one stopped Kai conversation for native runtime migration")
    parser.add_argument(
        "--inventory", action="store_true", help="List conversations that may need a Kai workspace export"
    )
    parser.add_argument(
        "--background",
        action="store_true",
        help="Stage a Kai workspace while the native Postgres instance serves chats",
    )
    parser.add_argument(
        "--install-prepared",
        action="store_true",
        help="Install every prepared Kai workspace into its chat without starting a sandbox",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="With --install-prepared, verify and count without changing anything"
    )
    parser.add_argument("--chat-id")
    parser.add_argument("--archive", type=Path, help="Complete workspace tar collected from the stopped source sandbox")
    parser.add_argument(
        "--expected-engine-key",
        help="Refuse unless the conversation is still in the Kai engine period its archive was captured from",
    )
    parser.add_argument(
        "--source-quiesced",
        action="store_true",
        help="Confirm all chat producers and source sandbox writers are stopped",
    )
    args = parser.parse_args(argv)
    if args.inventory and (args.chat_id or args.archive):
        parser.error("--inventory cannot be combined with --chat-id or --archive")
    if args.dry_run and not args.install_prepared:
        parser.error("--dry-run requires --install-prepared")
    if args.install_prepared and (not args.background or args.inventory or args.chat_id or args.archive):
        parser.error("--install-prepared requires --background and cannot be combined with other actions")
    if (
        not args.inventory
        and not args.install_prepared
        and (not args.chat_id or not args.archive or not args.source_quiesced)
    ):
        parser.error("import requires --chat-id, --archive and --source-quiesced")

    from app.chat.config import load_chat_config
    from app.chat.persistence import ChatRepository
    from app.chat.runtime_handoff import ENGINE_REF_PREFIX, engine_chat_key, runtime_state
    from app.chat.runtime_workspace import (
        WorkspaceTransferError,
        background_import_refusal,
        import_workspace_archive,
        prepared,
    )
    from app.secrets import _state_dir
    from src.repositories import chat_session_repo, use_pg

    try:
        provider = load_chat_config(_state_dir() / "instance.yaml").provider
        pg = use_pg()
        if args.background:
            if provider != "docker" or not pg:
                raise WorkspaceTransferError("Background import requires chat.provider=docker and Postgres persistence")
        elif provider != "kai-agent":
            raise WorkspaceTransferError("Prepare the migration while chat.provider is still kai-agent")
        repo = ChatRepository(None) if pg else chat_session_repo()
        if pg and repo._sessions_pg is None:
            raise WorkspaceTransferError("Postgres chat persistence could not be initialized")
        if args.inventory:
            from uuid import UUID

            rows = []
            for session in repo.list_runtime_migration_sessions():
                if args.background and background_import_refusal(session) is not None:
                    continue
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
                    row = {"chat_id": session.id, "engine_chat_id": engine_chat_key(session.id)}
                    if args.background:
                        row["prepared"] = prepared(session.id)
                    rows.append(row)
            print(json.dumps(rows, indent=2))
            return 0
        if args.install_prepared:
            return _install_all(repo, dry_run=args.dry_run)
        session = repo.get_session(args.chat_id)
        if session is None:
            raise WorkspaceTransferError("Conversation does not exist")
        from app.coordination.factory import coordination

        if args.expected_engine_key is not None and engine_chat_key(session.id) != args.expected_engine_key:
            raise WorkspaceTransferError("Conversation changed Kai engine period since its export or acceptance")
        if coordination().lease_owner(f"chat:{session.id}") is not None:
            raise WorkspaceTransferError(
                "Conversation still has a live gateway owner; stop writers before preparing it"
            )
        if args.background:
            count = import_workspace_archive(session, repo, args.archive, background=True)
        else:
            count = import_workspace_archive(session, repo, args.archive)
        print(json.dumps({"chat_id": session.id, "prepared": True, "files": count}))
        return 0
    except (WorkspaceTransferError, OSError, ValueError) as exc:
        print(f"Runtime migration was not prepared: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def _install_all(repo, *, dry_run: bool) -> int:
    import os
    import socket

    from app.chat.durable_turns import owner_lease_seconds
    from app.chat.runtime_workspace import (
        WorkspaceTransferError,
        background_import_refusal,
        install_prepared,
        prepared,
    )
    from app.coordination.factory import coordination
    from src.repositories import chat_turns_repo

    owners = chat_turns_repo()
    gateway = f"prepare-chat-runtime-{socket.gethostname()}-{os.getpid()}"
    summary = {"dry_run": dry_run, "installed": 0, "files": 0, "bytes": 0, "skipped": [], "failed": []}
    for session in repo.list_runtime_migration_sessions():
        if background_import_refusal(session) is not None or not prepared(session.id):
            continue
        generation = None
        try:
            if coordination().lease_owner(f"chat:{session.id}") is not None:
                summary["skipped"].append({"chat_id": session.id, "reason": "live gateway owner"})
                continue
            if not dry_run:
                generation = owners.acquire_owner(session.id, gateway, owner_lease_seconds())
                if generation is None:
                    summary["skipped"].append({"chat_id": session.id, "reason": "live gateway owner"})
                    continue
            files, size = install_prepared(session, repo, dry_run=dry_run)
            summary["installed"] += 1
            summary["files"] += files
            summary["bytes"] += size
        except (WorkspaceTransferError, OSError, ValueError, TypeError) as exc:
            summary["failed"].append({"chat_id": session.id, "reason": f"{type(exc).__name__}: {exc}"})
        finally:
            if generation is not None:
                owners.release_owner(session.id, gateway, generation)
    print(json.dumps(summary, indent=2))
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
