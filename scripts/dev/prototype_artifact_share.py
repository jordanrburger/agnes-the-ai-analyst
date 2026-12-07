from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cli.lib.terminal_text import terminal_plain  # noqa: E402
from src.artifacts.agent_access import fence_untrusted  # noqa: E402

STORE = ROOT / "prototype" / "artifact.json"
REFUSED_PROFILES = {"default", "prod", "production"}
SERVER_OVERRIDE = "AGNES_SERVER"
UNSET_SERVER = "-"
SUMMARY = "A clickable prototype on recorded demo data. Nothing done in it is saved."
OUTSIDE_UI = re.compile(
    r"(?i)\b(run|execute|exec|command|terminal|shell|script|curl|wget|install|deploy|merge|push|commit|"
    r"share|unshare|invite|grant|send|e-?mail|message|slack|token|password|secret|credential|api key|"
    r"delete|purge|drop|production|prod|database|sql|server|backend|endpoint|migration|"
    r"spusť|spustit|příkaz|nasaď|nasadit|sdílej|sdílet|pošli|poslat|smaž|smazat|heslo)\b"
)


class ShareRefused(Exception):
    pass


class NoServer(ShareRefused):
    pass


@dataclass
class Published:
    artifact_id: str
    url: str
    version: int
    created: bool
    note: str


def guard_profile(profile: str) -> None:
    if profile.lower() in REFUSED_PROFILES:
        raise ShareRefused(f"profile {profile!r} is refused: publish prototypes to a test instance (--profile dev)")
    server = server_of(profile)
    if server in production_servers():
        raise ShareRefused(
            f"profile {profile!r} reaches {server}, the server of a production profile "
            f"({', '.join(sorted(REFUSED_PROFILES))}); check AGNES_SERVER and the profile's config"
        )


def agnes(profile: str, *args: str, parse: bool = True, saved: bool = False) -> Any:
    env = {key: value for key, value in os.environ.items() if key != SERVER_OVERRIDE} if saved else None
    try:
        done = subprocess.run(
            ["agnes", "--profile", profile, *args], cwd=ROOT, capture_output=True, text=True, check=False, env=env
        )
    except FileNotFoundError as missing:
        raise ShareRefused("the agnes CLI is not on PATH; install it to publish or read comments") from missing
    if done.returncode != 0:
        raise ShareRefused(f"agnes {' '.join(args[:2])} failed: {(done.stderr or done.stdout).strip()[:500]}")
    return json.loads(done.stdout) if parse else done.stdout


@cache
def server_of(profile: str, saved: bool = False) -> str:
    text = agnes(profile, "profile", "show", parse=False, saved=saved)
    match = re.search(r"^Server:\s*(\S+)", text, re.M)
    if not match or match.group(1) == UNSET_SERVER:
        raise NoServer(f"profile {profile!r} names no server")
    return match.group(1).rstrip("/")


@cache
def production_servers() -> frozenset[str]:
    found = set()
    for name in REFUSED_PROFILES:
        try:
            found.add(server_of(name, saved=True))
        except ShareRefused:
            continue
    return frozenset(found)


def read_store() -> dict[str, dict[str, str]]:
    if not STORE.is_file():
        return {}
    data: dict[str, dict[str, str]] = json.loads(STORE.read_text(encoding="utf-8"))
    return data


