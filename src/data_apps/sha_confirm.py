from __future__ import annotations

MIN_CONFIRM_SHA_CHARS = 7


def require_matching_sha(actual_sha: str, confirm_sha: str) -> None:
    confirm = (confirm_sha or "").strip().lower()
    if len(confirm) < MIN_CONFIRM_SHA_CHARS or not (actual_sha or "").lower().startswith(confirm):
        raise ValueError(
            f"confirm_sha must match the deployment sha (at least {MIN_CONFIRM_SHA_CHARS} characters); "
            "read it with data_app_deployment_get. The rollback was not performed"
        )
