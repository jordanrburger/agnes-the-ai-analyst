"""The cached ``facets`` processor follows ``session_analysis`` config (#2855).

``FacetsProcessor`` captures the model and the per-run cap when it is built and
the registry caches it, so a config save used to leave scheduled analyst runs on
the old model and cap until the API restarted. ``get_processor`` now rebuilds it
when the config it was built from changed.
"""

from __future__ import annotations

import pytest

from services import session_processors as sp


class _Proc:
    def __init__(self, tag):
        self.tag = tag


@pytest.fixture
def cfg(monkeypatch):
    state = {"cfg": {"model": "m1", "corpora": ("analyst",), "max_conversations_per_run": 5}, "built": 0, "ai": None}

    def build():
        if state["cfg"] is None:
            raise RuntimeError("session_analysis is disabled")
        state["built"] += 1
        return _Proc(f"{state['cfg']['model']}/{state['cfg']['max_conversations_per_run']}")

    def fingerprint():
        c = state["cfg"]
        if c is None or "analyst" not in c["corpora"]:
            return None
        return (c["model"], c["max_conversations_per_run"], state["ai"])

    monkeypatch.setattr(sp, "build_facets_processor", build)
    monkeypatch.setitem(sp._CONFIG_DEPENDENT_BUILDERS, "facets", build)
    monkeypatch.setattr(sp, "facets_config_fingerprint", fingerprint)
    monkeypatch.setattr(sp, "build_verification_processor", lambda: (_ for _ in ()).throw(RuntimeError("no llm")))
    sp._build_registry.cache_clear()
    sp._built_for.clear()
    yield state
    sp._build_registry.cache_clear()
    sp._built_for.clear()


def test_unchanged_config_reuses_the_processor(cfg):
    first = sp.get_processor("facets")
    again = sp.get_processor("facets")
    assert first is again and cfg["built"] == 1  # the registry's own build is not repeated on first lookup


def test_changed_model_or_cap_rebuilds(cfg):
    first = sp.get_processor("facets")
    cfg["cfg"] = {**cfg["cfg"], "model": "m2"}
    second = sp.get_processor("facets")
    assert second is not first and second.tag == "m2/5"
    cfg["cfg"] = {**cfg["cfg"], "max_conversations_per_run": 9}
    assert sp.get_processor("facets").tag == "m2/9"


def test_changed_ai_block_rebuilds(cfg):
    first = sp.get_processor("facets")
    cfg["ai"] = "other-provider"
    assert sp.get_processor("facets") is not first


def test_turning_the_feature_off_drops_the_processor(cfg):
    assert sp.get_processor("facets") is not None
    cfg["cfg"] = None
    assert sp.get_processor("facets") is None
    assert "facets" not in sp.list_processor_names()


def test_turning_it_back_on_builds_again(cfg):
    cfg["cfg"] = None
    sp._build_registry.cache_clear()
    assert sp.get_processor("facets") is None
    cfg["cfg"] = {"model": "m3", "corpora": ("analyst",), "max_conversations_per_run": 1}
    assert sp.get_processor("facets").tag == "m3/1"


def test_other_processors_are_untouched(cfg):
    usage = sp.get_processor("usage")
    first = sp.get_processor("facets")
    cfg["cfg"] = {**cfg["cfg"], "model": "m2"}
    assert sp.get_processor("facets") is not first
    assert sp.get_processor("facets").tag == "m2/5"
    assert sp.get_processor("usage") is usage
