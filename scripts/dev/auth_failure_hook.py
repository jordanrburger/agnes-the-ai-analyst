#!/usr/bin/env python3

from __future__ import annotations

import contextlib
import json
import re
import sys


LOGINS = (
    (
        "gcloud application default credentials",
        "gcloud auth application-default login",
        re.compile(
            r"\$ gcloud auth application-default login\s+to obtain new credentials"
            r"|Please run `gcloud auth application-default login` to reauthenticate"
            r"|Your default credentials were not found\. To set up Application Default Credentials"
        ),
    ),
    (
        "gcloud",
        "gcloud auth login",
        re.compile(r"\$ gcloud auth login\s+to obtain new credentials"),
    ),
    (
        "GitHub CLI",
        "gh auth login",
        re.compile(
            r"(?:Try authenticating with|To get started with GitHub CLI, please run):\s+gh auth login"
            r"|gh: Bad credentials \(HTTP 401\)|^HTTP 401: Bad credentials"
            r"|^fatal: (?:Authentication failed for|could not read Username for) 'https://github\.com",
            re.MULTILINE,
        ),
    ),
    (
        "Agnes CLI",
        "agnes auth login",
        re.compile(r"Run: agnes auth login\s*$", re.MULTILINE),
    ),
)

_MAX_DEPTH = 4


def _texts(value: object, depth: int = 0) -> list[str]:
    if isinstance(value, str):
        return [value]
    if depth >= _MAX_DEPTH:
        return []
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in _texts(item, depth + 1)]
    return []


def expired_logins(payload: dict) -> list[tuple[str, str]]:
    output = "\n".join(_texts([payload.get("error"), payload.get("tool_response")]))
    return [(what, command) for what, command, pattern in LOGINS if pattern.search(output)]


def context_for(payload: dict) -> str | None:
    logins = expired_logins(payload)
    if not logins:
        return None
    steps = "; ".join(f"`{command}` ({what})" for what, command in logins)
    return (
        f"This command failed because a login has expired or is missing. Stop and ask the person to sign in again "
        f"now: {steps}. The login is interactive and opens a browser, so they run it in their own terminal "
        f"(in Claude Code they can type `! <command>` in the prompt); do not run it yourself. Until they confirm, do "
        f"not work around it: no guessing the answer from code, no other account or credential, no retrying the "
        f"command. Once they confirm, rerun the command that failed."
    )


def main() -> int:
    with contextlib.suppress(Exception):
        payload = json.loads(sys.stdin.read() or "{}")
        context = context_for(payload) if isinstance(payload, dict) else None
        if context:
            event = payload.get("hook_event_name")
            event = event if event in ("PostToolUse", "PostToolUseFailure") else "PostToolUse"
            print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
