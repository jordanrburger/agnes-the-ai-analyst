from __future__ import annotations

import logging
import os
import sys

logger = logging.getLogger("agnes.db_migrate")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    os.environ.pop("AGNES_PG_AUTO_MIGRATE", None)
    os.environ.pop("AGNES_SKIP_PG_REVISION_CHECK", None)

    from src.db_pg import ensure_pg_at_head

    try:
        ensure_pg_at_head()
    except Exception as exc:  # noqa: BLE001
        logger.error("Postgres schema migration failed: %s", exc)
        return 1
    logger.info("Postgres schema is up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
