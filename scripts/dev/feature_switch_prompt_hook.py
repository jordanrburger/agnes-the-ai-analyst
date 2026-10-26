#!/usr/bin/env python3

from __future__ import annotations

import contextlib
import json
import re
import sys

TRIGGER = re.compile(
    r"#\d+|github\.com/[^\s/]+/[^\s/]+/issues/\d+|\b(?:issues?|features?|tickets?|tikety?|tiketu|tiketem)\b",
    re.IGNORECASE,
)

CONTEXT = (
    "Before planning this work, decide whether it is a feature as CONTRIBUTING.md defines it "
    "(a user, admin or agent can newly see or use it, or it changes how an existing capability behaves; "
    "not a bug or security fix, copy change, refactor, tooling, test or docs change; when in doubt it is a feature). "
    "If it is, name the rollout switch that gates it, an existing one or a new one "
    "(CONTRIBUTING.md > New features ship behind a rollout switch; docs/feature-flags.md > Lifecycle of a feature switch). "
    "If it is unclear whether it is a feature or which switch gates it, ask the person before planning."
)


def context_for(prompt: str) -> str | None:
    return CONTEXT if TRIGGER.search(prompt) else None


def main() -> int:
    with contextlib.suppress(Exception):
        payload = json.loads(sys.stdin.read() or "{}")
        prompt = payload.get("prompt") if isinstance(payload, dict) else None
        context = context_for(prompt) if isinstance(prompt, str) else None
        if context:
            print(
                json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}})
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
