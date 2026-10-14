"""Model-based (differential) test of artifact access control.

A small REFERENCE MODEL of the documented semantics (docs/artifacts.md
"Visibility and sharing", "Sharing with individual people", "Admin: the
service-account audience rule"; spec 2026-09-25 §1) runs side by side with the
REAL system, driven over HTTP on the Postgres backend. After every step the
harness compares:

* the outcome of the operation — applied, or refused with which status and
  error token;
* the sharing state an Admin reads back (``GET /api/sharing/artifact/{id}``);
* every person's effective level, as the API reveals it (comments route:
  404 / ``may_comment`` / ``may_moderate``; the sharing GET for the owner);
* whether the artifact appears in each person's ``/api/artifacts`` list;
* each signed-in person's level on the reader host (``/p/{share}/meta``,
  ``your_level``; 404 when they cannot open it).

The walk is a seeded random sequence of operations (sharing PUT variants,
ownership transfer, trash/restore, visibility, instance audience, data mode,
the backing account's audience, the generic admin grant API). A divergence is shrunk (delta debugging over
the op list) to a minimal sequence and printed.

Every step is observed over HTTP (about 15 requests), so the CI default is
modest — 20 walks of 12 steps, half of them starting under a service account,
about 35 s. ``AGNES_ACCESS_MODEL_WALKS`` / ``AGNES_ACCESS_MODEL_STEPS`` /
``AGNES_ACCESS_MODEL_SEED`` (and ``AGNES_ACCESS_MODEL_VERBOSE=1`` for a line
per walk) run a longer exploration locally, with no timeout.
Sequences a random walk reaches only rarely live in ``SCENARIOS``, run
through the same model and harness.
"""

from __future__ import annotations

import json
import os
import random
import sys
import uuid
from dataclasses import dataclass, field, replace
from typing import Any

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
READER_BASE = f"https://{HOST}"

# People. A is the seeded analyst (initial owner of every walk's artifact).
A, B, C, D, ADMIN = "analyst1", "bob1", "carol1", "dave1", "admin1"
PEOPLE = (A, B, C, D)
EMAILS = {A: "analyst@test.com", B: "bob@test.com", C: "carol@test.com", D: "dave@test.com"}
# Groups: G1 = {A, B}, G2 = {A, C}, G3 = {D}. EVERYONE is the sharing sentinel.
G1, G2, G3, EVERYONE = "G1", "G2", "G3", "everyone"
MEMBERS = {G1: {A, B}, G2: {A, C}, G3: {D}}
EVERYONE_GROUP = "EVERYONE_GROUP"  # symbolic: the seeded Everyone group (account audiences only)

RANK = {None: 0, "read": 1, "contribute": 2, "manage": 3, "owner": 4, "admin": 5}
ALIASES = {"reader": "read", "commenter": "contribute", "editor": "manage"}


def _norm_level(value: str) -> str | None:
    key = value.strip().lower()
    key = ALIASES.get(key, key)
    return key if key in ("read", "contribute", "manage") else None


def groups_of(user: str) -> set[str]:
    return {g for g, m in MEMBERS.items() if user in m}


def _role(has_read: bool, level: str | None) -> str | None:
    """A group's effective role: a Commenter/Editor level already reads."""
    return level or ("read" if has_read else None)


# ---------------------------------------------------------------------------
# the reference model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Refusal:
    status: int
    error: str


