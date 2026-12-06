"""What counts as an account, and who "everyone" reaches (issue #2256).

The three kinds of row in ``users`` answer three different questions, and
mixing them up is what made the Access page print a number that included
its own plumbing. These tests pin the predicate every other surface reads.
"""

from __future__ import annotations

import pytest

from app.auth.scheduler_token import SCHEDULER_USER_EMAIL
from app.auth.system_users import (
    BRAIN_USER_EMAIL,
    MEMORY_CHECK_RUNNER_USER_EMAIL,
    MEMORY_CURATOR_USER_EMAIL,
    SEMANTIC_DRAFTER_USER_EMAIL,
)
from src.service_accounts import (
    HUMAN_KIND,
    SERVICE_ACCOUNT_KIND,
    SYSTEM_IDENTITY_EMAILS,
    SYSTEM_IDENTITY_KIND,
    is_person,
    is_service_account,
    is_system_identity,
)


def test_a_plain_account_is_a_person():
    assert is_person({"email": "a@example.com", "kind": HUMAN_KIND})


def test_a_row_with_no_kind_column_is_a_person():
    """The DuckDB backend has no ``kind`` column at all, so the key is
    simply absent — and a service account cannot exist there anyway."""
    assert is_person({"email": "a@example.com"})


def test_a_service_account_is_not_a_person():
    row = {"email": "ci-bot@service.local", "kind": SERVICE_ACCOUNT_KIND}
    assert is_service_account(row)
    assert not is_person(row)


def test_a_system_identity_is_not_a_person():
    row = {"email": "memory-curator@system.local", "kind": SYSTEM_IDENTITY_KIND}
    assert is_system_identity(row)
    assert not is_person(row)


def test_a_system_identity_is_recognised_by_address_before_the_backfill():
    """0098 stamps ``kind``, but the row exists on every instance long
    before that migration runs — and on DuckDB there is no column to stamp.
    The address has to be enough on its own."""
    for email in SYSTEM_IDENTITY_EMAILS:
        row = {"email": email.upper(), "kind": HUMAN_KIND}
        assert is_system_identity(row), email
        assert not is_person(row), email


def test_a_system_identity_is_not_a_service_account():
    """They are deliberately different kinds: 'service' refuses an
    interactive token and refuses Admin membership, and two of these three
    need one or the other."""
    row = {"email": "scheduler@system.local", "kind": SYSTEM_IDENTITY_KIND}
    assert not is_service_account(row)


def test_none_is_nobody():
    assert not is_person(None)
    assert not is_service_account(None)
    assert not is_system_identity(None)


@pytest.mark.parametrize(
    "email",
    [
        SCHEDULER_USER_EMAIL,
        SEMANTIC_DRAFTER_USER_EMAIL,
        MEMORY_CURATOR_USER_EMAIL,
        MEMORY_CHECK_RUNNER_USER_EMAIL,
        BRAIN_USER_EMAIL,
    ],
)
def test_every_seeded_identity_is_recognised_by_its_address(email):
    row = {"email": email, "kind": HUMAN_KIND}
    assert is_system_identity(row)
    assert not is_person(row)


def test_the_migration_inlines_the_same_addresses():
    """0098 inlines the constants rather than importing them — a migration
    describes the schema it shipped against. Its list stays a subset of the
    current one; an identity seeded later is marked at creation, not backfilled."""
    import importlib.util
    import pathlib

    path = pathlib.Path("migrations/versions/0098_everyone_becomes_a_scope.py")
    spec = importlib.util.spec_from_file_location("_m0098", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert set(mod.SYSTEM_IDENTITY_EMAILS) <= set(SYSTEM_IDENTITY_EMAILS)
    assert set(SYSTEM_IDENTITY_EMAILS) - set(mod.SYSTEM_IDENTITY_EMAILS) == {
        "memory-check-runner@system.local",
        "agnes@system.local",
        "brain@system.local",
        "brain-score-runner@system.local",
    }
    assert mod.SYSTEM_IDENTITY_KIND == SYSTEM_IDENTITY_KIND
    assert mod.HUMAN_KIND == HUMAN_KIND


def test_the_brain_identity_is_a_system_identity():
    row = {"email": "brain@system.local", "kind": HUMAN_KIND}
    assert "brain@system.local" in SYSTEM_IDENTITY_EMAILS
    assert is_system_identity(row)
    assert not is_person(row)
