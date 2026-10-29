import importlib
from unittest.mock import patch

import pytest

MODEL = "claude-haiku-4-5-20251001"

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
