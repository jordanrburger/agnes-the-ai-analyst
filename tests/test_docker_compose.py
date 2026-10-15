"""Static contract tests for docker-compose.yml."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml


@pytest.fixture(scope="module")
def compose() -> dict:
    root = Path(__file__).resolve().parent.parent
    return yaml.safe_load((root / "docker-compose.yml").read_text())


class TestComposeSchedulerWires:
    """The scheduler service must remain — it's the sole driver now."""

    def test_scheduler_service_present(self, compose):
        assert "scheduler" in compose["services"]
        scheduler = compose["services"]["scheduler"]
        assert scheduler["command"] == "python -m services.scheduler"

    def test_app_service_present(self, compose):
        assert "app" in compose["services"]
