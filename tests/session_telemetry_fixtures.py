from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).parent / "fixtures" / "session_telemetry"


def fixture_dir(name: str) -> Path:
    return ROOT / name


def batches(name: str) -> list[tuple[str, bytes]]:
    out = []
    for path in sorted(fixture_dir(name).glob("*.bin")):
        signal = path.name.split(".")[1]
        out.append((signal, path.read_bytes()))
    return out


def transcript_lines(name: str) -> list[dict]:
    directory = fixture_dir(name)
    path = directory / "transcript.jsonl"
    if not path.exists():
        path = directory / "rollout.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def claude_prompt_batch(
    session_id: str, prompt: str, *, attrs: dict | None = None, resource: dict | None = None
) -> bytes:
    from opentelemetry.proto.collector.logs.v1 import logs_service_pb2

    message = logs_service_pb2.ExportLogsServiceRequest()
    resource_logs = message.resource_logs.add()
    for key, value in {"service.name": "claude-code", **(resource or {})}.items():
        resource_logs.resource.attributes.add(key=key).value.string_value = value
    record = resource_logs.scope_logs.add().log_records.add()
    record.time_unix_nano = 1_791_100_800_000_000_000
    fields = {
        "session.id": session_id,
        "event.name": "user_prompt",
        "event.timestamp": "2026-10-04T08:00:00Z",
        "prompt.id": f"{session_id}-p1",
        "prompt": prompt,
        **(attrs or {}),
    }
    for key, value in fields.items():
        record.attributes.add(key=key).value.string_value = value
    return message.SerializeToString()
