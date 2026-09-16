"""`/api/version` must separate the tag an instance FOLLOWS from the build it RUNS.

A deployment's `/opt/agnes/.env` sets `AGNES_TAG` to the delivery channel
(`rapid`, `daily`, or a CalVer pin) and `env_file` beats the Dockerfile `ENV`,
so `AGNES_TAG` inside a container is the channel — never the build. The build
identity is `AGNES_BUILD_TAG`, which no deployment `.env` sets. Compose also
passes `AGNES_DELIVERY_CHANNEL` from `${AGNES_TAG:-stable}`, so a `.env` with no
`AGNES_TAG` still reports `stable` rather than the baked build tag.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(shared_app, monkeypatch):
    monkeypatch.delenv("AGNES_DELIVERY_CHANNEL", raising=False)
    monkeypatch.setenv("AGNES_TAG", "daily")
    monkeypatch.setenv("AGNES_BUILD_TAG", "stable-2026.09.2044")
    monkeypatch.setenv("RELEASE_CHANNEL", "stable")
    return TestClient(shared_app)


def test_version_reports_channel_and_build_separately(client):
    body = client.get("/api/version").json()

    assert body["delivery_channel"] == "daily"
    assert body["build_tag"] == "stable-2026.09.2044"
    # The build channel is baked in and reads "stable" on every delivery
    # channel — it answers "built from main?", not "which channel?".
    assert body["channel"] == "stable"
    # Kept for existing consumers; same value as delivery_channel.
    assert body["image_tag"] == "daily"


def test_version_falls_back_when_build_tag_is_absent(client, monkeypatch):
    monkeypatch.delenv("AGNES_BUILD_TAG", raising=False)

    assert client.get("/api/version").json()["build_tag"] == "unknown"


def test_compose_channel_wins_over_the_baked_build_tag(client, monkeypatch):
    """No AGNES_TAG in .env: the container still carries the image's baked
    AGNES_TAG (the build), while Compose resolved the image as `stable`."""
    monkeypatch.setenv("AGNES_TAG", "stable-2026.09.2044")
    monkeypatch.setenv("AGNES_DELIVERY_CHANNEL", "stable")

    assert client.get("/api/version").json()["delivery_channel"] == "stable"


def test_compose_passes_the_channel_from_the_image_expression():
    from pathlib import Path

    import yaml

    compose = yaml.safe_load((Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text())
    env = compose["services"]["app"]["environment"]
    assert "AGNES_DELIVERY_CHANNEL=${AGNES_TAG:-stable}" in env
