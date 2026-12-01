from __future__ import annotations

import json
import random
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
TOKENS = "coalesce(input_tokens,0)+coalesce(output_tokens,0)+coalesce(cache_read_tokens,0)"


@pytest.fixture
def env(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import users_repo

    users_repo().create("u-anna", "anna@example.com", "Anna")
    import app.switches

    real = app.switches.switch_value
    on = {
        "session_projection_incremental",
        "session_projection_merged_incremental",
        "session_projection_reattribution",
    }
    monkeypatch.setattr(app.switches, "switch_value", lambda name: True if name in on else real(name))
    yield pg_engine_with_schema, tmp_path
    db_pg.dispose()


def _body(records: list[dict]) -> bytes:
    from opentelemetry.proto.collector.logs.v1 import logs_service_pb2

    message = logs_service_pb2.ExportLogsServiceRequest()
    resource_logs = message.resource_logs.add()
    resource_logs.resource.attributes.add(key="service.name").value.string_value = "claude-code"
    scope = resource_logs.scope_logs.add()
    for attrs in records:
        record = scope.log_records.add()
        at = datetime.fromisoformat(attrs["event.timestamp"].replace("Z", "+00:00"))
        record.time_unix_nano = int(at.timestamp() * 1e9)
        for key, value in attrs.items():
            record.attributes.add(key=key).value.string_value = str(value)
    return message.SerializeToString()


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


@dataclass(repr=False)
class Session:
    csid: str
    request_ids: bool
    rng: random.Random
    batches: list[list[dict]] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)
    truth: int = 0
    clock: datetime = T0
    seq: int = 0

    def turn(self) -> None:
        self.clock += timedelta(seconds=self.rng.choice([20, 60, 180, 600]))
        prompt_id = f"{self.csid}-p{len(self.batches)}"
        records = [
            {
                "session.id": self.csid,
                "event.name": "user_prompt",
                "event.timestamp": _iso(self.clock),
                "prompt.id": prompt_id,
                "prompt": "do the thing",
            }
        ]
        parent = str(uuid.uuid4())
        self.lines.append(
            {
                "type": "user",
                "uuid": parent,
                "sessionId": self.csid,
                "timestamp": _iso(self.clock),
                "promptId": prompt_id,
                "message": {"role": "user", "content": "do the thing"},
            }
        )
        steps = ["main"] * self.rng.randint(1, 4)
        if self.rng.random() < 0.5:
            steps += ["sub"] * self.rng.randint(2, 6)
        for kind in steps:
            self.clock += timedelta(seconds=self.rng.uniform(2, 30))
            self.seq += 1
            counts = {
                "input_tokens": self.rng.randint(3, 12),
                "output_tokens": self.rng.randint(40, 1500),
                "cache_read_tokens": self.rng.randint(15_000, 180_000),
                "cache_creation_tokens": self.rng.randint(150, 6000),
            }
            request_id = f"req_{uuid.uuid4().hex[:20]}"
            duration = self.rng.randint(800, 9000)
            attrs = {
                "session.id": self.csid,
                "event.name": "api_request",
                "event.timestamp": _iso(self.clock),
                "event.sequence": self.seq,
                "model": "claude-sonnet-5-5",
                "duration_ms": duration,
                "query_source": "sdk" if kind == "main" else "agent:builtin:x",
                **counts,
            }
            if kind == "sub":
                attrs["agent.name"] = "general-purpose"
            if self.request_ids:
                attrs["request_id"] = request_id
            records.append(attrs)
            self.truth += sum(counts.values())
            if kind == "sub":
                continue
            self.lines.append(
                {
                    "type": "assistant",
                    "uuid": str(uuid.uuid4()),
                    "parentUuid": parent,
                    "sessionId": self.csid,
                    "timestamp": _iso(self.clock - timedelta(milliseconds=duration)),
                    "requestId": request_id,
                    "message": {
                        "id": f"msg_{uuid.uuid4().hex[:20]}",
                        "role": "assistant",
                        "model": "claude-sonnet-5-5",
                        "content": [{"type": "text", "text": "ok"}],
                        "usage": {
                            "input_tokens": counts["input_tokens"],
                            "output_tokens": counts["output_tokens"],
                            "cache_read_input_tokens": counts["cache_read_tokens"],
                            "cache_creation_input_tokens": counts["cache_creation_tokens"],
                        },
                    },
                }
            )
        self.batches.append(records)


