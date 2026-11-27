from app import instance_config
from app.chat.outside_content import matches_web_prefix
from app.instance_config import chat_admin_trust
from src.chat_admin_policy import CATEGORIES, patch_touches_protected


def _config(monkeypatch, config: dict) -> None:
    monkeypatch.setattr(instance_config, "load_instance_config", lambda: config)


def test_trusted_email_domains_default_to_the_sign_in_domains(monkeypatch):
    _config(monkeypatch, {"auth": {"allowed_domain": "Acme.com, acme.io"}})
    assert chat_admin_trust().trusted_email_domains == frozenset({"acme.com", "acme.io"})


def test_trust_lists_keep_web_path_case_and_an_empty_domain_list_trusts_none(monkeypatch):
    _config(
        monkeypatch,
        {
            "auth": {"allowed_domain": "acme.com"},
            "chat_admin_trust": {
                "trusted_connectors": ["Docs", " "],
                "trusted_email_domains": [],
                "trusted_web_prefixes": ["HTTPS://Docs.Example.com/Wiki/"],
            },
        },
    )
    trust = chat_admin_trust()
    assert trust.trusted_connectors == frozenset({"Docs"})
    assert trust.trusted_email_domains == frozenset()
    assert trust.mail_connectors == frozenset()
    assert matches_web_prefix("https://docs.example.com/Wiki/page", trust.trusted_web_prefixes)
    assert not matches_web_prefix("https://docs.example.com/wiki/page", trust.trusted_web_prefixes)


def test_policy_defaults_match_the_spec():
    assert {c for c, p in CATEGORIES.items() if p == "allow"} == {
        "data_apps",
        "tables",
        "jobs_routine",
        "knowledge",
        "semantic",
    }
    assert len(CATEGORIES) == 14


def test_protected_key_detection_covers_exact_keys_and_whole_sections():
    assert patch_touches_protected({"features": {"chat_admin_writes": True}})
    assert patch_touches_protected({"chat_admin_policy": {"accounts": "allow"}})
    assert patch_touches_protected({"features": None})
    assert not patch_touches_protected({"features": {"news_enabled": True}, "chat": {"max_message_chars": 10}})


def test_an_empty_or_replaced_protected_subtree_still_touches_the_key():
    assert patch_touches_protected({"auth": {"allowed_domain": {}}})
    assert patch_touches_protected({"auth": {"allowed_domain": []}})
    assert patch_touches_protected({"auth": {"allowed_domain": None}})
    assert patch_touches_protected({"chat_admin_policy": {}})
    assert patch_touches_protected({"features": {"approval_levels": True}})
    assert not patch_touches_protected({"auth": {"other": {}}})
    assert not patch_touches_protected({})