@dataclass
class Model:
    owner: str = A
    visibility: str = "instance"
    instance_audience: str = "shared"
    trashed: bool = False
    read: frozenset = frozenset()  # plain-read group grants (incl. the EVERYONE sentinel)
    levels: dict = field(default_factory=dict)  # group -> contribute|manage
    users: dict = field(default_factory=dict)  # user -> read|contribute|manage
    data_mode: str = "none"
    account_audience: frozenset = frozenset({G1, G2})

    # -- who may do what ------------------------------------------------
    def level(self, user: str) -> str | None:
        """Effective level of a signed-in, non-admin person (docs §Visibility).
        A trashed artifact is visible to its owner and Admins only."""
        if user == ADMIN:
            return "admin"
        if user == self.owner:
            return "owner"
        if self.trashed:
            return None
        mine = groups_of(user)
        best = max((self.levels[g] for g in mine if g in self.levels), key=RANK.get, default=None)
        if best is None and (mine & self.read or EVERYONE in self.read):
            best = "read"
        if best is None and self.visibility == "instance" and self.instance_audience == "everyone":
            best = "read"
        direct = self.users.get(user)
        return direct if RANK[direct] > RANK[best] else best

    def reader_level(self, user: str) -> str | None:
        """Reader host, signed in: trashed reads as gone; a public link opens
        for anyone, as a Reader when there is no stronger role."""
        if self.trashed:
            return None
        level = self.level(user)
        if level is None and self.visibility == "public":
            return "read"
        return level

    def shareable(self, caller: str) -> set[str]:
        if caller == ADMIN:
            return {G1, G2, G3, EVERYONE}
        return groups_of(caller) | {EVERYONE}

    # -- the live-data audience rule ------------------------------------
    def _person_covered(self, user: str) -> bool:
        return EVERYONE_GROUP in self.account_audience or bool(groups_of(user) & self.account_audience)

    def covered(self, **over: Any) -> bool:
        """The FULL effective audience: owner + both grant layers + Everyone when
        the settings open it to every account + every direct grantee."""
        st = replace(self, **over)
        if st.data_mode != "shared":
            return True
        aud = st.account_audience
        if EVERYONE_GROUP in aud:
            return True
        if not st._person_covered(st.owner):
            return False
        reach = {EVERYONE_GROUP if g == EVERYONE else g for g in set(st.read) | set(st.levels)}
        if st.visibility == "public" or (st.visibility == "instance" and st.instance_audience == "everyone"):
            reach.add(EVERYONE_GROUP)
        if reach - aud:
            return False
        return all(st._person_covered(u) for u in st.users)

    # -- operations: return a Refusal, or None after applying ----------
    def _gate(self, caller: str, required: str) -> Refusal | None:
        lvl = self.level(caller)
        if lvl is None:
            return Refusal(404, "artifact_not_found")
        if RANK[lvl] < RANK[required]:
            return Refusal(403, "insufficient_level")
        return None

    def share(self, caller: str, group_ids, levels, users, removes=None) -> Refusal | None:
        if caller not in (self.owner, ADMIN):
            return Refusal(404, "resource_not_found")
        # A malformed `levels` map is a 422 whatever the artifact's state.
        norm_levels = None
        if levels is not None:
            norm_levels = {}
            for g, raw in levels.items():
                lv = _norm_level(raw)
                # `everyone` is a scope, not a group: it can only be a Reader.
                if lv is None or (g == EVERYONE and lv != "read"):
                    return Refusal(422, "invalid_level")
                norm_levels[g] = lv
        if self.trashed:
            # Grants written on a trashed artifact would only take effect on
            # restore, invisible until then — refused outright, narrowing
            # included, same as the other settings writers.
            return Refusal(409, "artifact_trashed")
        new_users = None
        if users is not None:
            new_users = {}
            for email, raw in users:
                lv = _norm_level(raw)
                if lv is None:
                    return Refusal(422, "invalid_level")
                uid = next((u for u, e in EMAILS.items() if e == email.lower()), None)
                if uid is None:
                    return Refusal(422, "unknown_user")
                if uid == self.owner:
                    continue
                if RANK[lv] > RANK[new_users.get(uid)]:
                    new_users[uid] = lv
        removes = set(removes or [])
        if removes & (set(group_ids or []) | set(norm_levels or {})):
            return Refusal(422, "conflicting_group")
        # Groups: an INDEPENDENT per-group reading of docs/artifacts.md
        # ("Visibility and sharing" -> "Removing is always allowed; adding is
        # limited", "Sharing with individual people"), deliberately not a
        # port of the route's intermediate sets, so a mistake the two share
        # cannot hide. `_group_after` gives each group's end state;
        # `_group_refusal` the one rule that can refuse it.
        allowed = self.shareable(caller)
        touched = group_ids is not None or norm_levels is not None or bool(removes)
        after = {
            g: self._group_after(g, group_ids, norm_levels, removes, allowed) if touched else self._held(g)
            for g in {G1, G2, G3, EVERYONE}
        }
        for g, (has_read, lv) in after.items():
            refused = self._group_refusal(g, group_ids, norm_levels, allowed, _role(has_read, lv))
            if refused:
                return refused
        read = {g for g, (has_read, _) in after.items() if has_read}
        lv_map = {g: lv for g, (_, lv) in after.items() if lv}
        added = {g for g, (has_read, lv) in after.items() if _role(has_read, lv) and not _role(*self._held(g))}
        final_users = new_users if new_users is not None else dict(self.users)
        # The audience rule judges only what the request widens.
        if self.data_mode == "shared":
            if added:
                if not self.covered(read=frozenset(read), levels=lv_map, users=final_users):
                    return Refusal(409, "audience_exceeded")
            elif new_users is not None:
                widened = [u for u, v in new_users.items() if RANK[v] > RANK[self.users.get(u)]]
                if not all(self._person_covered(u) for u in widened):
                    return Refusal(409, "audience_exceeded")
        self.read, self.levels, self.users = frozenset(read), lv_map, final_users
        return None

    def _held(self, g: str) -> tuple[bool, str | None]:
        return g in self.read, self.levels.get(g)

    def _group_after(self, g, group_ids, levels, removes, allowed) -> tuple[bool, str | None]:
        """``(plain read grant, Commenter/Editor level)`` for group ``g`` after
        a request that touches groups, straight from the documented rules."""
        held_read, held_lv = self._held(g)
        if g in removes:  # `remove_group_ids`: gone on both layers
            return False, None
        named = g in (group_ids or ()) or g in (levels or {})
        if not named and g not in allowed:  # a foreign group not named: untouched
            return held_read, held_lv
        # Read layer: `group_ids` is the desired end state when given, omitted
        # leaves read grants untouched; a `read` level just shares the group.
        wants_read = (levels or {}).get(g) == "read"
        has_read = (g in group_ids or wants_read) if group_ids is not None else (held_read or wants_read)
        # Level layer: `levels` reconciles artifact_grants to exactly that end
        # state; without it, a group kept in `group_ids` keeps its role and one
        # left out loses it; with neither, roles are untouched.
        if levels is not None:
            lv = levels.get(g) if levels.get(g) in ("contribute", "manage") else None
        elif group_ids is not None:
            lv = held_lv if g in group_ids else None
        else:
            lv = held_lv
        return has_read, lv

    def _group_refusal(self, g, group_ids, levels, allowed, role_after) -> Refusal | None:
        """Adding a group the caller may not share into, or raising a foreign
        group's role, is ``403 group_not_shareable``; keeping, lowering and
        removing never are."""
        if g in allowed or not (g in (group_ids or ()) or g in (levels or {})):
            return None
        held = _role(*self._held(g))
        if held is None or RANK[role_after] > RANK[held]:
            return Refusal(403, "group_not_shareable")
        return None

    def transfer(self, new_owner: str) -> Refusal | None:
        remaining = {u: v for u, v in self.users.items() if u != new_owner}
        if not self.covered(owner=new_owner, users=remaining):
            return Refusal(409, "audience_exceeded")
        self.owner, self.users = new_owner, remaining
        return None

    def trash(self, caller: str) -> Refusal | None:
        refused = self._gate(caller, "manage")
        if refused:
            return refused
        self.trashed = True
        return None

    def restore(self, caller: str) -> Refusal | None:
        refused = self._gate(caller, "manage")
        if refused:
            return refused
        if not self.trashed:
            return Refusal(409, "invalid_state")
        self.trashed = False
        return None

    def set_visibility(self, caller: str, visibility: str) -> Refusal | None:
        refused = self._gate(caller, "owner")
        if refused:
            return refused
        if self.trashed:
            return Refusal(409, "invalid_state")
        if not self.covered(visibility=visibility):
            return Refusal(409, "audience_exceeded")
        self.visibility = visibility
        return None

    def set_instance_audience(self, caller: str, audience: str) -> Refusal | None:
        refused = self._gate(caller, "manage")
        if refused:
            return refused
        if self.trashed:
            return Refusal(409, "invalid_state")
        if not self.covered(instance_audience=audience):
            return Refusal(409, "audience_exceeded")
        self.instance_audience = audience
        return None

    def set_data_mode(self, caller: str, mode: str) -> Refusal | None:
        refused = self._gate(caller, "manage")
        if refused:
            return refused
        if self.trashed:
            return Refusal(409, "invalid_state")
        if mode == "shared" and not self.covered(data_mode="shared"):
            return Refusal(409, "audience_exceeded")
        self.data_mode = mode
        return None

    def set_account_audience(self, groups: list[str]) -> Refusal | None:
        self.account_audience = frozenset(groups)
        return None

    def admin_grant(self) -> Refusal | None:
        """The generic admin grant API refuses artifacts: sharing has one
        writer, the sharing API (PR #2969 decision 3)."""
        return Refusal(422, "use_artifact_sharing")


