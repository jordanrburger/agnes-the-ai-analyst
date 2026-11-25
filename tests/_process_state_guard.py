import os
import sys

import pytest

_PYTEST_OWNED_ENV = frozenset({"PYTEST_CURRENT_TEST"})
_IMPORT_TIME_LIBRARY_ENV = frozenset(
    {
        "KMP_DUPLICATE_LIB_OK",
        "KMP_INIT_AT_FORK",
        "LD_LIBRARY_PATH",
        "QT_QPA_FONTDIR",
        "QT_QPA_PLATFORM_PLUGIN_PATH",
        "TORCHINDUCTOR_CACHE_DIR",
    }
)
_HEAVY_LIBRARY_ROOTS = frozenset({"torch", "cv2", "rapidocr", "docling"})


def _heavy_library_imports() -> frozenset[str]:
    return frozenset(root for root in _HEAVY_LIBRARY_ROOTS if root in sys.modules)


def _fail_on_leak(env_before: dict[str, str], cwd_before: str, scope: str, heavy_before: frozenset[str]) -> None:
    tolerated = _PYTEST_OWNED_ENV
    if _heavy_library_imports() != heavy_before:
        tolerated = tolerated | _IMPORT_TIME_LIBRARY_ENV
    env_after = dict(os.environ)
    changed = sorted(k for k in (set(env_before) | set(env_after)) - tolerated if env_before.get(k) != env_after.get(k))
    try:
        cwd_after: str | None = os.getcwd()
    except FileNotFoundError:
        cwd_after = None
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
    heavy_before = _heavy_library_imports()
    yield
    _fail_on_leak(env_before, cwd_before, "test module", heavy_before)


@pytest.fixture(autouse=True)
def _guard_process_env_and_cwd():
    env_before = dict(os.environ)
    cwd_before = os.getcwd()
    heavy_before = _heavy_library_imports()
    yield
    _fail_on_leak(env_before, cwd_before, "test", heavy_before)
