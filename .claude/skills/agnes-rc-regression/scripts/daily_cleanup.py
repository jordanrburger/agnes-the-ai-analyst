import argparse
import json
import os
import sys
from pathlib import Path

import httpx


def listed(response: httpx.Response, key: str, what: str) -> list[dict]:
    if response.status_code != 200:
        sys.exit(f"{what}: HTTP {response.status_code}, nothing deleted from here on")
    return as_list(response.json(), key)


def as_list(body: object, key: str) -> list[dict]:
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        return list(body.get(key) or body.get("items") or body.get("data") or [])
    return []


def persona_objects(base: str, label: str, persona: dict, delete: bool) -> tuple[list[str], int]:
    log: list[str] = []
    if not persona.get("session_token"):
        return [f"{label}: never signed in, nothing it could have created"], 0
    left = 0
    headers = {"Authorization": f"Bearer {persona['session_token']}"}
    with httpx.Client(base_url=base, timeout=60, headers=headers) as client:
        for session in listed(
            client.get("/api/chat/sessions", params={"all": "true"}), "sessions", f"list {label} conversations"
        ):
            sid = session.get("id") or session.get("chat_id")
            status = client.delete(f"/api/chat/sessions/{sid}/permanent").status_code if delete else "dry run"
            log.append(f"{label} conversation {sid}: {status}")
        seen = set()
        mine = {"view": "mine", "owner": persona["user_id"]}
        for params in ({**mine, "status": "trashed"}, mine):
            for artifact in listed(client.get("/api/artifacts", params=params), "data", f"list {label} artifacts"):
                if artifact["id"] in seen:
                    continue
                seen.add(artifact["id"])
                if artifact.get("owner_user_id") != persona["user_id"]:
                    owner = artifact.get("owner_user_id") or "unknown"
                    log.append(f"{label} artifact {artifact['id']}: skipped, owner {owner}")
                    continue
                if not delete:
                    log.append(f"{label} artifact {artifact['id']} ({artifact.get('status') or 'live'}): dry run")
                    continue
                steps = []
                if artifact.get("status") != "trashed":
                    steps.append(("trash", client.delete(f"/api/artifacts/{artifact['id']}").status_code))
                if not steps or steps[-1][1] in (200, 204):
                    steps.append(("purge", client.delete(f"/api/artifacts/{artifact['id']}/purge").status_code))
                done = steps[-1][0] == "purge" and steps[-1][1] in (200, 204)
                left += 0 if done else 1
                log.append(f"{label} artifact {artifact['id']}: " + ", ".join(f"{s} {c}" for s, c in steps))
    return log, left


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Delete what the daily run's personas created, then the personas themselves."
    )
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--delete", action="store_true", help="Delete; without it the script only lists.")
    args = parser.parse_args()
    state = json.loads((args.run_dir / "state.json").read_text())
    base, prefix = state["url"], state["prefix"]
    log = []
    owns: dict[str, int] = {}
    for label, persona in state["personas"].items():
        lines, owns[label] = persona_objects(base, label, persona, args.delete)
        log += lines
    headers = {"Authorization": f"Bearer {os.environ['AGNES_RC_TOKEN']}"}
    with httpx.Client(base_url=base, timeout=60, headers=headers) as operator:
        admin = state["personas"].get("admin")
        groups = listed(operator.get("/api/admin/groups"), "groups", "list groups")
        admin_group = next(g["id"] for g in groups if g["name"] == "Admin")
        if args.delete and admin:
            response = operator.request(
                "DELETE", f"/api/admin/groups/{admin_group}/members", json={"email": admin["email"]}
            )
            if response.status_code in (404, 405):
                response = operator.delete(f"/api/admin/groups/{admin_group}/members/{admin['user_id']}")
            log.append(f"remove {admin['email']} from Admin: {response.status_code}")
        for label, persona in state["personas"].items():
            if not persona["email"].startswith(prefix):
                log.append(f"user {persona['email']}: skipped, outside the run prefix")
                continue
            if args.delete and owns.get(label):
                log.append(f"user {persona['email']}: kept, still owns {owns[label]} artifact(s) listed above")
            elif args.delete:
                response = operator.delete(f"/api/users/{persona['user_id']}", params={"hard": "true"})
                log.append(f"user {persona['email']}: {response.status_code}")
            else:
                log.append(f"user {persona['email']}: dry run")
    (args.run_dir / "triage").mkdir(exist_ok=True)
    (args.run_dir / "triage" / ("cleanup_done.md" if args.delete else "cleanup_plan.md")).write_text(
        "\n".join(log) + "\n"
    )
    print("\n".join(log))


main()
