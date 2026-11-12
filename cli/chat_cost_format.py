from collections.abc import Mapping


def format_chat_cost(row: Mapping[str, object], *, table: bool = False) -> str:
    value = row.get("cost_usd")
    if not isinstance(value, (int, float)):
        return "unavailable"
    formatted = f"${value:>9.4f}" if table else f"${value:.4f}"
    if row.get("cost_complete") is False or row.get("cost_accounting") == "partial":
        return f"{formatted} (partial)"
    return formatted
