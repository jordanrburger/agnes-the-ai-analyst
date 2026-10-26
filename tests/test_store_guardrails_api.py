from __future__ import annotations

from app import instance_config


def _headers(seeded_app) -> dict[str, str]:
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def test_guardrails_requires_a_signed_in_caller(seeded_app):
    assert seeded_app["client"].get("/api/store/guardrails").status_code == 401


def test_guardrails_reports_the_defaults(seeded_app):
    r = seeded_app["client"].get("/api/store/guardrails", headers=_headers(seeded_app))
    assert r.status_code == 200, r.text
    body = r.json()
    assert {
        k: body[k]
        for k in ("min_description_chars", "min_command_description_chars", "min_distinct_words", "min_body_chars")
    } == {
        "min_description_chars": 60,
        "min_command_description_chars": 25,
        "min_distinct_words": 5,
        "min_body_chars": 200,
    }


def test_guardrails_carries_what_the_upload_form_previews(seeded_app):
    body = seeded_app["client"].get("/api/store/guardrails", headers=_headers(seeded_app)).json()
    assert body["owner_username"] == "analyst"
    assert body["title_acronyms"]["api"] == "API"


def test_guardrails_reports_llm_review_only_when_enabled_and_ready(seeded_app, monkeypatch):
    monkeypatch.setattr(instance_config, "get_guardrails_enabled", lambda: True)
    monkeypatch.setattr(instance_config, "get_guardrails_llm_provider_ready", lambda: False)
    body = seeded_app["client"].get("/api/store/guardrails", headers=_headers(seeded_app)).json()
    assert (body["guardrails_enabled"], body["llm_review_ready"]) == (True, False)

    monkeypatch.setattr(instance_config, "get_guardrails_enabled", lambda: False)
    monkeypatch.setattr(instance_config, "get_guardrails_llm_provider_ready", lambda: True)
    body = seeded_app["client"].get("/api/store/guardrails", headers=_headers(seeded_app)).json()
    assert (body["guardrails_enabled"], body["llm_review_ready"]) == (False, False)


def test_guardrails_follows_the_instance_config_on_every_call(seeded_app, monkeypatch):
    overrides = {"min_description_chars": 90, "min_body_chars": 400}

    real_get_value = instance_config.get_value

    def fake_get_value(*keys, default=None):
        if len(keys) == 2 and keys[0] == "guardrails" and keys[1] in overrides:
            return overrides[keys[1]]
        return real_get_value(*keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", fake_get_value)
    body = seeded_app["client"].get("/api/store/guardrails", headers=_headers(seeded_app)).json()
    assert body["min_description_chars"] == 90
    assert body["min_body_chars"] == 400
    assert body["min_command_description_chars"] == 25
