from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import math
import random
import os
import signal
import ssl
import sys
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import certifi
import httpx
import yaml
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
from opentelemetry.proto.common.v1 import common_pb2
from opentelemetry.proto.trace.v1 import trace_pb2

DESCRIPTION = """\
Open-loop OTLP ingest load generator for /api/otlp/v1/{logs,traces}.

Sends OTLP http/protobuf export requests shaped like Claude Code's OpenTelemetry
exporter: every virtual user holds a telemetry token and walks a stream of
sessions (user_prompt, api_request, assistant_response and tool_result log
events; interaction, llm_request and tool spans), each with
increasing event.sequence and timestamps. Arrivals are scheduled by the clock at
the target rate whatever the server answers; when the in-flight cap is reached
an arrival is dropped and counted (dropped_at_cap), never silently delayed.

Tokens: mint them for throwaway accounts on the TEST instance with
scripts/stress/provision.py and pass the state file as --tokens:

    export AGNES_ADMIN_TOKEN="$(cat /path/to/admin-session-jwt)"
    python scripts/stress/provision.py create --base-url https://<test-host> \\
        --identity-kind user --token-kind telemetry --count 20 \\
        --state /path/otlp-identities.json

--token-kind telemetry mints the same token `agnes telemetry enable` uses
(POST /auth/tokens/telemetry). A plain text file with one token per line works
too. Tokens are read from the file and never printed.

Teardown, in this order: `provision.py teardown --state ...` deactivates the
accounts (their tokens stop working but are only suspended); wait until
GET /api/admin/telemetry/ingest shows no pending rows and the server-side
measurements are captured, because with store-first ingest a 200 only means the
batch is in the inbox and the drain drops rows of a deleted account; then
`provision.py teardown --state ... --purge-identities --purge-group` deletes the
accounts, which revokes their tokens.

Example, a three-step ramp:

    python scripts/stress/otlp_ingest.py \\
        --base-url https://<test-host> --allow-host <test-host> \\
        --i-know-this-is-not-production \\
        --tokens /path/otlp-identities.json --virtual-users 200 \\
        --steps 1900,3800,5700 --step-seconds 300 \\
        --out /path/otlp-ramp.jsonl

Every flag can also come from --profile (JSON or YAML, keys are the flag names
with underscores); flags given on the command line win.
"""

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
SAFETY_PAUSE_SECONDS = 5.0
RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})
REFUSED_STATUSES = frozenset({429, 503})
RECEIVER_TIMEOUTS = ("read_timeout", "deadline_awaiting_response")
CLIENT_SIDE_TIMEOUTS = ("write_timeout", "pool_timeout", "deadline_before_response")
AWAITING_RESPONSE_EVENTS = ("receive_response_headers", "receive_response_body")
RECEIVER_REASON_CODES = frozenset(
    {
        "otlp_batch_too_large",
        "otlp_batch_undecodable",
        "otlp_busy",
        "otlp_client_disconnected",
        "otlp_collector_refused",
        "otlp_collector_unreachable",
        "otlp_inbox",
        "otlp_protobuf_only",
        "otlp_signal_not_supported",
        "otlp_unauthorized",
        "otlp_unknown_signal",
    }
)
CONNECT_EVENTS = ("connection.connect_tcp.", "connection.start_tls.")
FOLDER_DOMAIN = "agnes-folder-v1:"
FOLDER_FINGERPRINT_LENGTH = 32
PROTOBUF = "application/x-protobuf"
LOGS_BODY_QUANTILES = "0:1175,0.1:2351,0.5:6959,0.9:20601,0.95:32780,0.9899:40975,0.99:267822,1:406303"
TRACES_BODY_QUANTILES = "0:1016,0.1:2032,0.5:6315,0.9:19623,0.95:31252,0.9811:39065,0.99:248991,1:300618"
LATENCY_BUCKET_GROWTH = 1.01
LATENCY_FLOOR_MS = 0.01
MODEL = "claude-sonnet-4-5-20250929"
TOOLS = ("Read", "Bash", "Grep", "Edit", "Glob", "Write")
WORDS = (
    "the table query revenue customer order region month join filter select from where group count sum "
    "average daily weekly metric column schema snapshot result value total distinct partition window rank "
    "file path read write edit command output error status session analysis report chart dataset sample "
    "check compare explain summarize because therefore however first second next then finally note issue"
).split()


@dataclass(frozen=True)
class Step:
    index: int
    rate_per_minute: float
    start_s: float
    end_s: float


@dataclass(frozen=True)
class SizeModel:
    knots: tuple[tuple[float, int], ...]
    bytes_per_record: int
    max_records: int

    def draw(self, rng: random.Random) -> tuple[int, int]:
        u = rng.random()
        for (u0, v0), (u1, v1) in zip(self.knots, self.knots[1:]):
            if u <= u1:
                t = (u - u0) / (u1 - u0)
                size = int(round(math.exp(math.log(v0) + t * (math.log(v1) - math.log(v0)))))
                break
        else:
            size = self.knots[-1][1]
        return size, max(1, min(self.max_records, round(size / self.bytes_per_record)))


def tls_context() -> ssl.SSLContext:
    cafile, capath = os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR")
    if cafile:
        return ssl.create_default_context(cafile=cafile)
    if capath:
        return ssl.create_default_context(capath=capath)
    return ssl.create_default_context(cafile=certifi.where())


def parse_quantiles(text: str, flag: str) -> tuple[tuple[float, int], ...]:
    try:
        knots = tuple((float(u), int(v)) for u, v in (part.split(":") for part in str(text).split(",")))
    except ValueError:
        raise SystemExit(
            f"{flag} must be comma-separated quantile:bytes pairs, e.g. 0:1000,0.5:7000,1:400000"
        ) from None
    us = [u for u, _ in knots]
    sizes = [v for _, v in knots]
    if (
        len(knots) < 2
        or not all(math.isfinite(u) for u in us)
        or us[0] != 0.0
        or us[-1] != 1.0
        or any(b <= a for a, b in zip(us, us[1:]))
        or sizes[0] < 1
        or any(b < a for a, b in zip(sizes, sizes[1:]))
    ):
        raise SystemExit(
            f"{flag}: quantiles must start at 0, end at 1 and increase; sizes must be at least 1 byte and not decrease"
        )
    return knots


class TextSource:
    def __init__(self, rng: random.Random, size: int) -> None:
        words: list[str] = []
        length = 0
        while length < size:
            word = rng.choice(WORDS)
            words.append(word)
            length += len(word) + 1
        self._corpus = " ".join(words)
        self._rng = rng

    def take(self, length: int) -> str:
        length = max(0, min(length, len(self._corpus) - 1))
        start = self._rng.randrange(0, len(self._corpus) - length)
        return self._corpus[start : start + length]


@dataclass
class ToolCall:
    tool_use_id: str
    tool_name: str
    start_ns: int
    end_ns: int


@dataclass
class Session:
    session_id: str
    trace_id: bytes
    interaction_span_id: bytes
    clock_ns: int
    prompts_left: int
    sequence: int = 0
    prompt_id: str = ""
    turn_open: bool = False
    turn_start_ns: int = 0
    tools_left_in_turn: int = 0
    untraced_tools: list[ToolCall] = field(default_factory=list)


@dataclass
class VirtualUser:
    index: int
    token: str
    email: Optional[str]
    install_id: str
    folder_fingerprint: str
    session: Optional[Session] = None
    retired: list[Session] = field(default_factory=list)
    pending_tools: int = 0
    sessions_started: int = 0


@dataclass
class Batch:
    signal: str
    body: bytes
    raw_bytes: int
    records: int
    user: VirtualUser
    session_id: str
    scheduled_at: float
    step: int


