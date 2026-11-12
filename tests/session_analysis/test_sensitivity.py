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
        assert facets_prompt_version(knowledge_signals=True, personal_signals=personal, sensitivity=True) in FACET_VERSIONS
        assert facets_prompt_version(knowledge_signals=True, personal_signals=personal) in FACET_VERSIONS
