from __future__ import annotations

import pytest

from scripts.dev.pre_pr_guards import decide, match


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --draft --title x",
        "gh pr ready 12",
        "cd /repo && gh pr create --fill",
        "GH_TOKEN=x gh pr ready",
        "git push && gh pr create",
        "gh -R org/repo pr create",
        "ls\ngh pr ready",
    ],
)
def test_pr_create_and_ready_are_matched(command):
    assert match(command)[0]


@pytest.mark.parametrize(
    "command",
    [
        "gh pr view 12",
        "gh pr merge 3 --auto",
        "gh pr checks 4",
        "echo gh pr create",
        'git commit -m "x; gh pr create"',
        "git push",
    ],
)
def test_other_commands_are_not_matched(command):
    assert not match(command)[0]


def test_the_skip_variable_in_the_command_is_reported():
    assert match("AGNES_SKIP_PRE_PR_GUARDS=1 gh pr create") == (True, True)


def test_a_skip_is_allowed_through_with_a_warning(tmp_path):
    code, message = decide({"tool_input": {"command": "gh pr ready"}}, tmp_path, {"AGNES_SKIP_PRE_PR_GUARDS": "1"})
    assert code == 0
    assert "AGNES_SKIP_PRE_PR_GUARDS" in message


def test_an_unrelated_command_is_never_blocked(tmp_path):
    assert decide({"tool_input": {"command": "gh pr view 1"}}, tmp_path, {}) == (0, "")