# ---------------------------------------------------------------------------
# op generation (symbolic: "owner"/"other" resolve at run time, so a shrunk
# sequence still means something)
# ---------------------------------------------------------------------------

_GROUP_CHOICES = (G1, G2, G3, EVERYONE)
_LEVEL_CHOICES = ("read", "contribute", "manage", "Reader", "commenter", "EDITOR")


def _subset(rng: random.Random, items, p: float = 0.4) -> list:
    return [x for x in items if rng.random() < p]


def gen_op(rng: random.Random) -> dict:
    kind = rng.choices(
        ["share", "transfer", "trash", "restore", "visibility", "audience", "data_mode", "account", "admin_grant"],
        weights=[10, 3, 1, 1, 2, 2, 2, 5, 1],
    )[0]
    who = rng.choice(["owner", "owner", "admin", "other"])
    if kind == "share":
        op: dict[str, Any] = {"op": "share", "caller": rng.choice(["owner", "owner", "admin", "admin", "other"])}
        r = rng.random()
        if r < 0.6:
            r = rng.random()
            op["group_ids"] = (
                [rng.choice(_GROUP_CHOICES)] if r < 0.4 else _subset(rng, _GROUP_CHOICES) if r < 0.9 else []
            )
        r = rng.random()
        if r < 0.5:
            groups = _subset(rng, (G1, G2, G3) if rng.random() < 0.95 else _GROUP_CHOICES)
            op["levels"] = {g: rng.choice(_LEVEL_CHOICES) for g in groups}
            if rng.random() < 0.02:
                op["levels"][rng.choice((G1, G2))] = "owner"
        if rng.random() < 0.25:
            # Mostly groups the request does not otherwise name; now and then
            # a conflicting one (422).
            named = set(op.get("group_ids") or []) | set(op.get("levels") or {})
            pool = _GROUP_CHOICES if rng.random() < 0.1 else [g for g in _GROUP_CHOICES if g not in named]
            op["remove"] = _subset(rng, pool, 0.5) or [rng.choice(_GROUP_CHOICES)]
        if rng.random() < 0.5:
            people = _subset(rng, list(EMAILS.values()), 0.35)
            op["users"] = [[e, rng.choice(_LEVEL_CHOICES)] for e in people]
            if rng.random() < 0.03:
                op["users"].append(["nobody@test.com", "read"])
        return op
    if kind == "transfer":
        return {"op": "transfer", "to": rng.choice(PEOPLE)}
    if kind == "admin_grant":
        return {"op": "admin_grant", "group": rng.choice((G1, G2, G3))}
    if kind in ("trash", "restore"):
        return {"op": kind, "caller": who}
    if kind == "visibility":
        return {"op": "visibility", "caller": who, "value": rng.choice(["instance", "public"])}
    if kind == "audience":
        return {"op": "audience", "caller": who, "value": rng.choice(["everyone", "shared"])}
    if kind == "data_mode":
        return {"op": "data_mode", "caller": who, "value": rng.choice(["shared", "shared", "none"])}
    if rng.random() < 0.5:  # a narrow audience: what traps stored sharing
        return {"op": "account", "groups": [rng.choice((G1, G2, G3))]}
    return {"op": "account", "groups": _subset(rng, (G1, G2, G3, EVERYONE_GROUP), 0.45)}


