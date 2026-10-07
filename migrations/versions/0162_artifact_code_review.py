"""artifacts — a security review per version before viewer-mode data flows.

In ``viewer`` data mode every query runs as the reader and the rows are handed
to the author's own JavaScript. The document is sandboxed and cannot connect
anywhere but its own host, so what is left is navigation (``location``,
``window.open``, a clicked link, a script-inserted meta refresh). Viewer data
is therefore served only for a version whose code passed a review: a
deterministic scan plus an LLM verdict (``src/artifacts/code_review.py``,
worker kind ``artifacts-code-review``), or an admin's explicit override.

Nine nullable columns on ``artifact_versions``:

- ``code_review_state`` — ``pending`` | ``approved`` | ``flagged`` |
  ``needs_admin`` | ``error``; NULL while no review was ever requested (the
  version was never the subject of viewer data). Anything but ``approved``
  holds the data. ``needs_admin`` is "the automatic check could not decide"
  (the model answered ``unknown``, no model is configured, the review is
  switched off, or an admin revoked an approval) — only an admin releases it.
- ``code_review_findings`` — JSON array of ``{severity, where, trace, why,
  source}``.
- ``code_review_reviewer`` — the model id, ``scan`` (decided by the
  deterministic pass alone), or ``admin:<user_id>`` for an override.
- ``code_review_note`` — a human line: the admin's reason, or why the check
  could not run.
- ``code_review_binding`` — sha256 over exactly what was reviewed (the HTML's
  sha256, the version's query-manifest hash, its design-system ref) and the
  review policy version. An approval is honoured only while the version
  still hashes to it, so a policy change re-reviews every version lazily.
- ``code_review_policy`` — the review policy version, for display.
- ``code_review_run`` — the fence token of the request in flight; a result is
  written only while it still matches, and an override clears it.
- ``code_review_requested_at`` / ``code_review_reviewed_at``.

The same revision seeds the system group ``Artifact live-data authors``
(``src/artifacts/viewer_authors.py``): viewer mode is limited to authors an
Admin put in it (Admins always qualify), and data is served for a version
only while its publisher still is. A system group because it is looked up by
name — renaming or deleting it would silently switch the rule off. Members
are added in ``/admin/access`` like any group; nobody is a member by default.

A new revision rather than an edit of ``0148``: instances running the
unreleased feature already stamped ``0156``, and an amended earlier revision
would never run there.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0162_artifact_code_review
Revises: 0161_artifact_comments_unified
Create Date: 2026-09-24
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0162_artifact_code_review"
down_revision: str | None = "0161_artifact_comments_unified"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_versions"
_CHECK = "ck_artifact_versions_code_review_state"
_COLUMNS = (
    ("code_review_state", sa.String()),
    ("code_review_findings", JSONB()),
    ("code_review_reviewer", sa.String()),
    ("code_review_note", sa.Text()),
    ("code_review_binding", sa.String()),
    ("code_review_policy", sa.String()),
    ("code_review_run", sa.String()),
    ("code_review_requested_at", sa.DateTime(timezone=True)),
    ("code_review_reviewed_at", sa.DateTime(timezone=True)),
)


_GROUP = "Artifact live-data authors"
_GROUP_DESCRIPTION = (
    "System: may publish artifacts whose live data runs as each reader (viewer mode). Admins always may."
)


def _seed_group(bind) -> None:
    if "user_groups" not in set(sa.inspect(bind).get_table_names()):
        return
    exists = bind.execute(sa.text("SELECT 1 FROM user_groups WHERE name = :n"), {"n": _GROUP}).first()
    if exists:
        return
    bind.execute(
        sa.text(
            "INSERT INTO user_groups (id, name, description, is_system, created_at, created_by) "
            "VALUES (:id, :n, :d, TRUE, now(), 'system:seed')"
        ),
        {"id": uuid4().hex, "n": _GROUP, "d": _GROUP_DESCRIPTION},
    )


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    _seed_group(bind)
    if _TABLE not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns(_TABLE)}
    for name, type_ in _COLUMNS:
        if name not in existing:
            op.add_column(_TABLE, sa.Column(name, type_, nullable=True))
    checks = {c.get("name") for c in insp.get_check_constraints(_TABLE)}
    if _CHECK not in checks:
        op.create_check_constraint(
            _CHECK,
            _TABLE,
            "code_review_state IS NULL OR code_review_state IN ('pending', 'approved', 'flagged', 'needs_admin', 'error')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "user_groups" in set(insp.get_table_names()):
        # Only an UNUSED seeded group is removed. Once an admin has put anyone
        # in it (or granted it anything), ``user_group_members`` /
        # ``resource_grants`` reference it without ``ON DELETE CASCADE`` and a
        # plain DELETE failed the whole rollback (23503). Keeping it is the
        # data-preserving choice: a re-upgrade finds it by name and reuses it,
        # members and all. The savepoint keeps a refused DELETE from aborting
        # the surrounding migration transaction.
        try:
            with bind.begin_nested():
                bind.execute(
                    sa.text("DELETE FROM user_groups WHERE name = :n AND created_by = 'system:seed'"), {"n": _GROUP}
                )
        except sa.exc.IntegrityError:
            pass
    if _TABLE not in set(insp.get_table_names()):
        return
    checks = {c.get("name") for c in insp.get_check_constraints(_TABLE)}
    if _CHECK in checks:
        op.drop_constraint(_CHECK, _TABLE, type_="check")
    existing = {c["name"] for c in insp.get_columns(_TABLE)}
    for name, _type in reversed(_COLUMNS):
        if name in existing:
            op.drop_column(_TABLE, name)
