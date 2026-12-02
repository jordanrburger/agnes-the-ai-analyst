from __future__ import annotations

import duckdb
from sqlalchemy import exc as sa_exc

from src.repositories import agents_repo


def default_agent_id(owner_user_id: str) -> str:
    try:
        return agents_repo().get_or_create_default(owner_user_id)["id"]
    except (duckdb.ConstraintException, sa_exc.IntegrityError):
        return agents_repo().get_or_create_default(owner_user_id)["id"]
