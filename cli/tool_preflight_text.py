from __future__ import annotations


def unavailable_tools_lines(unavailable: list[dict]) -> list[str]:
    plural = "s" if len(unavailable) != 1 else ""
    verb = "are" if plural else "is"
    head = f"{len(unavailable)} tool{plural} of this agent {verb} not available to you:"
    return [head] + [
        f"  - {t.get('name') or 'a tool'} ({t.get('source_name') or 'a connection you cannot see'}): "
        f"{t.get('detail') or t.get('reason')}"
        for t in unavailable
    ]
