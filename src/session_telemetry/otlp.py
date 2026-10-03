from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2


class UndecodableBatch(ValueError):
    pass


@dataclass(frozen=True)
class LogRecord:
    service: str
    resource: dict[str, Any]
    attrs: dict[str, Any]
    time_ns: int


@dataclass(frozen=True)
class SpanEvent:
    name: str
    attrs: dict[str, Any]
    time_ns: int


@dataclass(frozen=True)
class Span:
    service: str
    resource: dict[str, Any]
    name: str
    attrs: dict[str, Any]
    start_ns: int
    end_ns: int
    events: tuple[SpanEvent, ...]
    span_id: str = ""
    parent_span_id: str = ""


def _value(any_value: Any) -> Any:
    kind = any_value.WhichOneof("value")
    if kind is None:
        return None
    if kind == "array_value":
        return [_value(v) for v in any_value.array_value.values]
    if kind == "kvlist_value":
        return _attrs(any_value.kvlist_value.values)
    if kind == "bytes_value":
        return any_value.bytes_value.hex()
    return getattr(any_value, kind)


def _attrs(key_values: Any) -> dict[str, Any]:
    return {kv.key: _value(kv.value) for kv in key_values}


def _parse(message: Any, body: bytes) -> Any:
    try:
        message.ParseFromString(body)
    except (DecodeError, ValueError) as exc:
        raise UndecodableBatch(str(exc)) from exc
    if body and message.ByteSize() == 0:
        raise UndecodableBatch("no known fields")
    return message


def decode_logs(body: bytes) -> list[LogRecord]:
    request = _parse(logs_service_pb2.ExportLogsServiceRequest(), body)
    out: list[LogRecord] = []
    for resource_logs in request.resource_logs:
        resource = _attrs(resource_logs.resource.attributes)
        service = str(resource.get("service.name") or "")
        for scope_logs in resource_logs.scope_logs:
            for record in scope_logs.log_records:
                out.append(
                    LogRecord(
                        service=service,
                        resource=resource,
                        attrs=_attrs(record.attributes),
                        time_ns=record.time_unix_nano or record.observed_time_unix_nano,
                    )
                )
    return out


def decode_traces(body: bytes) -> list[Span]:
    request = _parse(trace_service_pb2.ExportTraceServiceRequest(), body)
    out: list[Span] = []
    for resource_spans in request.resource_spans:
        resource = _attrs(resource_spans.resource.attributes)
        service = str(resource.get("service.name") or "")
        for scope_spans in resource_spans.scope_spans:
            for span in scope_spans.spans:
                out.append(
                    Span(
                        service=service,
                        resource=resource,
                        name=span.name,
                        attrs=_attrs(span.attributes),
                        start_ns=span.start_time_unix_nano,
                        end_ns=span.end_time_unix_nano,
                        span_id=span.span_id.hex(),
                        parent_span_id=span.parent_span_id.hex(),
                        events=tuple(
                            SpanEvent(name=e.name, attrs=_attrs(e.attributes), time_ns=e.time_unix_nano)
                            for e in span.events
                        ),
                    )
                )
    return out
