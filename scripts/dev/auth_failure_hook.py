#!/usr/bin/env python3

from __future__ import annotations

import contextlib
import json
import os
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
        ("GOOGLE_APPLICATION_CREDENTIALS",),
    ),
    (
        "gcloud",
        "gcloud auth login",
        re.compile(r"\$ gcloud auth login\s+to obtain new credentials"),
        ("CLOUDSDK_AUTH_ACCESS_TOKEN", "CLOUDSDK_AUTH_ACCESS_TOKEN_FILE"),
    ),
    (
        "GitHub CLI",
        "gh auth login",
        re.compile(
            r"^(?:Try authenticating with|To get started with GitHub CLI, please run):\s+gh auth login"
            r"|gh: Bad credentials \(HTTP 401\)\s*$|^HTTP 401: Bad credentials"
            r"|^fatal: (?:Authentication failed for|could not read Username for) 'https://github\.com",
            re.MULTILINE,
        ),
        ("GH_TOKEN", "GITHUB_TOKEN"),
    ),
    (
        "Agnes CLI",
        "agnes auth login",
        re.compile(r"Run: agnes auth login\s*$|^\s*\"message\": \"[^\"\n]*Run: agnes auth login\"\s*$", re.MULTILINE),
        (),
    ),
)

AGNES_PROFILE_FLAG = re.compile(r"--profile[= ]([a-z0-9][a-z0-9-]{0,31})(?![A-Za-z0-9_.-])")
_EMPTY_VALUES = ("", '""', "''")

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


def _command_of(payload: dict) -> str:
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return command if isinstance(command, str) else ""


def _cleared(names: tuple[str, ...], command: str) -> list[str]:
    return [
        name
        for name in names
        if os.environ.get(name)
        and any(value in _EMPTY_VALUES for value in re.findall(rf"(?<![A-Za-z0-9_]){name}=(\S*)", command))
    ]


def _override(names: tuple[str, ...], command: str) -> tuple[str, str] | None:
    for name in names:
        inline = re.search(rf"(?<![A-Za-z0-9_]){name}=(\S*)", command)
        if inline:
            if inline.group(1) not in _EMPTY_VALUES:
                return name, "in the command"
        elif os.environ.get(name):
            return name, "in the environment"
    return None


def _advice(what: str, login: str, overrides: tuple[str, ...], command: str) -> str:
    override = _override(overrides, command)
    if override:
        name, where = override
        retry = f"; rerun the command without the inline `{name}=`" if where == "in the command" else ""
        return (
            f"{what}: `{name}` is set {where} and takes precedence over `{login}`, so a login does not fix it; "
            f"ask the person to refresh or remove `{name}` (never print its value){retry}"
        )
    if login == "agnes auth login":
        profile = AGNES_PROFILE_FLAG.search(command)
        if profile:
            return f"{what}: `agnes --profile {profile.group(1)} auth login`"
        return (
            f"{what}: `{login}`, run in the same directory and with the same `AGNES_PROFILE` as the failing command "
            f"so it signs in to the same profile"
        )
    clear = "".join(f"{name}= " for name in _cleared(overrides, command))
    return f"{what}: `{clear}{login}`"


def expired_logins(payload: dict) -> list[str]:
    output = "\n".join(_texts([payload.get("error"), payload.get("tool_response")]))
    command = _command_of(payload)
    return [
        _advice(what, login, overrides, command) for what, login, pattern, overrides in LOGINS if pattern.search(output)
    ]


def context_for(payload: dict) -> str | None:
    steps = expired_logins(payload)
    if not steps:
        return None
    return (
        f"This command failed because a login has expired or is missing. Stop and ask the person to sign in again "
        f"now. {'; '.join(steps)}. A login is interactive and opens a browser, so they run it in their own terminal "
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
