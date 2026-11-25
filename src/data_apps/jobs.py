from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from src import scheduler

JOBS_FILE = "agnes-config/jobs.json"
JOBS_FILE_MAX_BYTES = 65536
JOBS_SWITCH = "data_app_jobs"
MAX_JOBS = 20
MAX_COMMAND_CHARS = 4096
NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,40}")
TIMEOUT_MIN_S = 30
TIMEOUT_MAX_S = 21600
TIMEOUT_DEFAULT_S = 3600
MIN_GAP_MINUTES = 5
MANUAL = "manual"

RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
TIMED_OUT = "timed_out"
LOST = "lost"
STATUSES = (RUNNING, SUCCEEDED, FAILED, TIMED_OUT, LOST)
TRIGGER_SCHEDULE = "schedule"
WORKFLOW_TRIGGER_PREFIX = "workflow:"
INSTANCE_WORKFLOW_TRIGGER_PREFIX = f"{WORKFLOW_TRIGGER_PREFIX}instance:"
TIMEOUT_EXIT_CODE = 124
SUMMARY_MAX_CHARS = 200
RUNS_KEEP = 50
RUNS_LIST_DEFAULT = 20

_KEYS = frozenset({"name", "command", "schedule", "timeout_s", "params"})
_REQUIRED = ("name", "command", "schedule")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class JobsFileError(ValueError):
    def __init__(self, code: str, detail: dict[str, Any]):
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class JobSpec:
    name: str
    command: str
    schedule: str
    timeout_s: int
    params: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": self.command,
            "schedule": self.schedule,
            "timeout_s": self.timeout_s,
            "params": self.params,
        }


def jobs_enabled() -> bool:
    from app import switches

    return bool(switches.switch_value(JOBS_SWITCH))


def parse_jobs_file(raw: str) -> list[JobSpec]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise JobsFileError("jobs_file_invalid_json", {"line": exc.lineno, "column": exc.colno}) from exc
    if not isinstance(data, list):
        raise JobsFileError("jobs_file_invalid_shape", {"expected": "array", "got": type(data).__name__})
    if len(data) > MAX_JOBS:
        raise JobsFileError("jobs_file_too_many_jobs", {"count": len(data), "max": MAX_JOBS})
    jobs: list[JobSpec] = []
    for index, entry in enumerate(data):
        job = parse_job(index, entry)
        if any(existing.name == job.name for existing in jobs):
            raise JobsFileError("job_name_duplicate", {"index": index, "name": job.name})
        jobs.append(job)
    return jobs


def parse_job(index: int, entry: object) -> JobSpec:
    if not isinstance(entry, dict):
        raise JobsFileError("job_invalid_shape", {"index": index, "expected": "object", "got": type(entry).__name__})
    unknown = sorted(str(key) for key in entry if key not in _KEYS)
    missing = [key for key in _REQUIRED if key not in entry]
    if unknown or missing:
        raise JobsFileError("job_invalid_shape", {"index": index, "unknown": unknown, "missing": missing})
    name = entry["name"]
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise JobsFileError("job_name_invalid", {"index": index, "pattern": NAME_RE.pattern})
    command = entry["command"]
    if not isinstance(command, str) or not command.strip() or len(command) > MAX_COMMAND_CHARS or "\x00" in command:
        raise JobsFileError("job_command_invalid", {"index": index, "name": name, "max_chars": MAX_COMMAND_CHARS})
    schedule = _schedule(index, name, entry["schedule"])
    return JobSpec(
        name=name,
        command=command,
        schedule=schedule,
        timeout_s=_timeout(index, name, entry.get("timeout_s", TIMEOUT_DEFAULT_S)),
        params=_params(index, name, schedule, entry["params"]) if "params" in entry else None,
    )


def _params(index: int, name: str, schedule: str, value: object) -> dict[str, Any]:
    from src.workflows.param_schema import compile_params

    schema, problems = compile_params(value)
    if schema is None:
        detail = [f"{param}: {message}" if param else message for param, message in problems]
        raise JobsFileError("job_params_invalid", {"index": index, "name": name, "problems": detail})
    if schedule != MANUAL and schema["required"]:
        raise JobsFileError(
            "job_params_required_on_schedule", {"index": index, "name": name, "required": list(schema["required"])}
        )
    return schema


def _schedule(index: int, name: str, value: object) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not scheduler.is_valid_schedule(text) or scheduler.classify_schedule(text) == "on_change":
        raise JobsFileError("job_schedule_invalid", {"index": index, "name": name})
    if scheduler.classify_schedule(text) == MANUAL:
        return MANUAL
    gap = scheduler.shortest_gap_minutes(text)
    if gap is not None and gap < MIN_GAP_MINUTES:
        raise JobsFileError("job_schedule_too_frequent", {"index": index, "name": name, "min_minutes": MIN_GAP_MINUTES})
    return text


def _timeout(index: int, name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not TIMEOUT_MIN_S <= value <= TIMEOUT_MAX_S:
        raise JobsFileError(
            "job_timeout_invalid", {"index": index, "name": name, "min": TIMEOUT_MIN_S, "max": TIMEOUT_MAX_S}
        )
    return value


def summary_of(log: str) -> str:
    for line in reversed(log.splitlines()):
        text = _CONTROL.sub("", _ANSI.sub("", line)).strip()
        if text:
            return text[:SUMMARY_MAX_CHARS]
    return ""


def outcome_of(exit_code: int | None) -> str:
    if exit_code == 0:
        return SUCCEEDED
    if exit_code == TIMEOUT_EXIT_CODE:
        return TIMED_OUT
    return FAILED
