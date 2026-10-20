from __future__ import annotations

from pathlib import Path

from scripts.ci.draft_lane import narrow, parse
from scripts.dev.impacted_tests import smoke_tests

REPO_ROOT = Path(__file__).resolve().parents[1]

SAMPLE_BLOCK = (
    "scope=sample\ntests=tests/test_cli.py\nmain_groups=[1,2,3]\npg_groups=[1,2,3,4]\nweb=false\n# reason: sampled\n"
)


def test_a_draft_runs_the_smoke_set_on_the_smallest_shards():
    values, _ = parse(SAMPLE_BLOCK)
    narrowed = narrow(REPO_ROOT, values, 10, 18)
    assert narrowed["tests"].split() == smoke_tests(REPO_ROOT)
    assert narrowed["light"] == "true"
    assert narrowed["main_groups"] == "[1]"
    assert narrowed["pg_groups"] == "[1]"


def test_a_full_or_markdown_scope_is_left_alone_on_a_draft():
    for scope in ("full", "docs"):
        values, _ = parse(f"scope={scope}\ntests=\nmain_groups=[]\npg_groups=[]\nweb=false\n")
        assert narrow(REPO_ROOT, values, 10, 18) == values