# ---------------------------------------------------------------------------
# the harness: drives the real system and compares
# ---------------------------------------------------------------------------


class Divergence(AssertionError):
    def __init__(self, step: int, what: str, expected: Any, actual: Any) -> None:
        super().__init__(f"step {step}: {what}: expected {expected!r}, got {actual!r}")
        self.step, self.what = step, what

    @property
    def signature(self) -> str:
        return self.what


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@dataclass
class World:
    client: Any
    reader: dict
    tokens: dict
    group_ids: dict  # symbolic -> real
    account_id: str

    def real_group(self, g: str) -> str:
        return self.group_ids.get(g, g)

    def symbolic_group(self, g: str) -> str:
        return {v: k for k, v in self.group_ids.items()}.get(g, g)


def _error(response) -> str | None:
    try:
        detail = response.json().get("detail")
    except ValueError:
        return None
    if isinstance(detail, dict):
        return detail.get("error")
    return detail if isinstance(detail, str) else None


class Walk:
    def __init__(self, world: World) -> None:
        self.w = world
        self.m = Model()
        c = world.client
        r = c.put(
            f"/api/admin/service-accounts/{world.account_id}/artifact-audience",
            json={"group_ids": [world.real_group(g) for g in sorted(self.m.account_audience)]},
            headers=world.tokens[ADMIN],
        )
        assert r.status_code == 200, r.text
        # Comments closed to plain readers, so `may_comment` tells a
        # Commenter from a Reader.
        # A unique title, so the list probe can find this walk's row by search
        # however many artifacts earlier walks left behind.
        self.title = f"model-walk-{uuid.uuid4().hex}"
        r = c.post(
            "/api/artifacts",
            json={"markdown": "# Doc", "title": self.title, "comments_open": False},
            headers=world.tokens[A],
        )
        assert r.status_code == 201, r.text
        self.id = r.json()["id"]
        self.share_id = r.json()["share_id"]

    def _caller(self, sym: str, rng_pick: int) -> str:
        if sym == "owner":
            return self.m.owner
        if sym == "admin":
            return ADMIN
        others = [p for p in PEOPLE if p != self.m.owner]
        return others[rng_pick % len(others)]

    def discard(self) -> None:
        """Drop the walk's artifact and its grants: every sharing read scans
        all artifact grants, so hundreds of leftover walks slow the next ones."""
        import sqlalchemy as sa

        from src.repositories import artifacts_repo

        with artifacts_repo().engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM resource_grants WHERE resource_type = 'artifact' AND resource_id = :id"),
                {"id": self.id},
            )
            conn.execute(sa.text("DELETE FROM artifacts WHERE id = :id"), {"id": self.id})

    # -- one step --------------------------------------------------------
    def apply(self, step: int, op: dict) -> None:
        w, m, pid = self.w, self.m, self.id
        kind = op["op"]
        caller = self._caller(op.get("caller", "admin"), step)
        tok = w.tokens[caller]
        body: dict[str, Any] | None = None
        if kind == "share":
            body = {}
            if "group_ids" in op:
                body["group_ids"] = [w.real_group(g) for g in op["group_ids"]]
            if "levels" in op:
                body["levels"] = {w.real_group(g): v for g, v in op["levels"].items()}
            if "users" in op:
                body["users"] = [{"email": e, "level": lv} for e, lv in op["users"]]
            if "remove" in op:
                body["remove_group_ids"] = [w.real_group(g) for g in op["remove"]]
            users = [tuple(u) for u in op["users"]] if "users" in op else None
            expected = m.share(caller, op.get("group_ids"), op.get("levels"), users, op.get("remove"))
            method, url = "PUT", f"/api/sharing/artifact/{pid}"
        elif kind == "transfer":
            caller, tok = ADMIN, w.tokens[ADMIN]
            expected = m.transfer(op["to"])
            body = {"new_owner_user_id": op["to"]}
            method, url = "POST", f"/api/admin/artifacts/{pid}/transfer-ownership"
        elif kind == "trash":
            expected = m.trash(caller)
            method, url = "DELETE", f"/api/artifacts/{pid}"
        elif kind == "restore":
            expected = m.restore(caller)
            method, url = "POST", f"/api/artifacts/{pid}/restore"
        elif kind == "visibility":
            expected = m.set_visibility(caller, op["value"])
            body = {"visibility": op["value"]}
            method, url = "PUT", f"/api/artifacts/{pid}/visibility"
        elif kind == "audience":
            expected = m.set_instance_audience(caller, op["value"])
            body = {"instance_audience": op["value"]}
            method, url = "PATCH", f"/api/artifacts/{pid}"
        elif kind == "data_mode":
            expected = m.set_data_mode(caller, op["value"])
            body = {"data_mode": op["value"]}
            if op["value"] == "shared":
                body["data_identity_user_id"] = w.account_id
            method, url = "PUT", f"/api/artifacts/{pid}/data-settings"
        elif kind == "admin_grant":
            caller, tok = ADMIN, w.tokens[ADMIN]
            expected = m.admin_grant()
            body = {"group_id": w.real_group(op["group"]), "resource_type": "artifact", "resource_id": pid}
            method, url = "POST", "/api/admin/grants"
        elif kind == "account":
            caller, tok = ADMIN, w.tokens[ADMIN]
            expected = m.set_account_audience(op["groups"])
            body = {"group_ids": [w.real_group(g) for g in op["groups"]]}
            method, url = "PUT", f"/api/admin/service-accounts/{w.account_id}/artifact-audience"
        else:  # pragma: no cover
            raise AssertionError(kind)
        try:
            r = w.client.request(method, url, json=body, headers=tok)
        except Exception as exc:  # noqa: BLE001 - the TestClient re-raises a server error
            raise Divergence(step, f"{kind} as {caller}: server error", expected, repr(exc)[:300]) from None
        self._check_outcome(step, op, caller, expected, r)
        self._check_state(step)

    def _check_outcome(self, step: int, op: dict, caller: str, expected: Refusal | None, r) -> None:
        if r.status_code >= 500:
            raise Divergence(step, f"{op['op']} as {caller}: server error", expected, (r.status_code, r.text[:300]))
        if expected is None:
            if r.status_code >= 400:
                raise Divergence(
                    step, f"{op['op']} as {caller}: outcome", "applied", (r.status_code, _error(r) or r.text[:200])
                )
        else:
            got = (r.status_code, _error(r))
            if got != (expected.status, expected.error):
                raise Divergence(step, f"{op['op']} as {caller}: outcome", (expected.status, expected.error), got)

    # -- observation -----------------------------------------------------
    def observed_level(self, user: str) -> str | None:
        c, tok, pid = self.w.client, self.w.tokens[user], self.id
        r = c.get(f"/api/artifacts/{pid}/comments", headers=tok)
        if r.status_code == 404:
            return None
        assert r.status_code == 200, r.text
        body = r.json()
        if body["may_moderate"]:
            s = c.get(f"/api/sharing/artifact/{pid}", headers=tok)
            return "owner" if s.status_code == 200 else "manage"
        return "contribute" if body["may_comment"] else "read"

    def observed_in_list(self, user: str) -> bool:
        r = self.w.client.get("/api/artifacts", params={"q": self.title, "limit": 5}, headers=self.w.tokens[user])
        assert r.status_code == 200, r.text
        return any(row["id"] == self.id for row in r.json()["data"])

    def observed_reader(self, user: str) -> str | None:
        """The level the reader host grants this signed-in person (``/meta``)."""
        r = self.w.reader[user].get(f"/p/{self.share_id}/meta", follow_redirects=False)
        if r.status_code == 404:
            return None
        if r.status_code == 200:
            return r.json()["your_level"]
        raise AssertionError(f"reader host answered {r.status_code} for {user}: {r.text[:200]}")

    def observed_sharing(self) -> dict:
        r = self.w.client.get(f"/api/sharing/artifact/{self.id}", headers=self.w.tokens[ADMIN])
        assert r.status_code == 200, r.text
        body = r.json()
        return {
            "read": sorted(self.w.symbolic_group(g) for g in body["group_ids"]),
            "levels": {self.w.symbolic_group(g): v for g, v in sorted((body["levels"] or {}).items())},
            "users": {u["user_id"]: u["level"] for u in body["users"] or []},
        }

    def _check_state(self, step: int) -> None:
        m = self.m
        expected_sharing = {"read": sorted(m.read), "levels": dict(sorted(m.levels.items())), "users": m.users}
        got = self.observed_sharing()
        if got != expected_sharing:
            raise Divergence(step, "sharing state", expected_sharing, got)
        for user in PEOPLE:
            want = m.level(user)
            if m.trashed and want == "contribute":
                want = "read"  # a trashed artifact takes no comments: indistinguishable
            got_level = self.observed_level(user)
            if got_level != want:
                raise Divergence(step, f"effective level of {user}", want, got_level)
            in_list = self.observed_in_list(user)
            if in_list != (m.level(user) is not None):
                raise Divergence(step, f"{user} lists it", m.level(user) is not None, in_list)
            on_reader = self.observed_reader(user)
            if on_reader != m.reader_level(user):
                raise Divergence(step, f"{user}'s level on the reader host", m.reader_level(user), on_reader)