class Run:
    def __init__(self, engine, tmp: Path, seed: int, *, request_ids: bool = True):
        rng = random.Random(seed)
        self.engine, self.tmp = engine, tmp
        self.s = Session(csid=str(uuid.UUID(int=rng.getrandbits(128))), request_ids=request_ids, rng=rng)
        self.sid: str | None = None
        self.delivered = 0

    def grow(self, turns: int, *, gap: timedelta | None = None) -> None:
        if gap is not None:
            self.s.clock += gap
        for _ in range(turns):
            self.s.turn()
        self.deliver()

    def deliver(self, *, grouped: bool = False) -> None:
        from src.repositories import client_sessions_repo
        from src.session_telemetry.ingest import ingest, ingest_group, prepare_batch
        from src.session_telemetry.projection import project_session

        for records in self.s.batches[self.delivered :]:
            if grouped:
                batch = prepare_batch(
                    "logs", _body(records), token_user=PERSON, token_id="tok", received_at=self.s.clock
                )
                ingest_group([batch], lambda conn: None)
            else:
                ingest("logs", _body(records), token_user=PERSON, token_id="tok", received_at=self.s.clock)
            self.delivered += 1
            self.sid = self.sid or client_sessions_repo().find("claude_code", self.s.csid)["id"]
            project_session(self.sid)

    def path(self) -> Path:
        directory = self.tmp / "user_sessions" / PERSON["id"]
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"{self.s.csid}.jsonl"

    def upload(self, lines: list[dict] | None = None) -> None:
        from services.session_pipeline.runner import process_single_session

        self.path().write_text("\n".join(json.dumps(line) for line in (lines or self.s.lines)))
        assert process_single_session(PERSON["id"], f"{self.s.csid}.jsonl")

    def retract(self) -> None:
        from src.session_purge import purge_session_files

        report = purge_session_files([f"{PERSON['id']}/{self.s.csid}.jsonl"])
        assert not report.failed, report.failed

    def mark_private(self) -> None:
        from src.repositories import client_sessions_repo

        assert client_sessions_repo().mark_private(self.s.csid, PERSON["id"]) is not None

    def _sum(self, sql: str, **params) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(sa.text(sql), {"s": self.s.csid, **params}).scalar() or 0)

    def counted(self) -> int:
        return self._sum(
            f"select sum({TOKENS} + coalesce(cache_creation_tokens,0)) from usage_turns where session_id = :s"
        )

    def stored(self, source: str) -> int:
        return self._sum(
            f"select sum({TOKENS} + coalesce(e.cache_write_tokens,0)) from client_session_events e "
            "join client_sessions s on s.id = e.session_id and s.part = e.part "
            "where s.client_session_id = :s and e.kind = 'usage' and e.source = :src",
            src=source,
        )


@pytest.mark.parametrize("private", [False, True], ids=["retracted", "private_then_retracted"])
@pytest.mark.parametrize("request_ids", [True, False], ids=["request_id", "no_request_id"])
def test_retracting_a_merged_transcript_keeps_every_telemetry_token(env, request_ids, private):
    run = Run(*env, seed=12, request_ids=request_ids)
    run.grow(30)
    assert run.counted() == run.s.truth
    run.upload()
    assert run.counted() == run.s.truth
    if private:
        run.mark_private()
    run.retract()
    assert run.counted() == run.s.truth
    assert (run.stored("telemetry"), run.stored("file")) == (run.s.truth, 0)


def test_retracting_a_transcript_reuploaded_after_a_resume_keeps_every_telemetry_token(env):
    run = Run(*env, seed=13)
    run.grow(15)
    run.upload()
    run.grow(10, gap=timedelta(days=5))
    run.upload()
    assert run.counted() == run.s.truth
    run.retract()
    assert run.counted() == run.s.truth
    assert (run.stored("telemetry"), run.stored("file")) == (run.s.truth, 0)


def test_a_stale_upload_keeps_the_newer_hashed_telemetry_usage(env):
    run = Run(*env, seed=15, request_ids=False)
    run.grow(10)
    stale = list(run.s.lines)
    run.grow(10, gap=timedelta(days=5))
    run.upload(stale)
    assert run.counted() == run.s.truth
    run.retract()
    assert run.counted() == run.s.truth
    assert (run.stored("telemetry"), run.stored("file")) == (run.s.truth, 0)


@pytest.mark.parametrize("grouped", [False, True], ids=["direct", "inbox"])
def test_telemetry_delivered_after_the_upload_survives_its_retraction(env, grouped):
    run = Run(*env, seed=16)
    run.grow(10)
    run.s.turn()
    run.upload()
    run.deliver(grouped=grouped)
    assert run.counted() == run.s.truth
    run.retract()
    assert run.counted() == run.s.truth
    assert (run.stored("telemetry"), run.stored("file")) == (run.s.truth, 0)
