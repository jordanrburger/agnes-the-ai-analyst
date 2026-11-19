import ast
import importlib
from pathlib import Path
from unittest.mock import patch

import pytest

MODEL = "claude-haiku-4-5-20251001"
BUILT_IN_HAIKU = "claude-haiku-5-5"

BUILDERS = [
    "app.api.package_builder",
    "app.api.mcp_builder",
    "app.api.semantic_model_builder",
    "app.api.agent_builder",
    "app.api.entity_builder",
]

CALL_SITES = [(module, "_build_extractor") for module in BUILDERS] + [
    ("app.api.home_brief", "_extractor"),
    ("app.api.ontology", "_make_extractor"),
    ("src.knowledge_digests", "_make_extractor"),
    ("src.wallet.intent", "_extractor"),
    ("src.artifacts.summaries", "_extractor"),
    ("app.worker.kinds_voice", "_extractor"),
    ("cli.commands.admin_autodoc", "_build_extractor"),
]


def _ai(**extra):
    return {"provider": "anthropic", "api_key": "sk-ant-test", "model": MODEL, **extra}


@pytest.fixture
def instance_ai(monkeypatch):
    def configure(ai):
        monkeypatch.setattr("app.instance_config.load_instance_config", lambda: {"ai": ai})

    return configure


@pytest.mark.parametrize(("module", "builder"), CALL_SITES)
def test_ai_model_call_sites_resolve_as_before(module, builder, instance_ai):
    instance_ai(_ai(routes={"builder": "claude-opus-5-5"}))
    build = getattr(importlib.import_module(module), builder)
    with patch("connectors.llm.routing.routing_enabled", return_value=False):
        assert build()._model == MODEL


def test_ai_model_call_sites_follow_routes(instance_ai):
    from app.api.package_builder import _build_extractor

    instance_ai(_ai(routes={"builder": "claude-sonnet-5-5"}))
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        assert _build_extractor()._model == "claude-sonnet-5-5"


LEGACY = "claude-sonnet-5"


def _session(model):
    return {"session_analysis": {"enabled": True, "model": model}}


def _facets_worker(_legacy):
    from app.instance_config import get_session_analysis_config
    from app.worker.kinds_session_facets import session_analysis_extractor

    return session_analysis_extractor(get_session_analysis_config()["model"], "session_facets")


def _facets_service(_legacy):
    from services.session_processors.facets import build_facets_processor

    return build_facets_processor()._extractor


def _taxonomy(_legacy):
    from app.worker.kinds_session_taxonomy import build_naming_extractor
    from src.session_analysis.naming import NamingPolicy

    return build_naming_extractor(NamingPolicy())


def _admin_reextract(_legacy):
    from app.api.admin_session_analysis import _build_extractor
    from app.instance_config import get_session_analysis_config

    return _build_extractor(get_session_analysis_config())[0]


def _memory(_legacy):
    from src.corporate_memory.llm_client import build_memory_extractor

    return build_memory_extractor()


def _approvals(legacy):
    from src.workflows.approvals import approver_extractor

    return approver_extractor({"model": legacy} if legacy else {})


def _editor_assistant(_legacy):
    from src.artifacts.editor_assistant import _model_client

    return _model_client()[0]


def _code_review(_legacy):
    from src.artifacts.code_review import _extractor, review_config

    return _extractor(review_config())


def _standing_capture(_legacy):
    from src.standing_instructions.capture import _extractor

    return _extractor()


def _memory_use_judge(_legacy):
    from src.corporate_memory.use_judge import _extractor

    return _extractor()


def _issue_triage(_legacy):
    import src.issue_triage as triage

    triage._extractor_cache = None
    return triage.triage_extractor()


