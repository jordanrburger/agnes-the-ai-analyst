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

    def by_identity(
        self, provider_type: str, realm: str, values: Iterable[str], *, ignore_case: bool
    ) -> dict[str, str]:
        def key(value: str) -> str:
            return value.strip().lower() if ignore_case else value.strip()

        def column(name: str) -> str:
            return f"lower({name})" if ignore_case else name

        wanted = {key(v): v for v in values if v and v.strip()}
        source = (
            "user_external_identities i JOIN users u ON u.id = i.user_id "
            f"AND i.provider_type = :provider AND {column('i.tenant_id')} = :realm"
        )
        subject = column("i.subject")
        found = self._find(subject, source, subject, sorted(wanted), {"provider": provider_type, "realm": key(realm)})
        return {wanted[k]: user_id for k, user_id in found.items()}

    def _find(self, key: str, source: str, match: str, values: list[str], params: dict) -> dict[str, str]:
        if not values:
            return {}
        statement = sa.text(_PEOPLE.format(key=key, source=source, match=match)).bindparams(
            sa.bindparam("values", expanding=True)
        )
        with self._engine.connect() as conn:
            rows = conn.execute(statement, {**params, "values": values}).mappings().all()
        return {r["k"]: r["id"] for r in rows if is_person(dict(r))}
