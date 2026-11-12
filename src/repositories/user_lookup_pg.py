from __future__ import annotations

from collections.abc import Iterable

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.service_accounts import is_person

_PEOPLE = "SELECT u.id, u.email, u.kind, {key} AS k FROM {source} WHERE u.active IS NOT FALSE AND {match} IN :values"


class UserLookupPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def by_id(self, values: Iterable[str]) -> dict[str, str]:
        return self._find("u.id", "users u", "u.id", sorted(set(values)), {})

    def by_email(self, values: Iterable[str]) -> dict[str, str]:
        lowered = {v.strip().lower(): v for v in values if v and v.strip()}
        found = self._find("lower(u.email)", "users u", "lower(u.email)", sorted(lowered), {})
        return {lowered[k]: user_id for k, user_id in found.items()}

    def by_identity(self, provider_type: str, tenant_id: str, values: Iterable[str]) -> dict[str, str]:
        lowered = {v.strip().lower(): v for v in values if v and v.strip()}
        source = (
            "user_external_identities i JOIN users u ON u.id = i.user_id "
            "AND i.provider_type = :provider AND lower(i.tenant_id) = :tenant"
        )
        found = self._find(
            "lower(i.subject)",
            source,
            "lower(i.subject)",
            sorted(lowered),
            {"provider": provider_type, "tenant": tenant_id.lower()},
        )
        return {lowered[k]: user_id for k, user_id in found.items()}

    def _find(self, key: str, source: str, match: str, values: list[str], params: dict) -> dict[str, str]:
        if not values:
            return {}
        statement = sa.text(_PEOPLE.format(key=key, source=source, match=match)).bindparams(
            sa.bindparam("values", expanding=True)
        )
        with self._engine.connect() as conn:
            rows = conn.execute(statement, {**params, "values": values}).mappings().all()
        return {r["k"]: r["id"] for r in rows if is_person(dict(r))}