def run_ops(world: World, ops: list[dict]) -> Divergence | None:
    walk = Walk(world)
    try:
        for i, op in enumerate(ops):
            try:
                walk.apply(i, op)
            except Divergence as d:
                return d
        return None
    finally:
        walk.discard()


def shrink(world: World, ops: list[dict], signature: str) -> list[dict]:
    """ddmin-style: drop chunks, then single ops, while the SAME kind of
    divergence (its signature) still reproduces."""

    def fails(candidate: list[dict]) -> bool:
        d = run_ops(world, candidate)
        return d is not None and d.signature == signature

    current = list(ops)
    n = 2
    while len(current) >= 2:
        chunk = max(1, len(current) // n)
        reduced = False
        for start in range(0, len(current), chunk):
            candidate = current[:start] + current[start + chunk :]
            if candidate and fails(candidate):
                current, n, reduced = candidate, max(n - 1, 2), True
                break
        if not reduced:
            if chunk == 1:
                break
            n = min(len(current), n * 2)
    return current


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    # Direct-share notifications are out of scope here and only cost time.
    monkeypatch.setattr("app.api.sharing.notify_new_grantees", lambda *a, **k: None)


@pytest.fixture
def world(state_backend, seeded_app_both) -> World:
    if state_backend != "pg":
        pytest.skip("artifact sharing is Postgres-only (A3 ratchet)")
    from fastapi.testclient import TestClient

    from app.artifacts.reader_auth import VIEWER_COOKIE
    from app.auth.jwt import create_access_token
    from src.artifacts.secrets import mint_viewer_cookie
    from src.grant_scopes import carrier_group_id
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    for uid in (B, C, D):
        users_repo().create(id=uid, email=EMAILS[uid], name=uid.rstrip("1").title())
    group_ids: dict[str, str] = {}
    for sym, name in ((G1, "team-a"), (G2, "team-b"), (G3, "team-c")):
        group_ids[sym] = user_groups_repo().create(name=name)["id"]
        for uid in MEMBERS[sym]:
            user_group_members_repo().add_member(uid, group_ids[sym], source="test")
    group_ids[EVERYONE_GROUP] = carrier_group_id()
    assert group_ids[EVERYONE_GROUP]
    client = seeded_app_both["client"]
    tokens = {uid: _auth(create_access_token(uid, EMAILS[uid])) for uid in PEOPLE}
    tokens[ADMIN] = _auth(seeded_app_both["admin_token"])
    r = client.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-model"}, headers=tokens[ADMIN])
    assert r.status_code == 201, r.text
    reader = {}
    for uid in PEOPLE:
        rc = TestClient(client.app, base_url=READER_BASE)
        rc.cookies.set(f"__Host-{VIEWER_COOKIE}", mint_viewer_cookie(uid, HOST), domain=HOST)
        reader[uid] = rc
    return World(client=client, reader=reader, tokens=tokens, group_ids=group_ids, account_id=r.json()["id"])


def _explore(world: World, *, walks: int, steps: int, seed: int) -> None:
    for n in range(walks):
        rng = random.Random(seed * 100_003 + n)
        ops = [gen_op(rng) for _ in range(steps)]
        if n % 2:
            # Half the walks start with live data under the service account,
            # so the audience rule is exercised from the first step.
            ops = [
                {"op": "account", "groups": [G1, G2, G3]},
                {"op": "data_mode", "caller": "owner", "value": "shared"},
                *ops,
            ]
        found = run_ops(world, ops)
        if os.environ.get("AGNES_ACCESS_MODEL_VERBOSE"):
            print(f"walk {n}: {'DIVERGED ' + str(found) if found else 'ok'}", file=sys.stderr, flush=True)
        if found is None:
            continue
        ops = ops[: found.step + 1]
        minimal = shrink(world, ops, found.signature)
        final = run_ops(world, minimal) or found
        pytest.fail(
            f"access model diverged (walk {n}, seed {seed}): {final}\n"
            f"minimal reproduction ({len(minimal)} ops):\n" + "\n".join(json.dumps(op) for op in minimal),
            pytrace=False,
        )


# A local exploration (``AGNES_ACCESS_MODEL_WALKS`` set) runs as long as it needs.
@pytest.mark.timeout(0 if "AGNES_ACCESS_MODEL_WALKS" in os.environ else 180)
def test_access_model_random_walks(world):
    walks = int(os.environ.get("AGNES_ACCESS_MODEL_WALKS", "20"))
    steps = int(os.environ.get("AGNES_ACCESS_MODEL_STEPS", "12"))
    seed = int(os.environ.get("AGNES_ACCESS_MODEL_SEED", "1"))
    _explore(world, walks=walks, steps=steps, seed=seed)


def _shared(*groups: str) -> list[dict]:
    return [
        {"op": "account", "groups": list(groups)},
        {"op": "data_mode", "caller": "owner", "value": "shared"},
    ]


#: Directed sequences a random walk reaches only rarely, run through the same
#: model + harness. Each names what it pins.
SCENARIOS: dict[str, list[dict]] = {
    # PR #2961 review: group_ids alone is the end state for groups — a group
    # left out loses its Editor role too.
    "group_ids_without_levels_drops_the_role": [
        {"op": "share", "caller": "owner", "group_ids": [G1], "levels": {G1: "manage"}},
        {"op": "share", "caller": "owner", "group_ids": []},
    ],
    # `everyone` can only be a Reader (was a 500).
    "a_role_on_everyone_is_a_clean_422": [
        {"op": "share", "caller": "owner", "group_ids": [EVERYONE], "levels": {EVERYONE: "commenter"}},
        {"op": "share", "caller": "admin", "levels": {EVERYONE: "reader"}},
    ],
    # A levels-only Commenter role reads without any plain grant, and
    # group_ids without that group later takes the role away.
    "a_levels_only_role_reads_and_is_removed_by_group_ids": [
        {"op": "share", "caller": "owner", "levels": {G2: "contribute"}},
        {"op": "share", "caller": "owner", "group_ids": [G1]},
    ],
    # A group an Admin shared that the owner is not in survives an owner PUT
    # that does not name it; re-leveling it upward is refused.
    "an_admin_grant_survives_the_owner": [
        {"op": "share", "caller": "admin", "group_ids": [G3], "levels": {G3: "manage"}},
        {"op": "share", "caller": "owner", "group_ids": [], "levels": {}},
        {"op": "share", "caller": "owner", "levels": {G3: "read"}},
    ],
    # A levels-only PUT that lowers a foreign group's role keeps its plain
    # read grant: an omitted `group_ids` leaves read grants untouched.
    "lowering_a_foreign_role_keeps_its_read": [
        {"op": "share", "caller": "admin", "group_ids": [G3], "levels": {G3: "manage"}},
        {"op": "share", "caller": "owner", "levels": {G3: "commenter"}},
    ],
    # Narrowing is never refused, even with uncovered stored sharing.
    "narrowing_is_never_refused": [
        *_shared(G1, G2, G3),
        {"op": "share", "caller": "owner", "group_ids": [G1, G2], "users": [["dave@test.com", "manage"]]},
        {"op": "account", "groups": [G1]},
        {"op": "share", "caller": "owner", "users": [["dave@test.com", "read"]]},
        {"op": "share", "caller": "owner", "group_ids": [G2]},
        {"op": "share", "caller": "owner", "group_ids": [], "users": []},
    ],
    # Ownership moves: the new owner's direct grant is dropped; the new
    # owner must be covered.
    "transfer_drops_the_new_owners_grant": [
        *_shared(G1, G2),
        {"op": "share", "caller": "owner", "users": [["bob@test.com", "manage"], ["carol@test.com", "read"]]},
        {"op": "transfer", "to": B},
        {"op": "transfer", "to": D},
    ],
    # Adding a group checks the FULL resulting audience, including a group the
    # caller cannot share into and the PUT therefore preserves (was skipped).
    "an_added_group_counts_a_preserved_admin_group": [
        *_shared(G1, G2, G3),
        {"op": "share", "caller": "admin", "group_ids": [G3]},
        {"op": "account", "groups": [G1, G2]},
        {"op": "share", "caller": "owner", "group_ids": [G1]},
    ],
    # The same, when the preserved group is the previous owner's.
    "an_added_group_counts_the_previous_owners_group": [
        *_shared(G1, G2, G3),
        {"op": "share", "caller": "owner", "group_ids": [G1]},
        {"op": "transfer", "to": D},
        {"op": "account", "groups": [G2, G3]},
        {"op": "share", "caller": "owner", "group_ids": [G3]},
    ],
    # Decided (PR #2969 decision 1): a link change is checked against the
    # full audience even when it narrows (public -> instance), unlike a
    # sharing PUT — refused, with the uncovered groups named.
    "a_narrowing_link_change_is_still_checked": [
        {"op": "account", "groups": [G1, G2, EVERYONE_GROUP]},
        {"op": "data_mode", "caller": "owner", "value": "shared"},
        {"op": "visibility", "caller": "owner", "value": "public"},
        {"op": "share", "caller": "owner", "group_ids": [G2]},
        {"op": "account", "groups": [G1]},
        {"op": "visibility", "caller": "owner", "value": "instance"},
    ],
    # PR #2969 decision 2: the owner may remove any group grant — also one
    # an Admin added outside the owner's groups, with a role, and while the
    # account's audience no longer covers it — but may not raise its role.
    "the_owner_removes_an_admin_group": [
        *_shared(G1, G2, G3),
        {"op": "share", "caller": "admin", "group_ids": [G3], "levels": {G3: "contribute"}},
        {"op": "share", "caller": "owner", "group_ids": [G3], "levels": {G3: "manage"}},
        {"op": "account", "groups": [G1]},
        {"op": "share", "caller": "owner", "remove": [G3]},
        {"op": "share", "caller": "owner", "group_ids": [G3]},
    ],
    # PR #2969 decision 3: artifacts are not granted through the admin API.
    "the_admin_grant_api_refuses_an_artifact": [{"op": "admin_grant", "group": G3}],
    # Trashed (PR #2969 decision 4): gone for everyone but the owner and
    # Admins — reader host and API alike — and settings refuse until
    # restored; an Editor cannot restore what they can no longer see.
    "trash_and_restore": [
        {"op": "share", "caller": "owner", "users": [["bob@test.com", "manage"]], "group_ids": [G2]},
        {"op": "visibility", "caller": "owner", "value": "public"},
        {"op": "trash", "caller": "other"},
        {"op": "audience", "caller": "owner", "value": "everyone"},
        {"op": "restore", "caller": "other"},
        {"op": "restore", "caller": "owner"},
        {"op": "audience", "caller": "owner", "value": "everyone"},
    ],
    # A trashed artifact accepts no sharing PUT at all — a grant written
    # while trashed would take effect only on restore, invisible until
    # then. Both an addition and a bare removal are refused; restoring
    # first makes the same write succeed.
    "sharing_a_trashed_artifact_is_refused": [
        *_shared(G1, G2),
        {"op": "trash", "caller": "owner"},
        {"op": "share", "caller": "owner", "group_ids": [G1, G3]},
        {"op": "share", "caller": "owner", "remove": [G1]},
        {"op": "restore", "caller": "owner"},
        {"op": "share", "caller": "owner", "remove": [G1]},
    ],
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_access_model_scenario(world, name):
    found = run_ops(world, SCENARIOS[name])
    assert found is None, str(found)
