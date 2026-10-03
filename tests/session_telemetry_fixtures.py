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
