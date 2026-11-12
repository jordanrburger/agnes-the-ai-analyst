import gc
import os
import sys

import pytest

from src.observability import otel

pytest.importorskip("opentelemetry.sdk.trace")


def _cycle():
    assert otel.configure_otel(role="api") is True
    otel.shutdown_otel()


def test_forked_child_survives_repeated_configure_shutdown_cycles():
    _cycle()
    _cycle()
    gc.collect()
    otel.shutdown_otel()
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        status = 1
        try:
            os.close(read_fd)
            unraisable = []
            sys.unraisablehook = lambda args: unraisable.append(args)
            gc.collect()
            configured = otel.configure_otel(role="api")
            instance_id = otel._provider.resource.attributes["service.instance.id"]
            span = otel.tracer().start_span("child")
            span.end()
            healthy = configured and instance_id.endswith(f":{os.getpid()}") and not unraisable
            os.write(write_fd, b"ok" if healthy else b"bad")
            status = 0 if healthy else 2
        finally:
            os._exit(status)
    os.close(write_fd)
    payload = os.read(read_fd, 32)
    os.close(read_fd)
    _, wait_status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(wait_status) == 0
    assert payload == b"ok"


def test_configure_reuses_one_provider_across_cycles():
    _cycle()
    first = otel._shared_provider
    _cycle()
    assert otel._shared_provider is first
