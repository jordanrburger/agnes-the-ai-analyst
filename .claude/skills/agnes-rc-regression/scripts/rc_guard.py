"""Guards around an exploratory RC run on an Agnes test instance.

Reads AGNES_RC_URL and AGNES_RC_TOKEN from the environment and never prints either.

  rc_guard.py snapshot <out.json>
      Before the run: record the lead account id, the Admin group members and every
      feature flag's effective value and source.
  rc_guard.py verify <snapshot.json> [--allow-prefix <prefix>]
      Exit 1 when the lead account lost admin, the Admin group changed or a flag differs
      from the snapshot. During the run, --allow-prefix rcqa-<run_id>- tolerates the
      run's throwaway admin; the final check after cleanup runs without it.
  rc_guard.py chats <since_iso> <until_iso> [--yes]
      List (and with --yes delete) the lead account's chats started inside the run window.
  rc_guard.py leakcheck <file>...
      Count occurrences of the lead token in agent outputs and evidence; prints counts only
      and exits 1 on any hit.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ADMIN_GROUP = "Admin"
LIST_KEYS = ("items", "sessions", "groups", "members", "users")


def extract_list(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in LIST_KEYS:
            if isinstance(payload.get(key), list):
                return [row for row in payload[key] if isinstance(row, dict)]
    return []


def flags_state(server_config: dict) -> dict[str, list]:
    return {f["name"]: [f.get("effective"), f.get("source")] for f in server_config.get("feature_flags", [])}


def member_key(row: dict) -> str:
    return str(row.get("email") or row.get("user_email") or row.get("user_id") or row.get("id"))


def drift(before: dict, after: dict, allow_added_prefix: str = "") -> list[str]:
    out: list[str] = []
    if not after.get("lead_is_admin", False):
        out.append("lead account is no longer admin")
    if before.get("lead_user_id") != after.get("lead_user_id"):
        out.append("lead credential now belongs to a different account")
    b_admins, a_admins = set(before.get("admin_members", [])), set(after.get("admin_members", []))
    out += [f"admin member removed: {m}" for m in sorted(b_admins - a_admins)]
    out += [
        f"admin member added: {m}"
        for m in sorted(a_admins - b_admins)
        if not (allow_added_prefix and m.lower().startswith(allow_added_prefix.lower()))
    ]
    b_flags, a_flags = before.get("flags", {}), after.get("flags", {})
    out += [
        f"flag {name}: {b_flags.get(name)} -> {a_flags.get(name)}"
        for name in sorted(set(b_flags) | set(a_flags))
        if b_flags.get(name) != a_flags.get(name)
    ]
    return out


def chats_in_window(sessions: list[dict], since: str, until: str) -> list[dict]:
    return [s for s in sessions if s.get("id") and since <= str(s.get("started_at") or "") <= until]


def leak_counts(paths: list[Path], secret: str) -> dict[str, int]:
    if len(secret) < 16:
        raise ValueError("the token is too short to search for safely")
    counts: dict[str, int] = {}
    for path in paths:
        if path.is_file():
            hits = path.read_bytes().count(secret.encode())
            if hits:
                counts[str(path)] = hits
    return counts


class Client:
    def __init__(self) -> None:
        self.base = os.environ.get("AGNES_RC_URL", "").rstrip("/")
        self._token = os.environ.get("AGNES_RC_TOKEN", "")
        if not self.base or not self._token:
            raise SystemExit("AGNES_RC_URL and AGNES_RC_TOKEN must be set; load the env file first")

    def call(self, method: str, path: str) -> tuple[int, Any]:
        req = urllib.request.Request(self.base + path, method=method)
        req.add_header("Authorization", f"Bearer {self._token}")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            return err.code, None

    def get(self, path: str) -> Any:
        status, payload = self.call("GET", path)
        if status != 200:
            raise SystemExit(f"GET {path} answered {status}")
        return payload


def take_snapshot(client: Client) -> dict:
    me = client.get("/api/me")
    snap: dict[str, Any] = {"lead_user_id": me.get("id"), "lead_is_admin": bool(me.get("is_admin"))}
    if not snap["lead_is_admin"]:
        return snap
    groups = extract_list(client.get("/api/admin/groups"))
    admin = next((g for g in groups if g.get("name") == ADMIN_GROUP), None)
    members = extract_list(client.get(f"/api/admin/groups/{admin['id']}/members")) if admin else []
    snap["admin_members"] = sorted(member_key(m) for m in members)
    snap["flags"] = flags_state(client.get("/api/admin/server-config"))
    return snap


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd, args = argv[1], [a for a in argv[2:] if a != "--yes"]
    allow_prefix = ""
    if "--allow-prefix" in args:
        at = args.index("--allow-prefix")
        allow_prefix = args[at + 1]
        args = args[:at] + args[at + 2 :]
    if cmd == "leakcheck":
        counts = leak_counts([Path(a) for a in args], os.environ.get("AGNES_RC_TOKEN", ""))
        for path, hits in counts.items():
            print(f"TOKEN FOUND {hits}x in {path}")
        print("no token found" if not counts else f"token found in {len(counts)} file(s): stop and rotate it")
        return 1 if counts else 0
    client = Client()
    if cmd == "snapshot":
        snap = take_snapshot(client)
        if not snap["lead_is_admin"]:
            print("the lead credential is not admin; fix that before the run")
            return 1
        with open(args[0], "x") as fh:
            json.dump(snap, fh, indent=1)
        print(f"snapshot: {len(snap['admin_members'])} admin member(s), {len(snap['flags'])} flag(s) -> {args[0]}")
        return 0
    if cmd == "verify":
        with open(args[0]) as fh:
            diffs = drift(json.load(fh), take_snapshot(client), allow_prefix)
        print("\n".join(diffs) if diffs else "no drift: lead admin, Admin members and flags match the snapshot")
        return 1 if diffs else 0
    if cmd == "chats":
        hits = chats_in_window(extract_list(client.get("/api/chat/sessions?limit=200")), args[0], args[1])
        for s in hits:
            print(f"chat {s['id']} {str(s.get('started_at'))[:16]} {str(s.get('title') or '')[:60]}")
        if "--yes" in argv:
            for s in hits:
                status, _ = client.call("DELETE", f"/api/chat/sessions/{s['id']}")
                print(f"{status} DELETE chat {s['id']}")
        print(f"{len(hits)} chat(s) in the window")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
