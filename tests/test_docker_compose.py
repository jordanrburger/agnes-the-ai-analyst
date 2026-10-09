"""Static contract tests for docker-compose.yml.

The corporate-memory and session-collector side-car services were dropped
in #176 — the scheduler container now drives them through HTTP. These
tests pin that contract so the services can't quietly come back.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml


@pytest.fixture(scope="module")
def compose() -> dict:
    root = Path(__file__).resolve().parent.parent
    return yaml.safe_load((root / "docker-compose.yml").read_text())


class TestComposeServicesRemoved:
    """The two side-car services must not exist in docker-compose.yml."""

    def test_corporate_memory_service_removed(self, compose):
        assert "corporate-memory" not in compose["services"], (
            "corporate-memory was dropped in #176 — scheduler drives it via HTTP. Do not re-add the service stanza."
        )

    def test_session_collector_service_removed(self, compose):
        assert "session-collector" not in compose["services"], (
            "session-collector was dropped in #176 — scheduler drives it via HTTP. Do not re-add the service stanza."
        )


class TestComposeSchedulerWires:
    """The scheduler service must remain — it's the sole driver now."""

    def test_scheduler_service_present(self, compose):
        assert "scheduler" in compose["services"]
        scheduler = compose["services"]["scheduler"]
        assert scheduler["command"] == "python -m services.scheduler"

    def test_app_service_present(self, compose):
        assert "app" in compose["services"]
