from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from src.corporate_memory.scope import KIND_AGENT, KIND_AGENT_USER, KIND_ALL, KIND_GROUP, KIND_USER, Scope
from src.instance_mirror.entities import (
    AGENT,
    DOMAIN,
    DOMAIN_LIST,
    EMAIL,
    GROUP,
    IDENTITY,
    LEDGER_HASH,
    PROPOSAL_PAYLOAD,
    SCOPE,
    USER,
)

RAW = "raw"
PAYLOAD_SCOPE_KEYS = ("scope", "suggested_scope")
PAYLOAD_DOMAIN_KEYS = ("domain_ids",)


def _raw(value: Any) -> dict[str, Any]:
    return {RAW: value}


def _scope(value: Any) -> Scope | None:
    if not isinstance(value, str):
        return None
    try:
        return Scope.parse(value)
    except ValueError:
        return None


class Encoder:
    def __init__(self, repo: Any) -> None:
        self._repo = repo
        self.people: dict[str, dict[str, Any]] = {}
        self.groups: dict[str, dict[str, Any]] = {}
        self.agents: dict[str, dict[str, Any]] = {}
        self.domains: dict[str, dict[str, Any]] = {}
        self._users: dict[str, dict[str, Any]] = {}
        self._emails: dict[str, dict[str, Any]] = {}
        self._group_rows: dict[str, dict[str, Any]] = {}
        self._agent_rows: dict[str, dict[str, Any]] = {}
        self._domain_rows: dict[str, dict[str, Any]] = {}
        self._identity_rows: dict[str, dict[str, Any]] = {}

    def side_tables(self) -> dict[str, Any]:
        return {"people": self.people, "groups": self.groups, "agents": self.agents, "domains": self.domains}

    def encode(self, rows: Sequence[dict[str, Any]], refs: Mapping[str, str]) -> list[dict[str, Any]]:
        if not refs:
            return [dict(row) for row in rows]
        self._prefetch(rows, refs)
        out = []
        for row in rows:
            copy = dict(row)
            for column, kind in refs.items():
                if column in copy and copy[column] is not None:
                    copy[column] = self._encode_value(kind, copy[column])
            out.append(copy)
        return out

    def _prefetch(self, rows: Sequence[Mapping[str, Any]], refs: Mapping[str, str]) -> None:
        users: set[str] = set()
        emails: set[str] = set()
        groups: set[str] = set()
        agents: set[str] = set()
        domains: set[str] = set()
        identities: set[str] = set()

        def scope_ids(value: Any) -> None:
            scope = _scope(value)
            if scope is None:
                return
            if scope.group_id:
                groups.add(scope.group_id)
            if scope.user_id:
                users.add(scope.user_id)
            if scope.agent_id:
                agents.add(scope.agent_id)

        for row in rows:
            for column, kind in refs.items():
                value = row.get(column)
                if value is None:
                    continue
                if kind == USER:
                    users.add(str(value))
                elif kind == EMAIL:
                    emails.add(str(value))
                elif kind == GROUP:
                    groups.add(str(value))
                elif kind == AGENT:
                    agents.add(str(value))
                elif kind == DOMAIN:
                    domains.add(str(value))
                elif kind == DOMAIN_LIST and isinstance(value, list):
                    domains.update(str(v) for v in value)
                elif kind == SCOPE:
                    scope_ids(value)
                elif kind == IDENTITY:
                    identities.add(str(value))
                elif kind == PROPOSAL_PAYLOAD and isinstance(value, Mapping):
                    for key in PAYLOAD_SCOPE_KEYS:
                        scope_ids(value.get(key))
                    for key in PAYLOAD_DOMAIN_KEYS:
                        listed = value.get(key)
                        if isinstance(listed, list):
                            domains.update(str(v) for v in listed)
        new_identities = identities - self._identity_rows.keys()
        if new_identities:
            found = self._repo.identities_by_ids(new_identities)
            self._identity_rows.update(found)
            users.update(str(row["user_id"]) for row in found.values() if row.get("user_id"))
        new_agents = agents - self._agent_rows.keys()
        if new_agents:
            self._agent_rows.update(self._repo.agents_by_ids(new_agents))
        new_users = users - self._users.keys()
        if new_users:
            self._users.update(self._repo.users_by_ids(new_users))
        new_emails = {e.strip().lower() for e in emails} - self._emails.keys()
        if new_emails:
            self._emails.update(self._repo.users_by_emails(new_emails))
        new_groups = groups - self._group_rows.keys()
        if new_groups:
            self._group_rows.update(self._repo.groups_by_ids(new_groups))
        new_domains = domains - self._domain_rows.keys()
        if new_domains:
            self._domain_rows.update(self._repo.domains_by_ids(new_domains))

    def _person(self, user: Mapping[str, Any]) -> str:
        email = str(user["email"])
        self.people.setdefault(
            email, {"source_id": str(user["id"]), "name": user.get("name"), "kind": user.get("kind")}
        )
        return email

    def _user(self, value: Any) -> dict[str, Any]:
        user = self._users.get(str(value))
        return {"u": self._person(user)} if user else _raw(value)

    def _email(self, value: Any) -> dict[str, Any]:
        user = self._emails.get(str(value).strip().lower())
        if user is not None:
            self._person(user)
        return {"u": str(value)}

    def _group(self, value: Any) -> dict[str, Any]:
        group = self._group_rows.get(str(value))
        if group is None:
            return _raw(value)
        self.groups.setdefault(str(group["name"]), {"description": group.get("description")})
        return {"g": str(group["name"])}

    def _agent(self, value: Any) -> dict[str, Any]:
        agent = self._agent_rows.get(str(value))
        if agent is None:
            return _raw(value)
        owner = self._person(
            {
                "id": agent["owner_user_id"],
                "email": agent["owner_email"],
                "name": agent["owner_name"],
                "kind": agent["owner_kind"],
            }
        )
        ref = f"{owner}|{agent['slug']}"
        self.agents.setdefault(ref, {"owner": owner, "slug": agent["slug"], "name": agent["name"]})
        return {"a": ref}

    def _domain(self, value: Any) -> dict[str, Any]:
        domain = self._domain_rows.get(str(value))
        if domain is None:
            return _raw(value)
        slug = str(domain["slug"])
        self.domains.setdefault(
            slug,
            {key: domain.get(key) for key in ("name", "description", "icon", "color", "status")},
        )
        return {"d": slug}

    def _scope_value(self, value: Any) -> dict[str, Any]:
        scope = _scope(value)
        if scope is None:
            return _raw(value)
        encoded: dict[str, Any] = {"scope": scope.kind}
        if scope.group_id:
            encoded["g"] = self._group(scope.group_id)
        if scope.user_id:
            encoded["u"] = self._user(scope.user_id)
        if scope.agent_id:
            encoded["a"] = self._agent(scope.agent_id)
        return encoded

    def _identity(self, value: Any) -> dict[str, Any]:
        identity = self._identity_rows.get(str(value))
        if identity is None:
            return _raw(value)
        user = self._users.get(str(identity.get("user_id") or ""))
        return {
            "i": {
                "kind": identity["kind"],
                "value": identity["value"],
                "u": self._person(user) if user else None,
                "first_seen_at": identity["first_seen_at"].isoformat() if identity.get("first_seen_at") else None,
            }
        }

    def _payload(self, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        out = dict(value)
        for key in PAYLOAD_SCOPE_KEYS:
            if isinstance(out.get(key), str):
                out[key] = self._scope_value(out[key])
        for key in PAYLOAD_DOMAIN_KEYS:
            if isinstance(out.get(key), list):
                out[key] = [self._domain(v) for v in out[key]]
        return out

    def _encode_value(self, kind: str, value: Any) -> Any:
        if kind == USER:
            return self._user(value)
        if kind == EMAIL:
            return self._email(value)
        if kind == GROUP:
            return self._group(value)
        if kind == AGENT:
            return self._agent(value)
        if kind == DOMAIN:
            return self._domain(value)
        if kind == DOMAIN_LIST:
            return [self._domain(v) for v in value] if isinstance(value, list) else value
        if kind == SCOPE:
            return self._scope_value(value)
        if kind == IDENTITY:
            return self._identity(value)
        if kind == PROPOSAL_PAYLOAD:
            return self._payload(value)
        if kind == LEDGER_HASH:
            return value
        raise ValueError(f"unknown reference kind {kind!r}")


class Unmapped(Exception):
    pass


def rewrite_ledger_hash(value: Any, owner_user_id: str | None) -> Any:
    if not isinstance(value, str) or not owner_user_id:
        return value
    head, sep, rest = value.partition(":")
    if not sep or not head.startswith("v"):
        return value
    fingerprint, mark, text = rest.partition("#t")
    revision, colon, _owner = fingerprint.partition(":")
    if not colon or not revision.startswith("r"):
        return value
    return f"{head}:{revision}:{owner_user_id}{mark}{text}"


class Resolver:
    def __init__(self, repo: Any, people_source: Any) -> None:
        self._repo = repo
        self._people_source = people_source
        self.people: dict[str, dict[str, Any]] = {}
        self.groups: dict[str, dict[str, Any]] = {}
        self.agents: dict[str, dict[str, Any]] = {}
        self.domains: dict[str, dict[str, Any]] = {}
        self._user_ids: dict[str, str | None] = {}
        self._group_ids: dict[str, str] = {}
        self._agent_ids: dict[str, str | None] = {}
        self._domain_ids: dict[str, str] = {}
        self.stats: dict[str, int] = {"people_created": 0, "groups_created": 0, "domains_created": 0}

    def learn(self, side: Mapping[str, Any]) -> None:
        for name in ("people", "groups", "agents", "domains"):
            getattr(self, name).update(side.get(name) or {})

    def user(self, encoded: Any) -> str | None:
        if not isinstance(encoded, Mapping):
            return encoded
        if RAW in encoded:
            return encoded[RAW]
        email = str(encoded.get("u") or "")
        if not email:
            return None
        if email not in self._user_ids:
            self._user_ids[email] = self._resolve_person(email)
        return self._user_ids[email]

    def email(self, encoded: Any) -> str | None:
        if not isinstance(encoded, Mapping):
            return encoded
        if RAW in encoded:
            return encoded[RAW]
        user_id = self.user(encoded)
        if user_id is None:
            return None
        return self._people_source.email_of(user_id) or str(encoded.get("u"))

    def _resolve_person(self, email: str) -> str | None:
        from src.service_accounts import HUMAN_KIND

        info = self.people.get(email) or {}
        source_id = info.get("source_id")
        if source_id:
            mapped = self._repo.person(str(source_id))
            if mapped:
                return str(mapped["user_id"])
        existing = self._people_source.by_email(email)
        if existing is not None:
            if source_id:
                self._repo.map_person(str(source_id), str(existing["id"]), str(existing["email"]), False)
            return str(existing["id"])
        if not source_id or (info.get("kind") or HUMAN_KIND) != HUMAN_KIND:
            return None
        created = self._people_source.create(email, info.get("name") or email.split("@", 1)[0])
        if created is None:
            return None
        self.stats["people_created"] += 1
        self._repo.map_person(str(source_id), str(created["id"]), str(created["email"]), True)
        return str(created["id"])

    def group(self, encoded: Any) -> str | None:
        if not isinstance(encoded, Mapping):
            return encoded
        if RAW in encoded:
            return encoded[RAW]
        name = str(encoded.get("g") or "")
        if not name:
            return None
        if name not in self._group_ids:
            found, created = self._people_source.group(name, (self.groups.get(name) or {}).get("description"))
            self.stats["groups_created"] += int(created)
            self._group_ids[name] = found
        return self._group_ids[name]

    def agent(self, encoded: Any) -> str | None:
        if not isinstance(encoded, Mapping):
            return encoded
        if RAW in encoded:
            return None
        ref = str(encoded.get("a") or "")
        if ref not in self._agent_ids:
            info = self.agents.get(ref)
            owner = self.user({"u": info["owner"]}) if info else None
            self._agent_ids[ref] = self._repo.agent_id(owner, str(info["slug"])) if owner and info else None
        return self._agent_ids[ref]

    def domain(self, encoded: Any) -> str | None:
        if not isinstance(encoded, Mapping):
            return encoded
        if RAW in encoded:
            return None
        slug = str(encoded.get("d") or "")
        if not slug:
            return None
        if slug not in self._domain_ids:
            found, created = self._people_source.domain(slug, self.domains.get(slug) or {})
            self.stats["domains_created"] += int(created)
            self._domain_ids[slug] = found
        return self._domain_ids[slug]

    def scope(self, encoded: Any) -> str | None:
        if not isinstance(encoded, Mapping):
            return encoded
        if RAW in encoded:
            return encoded[RAW]
        kind = encoded.get("scope")
        if kind == KIND_ALL:
            return "all"
        group = self.group(encoded["g"]) if "g" in encoded else None
        user = self.user(encoded["u"]) if "u" in encoded else None
        agent = self.agent(encoded["a"]) if "a" in encoded else None
        if kind == KIND_GROUP and group:
            return f"group:{group}"
        if kind == KIND_USER and user:
            return f"user:{user}"
        if kind == KIND_AGENT and agent:
            return f"agent:{agent}"
        if kind == KIND_AGENT_USER and agent and user:
            return f"agent:{agent}/user:{user}"
        return None

    def identity(self, encoded: Any) -> str | None:
        if not isinstance(encoded, Mapping):
            return encoded
        if RAW in encoded:
            return None
        info = encoded.get("i") or {}
        if not info.get("kind") or not info.get("value"):
            return None
        user_id = self.user({"u": info["u"]}) if info.get("u") else None
        return self._repo.identity_id(str(info["kind"]), str(info["value"]), user_id, info.get("first_seen_at"))

    def domain_list(self, encoded: Any) -> Any:
        if not isinstance(encoded, list):
            return encoded
        return [found for found in (self.domain(v) for v in encoded) if found]

    def payload(self, encoded: Any) -> Any:
        if not isinstance(encoded, Mapping):
            return encoded
        out = dict(encoded)
        for key in PAYLOAD_SCOPE_KEYS:
            if isinstance(out.get(key), Mapping):
                resolved = self.scope(out[key])
                if resolved is None:
                    raise Unmapped(key)
                out[key] = resolved
        for key in PAYLOAD_DOMAIN_KEYS:
            if isinstance(out.get(key), list):
                out[key] = self.domain_list(out[key])
        return out

    def decode(
        self, rows: Iterable[Mapping[str, Any]], refs: Mapping[str, str], required: Sequence[str]
    ) -> tuple[list[dict[str, Any]], int]:
        out: list[dict[str, Any]] = []
        skipped = 0
        for row in rows:
            copy = dict(row)
            try:
                for column, kind in refs.items():
                    value = copy.get(column)
                    if value is None or kind == LEDGER_HASH:
                        continue
                    resolved = self._decode_value(kind, value)
                    if resolved is None and column in required:
                        raise Unmapped(column)
                    copy[column] = resolved
            except Unmapped:
                skipped += 1
                continue
            out.append(copy)
        return out, skipped

    def _decode_value(self, kind: str, value: Any) -> Any:
        if kind == USER:
            return self.user(value)
        if kind == EMAIL:
            return self.email(value)
        if kind == GROUP:
            return self.group(value)
        if kind == AGENT:
            return self.agent(value)
        if kind == DOMAIN:
            return self.domain(value)
        if kind == DOMAIN_LIST:
            return self.domain_list(value)
        if kind == SCOPE:
            return self.scope(value)
        if kind == IDENTITY:
            return self.identity(value)
        if kind == PROPOSAL_PAYLOAD:
            return self.payload(value)
        raise ValueError(f"unknown reference kind {kind!r}")