LEGACY_CALL_SITES = [
    ("facets_worker", _session, _facets_worker, MODEL),
    ("facets_service", _session, _facets_service, MODEL),
    ("taxonomy", _session, _taxonomy, MODEL),
    ("admin_reextract", _session, _admin_reextract, MODEL),
    ("memory_use_judge", _session, _memory_use_judge, MODEL),
    ("memory", lambda m: {"corporate_memory_v2": {"model": m}}, _memory, "claude-haiku-5-5"),
    ("approvals", lambda m: {}, _approvals, MODEL),
    ("editor_assistant", lambda m: {"artifacts": {"editor_assistant": {"model": m}}}, _editor_assistant, MODEL),
    ("code_review", lambda m: {"artifacts": {"code_review": {"model": m}}}, _code_review, MODEL),
    ("standing_capture", lambda m: {"standing_instructions": {"model": m}}, _standing_capture, "claude-haiku-5-5"),
    ("issue_triage", lambda m: {"issue_triage": {"model": m}}, _issue_triage, "claude-sonnet-5-5"),
]


@pytest.fixture
def instance_config(monkeypatch):
    def configure(**sections):
        monkeypatch.setattr("app.instance_config.load_instance_config", lambda **_kwargs: sections)

    return configure


@pytest.mark.parametrize("legacy", [LEGACY, ""])
@pytest.mark.parametrize(("site", "sections", "build", "when_empty"), LEGACY_CALL_SITES)
def test_legacy_call_sites_resolve_as_before(site, sections, build, when_empty, legacy, instance_config):
    from src.session_analysis.llm_model import extractor_model

    instance_config(ai=_ai(routes={"session_analysis": "claude-opus-5-5"}), **sections(legacy))
    with patch("connectors.llm.routing.routing_enabled", return_value=False):
        assert extractor_model(build(legacy)) == (legacy or when_empty)


@pytest.mark.parametrize("enabled", [False, True])
def test_memory_haiku_fallback_unchanged(enabled, instance_config, monkeypatch):
    from connectors.llm.exceptions import LLMModelNotFoundError
    from src.corporate_memory.llm_client import build_memory_extractor
    from src.session_analysis.llm_model import extractor_model
    from tests.test_corporate_memory_llm_client import _Fake

    built = {}

    def factory(_ai_config, model=None):
        built[model] = _Fake(model, LLMModelNotFoundError("404") if model == "claude-haiku-5-5" else None)
        return built[model]

    instance_config(ai=_ai(), session_analysis={"model": MODEL})
    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", factory)
    with patch("connectors.llm.routing.routing_enabled", return_value=enabled):
        extractor = build_memory_extractor()
        assert extractor.extract_json("p", 10, {}, "s") == {"model": MODEL}
        assert extractor.extract_json("p", 10, {}, "s") == {"model": MODEL}
    assert (built["claude-haiku-5-5"].calls, built[MODEL].calls) == (1, 2)
    assert extractor_model(extractor) == MODEL


@pytest.mark.parametrize(
    ("routes", "sections", "build", "expected"),
    [
        ({"session_analysis/session_facets": "claude-haiku-5-5"}, _session(LEGACY), _facets_worker, "claude-haiku-5-5"),
        (
            {"session_analysis/session_facets": "claude-haiku-5-5"},
            _session(LEGACY),
            _facets_service,
            "claude-haiku-5-5",
        ),
        (
            {"corporate_memory": "claude-opus-5-5"},
            {"corporate_memory_v2": {"model": LEGACY}},
            _memory,
            "claude-opus-5-5",
        ),
        ({"verification": "claude-opus-5-5"}, {}, lambda _legacy: _approvals(LEGACY), LEGACY),
    ],
)
def test_route_overrides_legacy_key(routes, sections, build, expected, instance_config):
    from src.session_analysis.llm_model import extractor_model

    instance_config(ai=_ai(routes=routes), **sections)
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        assert extractor_model(build(None)) == expected


class _Answering:
    def __init__(self, model):
        self._model = model

    def extract_json(self, *args, **kwargs):
        return {"ok": True, "model": self._model}


