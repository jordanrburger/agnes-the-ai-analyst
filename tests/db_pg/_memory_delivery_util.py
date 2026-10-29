from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any


@dataclass
class MemoryWorld:
    client: Any
    admin_headers: dict
    groups: dict[str, str] = field(default_factory=dict)

    def add_domain(self, domain_id: str, slug: str, name: str) -> None:
        from src.repositories import memory_domains_repo

        memory_domains_repo().ensure_seed(domain_id=domain_id, slug=slug, name=name)

    def add_user(self, user_id: str) -> dict:
        from src.repositories import users_repo

        existing = users_repo().get_by_id(user_id)
        if existing:
            return dict(existing)
        users_repo().create(id=user_id, email=f"{user_id}@example.com", name=user_id)
        return dict(users_repo().get_by_id(user_id))

    def add_group(self, name: str, members: list[str], domains: list[str]) -> str:
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

        group = user_groups_repo().create(name, created_by="admin1")
        for member in members:
            self.add_user(member)
            user_group_members_repo().add_member(member, group["id"], "admin", "admin1")
        for domain_id in domains:
            resource_grants_repo().create(group["id"], "memory_domain", domain_id, assigned_by="admin1")
        self.groups[name] = group["id"]
        return group["id"]

    def headers(self, user_id: str) -> dict:
        from app.auth.jwt import create_access_token

        return {"Authorization": f"Bearer {create_access_token(user_id, f'{user_id}@example.com')}"}

    def approve(
        self,
        statement: str,
        *,
        domains: list[str],
        audience: str = "all",
        title: str | None = None,
        action: str = "create",
        target_id: str | None = None,
    ) -> str:
        from src.corporate_memory.review import decide
        from src.repositories import improvement_proposals_repo

        proposal = improvement_proposals_repo().create(
            action=action,
            subject=title or "memory note",
            target_id=target_id,
            payload={
                "title": title or "memory note",
                "statement": statement,
                "entities": [],
                "scope": audience,
                "domain_ids": list(domains),
                "conflict_item_ids": [],
            },
        )
        return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]["id"]

    def dismiss(self, user_id: str, item_id: str) -> dict:
        response = self.client.put(f"/api/memory/received/{item_id}/dismissal", headers=self.headers(user_id))
        assert response.status_code == 200, response.text
        return response.json()

    def restore(self, user_id: str, item_id: str) -> None:
        response = self.client.delete(f"/api/memory/received/{item_id}/dismissal", headers=self.headers(user_id))
        assert response.status_code == 204, response.text

    def retire(self, item_id: str) -> None:
        from src.corporate_memory.review import retire_item

        retire_item(item_id)


def memory_world(pg_engine, monkeypatch, tmp_path) -> MemoryWorld:
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    import src.corporate_memory.delivery as delivery

    monkeypatch.setattr(
        delivery,
        "get_memory_config",
        lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2},
    )
    return MemoryWorld(client=client, admin_headers={"Authorization": f"Bearer {admin_token}"})


def _manifest_domains(world: MemoryWorld, user_id: str) -> list[dict]:
    response = world.client.get("/api/sync/manifest", headers=world.headers(user_id))
    assert response.status_code == 200, response.text
    return response.json().get("memory_domains") or []


def consumer_texts(world: MemoryWorld, user_id: str) -> dict[str, str]:
    from app.api.kai import _session_memory_members
    from app.chat.memory_rules import render_memory_rule_files

    email = f"{user_id}@example.com"
    bundle = world.client.get("/api/memory/bundle", headers=world.headers(user_id))
    assert bundle.status_code == 200, bundle.text
    payload = bundle.json()
    bundle_text = "\n".join(
        f"{i.get('title')}\n{i.get('content')}" for i in [*payload["mandatory"], *payload["approved"]]
    )
    sandbox = render_memory_rule_files(email) or {}
    owner = world.add_user(user_id)
    session = SimpleNamespace(
        id=f"chat-{user_id}", user_email=email, agent_id=None, is_co_session=False, started_at=None
    )
    engine = _session_memory_members(session, None, owner)
    bodies = []
    for entry in _manifest_domains(world, user_id):
        body = world.client.get("/api/memory/bundle", params={"domain": entry["slug"]}, headers=world.headers(user_id))
        assert body.status_code == 200, body.text
        bodies.append(body.text)
    return {
        "bundle": bundle_text,
        "sandbox": "\n".join(sandbox.values()),
        "engine": "\n".join(v.decode("utf-8") for v in engine.values()),
        "domains": "\n".join(bodies),
    }


def manifest_hashes_match(world: MemoryWorld, user_id: str) -> bool:
    entries = _manifest_domains(world, user_id)
    assert entries, "manifest has no memory_domains"
    for entry in entries:
        body = world.client.get("/api/memory/bundle", params={"domain": entry["slug"]}, headers=world.headers(user_id))
        if hashlib.md5(body.content, usedforsecurity=False).hexdigest() != entry["md5"]:
            return False
    return True
