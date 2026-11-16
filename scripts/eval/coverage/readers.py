from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.eval.corpus_gen import EVERYONE, load_company
from scripts.eval.corpus_helpers.vocab import slugify

ADMIN = "admin"
SEARCH_LIMIT = 100


@dataclass(frozen=True)
class Reader:
    name: str
    audiences: frozenset[str] | None

    def readable(self, audience_of: Mapping[str, str]) -> Callable[[str], bool]:
        if self.audiences is None:
            return lambda _: True
        allowed = self.audiences
        return lambda doc: audience_of.get(doc) in allowed

    def label(self) -> str:
        if self.audiences is None:
            return "admin (every document)"
        return f"{self.name} ({' + '.join(sorted(self.audiences))})"


def user_audiences(user: Mapping[str, Any]) -> frozenset[str]:
    return frozenset({EVERYONE, *(str(group) for group in user.get("groups") or [])})


def company_readers(company: Mapping[str, Any] | None = None) -> list[Reader]:
    users = (company or load_company())["users"]
    readers = [Reader(ADMIN, None)]
    patterns: set[frozenset[str]] = set()
    for user in sorted(users, key=lambda u: str(u["email"])):
        audiences = user_audiences(user)
        if audiences in patterns:
            continue
        patterns.add(audiences)
        readers.append(Reader(str(user["email"]), audiences))
    return readers


def pick_readers(names: Sequence[str] | None, company: Mapping[str, Any] | None = None) -> list[Reader]:
    readers = company_readers(company)
    if not names:
        return readers
    by_name = {reader.name: reader for reader in readers}
    if ADMIN not in by_name:
        by_name[ADMIN] = Reader(ADMIN, None)
    users = {str(u["email"]): u for u in (company or load_company())["users"]}
    out = []
    for name in names:
        if name in by_name:
            out.append(by_name[name])
        elif name in users:
            out.append(Reader(name, user_audiences(users[name])))
        else:
            raise ValueError(f"no reader {name!r}: use admin or a user email from the company")
    return out


Search = Callable[[str, str, str], Sequence[Mapping[str, Any]]]


def _alias_slug(alias: Any) -> str:
    text = str(alias)
    return slugify(text.split(":", 1)[1] if ":" in text else text)


def live_existence(
    entities: Iterable[tuple[str, Sequence[str], frozenset[str]]],
    search: Search,
    reader: str,
    graph_type: Mapping[str, str] | None = None,
) -> dict[str, bool]:
    found: dict[str, bool] = {}
    for entity, names, forms in entities:
        if entity in found:
            continue
        kind = entity.split(":", 1)[0]
        found[entity] = any(
            _alias_slug(alias) in forms
            for name in names
            for subject in search(reader, (graph_type or {}).get(kind, kind), name)
            for alias in subject.get("aliases") or []
        )
    return found


def http_search(base_url: str, tokens: Mapping[str, str], admin_token: str, transport: Any = None) -> Search:
    import httpx

    def search(reader: str, kind: str, name: str) -> Sequence[Mapping[str, Any]]:
        token = admin_token if reader == ADMIN else tokens[reader]
        with httpx.Client(base_url=base_url, timeout=60.0, transport=transport) as client:
            response = client.post(
                "/api/graph/search",
                json={"type": kind, "q": name, "limit": SEARCH_LIMIT},
                headers={"Authorization": f"Bearer {token}"},
            )
        response.raise_for_status()
        return list(response.json().get("subjects") or [])

    return search
