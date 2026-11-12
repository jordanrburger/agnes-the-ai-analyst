from src.session_analysis.prompt import facet_schema, system_prompt
from src.session_analysis.record import facets_prompt_version
from src.session_analysis.sensitivity import (
    DEFAULT_CATEGORIES,
    NORMAL,
    NOT_SAVED,
    RESTRICTED,
    SensitivityConfig,
    decide,
    parse_sensitivity,
)

CONFIG = SensitivityConfig(version=1, categories=DEFAULT_CATEGORIES)


def test_decision_ranks_not_saved_over_restricted_and_fails_safe():
    assert decide({"mnpi": 0.1, "personal": 0.1, "pii_high": 0.1}, CONFIG) == NORMAL
    assert decide({"mnpi": 0.9, "personal": 0.1, "pii_high": 0.1}, CONFIG) == RESTRICTED
    assert decide({"mnpi": 0.9, "personal": 0.9, "pii_high": 0.9}, CONFIG) == NOT_SAVED
    assert decide({"mnpi": 0.1}, CONFIG) == RESTRICTED
    assert decide({}, CONFIG) == RESTRICTED


def test_parse_clamps_and_drops_unusable_entries():
    parsed = parse_sensitivity(
        {"mnpi": {"probability": 1.4, "reason": "x"}, "personal": {"probability": "high"}, "pii_high": "n/a"}, CONFIG
    )
    assert parsed.scores == {"mnpi": 1.0}
    assert decide(parsed.scores, CONFIG) == RESTRICTED


def test_prompt_and_schema_carry_the_categories_only_when_configured():
    assert "sensitivity" not in facet_schema(knowledge_signals=False)["properties"]
    schema = facet_schema(knowledge_signals=False, sensitivity=CONFIG)
    assert list(schema["properties"]["sensitivity"]["properties"]) == list(DEFAULT_CATEGORIES)
    assert "sensitivity" in schema["required"]
    assert "- pii_high:" in system_prompt(knowledge_signals=False, sensitivity=CONFIG)
    assert facets_prompt_version(knowledge_signals=False, sensitivity=True) > facets_prompt_version(
        knowledge_signals=False
    )


def test_memory_capture_accepts_facets_extracted_with_sensitivity_scoring():
    from src.corporate_memory.capture import FACET_VERSIONS

    for personal in (False, True):
        assert (
            facets_prompt_version(knowledge_signals=True, personal_signals=personal, sensitivity=True) in FACET_VERSIONS
        )
        assert facets_prompt_version(knowledge_signals=True, personal_signals=personal) in FACET_VERSIONS


def _scored(scores, thread="t1"):
    from types import SimpleNamespace

    from src.session_analysis.sensitivity import Sensitivity

    record = SimpleNamespace(thread_id=thread, user_id="u1", conversation_end=None)
    return SimpleNamespace(
        record=record,
        sensitivity=Sensitivity(scores=scores, reasons={}),
        is_probe=False,
        model="m",
        prompt_version=105,
    )


def test_a_session_that_becomes_restricted_has_its_captured_signals_withdrawn(monkeypatch):
    from types import SimpleNamespace

    from services.session_processors import facets as processor

    stored, withdrawn = [], []
    monkeypatch.setattr(
        processor, "session_classification_repo", lambda: SimpleNamespace(upsert=lambda **kw: stored.append(kw))
    )
    monkeypatch.setattr("src.session_purge.withdraw_held_signals", lambda ids: withdrawn.append(list(ids)))
    clean = {"mnpi": 0.0, "personal": 0.0, "pii_high": 0.0}
    secret = {"mnpi": 0.9, "personal": 0.0, "pii_high": 0.0}
    assert processor.store_classification(_scored(clean), CONFIG) == NORMAL
    assert withdrawn == []
    assert processor.store_classification(_scored(secret), CONFIG) == RESTRICTED
    assert withdrawn == [["t1"]]
    assert [row["decision"] for row in stored] == [NORMAL, RESTRICTED]


def test_a_partial_category_config_keeps_the_shipped_categories(monkeypatch):
    import app.instance_config as cfg

    values = {
        ("session_analysis", "sensitivity", "categories"): {
            "mnpi": {"threshold": 0.5},
            "legal": {"definition": "legal"},
        }
    }
    monkeypatch.setattr(cfg, "get_session_analysis_config", lambda: {"enabled": True})
    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    monkeypatch.setattr(cfg, "get_value", lambda *keys, default=None: values.get(keys, default))
    config = cfg.get_session_sensitivity_config()
    assert set(config.categories) == {"mnpi", "personal", "pii_high", "legal"}
    assert config.categories["mnpi"].threshold == 0.5
    assert config.categories["personal"].action == NOT_SAVED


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
