from __future__ import annotations

import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

USAGE = """Guards around an exploratory RC run on an Agnes test instance.

Reads AGNES_RC_URL and AGNES_RC_TOKEN from the environment and never prints either.

  rc_guard.py snapshot <out.json>
      Before the run: record the lead account id, the Admin group members and every
      feature flag's effective value and source.
  rc_guard.py verify <snapshot.json> [--allow <admin member>]...
      Exit 1 when the lead account lost admin, the Admin group changed or a flag differs
      from the snapshot. During the run, --allow rcqa-<run_id>-uiadmin@example.com
      tolerates exactly the run's local admin; the final check after cleanup runs without it.
  rc_guard.py chats <since_iso> <until_iso> [--delete <id,id,...>]
      List the lead account's chats started inside the run window (ids and start times only,
      never titles). With --delete, archive and permanently delete exactly the listed ids that
      are also in the window; an id outside it is refused. Agent-builder conversations are not
      listed by the chat API; the agent that opens one deletes it.
  rc_guard.py revoke <run-local token.json>
      Revoke exactly the captured operator PAT (DELETE /auth/tokens/<its jti>, sent with
      that token to the server recorded next to it). Prints the status only.
  rc_guard.py leakcheck [--token-file <CLI profile token.json>]... <file or directory>...
      Count occurrences of the operator tokens (access_token from each --token-file, or
      AGNES_RC_TOKEN from the environment) in agent outputs and evidence, directories recursively. Only a persona header file
      (*.auth directly inside a scanned directory, mode 0600, every line a bearer header) is
      skipped and named; a store readable by others is an error. Prints counts only and exits
      1 on any hit, an unsafe store, a missing path or nothing to scan.
"""

ADMIN_GROUP = "Admin"
CREDENTIAL_STORE_SUFFIXES = (".auth",)
SCAN_CHUNK_BYTES = 1 << 20
CREDENTIAL_STORE_LINE = re.compile(r"^Authorization: Bearer \S+$")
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
    return {
        f["name"]: [f.get("effective"), f.get("source"), f.get("value_label")]
        for f in server_config.get("feature_flags", [])
    }


def member_key(row: dict) -> str:
    return str(row.get("email") or row.get("user_email") or row.get("user_id") or row.get("id"))


def drift(before: dict, after: dict, allowed_added: frozenset[str] = frozenset()) -> list[str]:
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
        if m.lower() not in {a.lower() for a in allowed_added}
    ]
    b_flags, a_flags = before.get("flags", {}), after.get("flags", {})
    out += [
        f"flag {name}: {b_flags.get(name)} -> {a_flags.get(name)}"
        for name in sorted(set(b_flags) | set(a_flags))
        if b_flags.get(name) != a_flags.get(name)
    ]
    return out


def parse_instant(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def chats_in_window(sessions: list[dict], since: str, until: str) -> list[dict]:
    start, end = parse_instant(since), parse_instant(until)
    if start is None or end is None:
        raise ValueError("the run window needs ISO timestamps")
    if start > end:
        raise ValueError("the run window starts after it ends")
    picked = []
    for session in sessions:
        started = parse_instant(str(session.get("started_at") or ""))
        if session.get("id") and started is not None and start <= started <= end:
            picked.append(session)
    return picked


def is_approved_location(path: Path, roots: list[Path]) -> bool:
    resolved = path.resolve()
    return resolved.suffix == ".auth" and any(resolved.parent == root.resolve() for root in roots if root.is_dir())


def is_credential_store(path: Path, roots: list[Path]) -> bool:
    if path.suffix not in CREDENTIAL_STORE_SUFFIXES or not is_approved_location(path, roots):
        return False
    if path.stat().st_mode & 0o077:
        raise PermissionError(f"credential store readable by others: {path}")
    lines = [line for line in path.read_text(errors="replace").splitlines() if line.strip()]
    return bool(lines) and all(CREDENTIAL_STORE_LINE.match(line) for line in lines)


def raise_walk_error(err: OSError) -> None:
    raise err


def walk_files(root: Path, seen: set[Path]) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=raise_walk_error, followlinks=False):
        here = Path(dirpath)
        for name in dirnames:
            entry = here / name
            if entry.is_symlink():
                target = entry.resolve()
                if target not in seen:
                    seen.add(target)
                    files += walk_files(target, seen)
        for name in filenames:
            entry = here / name
            target = entry.resolve() if entry.is_symlink() else entry
            if entry.is_symlink() and not target.exists():
                raise FileNotFoundError(f"dangling symbolic link in the scanned tree: {entry}")
            if target.is_file() and target not in seen:
                seen.add(target)
                files.append(entry)
    return files


