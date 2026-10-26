from __future__ import annotations

import pytest
import yaml

from app import instance_config
from app.secrets import _state_dir
from app.web import spa


def _set_features(monkeypatch, **flags: bool) -> None:
    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setattr(instance_config, "_overlay_cache_fingerprint", None)
    overlay_path = _state_dir() / "instance.yaml"
    overlay_path.parent.mkdir(parents=True, exist_ok=True)
    overlay = (yaml.safe_load(overlay_path.read_text()) if overlay_path.exists() else None) or {}
    overlay.setdefault("features", {}).update(flags)
    overlay_path.write_text(yaml.safe_dump(overlay))


@pytest.fixture
def client(seeded_app):
    return seeded_app["client"]


@pytest.fixture
def headers(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def _cards(page: dict) -> list[dict]:
    return [
        card
        for section in page["sections"]
        for block in section["blocks"]
        if block["type"] == "capabilities"
        for card in block["cards"]
    ]


def test_overview_page_and_news_are_served_when_the_switch_is_on(client, headers, monkeypatch):
    _set_features(monkeypatch, agnes_features=True)

    overview = client.get("/api/agnes-features", headers=headers).json()
    assert overview["page"]["slug"] == "overview"
    assert [p["slug"] for p in overview["pages"]][:2] == ["ask-agnes", "company-data"]
    assert overview["highlights"] and all(e["importance"] == "major" for e in overview["highlights"])

    page = client.get("/api/agnes-features/agents", headers=headers).json()
    assert page["header"]["title"] == "Agents that work for you"
    assert (page["previous"]["slug"], page["next"]["slug"]) == ("company-knowledge", "artifacts")
    shots = [b for s in page["sections"] for b in s["blocks"] if b["type"] == "screenshot"]
    assert shots and all(b["src"].startswith("/static/agnes-features/") and b["width"] and b["alt"] for b in shots)
    for shot in shots:
        assert client.get(shot["src"]).status_code == 200

    news = client.get("/api/agnes-features/news", headers=headers).json()
    dates = [e["date"] for e in news["entries"]]
    assert dates == sorted(dates, reverse=True)
    assert news["edition"]["coverage_start"] <= news["edition"]["reviewed_through_date"]
    assert {e["theme"] for e in news["entries"]} <= {t["id"] for t in news["themes"]}


def test_every_endpoint_is_404_while_the_switch_is_off(client, headers):
    for path in ("/api/agnes-features", "/api/agnes-features/news", "/api/agnes-features/agents"):
        r = client.get(path, headers=headers)
        assert (r.status_code, r.json()["detail"]) == (404, "feature_disabled")
    assert spa.GUARDS["agnes_features"]() is False


def test_a_switch_change_reaches_availability_without_touching_the_cached_content(client, headers, monkeypatch):
    _set_features(monkeypatch, agnes_features=True, agent_run_cancel=False)
    before = client.get("/api/agnes-features/agents", headers=headers).json()
    card_before = next(c for c in _cards(before) if c["title"] == "Stop a run")
    assert card_before["availability"] == "off_admin"

    _set_features(monkeypatch, agent_run_cancel=True)
    after = client.get("/api/agnes-features/agents", headers=headers).json()
    card_after = next(c for c in _cards(after) if c["title"] == "Stop a run")
    assert card_after["availability"] == "on"
    assert {**card_after, "availability": None} == {**card_before, "availability": None}


@pytest.mark.parametrize("slug", ["nope", "overview", "whats-new", "AGENTS", "agents.md"])
def test_only_loaded_pages_resolve(client, headers, monkeypatch, slug):
    _set_features(monkeypatch, agnes_features=True)
    r = client.get(f"/api/agnes-features/{slug}", headers=headers)
    assert r.status_code == 404