def test_memory_purpose_route_serves_only_that_purpose(instance_config, monkeypatch):
    from src.corporate_memory.llm_client import build_memory_extractor
    from src.observability.llm_context import llm_context

    def factory(_ai_config, model=None):
        return _Answering(model)

    instance_config(ai=_ai(routes={"corporate_memory/memory_check_grade": "claude-opus-5-5"}))
    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", factory)
    monkeypatch.setattr("connectors.llm.factory.create_extractor_from_env_or_config", factory)
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        extractor = build_memory_extractor()
        with llm_context(workload="corporate_memory", purpose="memory_check_grade"):
            assert extractor.extract_json("p", 10, {}, "s")["model"] == "claude-opus-5-5"
        assert extractor._model == "claude-opus-5-5"
        with llm_context(workload="corporate_memory", purpose="memory_check_draft"):
            assert extractor.extract_json("p", 10, {}, "s")["model"] == "claude-haiku-5-5"
        assert extractor._model == "claude-haiku-5-5"


def test_code_review_probe_tests_the_wanted_model(instance_config, monkeypatch):
    from src.artifacts.code_review import probe_model

    instance_config(ai=_ai(routes={"artifacts": "claude-opus-5-5"}))
    monkeypatch.setattr(
        "connectors.llm.factory.create_extractor_from_env_or_config", lambda _ai_config, model=None: _Answering(model)
    )
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        assert probe_model(LEGACY)["model"] == LEGACY


@pytest.mark.parametrize(("enabled", "expected"), [(True, "claude-opus-5-5"), (False, MODEL)])
def test_approver_is_priced_on_the_model_that_runs(enabled, expected):
    from src.workflows.approvals import approver_model, approver_route_model

    ai = _ai(routes={"verification": "claude-opus-5-5"})
    with patch("connectors.llm.routing.routing_enabled", return_value=enabled):
        assert approver_route_model({}, ai) == expected
    assert approver_model({}, ai) == MODEL


def test_approver_cascade_reserves_both_calls():
    from connectors.llm.factory import MODEL_TIERS
    from src.workflows.approvals import approver_route_models

    ai = _ai(routes={"verification": "light"}, cascades={"verification": "heavy"})
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        assert approver_route_models({}, ai) == (MODEL_TIERS["haiku"], MODEL_TIERS["opus"])
        fallbacks = _ai(routes={"verification": "light"}, fallbacks={"verification": "heavy, standard"})
        assert approver_route_models({}, fallbacks) == (MODEL_TIERS["haiku"], MODEL_TIERS["opus"])


GUARDRAIL_MODEL = "claude-sonnet-5"


def _recorded(monkeypatch):
    seen = []

    class Recorder:
        def __init__(self, *args, **kwargs):
            seen.append(kwargs.get("model"))
            raise RuntimeError("stop")

    return seen, Recorder


def _auto_title_model(monkeypatch):
    from app.chat import auto_title

    seen = []

    def build(model, *_args, **_kwargs):
        seen.append(model)
        raise RuntimeError("stop")

    monkeypatch.setattr("src.llm_client_select.build_messages_client", build)
    auto_title._generate_title_sync("hello", api_key="k")
    return seen[0]


def _llm_review_model(monkeypatch):
    from src.store_guardrails import llm_review

    seen, recorder = _recorded(monkeypatch)
    monkeypatch.setattr(llm_review, "AnthropicExtractor", recorder)
    verdict = llm_review._review_once(
        "payload",
        coverage={},
        large=False,
        api_key="k",
        model=GUARDRAIL_MODEL,
        purpose="llm_review",
        label="x",
    )
    return seen[0], verdict["reviewed_by_model"]


def _craft_review_model(monkeypatch):
    from src.store_guardrails import craft_review

    seen, recorder = _recorded(monkeypatch)
    monkeypatch.setattr(craft_review, "AnthropicExtractor", recorder)
    with pytest.raises(craft_review.CraftUnavailable):
        craft_review._craft_review_or_raise({}, "md", [], api_key="k", model=GUARDRAIL_MODEL)
    return seen[0]


def _scan_ocr_model(_monkeypatch):
    from src.ingest.scan_ocr import default_model

    return default_model()


def _vision_model(_monkeypatch):
    from src.ingest.vision import _model

    return _model()