def scan_files(paths: list[Path], skipped: list[Path]) -> list[Path]:
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        raise FileNotFoundError(f"not found: {', '.join(missing)}")
    seen: set[Path] = {p.resolve() for p in paths if p.is_dir()}
    files: list[Path] = []
    for path in paths:
        candidates = walk_files(path, seen) if path.is_dir() else [path]
        for candidate in candidates:
            if is_credential_store(candidate, paths):
                skipped.append(candidate)
                continue
            files.append(candidate)
    if not files:
        raise FileNotFoundError("nothing to scan: no file outside the credential stores")
    return files


def redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


def leak_counts(paths: list[Path], secrets: list[str], skipped: list[Path] | None = None) -> dict[str, int]:
    if not secrets or any(len(secret) < 16 for secret in secrets):
        raise ValueError("a token is missing or too short to search for safely")
    counts: dict[str, int] = {}
    needles = [secret.encode() for secret in secrets]
    for path in scan_files(paths, skipped if skipped is not None else []):
        hits = count_in_file(path, needles)
        if hits:
            counts[str(path)] = hits
    return counts


def count_overlapping(window: bytes, needle: bytes, first_new_end: int) -> int:
    hits, start = 0, window.find(needle)
    while start != -1:
        if start + len(needle) > first_new_end:
            hits += 1
        start = window.find(needle, start + 1)
    return hits


def count_in_file(path: Path, needles: list[bytes]) -> int:
    overlap = max(len(n) for n in needles) - 1
    hits, tail = 0, b""
    with path.open("rb") as handle:
        while chunk := handle.read(SCAN_CHUNK_BYTES):
            window = tail + chunk
            hits += sum(count_overlapping(window, needle, len(tail)) for needle in needles)
            tail = window[-overlap:] if overlap else b""
    return hits


def tokens_from(token_files: list[Path]) -> list[str]:
    if not token_files:
        return [os.environ.get("AGNES_RC_TOKEN", "")]
    tokens = []
    for token_file in token_files:
        payload = json.loads(token_file.read_text())
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise ValueError("a --token-file has no access_token")
        tokens.append(token)
    return tokens


class RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


NO_REDIRECTS = urllib.request.build_opener(RefuseRedirects)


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
            with NO_REDIRECTS.open(req, timeout=60) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            return err.code, None

    def get(self, path: str) -> Any:
        status, payload = self.call("GET", path)
        if status != 200:
            raise SystemExit(f"GET {path} answered {status}")
        return payload


def all_sessions(client: Client) -> list[dict]:
    sessions: list[dict] = []
    cursor = ""
    seen: set[str] = set()
    while True:
        page = client.get(
            "/api/chat/sessions?all=true&limit=200" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        )
        sessions += extract_list(page)
        cursor = page.get("next_cursor") if isinstance(page, dict) else None
        if not cursor:
            return sessions
        if cursor in seen:
            raise SystemExit("chat listing repeated a cursor; stopping before any delete")
        seen.add(cursor)


def token_id(token: str) -> str:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("the captured credential is not a JWT")
    claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    if not isinstance(claims, dict) or claims.get("typ") != "pat":
        raise ValueError("the captured credential is not a personal access token")
    jti = claims.get("jti")
    if not isinstance(jti, str) or not jti:
        raise ValueError("the captured credential carries no token id")
    return jti


def revoke(token_file: Path) -> int:
    payload = json.loads(token_file.read_text())
    server, token = payload.get("server"), payload.get("access_token")
    if not isinstance(server, str) or not isinstance(token, str) or not server or not token:
        raise ValueError("the token file needs server and access_token strings")
    jti = token_id(token)
    os.environ["AGNES_RC_URL"] = server
    os.environ["AGNES_RC_TOKEN"] = token
    client = Client()
    status, _ = client.call("DELETE", f"/auth/tokens/{urllib.parse.quote(jti)}")
    print(f"revoke captured token: {status}")
    return 0 if status in (200, 204, 404) else 1


