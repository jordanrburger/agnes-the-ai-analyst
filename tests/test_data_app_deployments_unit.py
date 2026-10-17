from __future__ import annotations

from src.data_apps import deployments


def test_log_tail_is_capped_to_the_end_of_the_log():
    text = "head\n" + "x" * (deployments.LOG_TAIL_MAX_BYTES + 10) + "\ntail"
    capped = deployments.cap_log_tail(text)
    assert len(capped.encode()) <= deployments.LOG_TAIL_MAX_BYTES
    assert capped.endswith("tail")
    assert deployments.cap_log_tail(None) == ""
    assert deployments.cap_log_tail("short") == "short"


def test_error_is_capped():
    assert len(deployments.cap_error("e" * 5000)) == deployments.ERROR_MAX_CHARS


def test_deploy_check_summary_is_capped_and_marks_truncation():
    findings = [{"rule_id": f"r{i % 3}", "path": "a", "line": i, "message": "m" * 400} for i in range(100)]
    summary = deployments.summarize_deploy_check({"status": "fail", "findings": findings})
    assert summary["finding_count"] == 100
    assert summary["rule_ids"] == ["r0", "r1", "r2"]
    assert len(summary["findings"]) <= deployments.DEPLOY_CHECK_MAX_FINDINGS
    assert summary["truncated"] is True


def test_no_report_summarizes_to_none():
    assert deployments.summarize_deploy_check(None) is None


def test_failure_text_prefers_a_structured_error_code():
    boom = Exception("x")
    boom.detail = {"error": "deploy_check_failed", "deploy_check": {}}

    assert deployments.failure_text(boom) == "deploy_check_failed"
    assert deployments.failure_text(ValueError("plain")) == "plain"


def test_keep_limit_defaults_and_rejects_nonsense(monkeypatch):
    monkeypatch.setattr(deployments, "get_value", lambda *a, default=None: 7)
    assert deployments.keep_limit() == 7
    monkeypatch.setattr(deployments, "get_value", lambda *a, default=None: 0)
    assert deployments.keep_limit() == deployments.DEFAULT_KEEP
    monkeypatch.setattr(deployments, "get_value", lambda *a, default=None: "x")
    assert deployments.keep_limit() == deployments.DEFAULT_KEEP
