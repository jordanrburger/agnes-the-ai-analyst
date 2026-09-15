"""/admin/corporate-memory — Create Memory Item modal, duplicate handling.

Devin Review on the PR that taught ``POST /api/memory`` to return an
existing item's id on a near-duplicate match (``{"duplicate": true}``)
flagged that this modal's submit handler never checked for it: it patched
domain/audience metadata and pushed an approve/mandate governance action
onto whatever id the create call returned, which — for a duplicate — is an
unrelated EXISTING item, not the one just created. A near-duplicate
submission could silently reassign another item's domains/audience and
force it through approve or mandate.

Source-level, same reason as the sibling delivery-notice test in this
package: ``submitCreateMemoryItem`` is client-side JS with no browser
harness in this suite, so what's pinned is the JS source the client runs.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_TEMPLATE = Path(__file__).resolve().parents[1] / "app/web/templates/admin_corporate_memory.html"


@pytest.fixture(scope="module")
def page() -> str:
    return _TEMPLATE.read_text(encoding="utf-8")


def _submit_fn(page: str) -> str:
    start = page.index("function submitCreateMemoryItem")
    # Next top-level function in the file closes this one off.
    end = page.index("\n      function openCreateMemoryDomainModal", start)
    return page[start:end]


def test_duplicate_response_is_checked(page):
    fn = _submit_fn(page)
    assert "created.duplicate" in fn


def test_duplicate_branch_returns_before_patch_and_approve(page):
    fn = _submit_fn(page)
    dup_idx = fn.index("if (created.duplicate)")
    # "Step 2" also appears inside Step 1's own comment ("even if Step 2
    # ... is a no-op") — anchor on the section-header spelling instead.
    patch_idx = fn.index("// Step 2 —")
    approve_idx = fn.index("// Step 3 —")
    assert dup_idx < patch_idx < approve_idx

    dup_block = fn[dup_idx:patch_idx]
    # The duplicate branch itself must stop the function — a `return`
    # inside it, before Step 2/3 ever run.
    assert "return" in dup_block
    # And it must not itself perform the PATCH/batch-approve calls it is
    # meant to skip.
    assert "/api/memory/admin/" not in dup_block


def test_duplicate_branch_does_not_silently_swallow_the_match(page):
    """An admin who submitted a near-duplicate should be told nothing was
    created, not see the modal quietly close as if it succeeded normally."""
    fn = _submit_fn(page)
    dup_block = fn[fn.index("if (created.duplicate)") : fn.index("// Step 2 —")]
    assert "showToast(" in dup_block