def take_snapshot(client: Client) -> dict:
    me = client.get("/api/me")
    account_id = me.get("account_id")
    if not account_id:
        raise SystemExit("/api/me returned no account_id; cannot tell which account the credential belongs to")
    snap: dict[str, Any] = {"lead_user_id": account_id, "lead_is_admin": bool(me.get("is_admin"))}
    if not snap["lead_is_admin"]:
        return snap
    groups = extract_list(client.get("/api/admin/groups"))
    admin = next((g for g in groups if g.get("name") == ADMIN_GROUP), None)
    if admin is None:
        raise SystemExit("no Admin group in /api/admin/groups; the guard cannot protect it")
    members = extract_list(client.get(f"/api/admin/groups/{admin['id']}/members"))
    if not members:
        raise SystemExit("the Admin group lists no members; the guard cannot protect it")
    snap["admin_members"] = sorted(member_key(m) for m in members)
    snap["flags"] = flags_state(client.get("/api/admin/server-config"))
    if not snap["flags"]:
        raise SystemExit("server-config lists no feature flags; the guard cannot protect them")
    return snap


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(USAGE)
        return 2
    cmd, args = argv[1], list(argv[2:])
    delete_ids: set[str] = set()
    if "--delete" in args:
        at = args.index("--delete")
        delete_ids = {i for i in args[at + 1].split(",") if i}
        args = args[:at] + args[at + 2 :]
    allowed: set[str] = set()
    while "--allow" in args:
        at = args.index("--allow")
        allowed.add(args[at + 1])
        args = args[:at] + args[at + 2 :]
    if cmd == "leakcheck":
        token_files = []
        while "--token-file" in args:
            at = args.index("--token-file")
            token_files.append(Path(args[at + 1]))
            args = args[:at] + args[at + 2 :]
        try:
            secrets = tokens_from(token_files)
        except (OSError, ValueError):
            print("leakcheck could not run: a --token-file could not be read")
            return 1
        skipped: list[Path] = []
        try:
            counts = leak_counts([Path(a) for a in args], secrets, skipped)
        except (OSError, ValueError) as err:
            print(redact(f"leakcheck could not run: {err}", secrets))
            return 1
        for path in skipped:
            print(redact(f"skipped credential store: {path}", secrets))
        for path, hits in counts.items():
            print(redact(f"TOKEN FOUND {hits}x in {path}", secrets))
        print("no token found" if not counts else f"token found in {len(counts)} file(s): stop and rotate it")
        return 1 if counts else 0
    if cmd == "revoke":
        try:
            return revoke(Path(args[0]))
        except (OSError, KeyError, ValueError):
            print("revoke could not run: the token file is unreadable or not a captured credential")
            return 1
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
            diffs = drift(json.load(fh), take_snapshot(client), frozenset(allowed))
        print("\n".join(diffs) if diffs else "no drift: lead admin, Admin members and flags match the snapshot")
        return 1 if diffs else 0
    if cmd == "chats":
        if len(args) != 2:
            print("chats takes exactly <since_iso> <until_iso>; pass ids as one comma-separated --delete value")
            return 2
        try:
            hits = chats_in_window(all_sessions(client), args[0], args[1])
        except ValueError as err:
            print(f"chats could not run: {err}")
            return 1
        for s in hits:
            print(f"chat {s['id']} {str(s.get('started_at'))[:19]}")
        failed = 0
        if delete_ids:
            in_window = {s["id"] for s in hits}
            refused = sorted(delete_ids - in_window)
            if refused:
                print(f"refusing ids outside the run window: {', '.join(refused)}")
                return 1
            for s in [h for h in hits if h["id"] in delete_ids]:
                archived, _ = client.call("DELETE", f"/api/chat/sessions/{s['id']}")
                if archived != 204:
                    print(f"chat {s['id']}: archive {archived}, not deleted")
                    failed += 1
                    continue
                deleted, _ = client.call("DELETE", f"/api/chat/sessions/{s['id']}/permanent?require_archived=true")
                print(f"chat {s['id']}: archive {archived}, permanent delete {deleted}")
                if deleted not in (204, 404):
                    failed += 1
        print(f"{len(hits)} chat(s) in the window" + (f", {failed} with cleanup errors (check them)" if failed else ""))
        return 1 if failed else 0
    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
