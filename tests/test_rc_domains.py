from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

spec = importlib.util.spec_from_file_location("rc_domains_under_test", REPO_ROOT / "scripts/rc/domains.py")
assert spec and spec.loader
domains_mod = importlib.util.module_from_spec(spec)
sys.modules["rc_domains_under_test"] = domains_mod
spec.loader.exec_module(domains_mod)

MINI_MAP = """
version: 1
fallback: "domain:shared"
labels:
  "domain:shared": "default"
  "domain:agents": "agents"
  "domain:brain": "brain"
prefixes:
  "tests/remote/codex/": "domain:agents"
  "tests/remote/codex/test_llm_tasks.py": "domain:brain"
  "tests/remote/test_mix.py": "domain:shared"
  "tests/remote/test_mix.py::test_agent_": "domain:agents"
  "tests/remote/test_mix.py::test_[chat]": "domain:brain"
  "tests/remote/test_mix.py::test_head[/login?x=1]": "domain:agents"
  "tests/remote/ui/": "domain:shared"
  "tests/remote/ui/test_pages.py::test_[chat]": "domain:agents"
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "domains.yaml"
    path.write_text(text)
    return path


def test_unmapped_files_and_unreachable_entries_are_reported(tmp_path: Path):
    domains = domains_mod.load_domains(_write(tmp_path, MINI_MAP))
    problems = domains_mod.check(
        domains,
        [
            "codex/test_00_smoke.py::test_x",
            "test_mix.py::test_other",
            "test_mix.py::test_pages[chat]",
            "test_mix.py::test_head[/login?x=1]",
            "ui/test_pages.py::test_pages[chromium-768-chat]",
            "test_new.py::test_x",
        ],
    )
    assert {problem.rsplit(" ", 1)[-1] for problem in problems} == {
        "tests/remote/test_new.py",
        "tests/remote/codex/test_llm_tasks.py",
        "tests/remote/test_mix.py::test_agent_",
    }
    empty = domains_mod.check(domains, [])
    assert sorted(problem.rsplit(" ", 1)[-1] for problem in empty if problem.startswith("matches")) == sorted(
        domains.prefixes
    )
    assert len(empty) == 1 + len(domains.prefixes)


def test_the_longest_prefix_wins_and_an_unmapped_test_falls_back_flagged(tmp_path: Path):
    domains = domains_mod.load_domains(_write(tmp_path, MINI_MAP))
    resolved = {
        test_id: domains_mod.domain_for(test_id, domains)
        for test_id in (
            "tests/remote/codex/test_00_smoke.py::test_x",
            "codex/test_llm_tasks.py::test_count[a-b]",
            "/runner/work/tests/remote/checkout/tests/remote/test_mix.py::test_agent_create_names[chromium]",
            "test_mix.py::TestAgents::test_agent_run[x::y]",
            "test_mix.py::test_other[test_agent_]",
            "codex/tests/remote/test_mix.py::test_x",
            f"{domains_mod.REPO_ROOT.as_posix()}/tests/remote/codex/tests/remote/test_mix.py::test_x",
            f"{domains_mod.REPO_ROOT.as_posix()}/candidate/tests/remote/test_mix.py::test_agent_x",
            "tests/remote/tests.remote.test_mix",
            "tests/remote/test_mix.pytest.py::test_x",
            "tests/remote/codex/../test_mix.py::test_other",
            "tests/remote/../codex/test_00_smoke.py::test_x",
            "tests//remote/./codex/test_00_smoke.py::test_x",
            "/codex/test_00_smoke.py::test_x",
            "tests/remote/../../test_mix.py::test_x",
            ".//tests/remote/../../test_mix.py::test_x",
            ".//tests/remote/test_mix.py::test_other",
            "C:/tests/remote/test_mix.py::test_other",
            "tests/remote/test_new.py::test_x",
            "ui/../test_mix.py::test_pages[chat]",
            "tests/remote/test_mix.py::test_pages[batch-42-chat]",
            "tests/remote/test_mix.py::test_pages",
            "tests/remote/test_mix.py::test_agent_run[chat]",
            "ui/test_pages.py::test_no_failed_requests[chromium-768-chat]",
            "ui/test_pages.py::test_no_failed_requests[chat]",
            "ui/test_pages.py::test_no_failed_requests[chromium-768-chat_admin]",
            "ui/test_pages.py::test_no_failed_requests[chromium-768-team-chat]",
            "ui/test_pages.py::test_no_failed_requests[batch-42-chat]",
            "tests/remote/test_mix.py::test_head[/login?x=1]",
        )
    }
    assert resolved == {
        "tests/remote/codex/test_00_smoke.py::test_x": ("domain:agents", True),
        "codex/test_llm_tasks.py::test_count[a-b]": ("domain:brain", True),
        "/runner/work/tests/remote/checkout/tests/remote/test_mix.py::test_agent_create_names[chromium]": (
            "domain:agents",
            True,
        ),
        "test_mix.py::TestAgents::test_agent_run[x::y]": ("domain:agents", True),
        "test_mix.py::test_other[test_agent_]": ("domain:shared", True),
        "codex/tests/remote/test_mix.py::test_x": ("domain:agents", True),
        f"{domains_mod.REPO_ROOT.as_posix()}/tests/remote/codex/tests/remote/test_mix.py::test_x": (
            "domain:agents",
            True,
        ),
        f"{domains_mod.REPO_ROOT.as_posix()}/candidate/tests/remote/test_mix.py::test_agent_x": ("domain:agents", True),
        "tests/remote/tests.remote.test_mix": ("domain:shared", True),
        "tests/remote/test_mix.pytest.py::test_x": ("domain:shared", False),
        "tests/remote/codex/../test_mix.py::test_other": ("domain:shared", True),
        "tests/remote/../codex/test_00_smoke.py::test_x": ("domain:shared", False),
        "tests//remote/./codex/test_00_smoke.py::test_x": ("domain:agents", True),
        "/codex/test_00_smoke.py::test_x": ("domain:shared", False),
        "tests/remote/../../test_mix.py::test_x": ("domain:shared", False),
        ".//tests/remote/../../test_mix.py::test_x": ("domain:shared", False),
        ".//tests/remote/test_mix.py::test_other": ("domain:shared", True),
        "C:/tests/remote/test_mix.py::test_other": ("domain:shared", True),
        "tests/remote/test_new.py::test_x": ("domain:shared", False),
        "ui/../test_mix.py::test_pages[chat]": ("domain:brain", True),
        "tests/remote/test_mix.py::test_pages[batch-42-chat]": ("domain:shared", True),
        "tests/remote/test_mix.py::test_pages": ("domain:shared", True),
        "tests/remote/test_mix.py::test_agent_run[chat]": ("domain:brain", True),
        "ui/test_pages.py::test_no_failed_requests[chromium-768-chat]": ("domain:agents", True),
        "ui/test_pages.py::test_no_failed_requests[chat]": ("domain:agents", True),
        "ui/test_pages.py::test_no_failed_requests[chromium-768-chat_admin]": ("domain:shared", True),
        "ui/test_pages.py::test_no_failed_requests[chromium-768-team-chat]": ("domain:shared", True),
        "ui/test_pages.py::test_no_failed_requests[batch-42-chat]": ("domain:agents", True),
        "tests/remote/test_mix.py::test_head[/login?x=1]": ("domain:agents", True),
    }


@pytest.mark.parametrize(
    "bad_entry",
    [
        '"tests/remote/test_other.py": "domain:nope"',
        '"tests/remote/test_other.py": ["domain:shared"]',
        '"tests/remote/test_mix.py": "domain:agents"',
        '"tests/remote/": "domain:shared"',
        '"tests/remote/ui": "domain:shared"',
        '"tests/remote/../other/": "domain:shared"',
        '"tests/remote/test_mix.py::test_agent_::extra": "domain:shared"',
        '"tests/remote/test_mix.py::test_[chat": "domain:shared"',
        '"tests/remote/test_mix.py::test_[]": "domain:shared"',
        '"tests/remote/test_mix.py::test_[a b]": "domain:shared"',
        '"tests/remote/test_mix.py::test_[a]b]": "domain:shared"',
        '"tests/remote/test_mix.py::test_[a\\x07b]": "domain:shared"',
        '"tests/remote/test_mix.py::test_[a\\x9bb]": "domain:shared"',
        '"tests/remote/test_mix.py::test_[a\\u202eb]": "domain:shared"',
        '"tests/remote/test_mix.py::test_[caf\\u00e9]": "domain:shared"',
        '? [a, b]\n  : "domain:shared"',
    ],
)
def test_an_unknown_label_a_duplicate_or_a_malformed_prefix_is_refused(tmp_path: Path, bad_entry: str):
    with pytest.raises(domains_mod.DomainError):
        domains_mod.load_domains(_write(tmp_path, MINI_MAP + f"  {bad_entry}\n"))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("version: 1", "version: true"),
        ("version: 1", "version: 2026-02-30"),
        ("version: 1", "version: !!bool maybe"),
        ("version: 1", 'version: "\\UFFFFFFFF"'),
        ("version: 1", "version: 0x" + "f" * 4000),
        ('"domain:brain"', '"brain"'),
        ('"domain:brain"', '"domain:brain\\n"'),
    ],
)
def test_a_malformed_header_or_label_catalogue_is_refused(tmp_path: Path, old: str, new: str):
    with pytest.raises(domains_mod.DomainError):
        domains_mod.load_domains(_write(tmp_path, MINI_MAP.replace(old, new)))
