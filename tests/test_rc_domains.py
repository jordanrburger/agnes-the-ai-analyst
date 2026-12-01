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
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "domains.yaml"
    path.write_text(text)
    return path


def test_every_remote_test_file_has_a_domain_and_every_entry_matches_a_test():
    assert domains_mod.check(domains_mod.load_domains()) == []


def test_the_longest_prefix_wins_and_an_unmapped_test_falls_back_flagged(tmp_path: Path):
    domains = domains_mod.load_domains(_write(tmp_path, MINI_MAP))
    resolved = {
        test_id: (d.label, d.mapped)
        for test_id in (
            "tests/remote/codex/test_00_smoke.py::test_x",
            "codex/test_llm_tasks.py::test_count[a-b]",
            "/runner/work/repo/tests/remote/test_mix.py::test_agent_create_names[x]",
            "test_mix.py::test_other",
            "tests/remote/test_new.py::test_x",
        )
        for d in [domains_mod.domain_for(test_id, domains)]
    }
    assert resolved == {
        "tests/remote/codex/test_00_smoke.py::test_x": ("domain:agents", True),
        "codex/test_llm_tasks.py::test_count[a-b]": ("domain:brain", True),
        "/runner/work/repo/tests/remote/test_mix.py::test_agent_create_names[x]": ("domain:agents", True),
        "test_mix.py::test_other": ("domain:shared", True),
        "tests/remote/test_new.py::test_x": ("domain:shared", False),
    }


@pytest.mark.parametrize(
    "bad_entry",
    [
        '"tests/remote/test_mix.py": "domain:nope"',
        '"tests/remote/": "domain:shared"',
        '"tests/remote/ui": "domain:shared"',
    ],
)
def test_an_unknown_label_or_a_malformed_prefix_is_refused(tmp_path: Path, bad_entry: str):
    with pytest.raises(domains_mod.DomainError):
        domains_mod.load_domains(_write(tmp_path, MINI_MAP + f"  {bad_entry}\n"))
