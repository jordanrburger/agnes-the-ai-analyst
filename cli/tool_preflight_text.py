from __future__ import annotations

DEFAULT_LABEL = "Passthrough tools, checked at run start"
NOT_CHECKED_TEXT = "Tool availability not checked for this engine"


def _name(row: dict) -> str:
    return row.get("name") or "a tool"


def _source(row: dict) -> str:
    return row.get("source_name") or "a connection you cannot see"


def toolset_lines(row: dict) -> list[str]:
    check = row.get("tools_check")
    label = row.get("tools_label") or DEFAULT_LABEL
    stamp = f" ({row['tools_checked_at']})" if row.get("tools_checked_at") else ""
    if check == "failed":
        return [
            f"{label}{stamp}: the check failed ({row.get('tools_check_message') or 'check_failed'}).",
            "  Which of this agent's passthrough tools work is unknown; this is not the same as having none.",
        ]
    unavailable = row.get("tools_unavailable") or []
    if check == "not_supported":
        return [NOT_CHECKED_TEXT] + [
            f"  - {_name(t)} ({_source(t)}): {t.get('detail') or t.get('reason')}" for t in unavailable
        ]
    limited = row.get("tools_limited") or []
    hidden = int(row.get("tools_hidden_unavailable") or 0)
    if not (unavailable or limited or hidden):
        return []
    lines = [f"{label}{stamp}:"]
    if unavailable:
        lines.append(f"  Not available to you ({len(unavailable)}):")
        lines.extend(f"    - {_name(t)} ({_source(t)}): {t.get('detail') or t.get('reason')}" for t in unavailable)
    if limited:
        lines.append(f"  Limited, a call may be refused ({len(limited)}):")
        for t in limited:
            reason = " ".join(part for part in (t.get("message"), t.get("remedy")) if part)
            lines.append(f"    - {_name(t)} ({_source(t)}): {reason or t.get('code')}")
    if hidden:
        plural = "s" if hidden != 1 else ""
        lines.append(f"  {hidden} more tool{plural} unavailable; the agent's owner can say why.")
    return lines
