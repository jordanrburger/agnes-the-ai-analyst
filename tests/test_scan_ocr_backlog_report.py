from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from scripts.scan_ocr_backlog_report import (
    BACKLOG_CAP,
    Assumptions,
    build_report,
    entry_from_backlog,
    main,
    pages_for,
    redact_report,
    render,
    summarize,
)

NOW = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)


def _entry(cid, name, stable_id, days_ago, size, filename, kind="crawl"):
    seen = (NOW - timedelta(days=days_ago)).isoformat() if days_ago is not None else None
    entry = entry_from_backlog(
        cid,
        name,
        stable_id,
        {"first_seen_at": seen, "path": f"/Shared Documents/{filename}", "item": {"name": filename, "size": size}},
        kind=kind,
    )
    assert entry is not None
    return entry


def _entries():
    return [
        _entry("c1", "Finance", "a", 2, 300_000, "lease.pdf"),
        _entry("c1", "Finance", "b", 10, 12_000_000, "tax-return.pdf"),
        _entry("c1", "Finance", "c", 45, None, "scan.PDF"),
        _entry("c2", "Legal", "d", 1, 800_000, "contract.pdf"),
        _entry("c2", "Legal", "e", None, 50_000, "note.tif"),
    ]


def test_summary_splits_the_backlog_from_the_run_rate():
    summary = summarize(_entries(), now=NOW)

    assert summary["totals"]["backlog_documents"] == 5
    assert summary["totals"]["new_last_30d"] == 3
    assert summary["totals"]["new_last_7d"] == 2
    assert summary["totals"]["first_seen_unknown"] == 1
    finance = summary["connections"][0]
    assert finance["connection_name"] == "Finance"
    assert finance["by_extension"] == {"pdf": 3}
    assert finance["size_buckets"] == {"<1 MB": 1, "5-20 MB": 1, "unknown": 1}
    assert sum(summary["new_per_day"].values()) == 3


def test_the_backlog_cap_is_per_crawl_state_kind():
    sharded = [
        _entry("c1", "Finance", f"a{i}", None, None, "scan.pdf", kind="crawl:shard-a") for i in range(BACKLOG_CAP)
    ] + [_entry("c1", "Finance", f"b{i}", None, None, "scan.pdf", kind="crawl:shard-b") for i in range(BACKLOG_CAP - 1)]
    summary = summarize(sharded, now=NOW)

    assert summary["connections"][0]["backlog_documents"] == 2 * BACKLOG_CAP - 1
    assert summary["connections"][0]["backlog_capped"] is True
    assert summarize(sharded[BACKLOG_CAP:], now=NOW)["connections"][0]["backlog_capped"] is False


def test_pages_come_from_size_when_known_and_the_default_otherwise():
    a = Assumptions(pages_per_doc=10, bytes_per_page=100_000)

    assert pages_for(None, a) == 10
    assert pages_for(250_000, a) == 3
    assert pages_for(1, a) == 1


def test_estimate_prices_floor_and_ceiling_from_the_pricing_table():
    entries = _entries()
    a = Assumptions(max_pages=50, preview_pages=5)
    report = build_report(
        source="test",
        summary=summarize(entries, now=NOW),
        entries=entries,
        assumptions=a,
        models={"haiku-class": "claude-haiku-5-5"},
        now=NOW,
    )

    pages = report["estimate"]["pages"]["backlog"]
    assert pages["pages_full"] == 3 + 50 + 10 + 8 + 1
    assert pages["pages_preview"] == 3 + 5 + 5 + 5 + 1
    haiku = report["estimate"]["models"][0]
    assert haiku["priced_as"] == "claude-haiku-5-5"
    assert haiku["usd_per_page"] == round((2_600 * 0.10 + 1_000 * 0.50) / 1e6, 5)
    assert haiku["backlog"]["full_ceiling_usd"] == round(72 * haiku["usd_per_page"], 2)
    assert haiku["backlog"]["triage_floor_usd"] < haiku["backlog"]["full_ceiling_usd"]
    assert pages["classify_calls"] == 3


def test_a_document_that_fits_in_the_preview_never_costs_more_on_the_floor_than_the_ceiling():
    entries = [_entry("c1", "Finance", "a", 1, 200_000, "short.pdf")]
    report = build_report(
        source="test",
        summary=summarize(entries, now=NOW),
        entries=entries,
        assumptions=Assumptions(),
        models={"haiku-class": "claude-haiku-5-5"},
        now=NOW,
    )

    haiku = report["estimate"]["models"][0]
    assert haiku["backlog"]["triage_floor_usd"] <= haiku["backlog"]["full_ceiling_usd"]


def test_redaction_hides_connection_names_and_the_rendering_still_reads():
    entries = _entries()
    report = build_report(
        source="test",
        summary=summarize(entries, now=NOW),
        entries=entries,
        assumptions=Assumptions(),
        models={"haiku-class": "claude-haiku-5-5"},
        now=NOW,
    )

    redacted = redact_report(report, salt=b"salt")
    text = render(redacted)
    assert "Finance" not in json.dumps(redacted)
    assert "Finance" not in text
    assert text
    assert "Finance" in render(report)


def _exit_code(argv):
    try:
        main(argv)
    except SystemExit as exc:
        return exc.code
    raise AssertionError("expected a SystemExit")


def test_without_a_source_it_refuses_instead_of_guessing(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert _exit_code([]) == 2
    assert "nothing to read" in capsys.readouterr().err


def test_secrets_on_argv_are_refused(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert _exit_code(["--dsn", "postgresql://agnes:hunter2@db.example.com/agnes"]) == 2
    assert "embeds a password" in capsys.readouterr().err
    assert _exit_code(["--dsn", "host=db.example.com user=agnes password=hunter2"]) == 2
    assert "embeds a password" in capsys.readouterr().err
    assert _exit_code(["--base-url", "https://agnes.example.com", "--token", "pat-literal"]) == 2
    assert "env:NAME only" in capsys.readouterr().err
    monkeypatch.setenv("AGNES_ADMIN_TOKEN", "pat")
    assert _exit_code(["--base-url", "http://agnes.example.com"]) == 2
    assert "https" in capsys.readouterr().err
