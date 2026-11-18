from __future__ import annotations

import csv
import io
import math
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

MIN_RATE_COUNT = 10
WEEK = timedelta(days=7)
RECENT_WEEKS = 4

TrendRange = Literal["4w", "3m", "launch", "all"]
TREND_RANGES: tuple[TrendRange, ...] = ("4w", "3m", "launch", "all")
LaunchSource = Literal["admin_set", "first_conversation"]


def small_sample(conversations: int) -> bool:
    return conversations < MIN_RATE_COUNT


def rate(succeeded: int, conversations: int) -> float | None:
    return succeeded / conversations if conversations else None


def parse_launch_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def resolve_launch(admin_set: date | None, first_conversation: datetime | None) -> dict[str, Any]:
    if admin_set is not None:
        return {"date": admin_set, "source": "admin_set"}
    if first_conversation is not None:
        return {"date": first_conversation.date(), "source": "first_conversation"}
    return {"date": None, "source": None}


def day_start(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=UTC)


def range_start(
    trend_range: TrendRange, *, until: datetime, launch: date | None, first_conversation: datetime | None
) -> datetime:
    if trend_range == "3m":
        return until - WEEK * 13
    if trend_range in ("launch", "all"):
        start = day_start(launch) if trend_range == "launch" and launch is not None else first_conversation
        if start is not None and start < until:
            return start
    return until - WEEK * RECENT_WEEKS


def range_weeks(start: datetime, until: datetime) -> int:
    return max(1, math.ceil((until - start) / WEEK))


def week_windows(since: datetime, until: datetime) -> list[tuple[datetime, datetime]]:
    return [
        (since + WEEK * index, min(since + WEEK * (index + 1), until)) for index in range(range_weeks(since, until))
    ]


def counts(conversations: int, people: int | None, succeeded: int) -> dict[str, Any]:
    row: dict[str, Any] = {
        "conversations": conversations,
        "succeeded": succeeded,
        "success_rate": rate(succeeded, conversations),
        "small_sample": small_sample(conversations),
    }
    if people is not None:
        row["people"] = people
    return row


def weekly_series(
    buckets: dict[int, dict[str, int]], *, since: datetime, until: datetime, people: bool = True
) -> list[dict[str, Any]]:
    series = []
    for index, (start, end) in enumerate(week_windows(since, until)):
        row = buckets.get(index, {})
        series.append(
            {
                "since": start,
                "until": end,
                **counts(
                    int(row.get("conversations", 0)),
                    int(row.get("people", 0)) if people else None,
                    int(row.get("succeeded", 0)),
                ),
            }
        )
    return series


def _theme_counts(row: dict[str, Any] | None) -> dict[str, Any]:
    row = row or {}
    return counts(int(row.get("conversations", 0)), int(row.get("users", 0)), int(row.get("succeeded", 0)))


def recent_since(as_of: datetime, since: datetime | None) -> datetime:
    start = as_of - WEEK * RECENT_WEEKS
    return max(start, since) if since is not None else start


def build_snapshot_payload(
    *,
    as_of: datetime,
    recent_since: datetime,
    since: datetime | None,
    launch: dict[str, Any],
    adoption: dict[str, int],
    recent_adoption: dict[str, int],
    themes: list[dict[str, Any]],
    recent_themes: list[dict[str, Any]],
) -> dict[str, Any]:
    recent_by_id = {row["node_id"]: row for row in recent_themes}
    rows = []
    for theme in themes:
        if not theme.get("conversations") and not recent_by_id.get(theme["node_id"], {}).get("conversations"):
            continue
        rows.append(
            {
                "theme_id": theme["node_id"],
                "name": theme.get("name"),
                **_theme_counts(theme),
                "recent": _theme_counts(recent_by_id.get(theme["node_id"])),
            }
        )
    rows.sort(key=lambda row: (-row["conversations"], row["name"] or "", row["theme_id"]))
    launch_date = launch.get("date")
    return {
        "version": 1,
        "min_rate_count": MIN_RATE_COUNT,
        "launch": {
            "date": launch_date.isoformat() if isinstance(launch_date, date) else launch_date,
            "source": launch.get("source"),
        },
        "since": since.isoformat() if since else None,
        "as_of": as_of.isoformat(),
        "recent_since": recent_since.isoformat(),
        "adoption": counts(int(adoption["conversations"]), int(adoption["people"]), int(adoption["succeeded"])),
        "recent": counts(
            int(recent_adoption["conversations"]), int(recent_adoption["people"]), int(recent_adoption["succeeded"])
        ),
        "themes": rows,
    }


def _delta(after: float | int | None, before: float | int | None) -> float | int | None:
    if after is None or before is None:
        return None
    return after - before