def _anonymization_model(_monkeypatch):
    from src.anonymization_ner import default_model

    return default_model()


def _facts_model(_monkeypatch):
    from connectors.sharepoint.facts_extraction import _model

    return _model()


DIRECT_SDK_SITES = [
    (_auto_title_model, BUILT_IN_HAIKU),
    (_llm_review_model, (GUARDRAIL_MODEL, GUARDRAIL_MODEL)),
    (_craft_review_model, GUARDRAIL_MODEL),
    (_scan_ocr_model, BUILT_IN_HAIKU),
    (_vision_model, BUILT_IN_HAIKU),
    (_anonymization_model, BUILT_IN_HAIKU),
    (_facts_model, BUILT_IN_HAIKU),
]


@pytest.mark.parametrize(("resolve", "expected"), DIRECT_SDK_SITES)
def test_direct_sdk_sites_resolve_as_before(resolve, expected, instance_config, monkeypatch):
    monkeypatch.delenv("AGNES_VISION_MODEL", raising=False)
    routes = {
        name: "claude-opus-5-5"
        for name in ("auto_title", "store_guardrails", "ocr", "vision", "anonymization", "extraction")
    }
    instance_config(ai=_ai(routes=routes, tiers={"light": "claude-sonnet-5-5"}))
    with patch("connectors.llm.routing.routing_enabled", return_value=False):
        assert resolve(monkeypatch) == expected


def test_auto_title_follows_light_tier(instance_config, monkeypatch):
    instance_config(ai=_ai(tiers={"light": "claude-sonnet-5-5"}))
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        assert _auto_title_model(monkeypatch) == "claude-sonnet-5-5"


def test_auto_title_never_follows_a_non_claude_light_tier(instance_config, monkeypatch):
    instance_config(ai=_ai(tiers={"light": "gemini-2.5-flash"}))
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        assert _auto_title_model(monkeypatch) == BUILT_IN_HAIKU


def _two_stage_review(tmp_path, second_error=None):
    from src.store_guardrails import llm_review

    ran = []

    def fake(_payload, *, model, purpose, **_kwargs):
        ran.append((purpose, model))
        if purpose == "llm_review":
            return {"error": None, "blocked_by": [llm_review.GATE_SECURITY], "reviewed_by_model": model}
        return {"error": second_error, "blocked_by": [], "reviewed_by_model": model}

    with (
        patch.object(llm_review, "review_gates_enabled", return_value=True),
        patch.object(llm_review, "build_review_payload", return_value=("p", {})),
        patch.object(llm_review, "_review_once", fake),
    ):
        verdict = llm_review.review_bundle(
            tmp_path, type_="skill", name="n", version="1", description=None, api_key="k", model=MODEL
        )
    return ran, verdict


def test_second_opinion_escalates_from_the_legacy_model_when_routing_is_off(tmp_path, instance_config):
    from src.store_guardrails.llm_review import second_opinion_model

    instance_config(ai=_ai(routes={"store_guardrails": "light"}, tiers={"light": "claude-haiku-5-5"}))
    with patch("connectors.llm.routing.routing_enabled", return_value=False):
        ran, verdict = _two_stage_review(tmp_path)
    assert ran == [("llm_review", MODEL), ("llm_review_second_opinion", second_opinion_model(MODEL))]
    assert verdict["reviewed_by_model"] == second_opinion_model(MODEL)


def test_second_opinion_is_one_tier_above_the_routed_first_review(tmp_path, instance_config):
    instance_config(
        ai=_ai(
            routes={"store_guardrails": "light"},
            tiers={"light": "claude-haiku-5-5", "standard": "claude-opus-5-5"},
        )
    )
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        ran, verdict = _two_stage_review(tmp_path)
    assert ran == [("llm_review", "claude-haiku-5-5"), ("llm_review_second_opinion", "claude-opus-5-5")]
    assert verdict["reviewed_by_model"] == "claude-opus-5-5"
    assert verdict["review_model"] == "claude-haiku-5-5"


