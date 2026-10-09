"""Every image that serves the app must BUILD the SPA bundle, not inherit one.

`app/web/static/spa/` is gitignored and dockerignored, so no build context can
ever carry a bundle in: an image without its own `web` stage serves the
missing-build notice for every React route. That is invisible while the pilot
route is still server-rendered and becomes a blank page the moment one flips —
which is precisely the kind of failure nobody notices until it is in front of a
user. Both images are asserted here rather than only the production one,
because the E2E image is the one the gates run against.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT_IGNORE = Path(".dockerignore")
E2E_IGNORE = Path("tests/e2e/Dockerfile.e2e.dockerignore")

# BuildKit uses `<Dockerfile-name>.dockerignore` INSTEAD of the root list, so
# the E2E file is a hand-maintained copy and drifts silently. Each deliberate
# difference is listed with its reason; anything else is drift and fails.
_E2E_MAY_OMIT = {
    "tests/": "the E2E image installs its own harness from tests/e2e/ — the whole reason this file exists",
    "docs/ZS_PADAK_*": "a redundant narrowing of the `docs/` line above it, which already excludes the tree",
}
_E2E_MAY_ADD = {
    ".dockerignore": "the root list is not itself part of the E2E build context",
}


def _rules(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


@pytest.mark.parametrize("dockerfile", ["Dockerfile", "tests/e2e/Dockerfile.e2e"])
def test_image_builds_and_copies_the_spa_bundle(dockerfile: str) -> None:
    body = Path(dockerfile).read_text(encoding="utf-8")
    assert re.search(r"^FROM node:22-alpine(@sha256:[0-9a-f]{64})? AS web$", body, re.MULTILINE), (
        f"{dockerfile} has no `web` stage. The SPA bundle cannot arrive any other way — "
        "app/web/static/spa/ is excluded from every build context."
    )
    assert "RUN pnpm build" in body, f"{dockerfile} declares a `web` stage but never builds the bundle"
    assert "COPY --from=web /src/app/web/static/spa /app/app/web/static/spa" in body, (
        f"{dockerfile} builds the bundle but never copies it into the serving stage"
    )


def test_the_two_dockerignore_lists_have_not_drifted() -> None:
    root = _rules(ROOT_IGNORE)
    e2e = _rules(E2E_IGNORE)

    unexplained_omissions = [rule for rule in root if rule not in e2e and rule not in _E2E_MAY_OMIT]
    assert not unexplained_omissions, (
        f"{E2E_IGNORE} is missing {unexplained_omissions} from {ROOT_IGNORE}. Copy them over, or — if the "
        "omission is deliberate — add each one to _E2E_MAY_OMIT with the reason."
    )

    unexplained_additions = [rule for rule in e2e if rule not in root and rule not in _E2E_MAY_ADD]
    assert not unexplained_additions, (
        f"{E2E_IGNORE} excludes {unexplained_additions}, which {ROOT_IGNORE} does not. Add them to the root "
        "list too, or add each one to _E2E_MAY_ADD with the reason."
    )


@pytest.mark.parametrize("ignore_file", [ROOT_IGNORE, E2E_IGNORE])
def test_neither_context_can_smuggle_in_a_local_bundle(ignore_file: Path) -> None:
    """A developer's local `pnpm build` output must never reach an image —
    otherwise what ships is whatever happened to be on that laptop's disk."""
    assert "app/web/static/spa/" in _rules(ignore_file), (
        f"{ignore_file} no longer excludes the SPA build output, so a stale local bundle can be COPYed in"
    )
