from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

LEDGER = Path(".claude") / "agnes-sessions-uploaded.txt"
PRIVATE_LIST = Path(".claude") / "agnes-sessions-private.txt"
PRIVATE_SKIPPED = Path(".claude") / "agnes-sessions-private-skipped.txt"
RETRACTED = Path(".claude") / "agnes-sessions-retracted.txt"
POLICY = Path(".claude") / "agnes" / "content-export.json"
SELF_SESSIONS = "/api/me/stats/sessions"
SELF_TOKENS = "/api/me/stats/tokens"
UNPRICED_LABEL = "unknown (no price table)"
RETRACT_UNSUPPORTED = "This server cannot remove the copy already uploaded"
LOCK_BUSY = "holds the convergence lock"


def session_key(thread_id: str) -> str:
    return f"codex-{thread_id}"


def session_file(thread_id: str) -> str:
    return f"{session_key(thread_id)}.jsonl"


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def ledger_rows(ws: Path) -> list[tuple[str, int]]:
    rows = []
    for line in read_text(ws / LEDGER).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0] and parts[1].strip().isdigit():
            rows.append((parts[0], int(parts[1].strip())))
    return rows


def ledger_counts(ws: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for key, _size in ledger_rows(ws):
        counts[key] = counts.get(key, 0) + 1
    return counts


def column(path: Path, index: int) -> set[str]:
    values = set()
    for line in read_text(path).splitlines():
        parts = line.split("\t")
        if len(parts) > index and parts[index].strip():
            values.add(parts[index].strip())
    return values


def wait_for(predicate: Callable[[], object], seconds: float, interval: float = 2.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def command_of(args: list[str]) -> list[str]:
    rest = list(args)
    while rest[:1] == ["--profile"]:
        rest = rest[2:]
    return rest


def calls_since(driver, start: int, verb: str) -> list[dict]:
    return [c for c in driver.invocations()[start:] if command_of(c.get("args") or [])[:1] == [verb]]


def set_export(ws: Path, enabled: bool) -> None:
    body = json.loads((ws / POLICY).read_text(encoding="utf-8"))
    body["session_content_export"] = enabled
    (ws / POLICY).write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def server_rows(client) -> list[dict]:
    response = client.get(SELF_SESSIONS, params={"limit": 200})
    assert response.status_code == 200, f"{SELF_SESSIONS} must answer 200, got {response.status_code}"
    return [r for r in (response.json() or {}).get("rows") or [] if isinstance(r, dict)]


def _basename(row: dict) -> str:
    return str(row.get("session_file") or "").rsplit("/", 1)[-1]


def server_names(client) -> list[str]:
    return [_basename(r) for r in server_rows(client)]


def server_row(client, thread_id: str) -> dict:
    name = session_file(thread_id)
    return next((r for r in server_rows(client) if _basename(r) == name), {})


def wait_processed(client, thread_id: str, seconds: float, interval: float) -> dict:
    found: dict = {}

    def processed() -> bool:
        nonlocal found
        found = server_row(client, thread_id)
        return bool(found.get("processed"))

    wait_for(processed, seconds, interval)
    return found


def row_usage(row: dict) -> dict[str, int]:
    return {
        "input": int(row.get("input_tokens") or 0),
        "output": int(row.get("output_tokens") or 0),
        "cache_read": int(row.get("cache_read_tokens") or 0),
        "cache_creation": int(row.get("cache_creation_tokens") or 0),
    }


def _records(path: Path) -> list[dict]:
    out = []
    for line in read_text(path).splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            out.append(record)
    return out


def rollout_path(home: Path, thread_id: str) -> Path | None:
    codex_home = home / ".codex"
    for folder in ("sessions", "archived_sessions"):
        for path in sorted((codex_home / folder).glob("**/rollout-*.jsonl")):
            records = _records(path)
            meta = records[0].get("payload") if records else None
            if isinstance(meta, dict) and meta.get("id") == thread_id:
                return path
    return None


def rollout_usage(home: Path, thread_id: str) -> dict[str, int] | None:
    path = rollout_path(home, thread_id)
    if path is None:
        return None
    total: dict | None = None
    for record in _records(path):
        payload = record.get("payload")
        if record.get("type") == "event_msg" and isinstance(payload, dict) and payload.get("type") == "token_count":
            info = payload.get("info")
            if isinstance(info, dict) and isinstance(info.get("total_token_usage"), dict):
                total = info["total_token_usage"]
    if total is None:
        return None
    cached = min(int(total.get("cached_input_tokens") or 0), int(total.get("input_tokens") or 0))
    return {
        "input": int(total.get("input_tokens") or 0) - cached,
        "output": int(total.get("output_tokens") or 0),
        "cache_read": cached,
        "cache_creation": int(total.get("cache_write_input_tokens") or 0),
    }


def rollout_model(home: Path, thread_id: str) -> str | None:
    path = rollout_path(home, thread_id)
    for record in _records(path) if path else []:
        payload = record.get("payload")
        if record.get("type") == "turn_context" and isinstance(payload, dict) and payload.get("model"):
            return str(payload["model"])
    return None


def pin_model(home: Path, name: str) -> None:
    config = home / ".codex" / "config.toml"
    config.write_text(f"model = {json.dumps(name)}\n" + read_text(config), encoding="utf-8")


def delete_uploads(client, workspaces: list[Path]) -> None:
    for ws in workspaces:
        for key in ledger_counts(ws):
            with contextlib.suppress(httpx.HTTPError):
                client.delete(f"/api/upload/sessions/{key}.jsonl")


def clean_uploads_after(request: pytest.FixtureRequest, client, *workspaces: Path) -> None:
    request.addfinalizer(lambda: delete_uploads(client, list(workspaces)))


def last_json(done) -> dict | None:
    for line in reversed((done.stdout or "").splitlines()):
        if not line.strip().startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    try:
        value = json.loads(done.stdout or "")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def until_json(run: Callable[[], object], seconds: float, interval: float) -> tuple[dict | None, object]:
    last = None
    deadline = time.monotonic() + seconds
    while True:
        last = run()
        report = last_json(last)
        if report is not None or getattr(last, "returncode", 0) != 0 or time.monotonic() >= deadline:
            return report, last
        time.sleep(interval)


def update_json(driver, ws: Path, seconds: float = 900) -> tuple[dict | None, object]:
    return until_json(lambda: driver.agnes("update", "--json", cwd=ws, timeout=900), seconds, 5)


def push_json(driver, ws: Path, seconds: float = 180) -> tuple[dict | None, object]:
    return until_json(lambda: driver.agnes("push", "--client", "codex", "--json", cwd=ws, timeout=300), seconds, 3)


def global_enable(driver, seconds: float = 120):
    done = None
    deadline = time.monotonic() + seconds
    while True:
        done = driver.agnes("global", "enable", "--client", "codex", timeout=600)
        if LOCK_BUSY not in done.stdout + done.stderr or time.monotonic() >= deadline:
            return done
        time.sleep(5)


DEAD_PROXY = "http://127.0.0.1:9"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]", "::1")
PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")


def go_offline(driver, base_url: str) -> None:
    if (urlsplit(base_url).hostname or "").lower() in LOCAL_HOSTS:
        pytest.skip(f"{base_url} is a local address; an outage cannot be simulated with a dead proxy")
    for name in PROXY_VARS:
        driver.env[name] = DEAD_PROXY
    driver.env["NO_PROXY"] = driver.env["no_proxy"] = "127.0.0.1,localhost"


def swap_token(driver, pat: str) -> None:
    token = driver.home / ".config" / "agnes" / "token.json"
    data = json.loads(token.read_text(encoding="utf-8"))
    data["access_token"] = pat
    token.write_text(json.dumps(data), encoding="utf-8")


def mint_pat(seeder, persona_key: str, name: str) -> tuple[str, str]:
    try:
        session = seeder.client(persona_key, credential="session")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"persona {persona_key} has no web session to mint a throwaway PAT: {exc}")
    response = session.post("/auth/tokens", json={"name": name, "expires_in_days": 1})
    if response.status_code != 201:
        pytest.skip(f"could not mint a throwaway PAT for {persona_key}: HTTP {response.status_code}")
    body = response.json()
    return body["token"], body["id"]
