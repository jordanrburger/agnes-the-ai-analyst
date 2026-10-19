from __future__ import annotations

import asyncio

import pytest


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


@pytest.fixture
def loop_probe(monkeypatch):
    from app import library_model

    real = library_model.build_library_model
    calls: list[bool] = []

    def probe(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            calls.append(True)
        except RuntimeError:
            calls.append(False)
        return real(*args, **kwargs)

    monkeypatch.setattr(library_model, "build_library_model", probe)
    return calls


@pytest.fixture
def named_destinations_on(monkeypatch):
    import app.web.router as web_router
    from app import instance_config

    monkeypatch.setattr(instance_config, "get_named_browse_destinations_enabled", lambda: True)
    monkeypatch.setattr(web_router, "get_named_browse_destinations_enabled", lambda: True, raising=False)


def test_library_page_builds_model_off_the_event_loop(seeded_app, loop_probe):
    r = seeded_app["client"].get("/_legacy/library", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})

    assert r.status_code == 200, r.text
    assert loop_probe == [False]


@pytest.mark.parametrize("path", ["/marketplace", "/data-packages", "/memory"])
def test_named_destinations_build_model_off_the_event_loop(seeded_app, loop_probe, named_destinations_on, path):
    r = seeded_app["client"].get(
        path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}, follow_redirects=False
    )

    assert r.status_code == 200, r.text
    assert loop_probe == [False]
