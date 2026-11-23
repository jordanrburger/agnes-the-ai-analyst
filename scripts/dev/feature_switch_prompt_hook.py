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
    "Verified features are available on deployment. Use a rollout switch only for staged enablement, "
    "or a kill switch when operators need to disable the feature quickly and independently. "
    "Reuse one switch across parts controlled together. See CONTRIBUTING.md > When a feature needs a rollout switch."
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