class PayloadFactory:
    def __init__(self, args: argparse.Namespace, rng: random.Random, ids: random.Random) -> None:
        self._rng = rng
        self._ids = ids
        self._text = TextSource(rng, args.text_corpus_bytes)
        self._sizes = {
            "logs": SizeModel(args.logs_knots, args.bytes_per_record, args.max_records),
            "traces": SizeModel(args.traces_knots, args.bytes_per_record, args.max_records),
        }
        self._logs_share = args.logs_share
        self._prompts_per_session = args.prompts_per_session
        self._tools_per_turn = args.tools_per_turn
        self._resource = {
            "host.arch": args.resource_host_arch,
            "os.type": args.resource_os_type,
            "os.version": args.resource_os_version,
            "service.name": "claude-code",
            "service.version": args.client_version,
        }
        self._client_version = args.client_version
        self._max_untraced = args.max_untraced_tools
        self.untraced_tools_dropped = 0
        self.retired_sessions_dropped = 0

    def next_batch(self, user: VirtualUser) -> tuple[str, bytes, int, str]:
        signal = "logs" if self._rng.random() < self._logs_share else "traces"
        target_bytes, records = self._sizes[signal].draw(self._rng)
        session = self._session_for(user)
        if signal == "logs":
            entries = []
            for _ in range(records):
                session = self._session_for(user)
                entries.append(self._log_entry(user, session))
            body = self._sized(entries, target_bytes, self._logs_message)
        else:
            entries = self._span_entries(user, session, records)
            body = self._sized(entries, target_bytes, self._traces_message)
        return signal, body, len(entries), session.session_id

    def _session_for(self, user: VirtualUser) -> Session:
        session = user.session
        if session is None or (session.prompts_left <= 0 and not session.turn_open):
            if session is not None and self._logs_share < 1.0 and (session.untraced_tools or session.turn_start_ns):
                if len(user.retired) >= self._max_untraced:
                    dropped = user.retired.pop(0)
                    user.pending_tools -= len(dropped.untraced_tools)
                    self.untraced_tools_dropped += len(dropped.untraced_tools)
                    self.retired_sessions_dropped += 1
                user.retired.append(session)
            session = Session(
                session_id=str(uuid.UUID(int=self._ids.getrandbits(128), version=4)),
                trace_id=self._ids.getrandbits(128).to_bytes(16, "big"),
                interaction_span_id=self._ids.getrandbits(64).to_bytes(8, "big"),
                clock_ns=time.time_ns(),
                prompts_left=max(1, int(round(self._rng.expovariate(1.0 / self._prompts_per_session)))),
            )
            user.session = session
            user.sessions_started += 1
        return session

    def _advance(self, session: Session, low_ms: int, high_ms: int) -> int:
        now = time.time_ns()
        stepped = max(session.clock_ns, now - 60_000_000_000) + self._rng.randint(low_ms, high_ms) * 1_000_000
        session.clock_ns = max(session.clock_ns + 1_000_000, min(stepped, now))
        return session.clock_ns

    def _common(self, user: VirtualUser, session: Session) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "user.id": user.install_id,
            "session.id": session.session_id,
            "terminal.type": "vscode",
        }
        if user.email:
            attrs["user.email"] = user.email
        return attrs

    def _log_entry(self, user: VirtualUser, session: Session) -> dict[str, Any]:
        session.sequence += 1
        if not session.turn_open:
            session.turn_open = True
            session.prompt_id = str(uuid.UUID(int=self._ids.getrandbits(128), version=4))
            session.tools_left_in_turn = self._rng.randint(0, self._tools_per_turn * 2)
            session.prompts_left -= 1
            at = self._advance(session, 5_000, 60_000)
            session.turn_start_ns = at
            return self._log(
                "user_prompt", user, session, at, {"prompt_length": "0", "message.uuid": _uuid(self._ids)}, "prompt"
            )
        phase = session.sequence % 4
        if session.tools_left_in_turn > 0 and phase in (0, 1):
            tool_name = self._rng.choice(TOOLS)
            tool_use_id = "toolu_" + self._ids.getrandbits(96).to_bytes(12, "big").hex()
            start = self._advance(session, 50, 2_000)
            end = self._advance(session, 3, 1_500)
            if self._logs_share < 1.0 and user.pending_tools >= self._max_untraced:
                self.untraced_tools_dropped += 1
            elif self._logs_share < 1.0:
                session.untraced_tools.append(ToolCall(tool_use_id, tool_name, start, end))
                user.pending_tools += 1
            session.tools_left_in_turn -= 1
            return self._log(
                "tool_result",
                user,
                session,
                end,
                {
                    "tool_name": tool_name,
                    "tool_use_id": tool_use_id,
                    "success": "true",
                    "duration_ms": str((end - start) // 1_000_000),
                    "tool_input_size_bytes": "0",
                    "tool_result_size_bytes": "0",
                },
                "tool_input",
            )
        if phase == 2:
            at = self._advance(session, 500, 8_000)
            input_tokens = self._rng.randint(5, 50)
            output_tokens = self._rng.randint(50, 1_500)
            return self._log(
                "api_request",
                user,
                session,
                at,
                {
                    "model": MODEL,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cache_read_tokens": self._rng.randint(5_000, 60_000),
                    "cache_creation_tokens": self._rng.randint(0, 5_000),
                    "cost_usd": round(output_tokens * 0.000015, 6),
                    "duration_ms": self._rng.randint(500, 8_000),
                    "ttft_ms": self._rng.randint(300, 2_000),
                    "request_id": "req_" + self._ids.getrandbits(96).to_bytes(12, "big").hex(),
                    "speed": "normal",
                    "query_source": "repl_main_thread",
                },
                None,
            )
        at = self._advance(session, 1, 50)
        if session.tools_left_in_turn <= 0:
            session.turn_open = False
        return self._log(
            "assistant_response",
            user,
            session,
            at,
            {"message.uuid": _uuid(self._ids), "model": MODEL, "query_source": "repl_main_thread"},
            "response",
        )

    def _log(
        self,
        name: str,
        user: VirtualUser,
        session: Session,
        at_ns: int,
        fields: dict[str, Any],
        text_key: Optional[str],
    ) -> dict[str, Any]:
        attrs = {
            **self._common(user, session),
            "event.name": name,
            "event.timestamp": _iso(at_ns),
            "event.sequence": session.sequence,
            "prompt.id": session.prompt_id,
            **fields,
        }
        return {"name": name, "time_ns": at_ns, "attrs": attrs, "text_key": text_key, "trace_id": session.trace_id}

    def _span_entries(self, user: VirtualUser, current: Session, count: int) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        while user.retired and len(entries) < count:
            old = user.retired[0]
            while old.untraced_tools and len(entries) < count:
                user.pending_tools -= 1
                self._tool_spans(user, old, old.untraced_tools.pop(0), entries, count)
            if not old.untraced_tools:
                self._close_interaction(user, old, entries)
                user.retired.pop(0)
        while len(entries) < count:
            if current.untraced_tools:
                user.pending_tools -= 1
                tool = current.untraced_tools.pop(0)
            else:
                tool = self._fresh_tool(current)
            self._tool_spans(user, current, tool, entries, count)
        if not current.turn_open:
            self._close_interaction(user, current, entries)
        return entries

    def _fresh_tool(self, session: Session) -> ToolCall:
        start = self._advance(session, 50, 2_000)
        end = self._advance(session, 3, 1_500)
        tool_use_id = "toolu_" + self._ids.getrandbits(96).to_bytes(12, "big").hex()
        return ToolCall(tool_use_id, self._rng.choice(TOOLS), start, end)

    def _tool_spans(
        self, user: VirtualUser, session: Session, tool: ToolCall, entries: list[dict[str, Any]], count: int
    ) -> None:
        tool_span_id = self._ids.getrandbits(64).to_bytes(8, "big")
        common = self._common(user, session)
        entries.append(
            self._span(
                "claude_code.tool",
                session,
                tool_span_id,
                session.interaction_span_id,
                tool.start_ns,
                tool.end_ns,
                {
                    **common,
                    "span.type": "tool",
                    "tool_name": tool.tool_name,
                    "tool_name_safe": tool.tool_name,
                    "tool_use_id": tool.tool_use_id,
                    "gen_ai.tool.call.id": tool.tool_use_id,
                    "duration_ms": (tool.end_ns - tool.start_ns) // 1_000_000,
                },
                "tool.output",
            )
        )
        if len(entries) < count:
            entries.append(
                self._span(
                    "claude_code.tool.execution",
                    session,
                    self._ids.getrandbits(64).to_bytes(8, "big"),
                    tool_span_id,
                    tool.start_ns,
                    tool.end_ns,
                    {**common, "span.type": "tool.execution", "tool_use_id": tool.tool_use_id, "success": True},
                    None,
                )
            )
        if len(entries) < count:
            llm_end = self._advance(session, 500, 8_000)
            entries.append(
                self._span(
                    "claude_code.llm_request",
                    session,
                    self._ids.getrandbits(64).to_bytes(8, "big"),
                    session.interaction_span_id,
                    tool.end_ns,
                    llm_end,
                    {
                        **common,
                        "span.type": "llm_request",
                        "model": MODEL,
                        "gen_ai.system": "anthropic",
                        "duration_ms": (llm_end - tool.end_ns) // 1_000_000,
                        "input_tokens": self._rng.randint(5, 50),
                        "output_tokens": self._rng.randint(50, 1_500),
                        "success": True,
                        "attempt": 1,
                    },
                    None,
                )
            )

    def _close_interaction(self, user: VirtualUser, session: Session, entries: list[dict[str, Any]]) -> None:
        if not session.turn_start_ns:
            return
        entries.append(
            self._span(
                "claude_code.interaction",
                session,
                session.interaction_span_id,
                b"",
                session.turn_start_ns,
                session.clock_ns,
                {**self._common(user, session), "span.type": "interaction", "interaction.sequence": session.sequence},
                None,
            )
        )
        session.interaction_span_id = self._ids.getrandbits(64).to_bytes(8, "big")
        session.turn_start_ns = 0

    def _span(
        self,
        name: str,
        session: Session,
        span_id: bytes,
        parent_span_id: bytes,
        start_ns: int,
        end_ns: int,
        attrs: dict[str, Any],
        text_key: Optional[str],
    ) -> dict[str, Any]:
        return {
            "name": name,
            "trace_id": session.trace_id,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "start_ns": start_ns,
            "end_ns": end_ns,
            "attrs": attrs,
            "text_key": text_key,
        }

    def _sized(self, entries: list[dict[str, Any]], target_bytes: int, build: Any) -> bytes:
        bare = build(entries, {})
        padded = [i for i, entry in enumerate(entries) if entry["text_key"]]
        deficit = target_bytes - len(bare)
        if deficit <= 0 or not padded:
            return bare
        share = deficit // len(padded)
        texts = {i: self._text.take(share) for i in padded}
        return build(entries, texts)

    def _resource_message(self, resource: Any) -> None:
        for key, value in self._resource.items():
            resource.attributes.add(key=key).value.string_value = value

    def _logs_message(self, entries: list[dict[str, Any]], texts: dict[int, str]) -> bytes:
        message = logs_service_pb2.ExportLogsServiceRequest()
        resource_logs = message.resource_logs.add()
        self._resource_message(resource_logs.resource)
        scope_logs = resource_logs.scope_logs.add()
        scope_logs.scope.name = "com.anthropic.claude_code.events"
        scope_logs.scope.version = self._client_version
        for index, entry in enumerate(entries):
            record = scope_logs.log_records.add()
            record.time_unix_nano = entry["time_ns"]
            record.observed_time_unix_nano = entry["time_ns"]
            record.body.string_value = f"claude_code.{entry['name']}"
            record.trace_id = entry["trace_id"]
            attrs = dict(entry["attrs"])
            if index in texts:
                attrs[entry["text_key"]] = texts[index]
                if entry["name"] == "user_prompt":
                    attrs["prompt_length"] = str(len(texts[index]))
                if entry["name"] == "assistant_response":
                    attrs["response_length"] = len(texts[index])
            _put_attributes(record.attributes, attrs)
        return message.SerializeToString()

    def _traces_message(self, entries: list[dict[str, Any]], texts: dict[int, str]) -> bytes:
        message = trace_service_pb2.ExportTraceServiceRequest()
        resource_spans = message.resource_spans.add()
        self._resource_message(resource_spans.resource)
        scope_spans = resource_spans.scope_spans.add()
        scope_spans.scope.name = "com.anthropic.claude_code.tracing"
        scope_spans.scope.version = "1.0.0"
        for index, entry in enumerate(entries):
            span = scope_spans.spans.add()
            span.trace_id = entry["trace_id"]
            span.span_id = entry["span_id"]
            span.parent_span_id = entry["parent_span_id"]
            span.name = entry["name"]
            span.kind = trace_pb2.Span.SPAN_KIND_INTERNAL
            span.flags = 257
            span.start_time_unix_nano = entry["start_ns"]
            span.end_time_unix_nano = entry["end_ns"]
            _put_attributes(span.attributes, entry["attrs"])
            if index in texts:
                event = span.events.add()
                event.name = entry["text_key"]
                event.time_unix_nano = entry["end_ns"]
                _put_attributes(event.attributes, {"content": texts[index]})
        return message.SerializeToString()


def _put_attributes(target: Any, attrs: dict[str, Any]) -> None:
    for key, value in attrs.items():
        _set_any(target.add(key=key).value, value)


def _set_any(any_value: common_pb2.AnyValue, value: Any) -> None:
    if isinstance(value, bool):
        any_value.bool_value = value
    elif isinstance(value, int):
        any_value.int_value = value
    elif isinstance(value, float):
        any_value.double_value = value
    else:
        any_value.string_value = str(value)


def _uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _iso(at_ns: int) -> str:
    return (
        datetime.fromtimestamp(at_ns / 1e9, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _percentile(values: list[float], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, int(math.ceil(q * len(ordered))) - 1))
    return round(ordered[rank], 1)


def _latency_bucket(ms: float) -> int:
    return int(math.ceil(math.log(max(ms, LATENCY_FLOOR_MS) / LATENCY_FLOOR_MS, LATENCY_BUCKET_GROWTH)))


def _bucket_percentile(buckets: Counter, count: int, q: float) -> Optional[float]:
    if not count:
        return None
    rank = max(1, int(math.ceil(q * count)))
    seen = 0
    for bucket in sorted(buckets):
        seen += buckets[bucket]
        if seen >= rank:
            return LATENCY_FLOOR_MS * LATENCY_BUCKET_GROWTH**bucket
    return None


@dataclass
class Tally:
    exact_latency: bool = True
    attempts_sent: int = 0
    batches_scheduled: int = 0
    statuses: Counter = field(default_factory=Counter)
    refusal_reasons: Counter = field(default_factory=Counter)
    retry_after: Counter = field(default_factory=Counter)
    latencies_ms: list[float] = field(default_factory=list)
    latency_buckets: Counter = field(default_factory=Counter)
    latency_count: int = 0
    latency_max_ms: float = 0.0
    delivered_first_try: int = 0
    delivered_after_retry: int = 0
    lost: int = 0
    lost_reasons: Counter = field(default_factory=Counter)
    dropped_at_cap: int = 0
    scheduler_dropped: int = 0
    interrupted: int = 0
    in_flight_max: int = 0
    schedule_lag_max_ms: float = 0.0
    raw_bytes: int = 0
    wire_bytes: int = 0
    records: int = 0

    def add_latency(self, ms: float) -> None:
        self.latency_count += 1
        self.latency_max_ms = max(self.latency_max_ms, ms)
        if self.exact_latency:
            self.latencies_ms.append(ms)
        else:
            self.latency_buckets[_latency_bucket(ms)] += 1

    def latency_percentile(self, q: float) -> Optional[float]:
        if self.exact_latency:
            return _percentile(self.latencies_ms, q)
        return _bucket_percentile(self.latency_buckets, self.latency_count, q)

    def attempts_done(self) -> int:
        return sum(self.statuses.values())

    def refused(self) -> int:
        return sum(
            count for status, count in self.statuses.items() if status.isdigit() and int(status) in REFUSED_STATUSES
        )

    def answered(self) -> int:
        return sum(count for status, count in self.statuses.items() if status.isdigit())

    def timeouts(self) -> int:
        return sum(self.statuses.get(label, 0) for label in RECEIVER_TIMEOUTS)

    def client_timeouts(self) -> int:
        return sum(self.statuses.get(label, 0) for label in CLIENT_SIDE_TIMEOUTS)

    def client_timeout_share(self) -> float:
        done = self.attempts_done()
        return self.client_timeouts() / done if done else 0.0

    def client_limited(self, limit: float) -> bool:
        return self.dropped_at_cap > 0 or self.scheduler_dropped > 0 or self.client_timeout_share() > limit

    def refused_share(self) -> float:
        answered = self.answered()
        return self.refused() / answered if answered else 0.0

    def timeout_share(self) -> float:
        done = self.attempts_done()
        return self.timeouts() / done if done else 0.0

    def ok(self) -> int:
        return sum(count for status, count in self.statuses.items() if status.isdigit() and 200 <= int(status) < 300)

    def unserved_share(self) -> float:
        done = self.attempts_done() - self.client_timeouts()
        return (done - self.ok()) / done if done > 0 else 0.0

    def over_threshold(self, limit: float) -> bool:
        return self.refused_share() > limit or self.unserved_share() > limit


class Recorder:
    def __init__(self, path: Path, window_seconds: float, steps: list[Step]) -> None:
        self._path = path
        self._window = window_seconds
        self._steps = steps
        self._windows: dict[int, Tally] = {}
        self.step_tallies: dict[int, Tally] = {step.index: Tally(exact_latency=False) for step in steps}
        self.in_flight = 0
        self._observed_through = -1
        self._flushed_through = -1
        self._fh: Any = None
        self.run_start = 0.0
        self.run_start_utc = ""
        self.ended_s: Optional[float] = None
        self.load_end_s = steps[-1].end_s

    def check_new(self) -> None:
        if self._path.exists():
            raise SystemExit(f"{self._path} already exists — pick a new --out so one file describes one run")

    def open(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self.check_new()
        self._fh = self._path.open("x")

    def close(self) -> None:
        if self._fh:
            self._fh.close()

    def start(self) -> None:
        self.run_start = time.monotonic()
        self.run_start_utc = datetime.now(timezone.utc).isoformat()

    def elapsed(self) -> float:
        return time.monotonic() - self.run_start

    def window(self) -> Tally:
        index = int(self.elapsed() // self._window)
        for missing in range(self._observed_through + 1, index + 1):
            if missing not in self._windows:
                self._windows[missing] = Tally(in_flight_max=self.in_flight)
            step = self.step_at(missing * self._window)
            if step is not None:
                step_tally = self.step(step.index)
                step_tally.in_flight_max = max(step_tally.in_flight_max, self.in_flight)
        self._observed_through = max(self._observed_through, index)
        return self._windows[index]

    def change_in_flight(self, delta: int) -> None:
        window = self.window()
        self.in_flight += delta
        window.in_flight_max = max(window.in_flight_max, self.in_flight)
        step = self.step_at(self.elapsed())
        if step is not None:
            step_tally = self.step(step.index)
            step_tally.in_flight_max = max(step_tally.in_flight_max, self.in_flight)

    def step(self, index: int) -> Tally:
        return self.step_tallies[index]

    def both(self, step: int) -> tuple[Tally, Tally]:
        return self.window(), self.step(step)

    def step_at(self, elapsed: float) -> Optional[Step]:
        for step in self._steps:
            if step.start_s <= elapsed < step.end_s:
                return step
        return None

    def note_in_flight(self) -> None:
        window = self.window()
        window.in_flight_max = max(window.in_flight_max, self.in_flight)
        step = self.step_at(self.elapsed())
        if step is not None:
            tally = self.step(step.index)
            tally.in_flight_max = max(tally.in_flight_max, self.in_flight)

    def step_seconds(self, step: Step) -> float:
        end = step.end_s if self.ended_s is None else min(step.end_s, self.ended_s)
        return max(0.0, end - step.start_s)

    def write(self, row: dict[str, Any]) -> None:
        self._fh.write(json.dumps(row) + "\n")
        self._fh.flush()

    def flush_windows(self, final: bool = False) -> None:
        elapsed = self.elapsed()
        current = int(elapsed // self._window)
        last = current if final else current - 1
        for index in range(self._flushed_through + 1, last + 1):
            start = index * self._window
            seconds = min(self._window, elapsed - start) if final and index == current else self._window
            tally = self._windows.pop(index, None) or Tally(in_flight_max=self.in_flight)
            if seconds <= 0 and tally.attempts_sent == 0 and tally.attempts_done() == 0:
                continue
            step = self.step_at(start)
            row = {
                "type": "window",
                "window_start_s": start,
                "window_seconds": round(seconds, 3),
                "phase": "load" if step is not None else "drain",
                "step": step.index if step is not None else None,
                "target_rpm": step.rate_per_minute if step is not None else 0.0,
                **_tally_row(tally, seconds),
            }
            self.write(row)
            self._flushed_through = index


def _tally_row(tally: Tally, seconds: float) -> dict[str, Any]:
    done = tally.attempts_done()
    return {
        "batches_scheduled": tally.batches_scheduled,
        "attempts_sent": tally.attempts_sent,
        "achieved_rpm": round((tally.batches_scheduled - tally.dropped_at_cap) * 60.0 / seconds, 1)
        if seconds > 0
        else None,
        "attempt_rpm": round(tally.attempts_sent * 60.0 / seconds, 1) if seconds > 0 else None,
        "statuses": dict(tally.statuses),
        "refusal_reasons": dict(tally.refusal_reasons),
        "retry_after": dict(tally.retry_after),
        "refused_share": round(tally.refused_share(), 4) if done else 0.0,
        "timeout_share": round(tally.timeout_share(), 4) if done else 0.0,
        "unserved_share": round(tally.unserved_share(), 4) if done else 0.0,
        "client_timeout_share": round(tally.client_timeout_share(), 4) if done else 0.0,
        "latency_ms": {
            "p50": tally.latency_percentile(0.50),
            "p95": tally.latency_percentile(0.95),
            "p99": tally.latency_percentile(0.99),
            "max": round(tally.latency_max_ms, 1) if tally.latency_count else None,
            "exact": tally.exact_latency,
        },
        "in_flight_max": tally.in_flight_max,
        "schedule_lag_max_ms": round(tally.schedule_lag_max_ms, 1),
        "batches": {
            "delivered_first_try": tally.delivered_first_try,
            "delivered_after_retry": tally.delivered_after_retry,
            "lost": tally.lost,
            "dropped_at_cap": tally.dropped_at_cap,
            "scheduler_dropped": tally.scheduler_dropped,
            "interrupted": tally.interrupted,
        },
        "lost_reasons": dict(tally.lost_reasons),
        "raw_bytes": tally.raw_bytes,
        "wire_bytes": tally.wire_bytes,
        "records": tally.records,
    }


class LoadRun:
    def __init__(
        self, args: argparse.Namespace, users: list[VirtualUser], steps: list[Step], recorder: Recorder, run_id: str
    ) -> None:
        self._args = args
        self._users = users
        self._steps = steps
        self._recorder = recorder
        self._rng = random.Random(args.seed)
        self._payloads = PayloadFactory(args, random.Random(self._rng.getrandbits(64)), random.Random(run_id))
        self._retry_rng = random.Random(self._rng.getrandbits(64))
        self._tasks: set[asyncio.Task] = set()
        self._next_user = 0
        self._client: Optional[httpx.AsyncClient] = None
        self._stop = asyncio.Event()
        self.interrupted = False
        self.client_errors = 0
        self.connect_errors = 0
        self.scheduler_dropped = 0
        self.payloads = self._payloads

    def _interrupt(self) -> None:
        if not self.interrupted:
            print("[interrupt] stopping: no new arrivals, cancelling open requests", file=sys.stderr)
        self.interrupted = True
        self._stop.set()

    async def run(self) -> None:
        limits = httpx.Limits(
            max_connections=self._args.max_in_flight, max_keepalive_connections=self._args.max_in_flight
        )
        async with httpx.AsyncClient(
            base_url=self._args.base_url.rstrip("/"),
            limits=limits,
            timeout=self._args.request_timeout,
            follow_redirects=False,
            trust_env=False,
            verify=tls_context(),
            headers={"User-Agent": self._args.user_agent},
        ) as client:
            self._client = client
            loop = asyncio.get_running_loop()
            for signum in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(signum, self._interrupt)
            self._recorder.start()
            flusher = asyncio.create_task(self._flush_periodically())
            try:
                await self._schedule()
                stopper = asyncio.create_task(self._stop.wait())
                while self._tasks and not self._stop.is_set():
                    await asyncio.wait({*self._tasks, stopper}, return_when=asyncio.FIRST_COMPLETED)
                stopper.cancel()
                for task in list(self._tasks):
                    task.cancel()
                if self._tasks:
                    await asyncio.wait(self._tasks)
            finally:
                for signum in (signal.SIGINT, signal.SIGTERM):
                    loop.remove_signal_handler(signum)
                    signal.signal(signum, signal.SIG_IGN)
                flusher.cancel()
                self._recorder.ended_s = self._recorder.elapsed()
                self._recorder.flush_windows(final=True)

    async def _flush_periodically(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            self._recorder.note_in_flight()
            self._recorder.flush_windows()

    def _gap(self, rate_per_minute: float) -> float:
        mean = 60.0 / rate_per_minute
        if self._args.arrival == "poisson":
            return self._rng.expovariate(1.0 / mean)
        return mean * (1.0 + self._rng.uniform(-self._args.jitter, self._args.jitter))

    async def _schedule(self) -> None:
        for step in self._steps:
            print(
                f"[step {step.index}] {step.rate_per_minute:g} requests/min for {step.end_s - step.start_s:g}s",
                file=sys.stderr,
            )
            due = self._recorder.run_start + step.start_s + self._gap(step.rate_per_minute)
            step_end = self._recorder.run_start + step.end_s
            while due < step_end:
                if time.monotonic() >= step_end:
                    self._drop_overdue(step, due, step_end)
                    break
                delay = due - time.monotonic()
                if delay > 0:
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=delay)
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(0)
                if self._stop.is_set():
                    return
                if time.monotonic() >= step_end:
                    self._drop_overdue(step, due, step_end)
                    break
                self._arrive(step, due)
                due += self._gap(step.rate_per_minute)
            remaining = step_end - time.monotonic()
            if remaining > 0:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=remaining)
                except TimeoutError:
                    pass
            if self._stop.is_set():
                return

    def _drop_overdue(self, step: Step, due: float, step_end: float) -> None:
        dropped = 0
        while due < step_end:
            dropped += 1
            due += self._gap(step.rate_per_minute)
        self.scheduler_dropped += dropped
        for t in self._recorder.both(step.index):
            t.scheduler_dropped += dropped
        print(f"[step {step.index}] client fell behind: {dropped} overdue arrival(s) not sent", file=sys.stderr)

    def _arrive(self, step: Step, due: float) -> None:
        window, tally = self._recorder.both(step.index)
        lag_ms = max(0.0, (time.monotonic() - due) * 1000.0)
        for t in (window, tally):
            t.batches_scheduled += 1
            t.schedule_lag_max_ms = max(t.schedule_lag_max_ms, lag_ms)
            t.in_flight_max = max(t.in_flight_max, self._recorder.in_flight)
        if self._recorder.in_flight >= self._args.max_in_flight:
            for t in (window, tally):
                t.dropped_at_cap += 1
            return
        user = self._users[self._next_user % len(self._users)]
        self._next_user += 1
        signal, body, records, session_id = self._payloads.next_batch(user)
        raw_bytes = len(body)
        if self._args.gzip:
            body = gzip.compress(body, compresslevel=self._args.gzip_level)
        batch = Batch(signal, body, raw_bytes, records, user, session_id, due, step.index)
        for t in (window, tally):
            t.raw_bytes += raw_bytes
            t.wire_bytes += len(body)
            t.records += records
        self._recorder.change_in_flight(1)
        task = asyncio.create_task(self._deliver(batch))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _deliver(self, batch: Batch) -> None:
        try:
            await self._attempts(batch)
        except asyncio.CancelledError:
            for t in self._recorder.both(batch.step):
                t.interrupted += 1
        except Exception as exc:
            self.client_errors += 1
            self._lose(batch, f"client_error:{type(exc).__name__}")
        finally:
            self._recorder.change_in_flight(-1)

    async def _attempts(self, batch: Batch) -> None:
        assert self._client is not None
        args = self._args
        headers = {"Authorization": f"Bearer {batch.user.token}", "Content-Type": PROTOBUF}
        if args.gzip:
            headers["Content-Encoding"] = "gzip"
        if args.folder_header:
            headers["X-Agnes-Folder"] = batch.user.folder_fingerprint
        deadline = time.monotonic() + args.retry_budget_seconds
        backoff = args.backoff_initial_seconds
        attempt = 0
        while True:
            attempt += 1
            timeout = min(args.request_timeout, deadline - time.monotonic())
            if timeout <= 0:
                self._lose(batch, "budget_exhausted")
                return
            for t in self._recorder.both(batch.step):
                t.attempts_sent += 1
            sent_at = time.monotonic()
            status_label, retry_after, reason = await self._send(batch, headers, timeout)
            latency_ms = (time.monotonic() - sent_at) * 1000.0
            for t in self._recorder.both(batch.step):
                t.statuses[status_label] += 1
                t.add_latency(latency_ms)
                if reason:
                    t.refusal_reasons[f"{status_label}:{reason}"] += 1
                if retry_after is not None:
                    t.retry_after[_retry_after_label(retry_after)] += 1
            if status_label.isdigit() and 200 <= int(status_label) < 300:
                for t in self._recorder.both(batch.step):
                    if attempt == 1:
                        t.delivered_first_try += 1
                    else:
                        t.delivered_after_retry += 1
                return
            retryable = status_label.isdigit() and int(status_label) in RETRYABLE_STATUSES
            if not args.retry or not retryable:
                self._lose(batch, status_label if not retryable else f"{status_label}_no_retry")
                return
            if attempt >= args.max_attempts:
                self._lose(batch, f"{status_label}_attempts_exhausted")
                return
            jittered = backoff * (1.0 + self._retry_rng.uniform(-args.backoff_jitter, args.backoff_jitter))
            wait = max(jittered, _retry_after_seconds(retry_after) or 0.0)
            if time.monotonic() + wait >= deadline:
                self._lose(batch, f"{status_label}_budget_exhausted")
                return
            await asyncio.sleep(wait)
            backoff = min(backoff * args.backoff_multiplier, args.backoff_max_seconds)

    def _lose(self, batch: Batch, reason: str) -> None:
        for t in self._recorder.both(batch.step):
            t.lost += 1
            t.lost_reasons[reason] += 1

    async def _send(
        self, batch: Batch, headers: dict[str, str], timeout: float
    ) -> tuple[str, Optional[str], Optional[str]]:
        assert self._client is not None
        phase = {"started": False, "connecting": False, "awaiting_response": False}

        async def trace(event: str, info: dict[str, Any]) -> None:
            phase["started"] = True
            if event.startswith(CONNECT_EVENTS):
                phase["connecting"] = not event.endswith(".complete")
            if any(name in event for name in AWAITING_RESPONSE_EVENTS):
                phase["awaiting_response"] = True

        try:
            response = await asyncio.wait_for(
                self._client.post(
                    f"/api/otlp/v1/{batch.signal}",
                    content=batch.body,
                    headers=headers,
                    timeout=httpx.Timeout(timeout, connect=min(timeout, self._args.connect_timeout)),
                    extensions={"trace": trace},
                ),
                timeout=timeout,
            )
        except httpx.ConnectError:
            self.connect_errors += 1
            return "connect_error", None, None
        except httpx.ConnectTimeout:
            self.connect_errors += 1
            return "connect_timeout", None, None
        except httpx.ReadTimeout:
            return "read_timeout", None, None
        except httpx.WriteTimeout:
            return "write_timeout", None, None
        except httpx.PoolTimeout:
            return "pool_timeout", None, None
        except (TimeoutError, httpx.TimeoutException):
            if phase["awaiting_response"]:
                return "deadline_awaiting_response", None, None
            if phase["connecting"]:
                self.connect_errors += 1
                return "connect_timeout", None, None
            if not phase["started"]:
                return "pool_timeout", None, None
            return "deadline_before_response", None, None
        except httpx.TransportError as exc:
            return type(exc).__name__, None, None
        except httpx.DecodingError:
            return "decoding_error", None, None
        reason = _refusal_reason(response) if response.status_code >= 400 else None
        return str(response.status_code), response.headers.get("retry-after"), reason


def _refusal_reason(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return "non_json_body"
    detail = payload.get("detail") if isinstance(payload, dict) else None
    candidate = detail.get("code") if isinstance(detail, dict) else detail
    if not isinstance(candidate, str):
        return "no_code"
    return candidate if candidate in RECEIVER_REASON_CODES else "unrecognised_detail"


def _retry_after_label(value: str) -> str:
    seconds = _retry_after_seconds(value)
    return "unparseable" if seconds is None else f"{round(seconds)}s"


def _retry_after_seconds(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    return max(0.0, seconds) if math.isfinite(seconds) else None


def _origin(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme.lower()}://{host}{port}"


def check_target(args: argparse.Namespace) -> str:
    parsed = urlparse(args.base_url)
    if "@" in parsed.netloc:
        raise SystemExit("--base-url must not carry credentials (user:password@); tokens come from --tokens only")
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        raise SystemExit("--base-url must be an origin only (scheme://host[:port]), with no path, query or fragment")
    try:
        parsed.port
    except ValueError:
        raise SystemExit("--base-url has an invalid port") from None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise SystemExit("--base-url must be an http(s) URL with a host")
    if (args.allow_host or "").lower() != host:
        raise SystemExit(f"--allow-host must equal the target host exactly: it is {host!r}")
    if host not in LOCAL_HOSTS and not args.i_know_this_is_not_production:
        raise SystemExit(
            f"{host} is not localhost. Never point this at an instance people use; pass "
            "--i-know-this-is-not-production only for a disposable test instance."
        )
    if parsed.scheme == "http" and host not in LOCAL_HOSTS:
        raise SystemExit(f"refusing to send tokens to {host} over plain http")
    return host


def load_tokens(path: Path, base_url: str, *, allow_host_mismatch: bool) -> list[tuple[str, Optional[str]]]:
    text = path.read_text(encoding="utf-8-sig")
    try:
        raw = json.loads(text)
    except ValueError:
        raw = None
    if isinstance(raw, dict):
        minted_for = str(raw.get("base_url") or "")
        if minted_for and _origin(minted_for) != _origin(base_url) and not allow_host_mismatch:
            raise SystemExit(
                f"{path} holds tokens minted for {_origin(minted_for)}, but --base-url is {_origin(base_url)}. "
                "Refusing to send them there. Pass --allow-host-mismatch only if they are valid on both."
            )
        identities = raw.get("identities") or []
        missing = [str(i.get("slug")) for i in identities if not i.get("token")]
        if missing:
            raise SystemExit(f"{path} has identities without a token ({', '.join(missing)}) — re-provision")
        tokens = [(str(i["token"]), str(i.get("email") or "") or None) for i in identities]
    else:
        tokens = [(line.strip(), None) for line in text.splitlines() if line.strip() and not line.startswith("#")]
    if not tokens:
        raise SystemExit(f"{path} holds no tokens")
    for index, (token, _) in enumerate(tokens, start=1):
        if not _header_safe(token):
            raise SystemExit(f"token #{index} in {path} has non-ASCII, whitespace or control characters")
    return tokens


def _header_safe(value: str) -> bool:
    return bool(value) and all(" " < ch <= "~" for ch in value)


def build_users(tokens: list[tuple[str, Optional[str]]], count: int, rng: random.Random) -> list[VirtualUser]:
    users = []
    for index in range(count):
        token, email = tokens[index % len(tokens)]
        folder = f"/Users/loadtest-{index:04d}/project"
        fingerprint = hashlib.sha256((FOLDER_DOMAIN + folder).encode()).hexdigest()[:FOLDER_FINGERPRINT_LENGTH]
        users.append(VirtualUser(index, token, email, _uuid(rng), fingerprint))
    return users


def build_steps(args: argparse.Namespace) -> list[Step]:
    if args.steps is not None:
        try:
            rates = [float(part) for part in str(args.steps).split(",") if part.strip()]
        except ValueError:
            raise SystemExit("--steps must be comma-separated numbers") from None
        if not rates:
            raise SystemExit("--steps must list at least one rate")
        seconds = args.step_seconds
    elif args.rate:
        rates, seconds = [float(args.rate)], args.duration
    else:
        raise SystemExit("give --steps (with --step-seconds) or --rate (with --duration)")
    if not seconds or seconds <= 0:
        raise SystemExit("--step-seconds / --duration must be positive")
    if any(not math.isfinite(rate) or rate <= 0 for rate in rates):
        raise SystemExit("every rate must be a finite positive number")
    windows_per_step = round(seconds / args.window_seconds)
    if windows_per_step < 1 or abs(seconds / args.window_seconds - windows_per_step) > 1e-9 * windows_per_step:
        raise SystemExit(
            "--step-seconds / --duration must be a multiple of --window-seconds so no window spans two steps"
        )
    return [
        Step(
            i + 1,
            rate,
            (i * windows_per_step) * args.window_seconds,
            ((i + 1) * windows_per_step) * args.window_seconds,
        )
        for i, rate in enumerate(rates)
    ]


POSITIVE_FLOATS = (
    "window_seconds",
    "prompts_per_session",
    "request_timeout",
    "connect_timeout",
    "retry_budget_seconds",
    "backoff_initial_seconds",
    "backoff_max_seconds",
)
FRACTIONS_BELOW_ONE = ("jitter", "backoff_jitter")


def validate(args: argparse.Namespace) -> None:
    for name, value in vars(args).items():
        if isinstance(value, float) and not math.isfinite(value):
            raise SystemExit(f"--{name.replace('_', '-')} must be a finite number")
    for name in POSITIVE_FLOATS:
        if getattr(args, name) <= 0:
            raise SystemExit(f"--{name.replace('_', '-')} must be positive")
    for name in FRACTIONS_BELOW_ONE:
        if not 0.0 <= getattr(args, name) < 1.0:
            raise SystemExit(f"--{name.replace('_', '-')} must be at least 0 and below 1")
    if args.backoff_multiplier < 1.0:
        raise SystemExit("--backoff-multiplier must be at least 1")
    if not 0.0 < args.logs_share <= 1.0:
        raise SystemExit(
            "--logs-share must be above 0 and at most 1: sessions advance on log events, so traces-only load is refused"
        )
    if args.virtual_users is not None and args.virtual_users < 1:
        raise SystemExit("--virtual-users must be at least 1 (omit it for one per token)")
    if args.max_untraced_tools < 1:
        raise SystemExit("--max-untraced-tools must be at least 1")
    if not args.user_agent or not all(" " <= ch <= "~" for ch in args.user_agent):
        raise SystemExit("--user-agent must be printable ASCII")
    if args.tools_per_turn < 0 or not 0 <= args.gzip_level <= 9 or args.text_corpus_bytes < 1024:
        raise SystemExit("--tools-per-turn must be >= 0, --gzip-level 0-9, --text-corpus-bytes >= 1024")
    args.logs_knots = parse_quantiles(args.logs_body_quantiles, "--logs-body-quantiles")
    args.traces_knots = parse_quantiles(args.traces_body_quantiles, "--traces-body-quantiles")
    if min(args.bytes_per_record, args.max_records, args.max_in_flight, args.max_attempts) < 1:
        raise SystemExit("--bytes-per-record, --max-records, --max-in-flight and --max-attempts must be at least 1")
    if not 0.0 <= args.max_refused_share <= 1.0 or not 0.0 <= args.max_client_timeout_share <= 1.0:
        raise SystemExit("--max-refused-share and --max-client-timeout-share must be between 0 and 1")


def print_summary(recorder: Recorder, steps: list[Step], client_limit: float) -> list[dict[str, Any]]:
    header = (
        f"{'step':>4} {'target':>7} {'achvd':>7} {'sent':>7} {'2xx':>7} {'refusd':>7} {'other':>6} {'refus%':>7} {'tmout%':>7} {'unsrv%':>7} {'cltmo%':>7} "
        f"{'1st':>7} {'retry':>6} {'lost':>6} {'capdrp':>6} {'schdrp':>6} {'p50ms':>7} {'p95ms':>7} {'p99ms':>7} {'maxms':>8} {'infl':>5}"
    )
    print(header)
    rows = []
    for step in steps:
        tally = recorder.step(step.index)
        row = _tally_row(tally, recorder.step_seconds(step))
        ok = sum(n for s, n in tally.statuses.items() if s.isdigit() and 200 <= int(s) < 300)
        refused = tally.refused()
        other = tally.attempts_done() - ok - refused
        lat = row["latency_ms"]
        print(
            f"{step.index:>4} {step.rate_per_minute:>7g} {_fmt(row['achieved_rpm']):>7} {tally.attempts_sent:>7} {ok:>7} "
            f"{refused:>7} {other:>6} {row['refused_share'] * 100:>6.2f}% "
            f"{row['timeout_share'] * 100:>6.2f}% {row['unserved_share'] * 100:>6.2f}% "
            f"{row['client_timeout_share'] * 100:>6.2f}% {tally.delivered_first_try:>7} "
            f"{tally.delivered_after_retry:>6} {tally.lost:>6} {tally.dropped_at_cap:>6} {tally.scheduler_dropped:>6} {_fmt(lat['p50']):>7} "
            f"{_fmt(lat['p95']):>7} {_fmt(lat['p99']):>7} {_fmt(lat['max']):>8} {tally.in_flight_max:>5}"
            f"{'  CLIENT-LIMITED' if tally.client_limited(client_limit) else ''}"
        )
        rows.append(
            {
                "type": "step_summary",
                "step": step.index,
                "target_rpm": step.rate_per_minute,
                "seconds": round(recorder.step_seconds(step), 3),
                "client_limited": tally.client_limited(client_limit),
                **row,
            }
        )
    print(
        "target/achvd: batches per minute; sent: attempts incl. retries; refusd: 429/503 answers; "
        "refus%: of HTTP answers; tmout%: timeouts while awaiting the answer, of finished attempts; "
        "unsrv%: attempts without a 2xx (refusals, other 5xx, timeouts, resets), client-side timeouts excluded; "
        "cltmo%: write, pool and pre-response deadline timeouts, reported apart; "
        "CLIENT-LIMITED: arrivals dropped at the cap or by the scheduler, or cltmo% above "
        "--max-client-timeout-share; "
        "1st/retry/lost/capdrp/schdrp: batch outcomes; interrupted batches are in the JSONL"
    )
    return rows


def _fmt(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.0f}"


def build_parser(defaults: Optional[dict[str, Any]] = None) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--profile", help="JSON or YAML file of flag values (keys: flag names with underscores)")
    p.add_argument("--base-url", help="https://<test-host> of a disposable test instance")
    p.add_argument("--allow-host", help="must equal the host of --base-url")
    p.add_argument(
        "--i-know-this-is-not-production",
        action="store_true",
        help="allow a host other than localhost; only for a disposable test instance",
    )
    p.add_argument("--tokens", help="provision.py state file, or a text file with one token per line")
    p.add_argument("--allow-host-mismatch", action="store_true", help="send a state file's tokens to another host")
    p.add_argument(
        "--virtual-users",
        type=int,
        default=None,
        help="default: one per token; tokens are shared round-robin beyond that",
    )
    p.add_argument("--rate", type=float, help="requests/min for a single step (with --duration)")
    p.add_argument("--duration", type=float, help="seconds of the single --rate step")
    p.add_argument("--steps", help="comma-separated requests/min, one step each, e.g. 1900,3800,5700")
    p.add_argument("--step-seconds", type=float, help="seconds per --steps step")
    p.add_argument("--arrival", choices=("poisson", "uniform"), default="poisson")
    p.add_argument("--jitter", type=float, default=0.1, help="uniform arrivals: +- fraction of the mean gap")
    p.add_argument(
        "--logs-share",
        type=float,
        default=0.553,
        help="share of requests that are logs, the rest traces (default measured on a busy instance)",
    )
    p.add_argument(
        "--logs-body-quantiles",
        default=LOGS_BODY_QUANTILES,
        help="uncompressed logs body size as quantile:bytes knots, log-linear between them (default measured on "
        "a busy instance: p50, p90, p95, p99 and max measured, 0 and 0.1 assumed, the knot below p99 fitted to "
        "the measured mean)",
    )
    p.add_argument(
        "--traces-body-quantiles",
        default=TRACES_BODY_QUANTILES,
        help="uncompressed traces body size as quantile:bytes knots, built like --logs-body-quantiles",
    )
    p.add_argument(
        "--bytes-per-record",
        type=int,
        default=700,
        help="records per batch = body size / this (captured Claude Code batches run 600-750 bytes per record)",
    )
    p.add_argument(
        "--max-records",
        type=int,
        default=512,
        help="records per batch cap (the OpenTelemetry batch processor's default export size)",
    )
    p.add_argument(
        "--prompts-per-session", type=float, default=6.0, help="mean prompts before a user starts a new session"
    )
    p.add_argument("--tools-per-turn", type=int, default=3, help="mean tool calls per prompt")
    p.add_argument(
        "--max-untraced-tools",
        type=int,
        default=500,
        help="per virtual user: tool calls (and retired sessions) kept waiting for their trace; overflow is dropped "
        "and counted in the run row",
    )
    p.add_argument(
        "--gzip",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="gzip bodies (Content-Encoding: gzip); the exporter compresses only with OTEL_EXPORTER_OTLP_COMPRESSION=gzip",
    )
    p.add_argument("--gzip-level", type=int, default=6)
    p.add_argument("--folder-header", action=argparse.BooleanOptionalAction, default=True, help="send X-Agnes-Folder")
    p.add_argument(
        "--request-timeout",
        type=float,
        default=25.0,
        help="wall-clock seconds per attempt, always capped by what is left of --retry-budget-seconds",
    )
    p.add_argument(
        "--connect-timeout",
        type=float,
        default=5.0,
        help="seconds to open a connection; a connect timeout or error makes the run not a measurement (exit 3)",
    )
    p.add_argument(
        "--retry", action=argparse.BooleanOptionalAction, default=True, help="retry 429/502/503/504 like the exporter"
    )
    p.add_argument("--max-attempts", type=int, default=5)
    p.add_argument(
        "--retry-budget-seconds",
        type=float,
        default=25.0,
        help="wall-clock deadline per batch, all attempts and waits included, as OTEL_EXPORTER_OTLP_TIMEOUT",
    )
    p.add_argument("--backoff-initial-seconds", type=float, default=1.0)
    p.add_argument("--backoff-multiplier", type=float, default=1.5)
    p.add_argument("--backoff-max-seconds", type=float, default=5.0)
    p.add_argument("--backoff-jitter", type=float, default=0.2, help="+- fraction of each backoff")
    p.add_argument(
        "--max-in-flight", type=int, default=512, help="arrivals beyond this are dropped and counted, not queued"
    )
    p.add_argument("--window-seconds", type=float, default=10.0)
    p.add_argument(
        "--max-refused-share",
        type=float,
        default=0.01,
        help="exit 2 when a step's 429/503 share of HTTP answers, or its share of finished attempts without a 2xx "
        "(client-side timeouts excluded), exceeds this",
    )
    p.add_argument(
        "--max-client-timeout-share",
        type=float,
        default=0.001,
        help="flag a step CLIENT-LIMITED when write and pool timeouts exceed this share of finished attempts",
    )
    p.add_argument("--user-agent", default="agnes-otlp-loadgen/1")
    p.add_argument("--client-version", default="2.1.280", help="service.version of the simulated Claude Code")
    p.add_argument("--resource-os-type", default="darwin")
    p.add_argument("--resource-os-version", default="25.0.0")
    p.add_argument("--resource-host-arch", default="arm64")
    p.add_argument("--text-corpus-bytes", type=int, default=1_048_576, help="pseudo-text pool the padding is cut from")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--out", help="JSONL output path; must not exist")
    if defaults:
        actions = {action.dest: action for action in p._actions if action.dest not in ("help", "profile")}
        unknown = sorted(set(defaults) - set(actions))
        if unknown:
            raise SystemExit(f"unknown profile keys: {', '.join(unknown)}")
        p.set_defaults(**{key: _profile_value(actions[key], key, value) for key, value in defaults.items()})
    return p


def _profile_value(action: argparse.Action, key: str, value: Any) -> Any:
    if value is None and action.default is None:
        return None
    if action.nargs == 0:
        if not isinstance(value, bool):
            raise SystemExit(f"profile key {key} must be true or false (unquoted)")
        return value
    if action.type is int:
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif action.type is float:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        value = float(value) if ok else value
    else:
        ok = isinstance(value, str)
    if not ok:
        expected = "an integer" if action.type is int else "a number" if action.type is float else "a string"
        raise SystemExit(f"profile key {key} must be {expected}")
    if action.choices is not None and value not in action.choices:
        raise SystemExit(f"profile key {key} must be one of {', '.join(map(str, action.choices))}")
    return value


def parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    first = build_parser().parse_args(argv)
    defaults: dict[str, Any] = {}
    if first.profile:
        loaded = yaml.safe_load(Path(first.profile).read_text())
        if not isinstance(loaded, dict):
            raise SystemExit(f"{first.profile} must hold a mapping of flag names to values")
        defaults = {str(key).replace("-", "_"): value for key, value in loaded.items()}
        if (
            "steps" in defaults
            and isinstance(defaults["steps"], (list, int, float))
            and not isinstance(defaults["steps"], bool)
        ):
            values = defaults["steps"] if isinstance(defaults["steps"], list) else [defaults["steps"]]
            defaults["steps"] = ",".join(str(v) for v in values)
    args = build_parser(defaults).parse_args(argv)
    missing = [flag for flag in ("base_url", "allow_host", "tokens", "out") if not getattr(args, flag)]
    if missing:
        raise SystemExit("missing: " + ", ".join("--" + m.replace("_", "-") for m in missing))
    return args


def _raise_keyboard_interrupt(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    host = check_target(args)
    validate(args)
    steps = build_steps(args)
    tokens = load_tokens(Path(args.tokens), args.base_url, allow_host_mismatch=args.allow_host_mismatch)
    run_id = uuid.uuid4().hex
    users = build_users(tokens, args.virtual_users or len(tokens), random.Random(run_id))
    recorder = Recorder(Path(args.out), args.window_seconds, steps)
    recorder.check_new()
    total = steps[-1].end_s
    print(
        f"[target] {_origin(args.base_url)}/api/otlp/v1/{{logs,traces}} (host {host}); "
        f"{len(users)} virtual users on {len(tokens)} tokens; steps {[s.rate_per_minute for s in steps]} requests/min, "
        f"{total:g}s total; starting in {SAFETY_PAUSE_SECONDS:g}s — Ctrl-C to stop",
        file=sys.stderr,
    )
    previous_sigterm = signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)
    try:
        time.sleep(SAFETY_PAUSE_SECONDS)
        load = LoadRun(args, users, steps, recorder, run_id)
    except KeyboardInterrupt:
        print("[interrupt] stopped before the first request", file=sys.stderr)
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm)
    recorder.open()
    previous_handlers = {signum: signal.getsignal(signum) for signum in (signal.SIGINT, signal.SIGTERM)}
    try:
        asyncio.run(load.run())
        recorder.write(
            {
                "type": "run",
                "started_at": recorder.run_start_utc,
                "ended_at": datetime.now(timezone.utc).isoformat(),
                "interrupted": load.interrupted,
                "run_id": run_id,
                "seed": args.seed,
                "base_url": _origin(args.base_url),
                "virtual_users": len(users),
                "tokens": len(tokens),
                "sessions_started": sum(u.sessions_started for u in users),
                "gzip": args.gzip,
                "retry": args.retry,
                "max_in_flight": args.max_in_flight,
                "client_errors": load.client_errors,
                "connect_errors": load.connect_errors,
                "scheduler_dropped": load.scheduler_dropped,
                "untraced_tools_dropped": load.payloads.untraced_tools_dropped,
                "retired_sessions_dropped": load.payloads.retired_sessions_dropped,
            }
        )
        summaries = print_summary(recorder, steps, args.max_client_timeout_share)
        for row in summaries:
            recorder.write({**row, "interrupted": load.interrupted})
    finally:
        recorder.close()
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
    if load.interrupted:
        print(f"[interrupt] partial run; summaries written to {args.out}", file=sys.stderr)
        return 130
    rejected = sorted(
        {
            status
            for step in steps
            for status in recorder.step(step.index).statuses
            if status.isdigit() and (300 <= int(status) < 400 or (400 <= int(status) < 500 and int(status) != 429))
        }
    )
    answered = sum(n for step in steps for status, n in recorder.step(step.index).statuses.items() if status.isdigit())
    unreachable = answered == 0
    if load.client_errors or load.connect_errors or rejected or unreachable:
        print(
            f"[fail] the run is not a measurement: {load.client_errors} client error(s), "
            f"{load.connect_errors} connect error(s), 3xx or 4xx other than 429: {rejected or 'none'}"
            f"{', no HTTP answer at all' if unreachable else ''} — check the URL, tokens and payload settings",
            file=sys.stderr,
        )
        return 3
    limited = [step.index for step in steps if recorder.step(step.index).client_limited(args.max_client_timeout_share)]
    if limited:
        print(
            f"[fail] client-limited step(s) {limited}: arrivals dropped at the cap or by the scheduler, or client-side "
            "timeouts above --max-client-timeout-share; the target load was not exercised",
            file=sys.stderr,
        )
        return 3
    over = [step.index for step in steps if recorder.step(step.index).over_threshold(args.max_refused_share)]
    if over:
        print(
            f"[fail] refused or unserved share above {args.max_refused_share:.2%} in step(s) {over}",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
