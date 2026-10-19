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
    parser.add_argument("--chat-id")
    parser.add_argument("--archive", type=Path, help="Complete workspace tar collected from the stopped source sandbox")
    parser.add_argument(
        "--source-quiesced",
        action="store_true",
        help="Confirm all chat producers and source sandbox writers are stopped",
    )
    args = parser.parse_args(argv)
    if args.inventory and (args.chat_id or args.archive):
        parser.error("--inventory cannot be combined with --chat-id or --archive")
    if not args.inventory and (not args.chat_id or not args.archive or not args.source_quiesced):
        parser.error("import requires --chat-id, --archive and --source-quiesced")

    from app.chat.config import load_chat_config
    from app.chat.persistence import ChatRepository
    from app.chat.runtime_handoff import ENGINE_REF_PREFIX, engine_chat_key, runtime_state
    from app.chat.runtime_workspace import WorkspaceTransferError, import_workspace_archive
    from app.secrets import _state_dir
    from src.repositories import chat_session_repo, use_pg

    try:
        if load_chat_config(_state_dir() / "instance.yaml").provider != "kai-agent":
            raise WorkspaceTransferError("Prepare the migration while chat.provider is still kai-agent")
        pg = use_pg()
        repo = ChatRepository(None) if pg else chat_session_repo()
        if pg and repo._sessions_pg is None:
            raise WorkspaceTransferError("Postgres chat persistence could not be initialized")
        if args.inventory:
            from uuid import UUID

            rows = []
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
                    rows.append({"chat_id": session.id, "engine_chat_id": engine_chat_key(session.id)})
            print(json.dumps(rows, indent=2))
            return 0
        session = repo.get_session(args.chat_id)
        if session is None:
            raise WorkspaceTransferError("Conversation does not exist")
        from app.coordination.factory import coordination

        if coordination().lease_owner(f"chat:{session.id}") is not None:
            raise WorkspaceTransferError(
                "Conversation still has a live gateway owner; stop writers before preparing it"
            )
        count = import_workspace_archive(session, repo, args.archive)
        print(json.dumps({"chat_id": session.id, "prepared": True, "files": count}))
        return 0
    except (WorkspaceTransferError, OSError, ValueError) as exc:
        print(f"Runtime migration was not prepared: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
