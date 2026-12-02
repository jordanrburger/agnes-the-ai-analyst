from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from src.brain_pages.audience import DOMAIN_PREFIX, EVERYONE_KEY, brain_from_key


def brain_key_of(artifact_id: str) -> str | None:
    from src.repositories import brain_pages_repo

    return brain_pages_repo().audience_key_of(artifact_id)


def _people(subject: Any) -> list[str]:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.corporate_memory.delivery import _people_behind

    if isinstance(subject, PRINCIPAL_TYPES):
        return _people_behind(subject)
    found = subject.get("id") if isinstance(subject, dict) else None
    return [str(found)] if found else []


def _has_person(subject: Any) -> bool:
    from app.auth.access import reaches_everyone_from_row
    from src.repositories import users_repo

    people = _people(subject)
    rows = [users_repo().get_by_id(person) for person in people]
    return bool(rows) and all(row and reaches_everyone_from_row(row) for row in rows)


def reader_for(subject: Any) -> Callable[[str], bool]:
    from src.corporate_memory.delivery import DeliveryAudience, _granted, audience_for

    answers: dict[str, bool] = {}
    audience: list[DeliveryAudience] = []

    def domain(domain_id: str) -> bool:
        if not audience:
            audience.append(audience_for(subject))
        return _granted(audience[0], domain_id)

    def read(key: str) -> bool:
        if key not in answers:
            brain = brain_from_key(key)
            if brain is None:
                answers[key] = False
            elif brain.domain_id is None:
                answers[key] = _has_person(subject)
            else:
                answers[key] = domain(brain.domain_id)
        return answers[key]

    return read


def brain_read(subject: Any, brain_key: str) -> bool:
    return reader_for(subject)(brain_key)


def readable_brain_ids(subject: Any) -> frozenset[str]:
    from src.brain_pages.sync import enabled
    from src.repositories import brain_pages_repo

    if not enabled():
        return frozenset()
    read = reader_for(subject)
    return frozenset(artifact_id for artifact_id, key in brain_pages_repo().open_artifact_keys().items() if read(key))


def _sharing_for(key: str | None, load: Callable[[], Any]) -> dict[str, Any]:
    from src.db import SYSTEM_EVERYONE_GROUP

    brain = brain_from_key(key or "")
    if brain is None:
        return {"level": "private"}
    if brain.domain_id is None:
        return {"level": "everyone"}
    sharing = load()
    names = list(sharing.domain_group_names(brain.domain_id))
    if sharing.shared_with_everyone(brain.domain_id) or SYSTEM_EVERYONE_GROUP in names:
        return {"level": "everyone"}
    return {"level": "groups", "groups": names} if names else {"level": "private"}


def _domain_sharing_loader() -> Callable[[], Any]:
    from src.corporate_memory.sharing import DomainSharing

    loaded: list[DomainSharing] = []

    def load() -> DomainSharing:
        if not loaded:
            loaded.append(DomainSharing.load())
        return loaded[0]

    return load


def brain_sharing(artifact_id: str) -> dict[str, Any]:
    return _sharing_for(brain_key_of(artifact_id), _domain_sharing_loader())


def brain_sharings(artifact_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    from src.repositories import brain_pages_repo

    wanted = {str(artifact_id) for artifact_id in artifact_ids}
    if not wanted:
        return {}
    keys = brain_pages_repo().open_artifact_keys()
    load = _domain_sharing_loader()
    return {artifact_id: _sharing_for(keys.get(artifact_id), load) for artifact_id in wanted}


def _close(ids: list[str]) -> int:
    from src.repositories import artifacts_repo, brain_pages_repo

    if not ids:
        return 0
    pages = brain_pages_repo()
    for artifact_id in ids:
        pages.set_closed(artifact_id, True)
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        return int(repo.bump_share_generations(conn, ids))


def close_tokens(domain_id: str) -> int:
    from src.repositories import brain_pages_repo

    pages = brain_pages_repo()
    company = pages.open_pages_showing_domain(EVERYONE_KEY, domain_id)
    return _close(sorted({*pages.artifacts_for_key(DOMAIN_PREFIX + domain_id), *company}))


def close_pages_showing(item_ids: Iterable[str]) -> int:
    from src.repositories import brain_pages_repo

    return _close(brain_pages_repo().open_pages_showing_items(sorted({str(i) for i in item_ids})))


def _curates(subject: Any, brain_key: str | None) -> bool:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.corporate_memory.curation import curated_domain_ids

    if brain_key is None or isinstance(subject, PRINCIPAL_TYPES) or not isinstance(subject, dict):
        return False
    if not subject.get("id"):
        return False
    curated = curated_domain_ids(subject)
    if curated is None:
        return True
    brain = brain_from_key(brain_key)
    if brain is None:
        return False
    return bool(curated) if brain.domain_id is None else brain.domain_id in curated


def readable_versions(subject: Any, artifact_id: str, numbers: Iterable[int]) -> frozenset[int]:
    from app.auth.system_users import is_brain_artifact
    from src.repositories import artifacts_repo, brain_pages_repo

    wanted = {int(n) for n in numbers}
    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or not is_brain_artifact(artifact):
        return frozenset(wanted)
    head = int(artifact.get("head_version") or 0)
    if not wanted or _curates(subject, brain_key_of(artifact_id)):
        return frozenset(wanted)
    key = brain_key_of(artifact_id)
    if key is None:
        return frozenset(wanted & {head})
    repo = brain_pages_repo()
    records = {n: repo.page_record(artifact_id, n) for n in wanted}
    shown = {n: {str(i) for i in (record.get("items") or {})} for n, record in records.items() if record is not None}
    kept = _still_in_brain(set().union(*shown.values()), key) if shown else set()
    unrecorded = (wanted & {head}) - shown.keys()
    return frozenset(unrecorded | {n for n, ids in shown.items() if ids <= kept})


def _still_in_brain(item_ids: set[str], key: str) -> set[str]:
    from src.brain_pages.audience import brains_of
    from src.brain_pages.load import org_reader
    from src.corporate_memory.sharing import DomainSharing
    from src.repositories import brain_pages_repo, memory_items_repo

    lineage = brain_pages_repo().active_lineage(sorted(item_ids))
    active = sorted(set().union(*lineage.values())) if lineage else []
    if not active:
        return set()
    rows = memory_items_repo().current_many(active, reader=org_reader())
    sharing = DomainSharing.load()
    placed = {i for i, row in rows.items() if any(b.key == key for b in brains_of(row, sharing))}
    return {root for root, ids in lineage.items() if ids & placed}


def version_readable(subject: Any, artifact_id: str, version: int) -> bool:
    return int(version) in readable_versions(subject, artifact_id, [version])


def version_shown(subject: Any, artifact: dict, version: int | None) -> bool:
    from app.auth.system_users import is_brain_artifact

    if version is None or not is_brain_artifact(artifact):
        return True
    return version_readable(subject, str(artifact["id"]), int(version))


def require_version_shown(subject: Any, artifact: dict, version: int | None) -> None:
    from src.artifacts.errors import NotFound

    if not version_shown(subject, artifact, version):
        raise NotFound(f"no such version: v{version}")
