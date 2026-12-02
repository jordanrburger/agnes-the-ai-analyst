from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import api_seed
import comments
import fingerprint
import many
import records
import unpublished
from client import Api, ApiError, signed_in
from world import load


def admin_of(api: Api) -> dict[str, Any]:
    account = api.get("/api/me/profile")["account"]
    return {"id": account["id"], "email": account["email"]}


def _setup_token(person: dict[str, Any]) -> str:
    query = parse_qs(urlparse(person.get("invite_url") or "").query)
    if "token" in query:
        return query["token"][0]
    from datetime import UTC, datetime

    from app.auth.token_hash import hash_token
    from src.repositories import users_repo

    token = secrets.token_urlsafe(32)
    users_repo().update(id=person["id"], setup_token=hash_token(token), setup_token_created=datetime.now(UTC))
    return token


def _write_secret(path: Path, value: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(value + "\n")


def real_auth_passwords(api: Api, people: dict[str, dict[str, Any]], state: Path) -> int:
    made = 0
    for person in people.values():
        folder = state / "personas" / person["email"].lower()
        if (folder / "password").is_file():
            continue
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        password = secrets.token_urlsafe(18)
        try:
            Api(api.base).post(
                "/auth/password/setup", {"email": person["email"], "token": _setup_token(person), "password": password}
            )
        except ApiError as exc:
            raise RuntimeError(f"no password for persona {person['email']}: {exc}") from exc
        _write_secret(folder / "password", password)
        made += 1
    return made


def seed(api: Api, world: dict[str, Any], auth: str, state: Path) -> dict[str, Any]:
    admin = admin_of(api)
    done: dict[str, Any] = {"switches": api_seed.switches(api, world)}
    people = api_seed.users(api, world, invite=auth == "real")
    group_ids = api_seed.groups(api, world, people)
    done["people"] = len(people)
    done["groups"] = len(group_ids)
    if auth == "real":
        done["persona_passwords"] = real_auth_passwords(api, people, state)
    done["new_deactivated"] = api_seed.deactivate(api, world, people)
    package_ids = api_seed.packages(api, world, group_ids)
    done["data_packages"] = len(package_ids)
    done["tables"] = len(api_seed.tables(api, world, package_ids))
    artifact_ids = api_seed.artifacts(api, world)
    done["artifacts"] = len(artifact_ids)
    done["new_comment_threads"] = comments.seed(api, world, artifact_ids, people, admin["id"])
    done["new_unpublished"] = unpublished.seed(api, world, artifact_ids)
    agents = api_seed.agents(api, world)
    default = api_seed.agents_by_slug(api).get("default")
    done["agents"] = len(agents)
    done["new_runs"] = records.runs(world, agents, admin)
    done["new_chats"] = records.chats(world, admin, default["id"] if default else None)
    done["pinned_chats"] = api_seed.pin_chats(api, world)
    done["new_notifications"] = records.notifications(world, admin)
    done["new_glossary_terms"] = records.glossary(world)
    done["new_memory_items"] = records.memory(world, admin, api_seed.memory_domains(api, world))
    return done


def main() -> int:
    parser = argparse.ArgumentParser(prog="seed-demo.sh")
    parser.add_argument("--many", choices=many.JOURNEYS, help="add many items for one journey")
    parser.add_argument("--remove-many", choices=many.JOURNEYS, help="remove what --many added")
    parser.add_argument("--fingerprint", action="store_true", help="print row counts of every app-state table")
    args = parser.parse_args()
    state = Path(os.environ["AGNES_VERIFY_STATE"])
    auth = os.environ.get("AGNES_VERIFY_AUTH", "dev")
    if args.fingerprint:
        print(json.dumps(fingerprint.report(fingerprint.counts()), indent=1, sort_keys=True))
        return 0
    api = signed_in(os.environ["AGNES_SERVER"], auth, state)
    world = load()
    if args.many or args.remove_many:
        journey = args.many or args.remove_many
        changed = many.apply(api, world, journey, bool(args.many), admin_of(api))
        print(f"seed-demo: {'added' if args.many else 'removed'} {changed} {journey} item(s) for the many-items state")
        return 0
    done = seed(api, world, auth, state)
    print("seed-demo: " + ", ".join(f"{k} {v if not isinstance(v, list) else len(v)}" for k, v in done.items()))
    print("seed-demo: switches on: " + ", ".join(done["switches"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
