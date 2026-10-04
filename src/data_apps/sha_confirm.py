from __future__ import annotations

MIN_CONFIRM_SHA_CHARS = 7


def require_matching_sha(actual_sha: str, confirm_sha: str) -> None:
    confirm = (confirm_sha or "").strip().lower()
    if len(confirm) < MIN_CONFIRM_SHA_CHARS or not (actual_sha or "").lower().startswith(confirm):
        raise ValueError(
            f"confirm_sha must be the first {MIN_CONFIRM_SHA_CHARS}+ characters of the target deployment's sha "
            f"({(actual_sha or '')[:12] or 'unknown'}); rollback redeploys the app and was not performed"
        )
