"""The serialised OTLP success responses an ingest route answers with."""

from __future__ import annotations


def empty_logs_response() -> bytes:
    from opentelemetry.proto.collector.logs.v1 import logs_service_pb2

    return logs_service_pb2.ExportLogsServiceResponse().SerializeToString()


def empty_export_response(signal: str) -> bytes:
    if signal == "traces":
        from opentelemetry.proto.collector.trace.v1 import trace_service_pb2

        return trace_service_pb2.ExportTraceServiceResponse().SerializeToString()
    if signal == "metrics":
        from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2

        return metrics_service_pb2.ExportMetricsServiceResponse().SerializeToString()
    if signal == "logs":
        return empty_logs_response()
    raise ValueError(f"not an OTLP signal: {signal!r}")


__all__ = ["empty_export_response", "empty_logs_response"]
