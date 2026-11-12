from __future__ import annotations

CHECK_BEFORE_PREFIX = "Before acting, check with me:"

CHECK_BEFORE: dict[str, str] = {
    "writes": "before any write, send or delete",
    "outside": "before anything that leaves Agnes: sending, sharing or posting",
    "deletes": "before deleting anything or spending money",
    "every_step": "before every step: show me the plan first",
}

DEFAULT_CHECK_BEFORE = "writes"


def check_before_line(choice: str) -> str:
    return f"{CHECK_BEFORE_PREFIX} {CHECK_BEFORE[choice]}."


def with_check_before_removed(instructions: str) -> str:
    kept = [line for line in (instructions or "").splitlines() if not line.startswith(CHECK_BEFORE_PREFIX)]
    return "\n".join(kept).rstrip()


def with_check_before(instructions: str, choice: str) -> str:
    body = with_check_before_removed(instructions)
    line = check_before_line(choice)
    return f"{body}\n\n{line}" if body else line


def check_before_of(instructions: str) -> str | None:
    for line in (instructions or "").splitlines():
        if line.startswith(CHECK_BEFORE_PREFIX):
            for choice in CHECK_BEFORE:
                if line == check_before_line(choice):
                    return choice
    return None