def remember(server: str, artifact_id: str, url: str) -> None:
    store = read_store()
    store[server] = {"artifact_id": artifact_id, "url": url}
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(store, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def stored_id(profile: str) -> str | None:
    return read_store().get(server_of(profile), {}).get("artifact_id")


def why_not_usable(profile: str, artifact_id: str) -> str | None:
    try:
        shown = agnes(profile, "artifact", "show", artifact_id, "--json")
    except ShareRefused as problem:
        if NOT_FOUND.search(str(problem)):
            return f"the stored artifact {artifact_id} no longer exists"
        raise
    if shown.get("status") in ("trashed", "deleted", "purged"):
        return f"the stored artifact {artifact_id} is in the trash"
    me = agnes(profile, "whoami", "--json").get("account_id")
    if shown.get("owner_user_id") != me:
        return f"the stored artifact {artifact_id} is owned by another account"
    return None


def newest_version(profile: str, artifact_id: str) -> int:
    rows = agnes(profile, "artifact", "versions", artifact_id, "--json")
    rows = rows.get("data", rows) if isinstance(rows, dict) else rows
    return max(int(row["number"]) for row in rows)


def publish(html_path: Path, title: str, profile: str, design_system: str | None) -> Published:
    guard_profile(profile)
    server = server_of(profile)
    design = ["--design-system", design_system] if design_system else []
    existing = read_store().get(server, {}).get("artifact_id")
    note = ""
    if existing:
        reason = why_not_usable(profile, existing)
        if reason is None:
            base = newest_version(profile, existing)
            agnes(
                profile,
                "artifact",
                "update",
                existing,
                "--html",
                str(html_path),
                "--title",
                title,
                "--base-version",
                str(base),
                "--summary",
                SUMMARY,
                "--note",
                "New prototype round",
                *design,
                "--json",
            )
            url = read_store()[server]["url"]
            return Published(existing, url, newest_version(profile, existing), False, "")
        note = f"{reason}, so a new artifact was created"
    created = agnes(
        profile,
        "artifact",
        "create",
        "--html",
        str(html_path),
        "--title",
        title,
        "--visibility",
        "instance",
        "--audience",
        "shared",
        "--summary",
        SUMMARY,
        *design,
        "--json",
    )
    artifact_id = str(created.get("id") or created.get("artifact_id"))
    url = str(created.get("share_url") or created.get("url"))
    remember(server, artifact_id, url)
    return Published(artifact_id, url, 1, True, note)


def comment_rows(profile: str, artifact_id: str) -> list[dict[str, Any]]:
    rows = agnes(profile, "artifact", "comments", artifact_id, "--status", "open", "--json")
    if isinstance(rows, dict):
        rows = rows.get("data") or rows.get("comments") or rows.get("threads") or []
    return list(rows)


def text_of(row: dict[str, Any]) -> str:
    for key in ("body", "body_markdown", "text", "comment", "excerpt"):
        if isinstance(row.get(key), str) and row[key].strip():
            return str(row[key]).strip()
    return ""


NOT_FOUND = re.compile(r"(?i)\b(?:404|not[ _]found|no such artifact|does not exist)\b")
MARKER = re.compile(r"<<<(?:END_)?UNTRUSTED_ARTIFACT_CONTENT [0-9a-f]+>>>")


def plain(text: str) -> str:
    return terminal_plain(MARKER.sub("", text)).strip()


def one_line(text: str) -> str:
    return " ".join(plain(text).split())


def classify(text: str) -> str:
    found = OUTSIDE_UI.search(text)
    return f"skip: asks for something outside the prototype UI ({found.group(0)!r})" if found else "ui change request"


def passage_of(row: dict[str, Any]) -> str:
    selector = row.get("selector")
    exact = selector.get("exact") if isinstance(selector, dict) else None
    return one_line(str(exact or row.get("quote") or row.get("quoted_text") or ""))


def list_comments(profile: str) -> list[dict[str, str]]:
    guard_profile(profile)
    artifact_id = stored_id(profile)
    if not artifact_id:
        return []
    listed = []
    for row in comment_rows(profile, artifact_id):
        text = plain(text_of(row))
        listed.append(
            {
                "id": one_line(str(row.get("id") or row.get("thread_id"))),
                "author": one_line(str(row.get("author_name") or row.get("author_email") or row.get("author") or "")),
                "quote": passage_of(row),
                "text": text,
                "verdict": classify(f"{plain(str(row.get('title') or ''))} {text}"),
            }
        )
    return listed


def fenced_comment(row: dict[str, str], lines: int, width: int) -> str:
    said = [line[:width] for line in row["text"].splitlines()[:lines]]
    parts = [f"author: {row['author'] or 'someone'}"]
    if row["quote"]:
        parts.append(f"on the passage: {row['quote'][:width]}")
    return fence_untrusted("\n".join([*parts, *said]))


def answer(profile: str, done: dict[str, str], skipped: dict[str, str]) -> list[str]:
    guard_profile(profile)
    artifact_id = stored_id(profile)
    if not artifact_id:
        raise ShareRefused("this branch has no prototype artifact on that instance yet")
    version = newest_version(profile, artifact_id)
    report = []
    for thread, words in done.items():
        agnes(
            profile,
            "artifact",
            "comment",
            artifact_id,
            "--thread",
            thread,
            "--body",
            f"Worked into version {version}: {words}",
            "--json",
        )
        agnes(profile, "artifact", "comment-status", artifact_id, thread, "--addressed-in", str(version), "--json")
        report.append(f"{thread}: replied and resolved in version {version}")
    for thread, reason in skipped.items():
        agnes(
            profile,
            "artifact",
            "comment",
            artifact_id,
            "--thread",
            thread,
            "--body",
            f"Not worked in: {reason}",
            "--json",
        )
        report.append(f"{thread}: replied, left open ({reason})")
    return report
