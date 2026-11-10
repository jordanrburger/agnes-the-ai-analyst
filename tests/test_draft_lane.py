from __future__ import annotations

from scripts.ci.draft_lane import narrow, parse

SAMPLE_BLOCK = (
    "scope=sample\ntests=tests/test_cli.py\nmain_groups=[1,2,3]\npg_groups=[1,2,3,4]\nweb=true\n# reason: sampled\n"
)


def test_a_draft_runs_no_test_shards_and_no_web_checks():
    for scope in ("sample", "impacted", "full"):
        values, _ = parse(SAMPLE_BLOCK.replace("scope=sample", f"scope={scope}"))
        narrowed = narrow(values)
        assert narrowed["scope"] == scope
        assert narrowed["tests"] == ""
        assert narrowed["main_groups"] == "[]"
        assert narrowed["pg_groups"] == "[]"
        assert narrowed["web"] == "false"
        assert narrowed["light"] == "true"


def test_a_markdown_scope_is_left_alone_on_a_draft():
    values, _ = parse("scope=docs\ntests=docs/a.md\nmain_groups=[]\npg_groups=[]\nweb=false\n")
    assert narrow(values) == values
