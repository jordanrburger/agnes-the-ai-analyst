from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

WORLD_FILE = Path(__file__).resolve().parents[2] / "demo" / "world.json"
UNITS = {"m": "minutes", "h": "hours", "d": "days"}


def load() -> dict[str, Any]:
    return json.loads(WORLD_FILE.read_text(encoding="utf-8"))


def ago(text: str, now: datetime | None = None) -> datetime:
    parts = re.findall(r"(\d+)([mhd])", text)
    if not parts or "".join(n + u for n, u in parts) != text:
        raise ValueError(f"not a duration like 3d or 2h30m: {text!r}")
    delta = timedelta()
    for number, unit in parts:
        delta += timedelta(**{UNITS[unit]: int(number)})
    return (now or datetime.now(UTC)) - delta


def by_key(rows: list[dict[str, Any]], key: str = "key") -> dict[str, dict[str, Any]]:
    return {row[key]: row for row in rows}
