import httpx


def _config(monkeypatch, values):
    import app.instance_config as cfg

    monkeypatch.setattr(cfg, "get_session_analysis_config", lambda: {"enabled": True})
    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    monkeypatch.setattr(cfg, "get_value", lambda *keys, default=None: values.get(keys, default))
    return cfg.get_session_sensitivity_config()


def test_sensitivity_config_merges_shipped_defaults_and_reads_retired_keys(monkeypatch):
    config = _config(
        monkeypatch,
        {
            ("session_analysis", "sensitivity", "categories"): {"mnpi": {"action": "not_saved"}},
            ("session_analysis", "sensitivity", "not_saved_hold_days"): 3,
            ("session_analysis", "sensitivity", "builtin", "categories"): {
                "mnpi": {"threshold": 55},
                "legal": {"question": "Is the text legal advice?"},
            },
        },
    )
    assert config.provider == "builtin"
    assert dict(config.actions) == {"mnpi": "erase", "personal": "erase", "pii_high": "erase", "secrets": "record"}
    assert config.erase_hold_days == 3
    assert set(config.builtin_categories) == {"mnpi", "personal", "pii_high", "legal"}
    assert config.builtin_categories["mnpi"].threshold == 55.0
    assert config.builtin_categories["personal"].aggregate == "share"
    assert (config.seal_chars, config.error_after_attempts) == (8000, 24)


def test_configured_actions_merge_over_defaults(monkeypatch):
    config = _config(monkeypatch, {("session_analysis", "sensitivity", "actions"): {"personal": "restrict"}})
    assert dict(config.actions) == {
        "mnpi": "restrict",
        "personal": "restrict",
        "pii_high": "erase",
        "secrets": "record",
    }


def test_off_removes_a_default_category(monkeypatch):
    from src.session_sensitivity.contract import CategoryResult
    from src.session_sensitivity.policy import NORMAL, decide, missing_required

    config = _config(monkeypatch, {("session_analysis", "sensitivity", "actions"): {"mnpi": "off"}})
    no = CategoryResult(score=1.0, decision="no")
    categories = {"mnpi": CategoryResult(score=99.0, decision="yes"), "personal": no, "pii_high": no}
    assert missing_required({"personal": no, "pii_high": no}, config.actions) is False
    assert decide(categories, config.actions) == NORMAL


def test_purge_one_erases_only_the_owners_uploaded_files(monkeypatch):
    from types import SimpleNamespace

    from src import session_sensitivity_purge as purge

    erased = []
    monkeypatch.setattr(
        "src.repositories.client_sessions_repo",
        lambda: SimpleNamespace(mark_private=lambda thread, user: SimpleNamespace(batches_since=None, legacy_keys=[])),
    )
    monkeypatch.setattr(
        "src.repositories.usage_repo",
        lambda: SimpleNamespace(session_files_for_owner=lambda thread, user: [f"{user}/{thread}.jsonl"]),
    )
    monkeypatch.setattr("src.session_purge.purge_session_analysis", lambda ids: SimpleNamespace(failed=[]))
    monkeypatch.setattr(
        "src.session_purge.purge_transcript_files",
        lambda files: erased.extend(files) or SimpleNamespace(failed=[]),
    )
    failed = []
    assert purge._purge_one("t1", "owner", failed) is True
    assert erased == ["owner/t1.jsonl"]
    assert failed == []


def test_retention_days_stays_off_without_scoring_or_pending_rows(monkeypatch):
    from types import SimpleNamespace

    from src import session_sensitivity_purge as purge

    monkeypatch.setattr("app.instance_config.get_session_sensitivity_config", lambda: None)
    monkeypatch.setattr(
        "src.repositories.session_classification_repo", lambda: SimpleNamespace(has_pending_not_saved=lambda: False)
    )
    assert purge.retention_days() == 0
    monkeypatch.setattr(
        "src.repositories.session_classification_repo", lambda: SimpleNamespace(has_pending_not_saved=lambda: True)
    )
    assert purge.retention_days() == 7


def _saved_config(monkeypatch, values):
    import app.instance_config as cfg

    def read(*keys, default=None):
        return values.get(keys, default)

    values = {("session_analysis", "sensitivity", "enabled"): True, **values}
    monkeypatch.setattr(cfg, "get_session_analysis_config", lambda: {"enabled": True})
    monkeypatch.setattr(cfg, "get_value", read)
    monkeypatch.setattr(cfg, "get_value_with_legacy", read)
    return cfg.get_session_sensitivity_config()


def _sent_headers(monkeypatch, config) -> httpx.Headers:
    from src.session_sensitivity.events import SessionEvent
    from src.session_sensitivity.policy import provider_for

    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"status": "ok", "covered_through_position": 0, "categories": {}})

    monkeypatch.setattr("src.session_sensitivity.http_provider.vault_token", lambda: "token-value")
    monkeypatch.setattr("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", lambda url: True)
    monkeypatch.setattr(
        "src.net.ssrf_safe_client.build_client", lambda **kwargs: httpx.Client(transport=httpx.MockTransport(handler))
    )
    events = [SessionEvent("k0", "user", "hello", None, "h0")]
    rating = provider_for(config).rate(content_id="c1", source="analyst", events=events, raw_lines=[], previous=[])
    assert rating.status == "ok"
    assert len(seen) == 1
    return seen[0].headers


def test_saved_http_gzip_setting_reaches_the_rating_request(monkeypatch):
    http = {
        ("session_analysis", "sensitivity", "provider"): "http",
        ("session_analysis", "sensitivity", "http", "url"): "https://rater.example.com/rate",
    }
    off = _saved_config(monkeypatch, http)
    assert off.http_gzip is False
    assert "content-encoding" not in _sent_headers(monkeypatch, off)
    on = _saved_config(monkeypatch, {**http, ("session_analysis", "sensitivity", "http", "gzip"): True})
    assert on.http_gzip is True
    assert _sent_headers(monkeypatch, on)["content-encoding"] == "gzip"