def test_second_opinion_is_never_cheaper_than_the_first_review(tmp_path, instance_config):
    from src.llm_pricing import resolve_price

    instance_config(
        ai=_ai(
            routes={"store_guardrails": "light"},
            tiers={"light": "claude-opus-5", "standard": "claude-sonnet-5"},
        )
    )
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        ran, _verdict = _two_stage_review(tmp_path)
    (_, first), (_, second) = ran
    assert first == "claude-opus-5"
    assert resolve_price(second).input_per_mtok >= resolve_price(first).input_per_mtok


def test_second_opinion_prefers_the_next_tier_over_a_pricier_older_model(tmp_path, instance_config):
    instance_config(
        ai=_ai(
            routes={"store_guardrails": "light"},
            tiers={"light": "claude-haiku-5-5", "standard": "claude-sonnet-5-5"},
        )
    )
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        ran, _verdict = _two_stage_review(tmp_path)
    assert [model for _, model in ran] == ["claude-haiku-5-5", "claude-sonnet-5-5"]


def test_failed_second_opinion_records_the_model_that_ran(tmp_path, instance_config):
    instance_config(
        ai=_ai(
            routes={"store_guardrails": "light"},
            tiers={"light": "claude-haiku-5-5", "standard": "claude-opus-5-5"},
        )
    )
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        ran, verdict = _two_stage_review(tmp_path, second_error="boom")
    assert verdict["second_opinion"] == {"model": "claude-opus-5-5", "error": "boom"}
    assert ran[-1] == ("llm_review_second_opinion", "claude-opus-5-5")


ROUTING_CALLS = {"route_model", "create_routed_extractor", "resolve_route"}
ROOT = Path(__file__).resolve().parents[1]


def _literal(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _literal_legacy_call_keys():
    from connectors.llm.routing import route_key

    for folder in ("app", "src", "services", "cli", "connectors"):
        for path in (ROOT / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
                keywords = {kw.arg: kw.value for kw in node.keywords}
                if name not in ROUTING_CALLS or not {"legacy_model", "default_tier"} & keywords.keys():
                    continue
                workload = _literal(node.args[0])
                purpose_node = node.args[1] if len(node.args) > 1 else keywords.get("purpose")
                purpose = _literal(purpose_node) if purpose_node is not None else None
                if workload and (purpose_node is None or purpose):
                    yield route_key(workload, purpose)


def _load(path):
    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


def test_every_legacy_call_site_is_registered():
    from connectors.llm.routing import CALL_SITE_DEFAULTS

    keys = set(_literal_legacy_call_keys())
    assert {"auto_title", "ocr/scan_ocr", "store_guardrails/llm_review"} <= keys
    assert keys <= set(CALL_SITE_DEFAULTS)
    assert all(callable(_load(path)) for path, _ in CALL_SITE_DEFAULTS.values() if path)


def test_hand_registered_variable_workload_keys_are_present():
    from connectors.llm.routing import CALL_SITE_DEFAULTS, call_site_defaults

    assert {
        "artifacts/artifact_code_review",
        "artifacts/artifact_code_review_probe",
        "artifacts/editor_assistant_turn",
        "corporate_memory",
        "issue_triage/issue_triage",
        "session_analysis/session_facets",
        "session_analysis/session_taxonomy",
    } <= set(CALL_SITE_DEFAULTS)
    assert "artifacts" not in CALL_SITE_DEFAULTS
    assert call_site_defaults("artifacts", "artifact_summary") == (None, None)


def test_call_site_defaults_fall_back_to_the_workload_and_survive_a_failing_function(caplog):
    from connectors.llm.routing import call_site_defaults

    assert call_site_defaults("auto_title", "anything") == (None, "light")
    assert call_site_defaults("builder", "turn") == (None, None)
    with patch("src.ingest.scan_ocr.legacy_default_model", side_effect=RuntimeError("boom")):
        assert call_site_defaults("ocr", "scan_ocr") == (None, None)
    assert "ocr/scan_ocr" in caplog.text
