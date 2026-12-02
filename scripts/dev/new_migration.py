"""Create the next Alembic revision: ``python3 scripts/dev/new_migration.py <slug>``.

The id is ``YYMMDD_<slug>`` and never changes. ``down_revision`` is every head
of the tree you are on, so the revision runs after everything you can see and
two branches never edit one shared file.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VERSIONS = REPO_ROOT / "migrations" / "versions"
SHIPPED = REPO_ROOT / "migrations" / "shipped"
MAX_ID_LENGTH = 32
SLUG = re.compile(r"[a-z][a-z0-9_]*")

TEMPLATE = '''"""{slug}

Revision ID: {revision}
Revises: {revises}
Create Date: {created}
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "{revision}"
down_revision: str | Sequence[str] | None = {down_revision}
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
'''


def current_heads() -> list[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    return sorted(ScriptDirectory.from_config(cfg).get_heads())


def render(slug: str, today: date, heads: list[str]) -> tuple[str, str]:
    revision = f"{today:%y%m%d}_{slug}"
    if len(revision) > MAX_ID_LENGTH:
        raise ValueError(f"{revision!r} is {len(revision)} characters; alembic_version holds {MAX_ID_LENGTH}")
    if not SLUG.fullmatch(slug):
        raise ValueError("slug must be lower snake_case")
    down = f'"{heads[0]}"' if len(heads) == 1 else "(" + ", ".join(f'"{h}"' for h in heads) + ")"
    text = TEMPLATE.format(
        slug=slug,
        revision=revision,
        revises=", ".join(heads),
        created=today.isoformat(),
        down_revision=down,
    )
    return revision, text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("slug")
    args = parser.parse_args(argv)
    try:
        revision, text = render(args.slug, datetime.now(UTC).date(), current_heads())
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    path = VERSIONS / f"{revision}.py"
    if path.exists() or (SHIPPED / revision).exists():
        print(f"error: {revision} already exists", file=sys.stderr)
        return 2
    path.write_text(text, encoding="utf-8")
    (SHIPPED / revision).touch()
    print(path.relative_to(REPO_ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
