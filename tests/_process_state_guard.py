"""Fail a test that leaves ``os.environ`` or the working directory changed.

The next test on the same xdist worker inherits whatever a test left, and
which test that is depends on how files are packed onto shards, so a leak
surfaces as a failure somewhere else, at random. Loaded as a plugin from the
root ``conftest.py`` so this is the first function-scoped autouse fixture:
it is set up after every module- and session-scoped fixture, which may set
the environment for their whole scope, and torn down after every other
function-scoped fixture, so ``monkeypatch`` has already undone its own
changes. The state is restored before failing, so one leak is reported once.
It reports names only, never values: the environment holds tokens.
"""

import os

import pytest

_PYTEST_OWNED_ENV = frozenset({"PYTEST_CURRENT_TEST"})


@pytest.fixture(autouse=True)
def _guard_process_env_and_cwd():
    env_before = dict(os.environ)
    cwd_before = os.getcwd()
    yield
    env_after = dict(os.environ)
    changed = sorted(
        k for k in (set(env_before) | set(env_after)) - _PYTEST_OWNED_ENV if env_before.get(k) != env_after.get(k)
    )
    cwd_after = os.getcwd()
    for name in changed:
        if name in env_before:
            os.environ[name] = env_before[name]
        else:
            os.environ.pop(name, None)
    if cwd_after != cwd_before:
        os.chdir(cwd_before)
    problems = []
    if changed:
        problems.append("environment variables " + ", ".join(changed))
    if cwd_after != cwd_before:
        problems.append("the working directory")
    if problems:
        pytest.fail(
            "This test left "
            + " and ".join(problems)
            + " changed for the next test on this worker. Use monkeypatch.setenv/delenv and "
            "monkeypatch.chdir, which undo themselves at teardown.",
            pytrace=False,
        )