def compare_payloads(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    old = {row["theme_id"]: row for row in before["themes"]}
    new = {row["theme_id"]: row for row in after["themes"]}
    themes = []
    for theme_id in [*new, *(key for key in old if key not in new)]:
        a, b = old.get(theme_id), new.get(theme_id)
        status = "both" if a and b else ("new" if b else "gone")
        source = b or a
        assert source is not None
        themes.append(
            {
                "theme_id": theme_id,
                "name": source.get("name"),
                "status": status,
                "before": _row_counts(a),
                "after": _row_counts(b),
                "conversations_change": _delta(b and b["conversations"], a and a["conversations"])
                if status == "both"
                else None,
                "people_change": _delta(b and b["people"], a and a["people"]) if status == "both" else None,
                "success_rate_change": _delta(b and b["success_rate"], a and a["success_rate"])
                if status == "both"
                else None,
            }
        )
    order = {"new": 0, "both": 1, "gone": 2}
    themes.sort(
        key=lambda row: (order[row["status"]], -((row["after"] or row["before"] or {}).get("conversations", 0)))
    )
    return {
        "adoption": {
            "before": before["adoption"],
            "after": after["adoption"],
            "conversations_change": after["adoption"]["conversations"] - before["adoption"]["conversations"],
            "people_change": after["adoption"]["people"] - before["adoption"]["people"],
            "success_rate_change": _delta(after["adoption"]["success_rate"], before["adoption"]["success_rate"]),
        },
        "themes": themes,
    }


def _row_counts(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in ("conversations", "people", "succeeded", "success_rate", "small_sample")}


def _percent(value: float | None, small: bool) -> str:
    if value is None:
        return "—"
    text = f"{round(value * 100)}%"
    return f"{text} (small sample)" if small else text


def _day(value: str | None) -> str:
    return value[:10] if value else "—"


def _recent_label(payload: dict[str, Any]) -> str:
    full = datetime.fromisoformat(payload["as_of"]) - WEEK * RECENT_WEEKS
    label = f"Last {RECENT_WEEKS} weeks"
    return label if datetime.fromisoformat(payload["recent_since"]) <= full else f"{label} (since launch)"


def render_markdown(snapshot: dict[str, Any]) -> str:
    payload = snapshot["payload"]
    adoption, recent = payload["adoption"], payload["recent"]
    recent_label = _recent_label(payload)
    title = snapshot.get("label") or f"Session analysis snapshot {_day(payload['as_of'])}"
    lines = [
        f"# {title}",
        "",
        f"- As of: {_day(payload['as_of'])}",
        f"- Since: {_day(payload['since'])} (launch: {payload['launch']['date'] or '—'}, "
        f"{_launch_word(payload['launch']['source'])})",
        f"- Taken: {_day(_iso(snapshot['taken_at']))}",
    ]
    if snapshot.get("backdated"):
        lines.append(f"- Back-dated: uses the Themes as they were on {_day(_iso(snapshot['taken_at']))}")
    lines += [
        f"- Rates from fewer than {payload['min_rate_count']} conversations are marked as a small sample.",
        "",
        "## Adoption",
        "",
        "| Period | Conversations | People | Success rate |",
        "|---|---:|---:|---:|",
        f"| Since launch | {adoption['conversations']} | {adoption['people']} | "
        f"{_percent(adoption['success_rate'], adoption['small_sample'])} |",
        f"| {recent_label} | {recent['conversations']} | {recent['people']} | "
        f"{_percent(recent['success_rate'], recent['small_sample'])} |",
        "",
        "## Success by Theme",
        "",
        f"| Theme | Conversations | People | Success rate | {recent_label} | Success rate, {recent_label.lower()} |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in payload["themes"]:
        name = _cell(row["name"] or "Unnamed Theme")
        lines.append(
            f"| {name} | {row['conversations']} | {row['people']} | "
            f"{_percent(row['success_rate'], row['small_sample'])} | {row['recent']['conversations']} | "
            f"{_percent(row['recent']['success_rate'], row['recent']['small_sample'])} |"
        )
    if not payload["themes"]:
        lines.append("| No Themes yet | | | | | |")
    return "\n".join(lines) + "\n"


CSV_COLUMNS = (
    "theme_id",
    "theme",
    "conversations",
    "people",
    "succeeded",
    "success_rate",
    "small_sample",
    "recent_conversations",
    "recent_people",
    "recent_succeeded",
    "recent_success_rate",
    "recent_small_sample",
)


def render_csv(snapshot: dict[str, Any]) -> str:
    payload = snapshot["payload"]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    writer.writerow(_csv_row("", "All conversations", payload["adoption"], payload["recent"]))
    for row in payload["themes"]:
        writer.writerow(_csv_row(row["theme_id"], row["name"] or "", row, row["recent"]))
    return buffer.getvalue()


def _csv_row(theme_id: str, name: str, total: dict[str, Any], recent: dict[str, Any]) -> list[Any]:
    return [
        theme_id,
        _csv_text(name),
        total["conversations"],
        total["people"],
        total["succeeded"],
        "" if total["success_rate"] is None else round(total["success_rate"], 4),
        str(total["small_sample"]).lower(),
        recent["conversations"],
        recent["people"],
        recent["succeeded"],
        "" if recent["success_rate"] is None else round(recent["success_rate"], 4),
        str(recent["small_sample"]).lower(),
    ]


def _csv_text(value: str) -> str:
    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value else None


def _launch_word(source: str | None) -> str:
    return {"admin_set": "set by an admin", "first_conversation": "first analysed conversation"}.get(
        source or "", "no conversations yet"
    )
