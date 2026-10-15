import os

import pytest

_PYTEST_OWNED_ENV = frozenset({"PYTEST_CURRENT_TEST"})


def _fail_on_leak(env_before: dict[str, str], cwd_before: str, scope: str) -> None:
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
            f"This {scope} left "
            + " and ".join(problems)
            + " changed for the tests that run after it on this worker. Use monkeypatch.setenv/delenv and "
            "monkeypatch.chdir (pytest.MonkeyPatch() with undo() in a broader-scoped fixture), which undo "
            "themselves.",
            pytrace=False,
        )


@pytest.fixture(autouse=True, scope="module")
def _guard_module_env_and_cwd():
    env_before = dict(os.environ)
    cwd_before = os.getcwd()
    yield
    _fail_on_leak(env_before, cwd_before, "test module")


@pytest.fixture(autouse=True)
def _guard_process_env_and_cwd():
    env_before = dict(os.environ)
    cwd_before = os.getcwd()
    yield
    _fail_on_leak(env_before, cwd_before, "test")
