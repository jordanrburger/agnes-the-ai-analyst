from app.services import usage_stats
from src.llm_pricing import known_model

_TOKENS = {"input": 1_000_000, "output": 1_000_000, "cache_read": 0, "cache_creation": 0}


def _row(model):
    return {"model": model, **_TOKENS, "sessions": 1, "turns": None, "grain": "session"}


def test_known_model():
    assert known_model("claude-sonnet-5")
    assert known_model("claude-sonnet-5-20260101")
    assert not known_model("gpt-5.5")
    assert not known_model(None)


def test_codex_model_cost_is_unknown_not_a_guess():
    out = usage_stats._assemble(
        [_row("claude-sonnet-5"), _row("gpt-5.5")],
        {"input": 2_000_000, "output": 2_000_000, "cache_read": 0, "cache_creation": 0},
        sessions=2,
        source="summaries",
    )
    by = {r["model"]: r for r in out["by_model"]}
    assert by["gpt-5.5"]["cost_usd"] is None
    assert by["gpt-5.5"]["cost_label"] == "unknown (no price table)"
    assert by["claude-sonnet-5"]["cost_usd"] == usage_stats.price("claude-sonnet-5", _TOKENS)
    assert out["cost_usd"] == by["claude-sonnet-5"]["cost_usd"]
    assert out["cost_complete"] is False


def test_unrecognised_claude_alias_keeps_the_conservative_guess():
    assert usage_stats.price_or_none("claude-future-9", _TOKENS) == usage_stats.price("claude-future-9", _TOKENS)
    assert usage_stats.price_or_none(None, _TOKENS) is not None


def test_a_session_without_a_model_is_priced_the_same_in_both_tables():
    assert usage_stats.has_price_table("(unknown)") is usage_stats.has_price_table(None) is True


def test_the_kpi_cost_is_unknown_when_any_usage_could_not_be_priced(monkeypatch):
    monkeypatch.setattr(usage_stats, "token_totals", lambda *a, **k: {"cost_usd": 1.5, "cost_complete": False})
    assert usage_stats.cost_usd_for_user("u1", 30) is None
    monkeypatch.setattr(usage_stats, "token_totals", lambda *a, **k: {"cost_usd": 1.5, "cost_complete": True})
    assert usage_stats.cost_usd_for_user("u1", 30) == 1.5
