from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.ledger_access import LEDGER_PREFIXES

log = logging.getLogger(__name__)

SWITCH = "artifact_prepared_numbers"
KEPT_FOR = timedelta(hours=72)
KEY_VERSION = 1
FAILURES_TO_PAUSE = 3
OFFER_AFTER_S = 10
CONSENT_STATES_PREPARED = ("active", "paused_capacity")
_PRIVATE_KEY_PREFIXES = LEDGER_PREFIXES
_BUDGET_CODES = frozenset({"budget_exhausted", "refresh_quota_exhausted"})
_SIGNIN_CODES = frozenset({"reconnect_required", "sign_in_required", "oauth_rejected", "credential_missing"})


def enabled() -> bool:
    from app.switches import switch_value

    try:
        return bool(switch_value(SWITCH))
    except Exception:
        log.warning("prepared numbers: could not read the switch", exc_info=True)
        return False


def require_enabled() -> None:
    if not enabled():
        raise ArtifactError("prepared_numbers_disabled", 404, "prepared numbers are not available on this server")


def vault_stable() -> bool:
    from app.secrets_vault import VaultKeyState, vault_key_state

    return vault_key_state() is VaultKeyState.VALID


def _repo() -> Any:
    from src.repositories import artifact_prepared_numbers_repo

    return artifact_prepared_numbers_repo()


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: Any) -> str | None:
    moment = _aware(value)
    return moment.isoformat() if moment is not None else None


def _digest(material: Any) -> str:
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def source_names(manifest: Any) -> list[str]:
    from src.artifacts import certified_entries

    names = {str(fetch.source) for fetch in getattr(manifest, "fetches", ()) or () if getattr(fetch, "source", None)}
    for query in getattr(manifest, "queries", ()) or ():
        if not certified_entries.reads_inputs(query):
            continue
        definition = certified_entries.current(query).definition or {}
        for spec in definition.get("inputs") or []:
            if isinstance(spec, dict) and spec.get("source"):
                names.add(str(spec["source"]))
    return sorted(names)


def _sources(manifest: Any) -> list[dict]:
    from src import refresh_auth_cache
    from src.repositories import mcp_sources_repo

    repo = mcp_sources_repo()
    found = []
    for name in source_names(manifest):
        row = refresh_auth_cache.mcp_source_by_name(repo, name)
        if row is not None:
            found.append(row)
    return found


def computation_digest(live: Any, artifact: dict) -> str:
    from src.artifacts import certified_entries

    manifest = live.manifest(artifact)
    certified = []
    for query in manifest.queries:
        if query.certified is None:
            continue
        state = certified_entries.current(query)
        definition_hash = (state.certification or certified_entries.pinned(query) or {}).get("definition_hash")
        certified.append(
            {"name": query.name, "query": certified_entries.query_id(query), "definition": definition_hash}
        )
    return _digest({"manifest": manifest.hash, "certified": certified})


def credential_identity(artifact: dict, manifest: Any, user_id: str) -> tuple[str | None, list[str]]:
    from src.artifacts.fetch_live import credential_identity as identity_of

    sources = _sources(manifest)
    if not sources:
        return None, []
    parts = {str(source["id"]): identity_of(source, user_id) for source in sources}
    return _digest(parts), sorted(parts)


def _signed_out(manifest: Any, user_id: str) -> bool:
    from src.repositories import mcp_user_oauth_tokens_repo

    tokens = mcp_user_oauth_tokens_repo()
    for source in _sources(manifest):
        if (source.get("auth_method") or "").lower() != "oauth":
            continue
        row = tokens.get(source["id"], user_id)
        if row is None or row.get("rejected_at"):
            return True
    return False


def binding_digest(live: Any, artifact: dict, credential: str | None) -> str:
    manifest = live.manifest(artifact)
    return _digest(
        {
            "share_generation": int(artifact.get("share_generation") or 0),
            "data_generation": int(artifact.get("data_generation") or 0),
            "data_mode": artifact.get("data_mode") or "none",
            "data_identity": artifact.get("data_identity_user_id"),
            "manifest": manifest.hash,
            "credential": credential,
        }
    )


def _aad(artifact_id: str, user_id: str, generation: int, binding: str) -> bytes:
    return f"{artifact_id}|{user_id}|{int(generation)}|{binding}".encode()


def _wrap(key: bytes) -> bytes:
    from app.secrets_vault import encrypt_secret

    return encrypt_secret(base64.b64encode(key).decode("ascii"))


def _unwrap(wrapped: bytes) -> bytes:
    from app.secrets_vault import decrypt_secret

    return base64.b64decode(decrypt_secret(bytes(wrapped)))


def seal(plaintext: bytes, key: bytes, aad: bytes) -> tuple[bytes, bytes]:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    return nonce, AESGCM(key).encrypt(nonce, zlib.compress(plaintext), aad)


def unseal(nonce: bytes, ciphertext: bytes, key: bytes, aad: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return zlib.decompress(AESGCM(key).decrypt(bytes(nonce), bytes(ciphertext), aad))


def reader_presence_refusal(claims: dict | None, user: Any, request: Any = None) -> str | None:
    from app.artifacts.access import real_person
    from app.artifacts.reader_auth import person_origin
    from src.source_access.principal import is_view_as

    claims = claims or {}
    binding = claims.get("bnd")
    if not isinstance(user, dict) or not user.get("id") or real_person(user) is None:
        return "a signed-in person"
    if claims.get("vas") or is_view_as(user):
        return "not while viewing as another person"
    if not isinstance(binding, dict) or binding.get("sb") not in ("cookie", "code"):
        return "a browser session"
    if binding.get("sb") == "code" and binding.get("pur") != "view":
        return "a browser session"
    admin = binding.get("sadm") if binding.get("sb") == "cookie" else binding.get("cadm")
    if str(admin or "") != str(user["id"]):
        return "not while viewing as another person"
    if not person_origin(binding.get("org")):
        return "a browser session"
    if request is not None:
        from app.auth.session_binding import request_chat_session_id

        if request_chat_session_id(request, user) is not None:
            return "a browser session"
    return None


def main_origin_person(request: Any, user: Any) -> str | None:
    from app.artifacts.reader_auth import interactive_self, origin_credential, person_origin
    from app.auth.session_binding import request_chat_session_id

    person = interactive_self(request, user)
    if person is None or not person_origin(origin_credential(request)):
        return None
    if request_chat_session_id(request, user) is not None:
        return None
    return person


def require_reader_presence(claims: dict | None, user: Any, request: Any = None) -> None:
    refusal = reader_presence_refusal(claims, user, request)
    if refusal is not None:
        raise ArtifactError(
            "prepared_numbers_reader_only",
            403,
            "prepared numbers are only for the reader themself, in their own signed-in browser",
        )


def granted_reader(user: Any, artifact: dict | None) -> bool:
    from app.artifacts.access import at_least, effective_level
    from app.artifacts.reader_auth import _without_admin

    if artifact is None or artifact.get("status") == "trashed":
        return False
    return at_least(effective_level(_without_admin(user), artifact), "read")


def may_consent_on_reader_host(ctx: Any) -> bool:
    from app.artifacts.reader_auth import person_origin

    binding = ctx.binding
    actor = ctx.actor
    return (
        actor is not None
        and not ctx.read_only
        and isinstance(binding, dict)
        and binding.get("sb") == "cookie"
        and bool(actor.get("id"))
        and str(binding.get("sadm") or "") == str(actor.get("id"))
        and person_origin(binding.get("org"))
    )


def _per_reader(artifact: dict) -> bool:
    return (artifact.get("data_mode") or "none") == "viewer"


def availability(artifact: dict) -> str | None:
    if not enabled():
        return "prepared_numbers_disabled"
    if not _per_reader(artifact):
        return "not_per_reader"
    if not vault_stable():
        return "vault_key_unstable"
    return None


def state_of(live: Any, artifact: dict, user_id: str) -> dict[str, Any]:
    unavailable = availability(artifact)
    if unavailable is not None:
        return {"available": False, "reason": unavailable, "consent": False, "state": None}
    consent = _repo().get_consent(str(artifact["id"]), user_id)
    if consent is None:
        return {"available": True, "reason": None, "consent": False, "state": None, "offer_after_s": OFFER_AFTER_S}
    consent = _reconcile(live, artifact, consent)
    result = _repo().get_result(str(artifact["id"]), user_id) if consent is not None else None
    if consent is None:
        return {"available": True, "reason": None, "consent": False, "state": None, "offer_after_s": OFFER_AFTER_S}
    kept = result is not None and _still_valid(result, consent)
    return {
        "available": True,
        "reason": None,
        "consent": True,
        "state": consent["state"],
        "prepared_at": _iso(result["computed_at"]) if kept else None,
        "expires_at": _iso(result["expires_at"]) if kept else None,
        "last_error_code": consent.get("last_error_code"),
        "offer_after_s": OFFER_AFTER_S,
    }


def _still_valid(result: dict, consent: dict, now: datetime | None = None) -> bool:
    now = now or _now()
    expires = _aware(result.get("expires_at"))
    computed = _aware(result.get("computed_at"))
    return (
        expires is not None
        and computed is not None
        and now < expires
        and now < computed + KEPT_FOR
        and int(result.get("consent_generation") or 0) == int(consent["generation"])
    )


def _reconcile(live: Any, artifact: dict, consent: dict) -> dict | None:
    if consent["state"] == "needs_reconsent":
        return consent
    try:
        manifest = live.manifest(artifact)
        digest = computation_digest(live, artifact)
        credential, _ = credential_identity(artifact, manifest, str(consent["user_id"]))
    except Exception:
        log.warning("prepared numbers: could not check the computation of %s", artifact.get("id"), exc_info=True)
        return consent
    mode = artifact.get("data_mode") or "none"
    if (
        digest == consent["computation_digest"]
        and mode == consent["data_mode"]
        and credential == consent.get("credential_identity")
    ):
        return consent
    same_computation = digest == consent["computation_digest"] and mode == consent["data_mode"]
    if same_computation and _signed_out(manifest, str(consent["user_id"])):
        if _repo().set_state(str(artifact["id"]), str(consent["user_id"]), int(consent["generation"]), "paused_signin"):
            return {**consent, "state": "paused_signin"}
        return consent
    code = "computation_changed" if not same_computation else "binding_changed"
    _repo().set_state(
        str(artifact["id"]),
        str(consent["user_id"]),
        int(consent["generation"]),
        "needs_reconsent",
        error_code=code,
        drop_result=True,
    )
    return {**consent, "state": "needs_reconsent", "last_error_code": code}


def give_consent(live: Any, artifact: dict, user: dict, *, surface: str) -> dict[str, Any]:
    require_enabled()
    if not _per_reader(artifact):
        raise ArtifactError("not_per_reader", 409, "only a report where each reader sees their own data can do this")
    if not vault_stable():
        raise ArtifactError(
            "vault_key_unstable",
            409,
            "this server has no stable encryption key, so it cannot keep numbers safely across a restart",
            hint="an administrator sets AGNES_VAULT_KEY",
        )
    manifest = live.manifest(artifact)
    if not manifest.queries:
        raise ArtifactError("no_queries", 409, "this report has no numbers to keep")
    user_id = str(user["id"])
    credential, source_ids = credential_identity(artifact, manifest, user_id)
    consent = _repo().give_consent(
        artifact_id=str(artifact["id"]),
        user_id=user_id,
        computation_digest=computation_digest(live, artifact),
        data_mode=artifact.get("data_mode") or "none",
        credential_identity=credential,
        source_ids=source_ids,
        now=_now(),
    )
    _audit(
        user_id,
        "artifact.prepared_numbers.consent_on",
        artifact,
        {"generation": consent["generation"], "surface": surface},
    )
    try:
        keep(
            live,
            artifact,
            user,
            capture(live, artifact, user),
            generation=int(consent["generation"]),
            digest=consent["computation_digest"],
        )
    except Exception:
        log.warning("prepared numbers: could not keep the numbers shown when consent was given", exc_info=True)
    return consent


def withdraw(artifact: dict, user_id: str, *, surface: str) -> bool:
    gone = bool(_repo().withdraw(str(artifact["id"]), user_id))
    if gone:
        _audit(user_id, "artifact.prepared_numbers.consent_off", artifact, {"surface": surface})
    return gone


def withdraw_all(user_id: str, *, surface: str) -> int:
    count = int(_repo().withdraw_all_for_user(user_id))
    if count:
        _audit(user_id, "artifact.prepared_numbers.consent_off", None, {"surface": surface, "count": count})
    return count


def source_disconnected(user_id: str, source_id: str) -> None:
    try:
        from src.repositories import use_pg

        if not use_pg():
            return
        count = int(_repo().withdraw_for_source(user_id, source_id))
    except Exception:
        log.warning("prepared numbers: could not switch off after a disconnect", exc_info=True)
        return
    if count:
        _audit(user_id, "artifact.prepared_numbers.consent_off", None, {"surface": "disconnect", "count": count})


def _audit(user_id: str, action: str, artifact: dict | None, params: dict[str, Any]) -> None:
    from src.audit_helpers import log_safe

    resource = f"artifact:{artifact['id']}" if artifact is not None else f"user:{user_id}"
    log_safe(user_id=user_id, action=action, resource=resource, params=params)


def capture(live: Any, artifact: dict, viewer: dict) -> dict[str, Any] | None:
    from src.artifacts import certified_input_live

    cached = live._viewer_cached(artifact, viewer)
    if not cached:
        return None
    staged = {
        name: _with_rows_marker(entry, certified_input_live.ROWS_OF)
        for name, entry in (cached.get("results") or {}).items()
    }
    filled = live._with_rows(artifact, viewer, staged)
    results = {}
    for name, entry in filled.items():
        if not isinstance(entry, dict) or "rows" not in entry or certified_input_live.ROWS_OF in entry:
            continue
        results[name] = entry
    if not results:
        return None
    return {
        "refreshed_at": cached.get("refreshed_at"),
        "enforcement_mode": cached.get("enforcement_mode"),
        "results": results,
    }


def _with_rows_marker(entry: Any, marker: str) -> Any:
    if isinstance(entry, dict) and "rows" not in entry and marker not in entry and entry.get("run_id"):
        return {**entry, marker: entry["run_id"]}
    return entry


def _computed_at(captured: dict) -> datetime:
    stamps = [
        _aware(entry.get("refreshed_at"))
        for entry in (captured.get("results") or {}).values()
        if isinstance(entry, dict) and entry.get("refreshed_at")
    ]
    stamps = [stamp for stamp in stamps if stamp is not None]
    return min(stamps) if stamps else _now()


def keep(
    live: Any,
    artifact: dict,
    viewer: dict,
    captured: dict[str, Any] | None,
    *,
    generation: int | None = None,
    digest: str | None = None,
) -> bool:
    if captured is None or not enabled() or not _per_reader(artifact) or not vault_stable():
        return False
    user_id = str(viewer["id"])
    repo = _repo()
    consent = repo.get_consent(str(artifact["id"]), user_id)
    if consent is None or consent["state"] == "needs_reconsent":
        return False
    consent = _reconcile(live, artifact, consent)
    if consent is None or consent["state"] == "needs_reconsent":
        return False
    if generation is not None and int(consent["generation"]) != int(generation):
        return False
    if digest is not None and consent["computation_digest"] != digest:
        return False
    computed_at = _computed_at(captured)
    expires_at = computed_at + KEPT_FOR
    if expires_at <= _now():
        return False
    plaintext = json.dumps(captured, allow_nan=False, default=str).encode("utf-8")
    cap = live._viewer_cache_cap()
    if cap and len(plaintext) > cap:
        log.info("prepared numbers: a result of %s is over the per-reader cap and is not kept", artifact.get("id"))
        return False
    manifest = live.manifest(artifact)
    credential, _ = credential_identity(artifact, manifest, user_id)
    binding = binding_digest(live, artifact, credential)
    gen = int(consent["generation"])
    existing = repo.result_key(str(artifact["id"]), user_id, gen)
    key = _unwrap(existing[0]) if existing is not None else os.urandom(32)
    wrapped = existing[0] if existing is not None else _wrap(key)
    nonce, ciphertext = seal(plaintext, key, _aad(str(artifact["id"]), user_id, gen, binding))
    with repo.engine.begin() as conn:
        locked = repo.lock_consent(conn, str(artifact["id"]), user_id)
        if (
            locked is None
            or int(locked["generation"]) != gen
            or locked["state"] == "needs_reconsent"
            or locked["computation_digest"] != consent["computation_digest"]
        ):
            return False
        if not enabled():
            return False
        repo.write_result(
            conn,
            artifact_id=str(artifact["id"]),
            user_id=user_id,
            generation=gen,
            binding_digest=binding,
            wrapped_key=wrapped,
            key_version=KEY_VERSION,
            nonce=nonce,
            ciphertext=ciphertext,
            computed_at=computed_at,
            expires_at=expires_at,
        )
    return True


def manifest_flag(artifact: dict, claims: dict | None, user: Any, request: Any = None) -> dict[str, Any] | None:
    try:
        if not enabled() or not _per_reader(artifact) or not isinstance(user, dict):
            return None
        if reader_presence_refusal(claims, user, request) is not None:
            return None
        from src.repositories import use_pg

        if not use_pg():
            return None
        consent = _repo().get_consent(str(artifact["id"]), str(user["id"]))
        granted = granted_reader(user, artifact)
    except Exception:
        log.warning("prepared numbers: could not read a reader's consent", exc_info=True)
        return None
    if not granted and consent is None:
        return None
    flag: dict[str, Any] = {
        "available": vault_stable(),
        "consent": consent is not None,
        "state": consent["state"] if consent is not None else None,
        "offer_after_s": OFFER_AFTER_S,
    }
    if not granted:
        flag["manage_url"] = manage_url()
    return flag


def manage_url() -> str:
    from app.artifacts.headers import main_origin

    return f"{main_origin()}/me/prepared-numbers"


def reader_host_state(live: Any, artifact: dict, user: dict, consent_url: str) -> dict[str, Any]:
    if not granted_reader(user, artifact):
        consent = _repo().get_consent(str(artifact["id"]), str(user["id"])) if enabled() else None
        if consent is None:
            return {"available": False, "reason": "not_granted", "consent": False, "state": None}
        return {
            "available": True,
            "reason": "not_granted",
            "consent": True,
            "state": consent["state"],
            "consent_url": manage_url(),
        }
    return {**state_of(live, artifact, str(user["id"])), "consent_url": consent_url}


def keep_after_open(live: Any, artifact: dict, viewer: Any, claims: dict | None = None, request: Any = None) -> None:
    if not isinstance(viewer, dict) or not viewer.get("id"):
        return
    if reader_presence_refusal(claims, viewer, request) is not None:
        return
    try:
        if not enabled() or not _per_reader(artifact):
            return
        from src.repositories import use_pg

        if not use_pg():
            return
        consent = _repo().record_open(str(artifact["id"]), str(viewer["id"]), _now())
        if consent is None:
            return
        keep(live, artifact, viewer, capture(live, artifact, viewer))
    except Exception:
        log.warning("prepared numbers: could not keep the numbers of an open", exc_info=True)


def record_open(artifact: dict, user_id: str) -> None:
    try:
        from src.repositories import use_pg

        if enabled() and use_pg():
            _repo().record_open(str(artifact["id"]), user_id, _now())
    except Exception:
        log.warning("prepared numbers: could not record an open", exc_info=True)


def take(live: Any, artifact: dict, user: dict) -> dict[str, Any] | None:
    require_enabled()
    if not _per_reader(artifact):
        return None
    user_id = str(user["id"])
    repo = _repo()
    consent = repo.record_open(str(artifact["id"]), user_id, _now())
    if consent is None:
        return None
    consent = _reconcile(live, artifact, consent)
    if consent is None or consent["state"] == "needs_reconsent":
        return None
    result = repo.get_result(str(artifact["id"]), user_id)
    if result is None or not _still_valid(result, consent):
        return None
    manifest = live.manifest(artifact)
    credential, _ = credential_identity(artifact, manifest, user_id)
    binding = binding_digest(live, artifact, credential)
    if result["binding_digest"] != binding:
        return None
    try:
        key = _unwrap(result["wrapped_key"])
        plaintext = unseal(
            result["nonce"],
            result["ciphertext"],
            key,
            _aad(str(artifact["id"]), user_id, int(result["consent_generation"]), binding),
        )
        captured = json.loads(plaintext)
    except Exception:
        log.warning("prepared numbers: a kept result of %s could not be opened", artifact.get("id"))
        repo.delete_result(str(artifact["id"]), user_id)
        return None
    live.refuse_view_as_passthrough(artifact, user)
    if live._valid_viewer_catalog(artifact, captured) is None:
        return None
    kept_until = _iso(result["expires_at"])
    results = {
        name: ({**entry, "expires_at": kept_until} if entry.get("expires_at") else entry)
        for name, entry in (captured.get("results") or {}).items()
        if isinstance(entry, dict) and isinstance(entry.get("rows"), list)
    }
    if not results:
        return None
    served = live._served_results(artifact, manifest, user, results, prepared=True)
    _audit(user_id, "artifact.prepared_numbers.read", artifact, {"queries": len(served)})
    return {
        "prepared_at": _iso(result["computed_at"]),
        "expires_at": _iso(result["expires_at"]),
        "results": served,
    }


class _PreparationStore:
    def __init__(self, shared: Any) -> None:
        from app.coordination.memory import MemoryCoordinationBackend

        self._shared = shared
        self._own = MemoryCoordinationBackend()

    def _for(self, key: str) -> Any:
        return self._own if str(key).startswith(_PRIVATE_KEY_PREFIXES) else self._shared

    def kv_set(self, key: str, value: str, *, ttl_s: int) -> None:
        self._for(key).kv_set(key, value, ttl_s=ttl_s)

    def kv_get(self, key: str) -> Any:
        return self._for(key).kv_get(key)

    def kv_get_many(self, keys: list[str]) -> list[Any]:
        return [self.kv_get(key) for key in keys]

    def kv_delete(self, key: str) -> Any:
        return self._for(key).kv_delete(key)

    def private_keys(self) -> int:
        return len(getattr(self._own, "_kv", {}) or {})

    def __getattr__(self, name: str) -> Any:
        return getattr(self._shared, name)


def preparation_service() -> Any:
    from app.coordination.factory import coordination
    from app.instance_config import artifacts_limits
    from src.artifacts import ledger_access
    from src.artifacts.live_data import LiveDataService
    from src.artifacts.query_runner import CatalogRunner
    from src.artifacts.store import artifacts_object_store
    from src.repositories import artifact_data_repo, artifacts_repo

    return LiveDataService(
        repo=artifacts_repo(),
        data_repo=artifact_data_repo(),
        store=artifacts_object_store(),
        runner=CatalogRunner(),
        cache=ledger_access.counted(_PreparationStore(coordination()), "prepared_numbers"),
        limits=artifacts_limits(),
    )


@dataclass
class PreparationAuthority:
    artifact_id: str
    user_id: str
    generation: int
    digest: str
    refused: str | None = None
    allowance: int | None = None
    spent: Any = None
    over_capacity: bool = False

    def within_allowance(self) -> bool:
        if self.allowance is None or self.spent is None:
            return True
        if int(self.spent()) >= self.allowance:
            self.over_capacity = True
            return False
        return True

    def holds(self) -> bool:
        if self.refused is not None:
            return False
        try:
            consent = _repo().get_consent(self.artifact_id, self.user_id) if enabled() else None
        except Exception:
            log.warning("prepared numbers: could not confirm a preparation's consent", exc_info=True)
            consent = None
        if (
            consent is None
            or int(consent["generation"]) != self.generation
            or consent["computation_digest"] != self.digest
            or consent["state"] not in CONSENT_STATES_PREPARED
        ):
            self.refused = "consent_withdrawn"
            return False
        return True

    def admits_call(self) -> bool:
        return self.within_allowance() and self.holds()

    def proceed(self) -> bool:
        return self.holds()

    def stopped(self) -> bool:
        return not self.holds()

    def confirm(self) -> bool:
        return self.holds()

    def committed(self, name: str) -> None:
        return None


def budget_keys(artifact_id: str, manifest: Any) -> list[str]:
    from src.artifacts import certified_entries
    from src.semantic.certified_query_inputs import via

    keys = [artifact_id]
    for query in getattr(manifest, "queries", ()) or ():
        if not certified_entries.reads_inputs(query):
            continue
        definition = certified_entries.current(query).definition or {}
        if definition.get("id"):
            keys.append(via(str(definition["id"])))
    return list(dict.fromkeys(keys))


def _calls_today(keys: list[str]) -> int:
    from src.artifacts.mcp_fetch import BUDGET_SCOPE, _budget_day
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    day = _budget_day()
    total = 0
    for key in keys:
        try:
            total += int(repo.read_counter(BUDGET_SCOPE, key, day) or 0)
        except Exception:
            log.warning("prepared numbers: could not read a call counter", exc_info=True)
    return total


def _error_codes(results: dict[str, Any]) -> set[str]:
    codes = set()
    for entry in results.values():
        if not isinstance(entry, dict):
            continue
        for key in ("error_code", "reason"):
            if isinstance(entry.get(key), str):
                codes.add(entry[key])
        refusal = entry.get("refusal")
        if isinstance(refusal, dict) and isinstance(refusal.get("kind"), str):
            codes.add(refusal["kind"])
    return codes


def _usable(results: dict[str, Any]) -> bool:
    return any(
        isinstance(entry, dict) and isinstance(entry.get("rows"), list) and not entry.get("error")
        for entry in results.values()
    )


PREPARED_CALLS_SCOPE = "prepared_calls"


def prepared_calls_today(artifact_id: str, day: str) -> int:
    from src.repositories import artifacts_repo

    try:
        return int(artifacts_repo().read_counter(PREPARED_CALLS_SCOPE, artifact_id, day) or 0)
    except Exception:
        return 0


def _charge_prepared_calls(artifact_id: str, day: str, calls: int) -> None:
    if calls <= 0:
        return
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.bump_counter(conn, PREPARED_CALLS_SCOPE, artifact_id, day, amount=int(calls))


def prepare(artifact_id: str, user_id: str, generation: int, *, day: str) -> dict[str, Any]:
    import time

    started = time.monotonic()

    def outcome(status: str, code: str | None = None, **extra: Any) -> dict[str, Any]:
        return {
            "status": status,
            "error_code": code,
            "duration_ms": int((time.monotonic() - started) * 1000),
            **{key: int(value) for key, value in extra.items()},
        }

    if not enabled():
        return outcome("skipped", "prepared_numbers_disabled")
    repo = _repo()
    consent = repo.get_consent(artifact_id, user_id)
    if consent is None or int(consent["generation"]) != int(generation):
        return outcome("skipped", "consent_withdrawn")
    if consent["state"] not in CONSENT_STATES_PREPARED:
        return outcome("skipped", consent["state"])
    from src.repositories import artifacts_repo, users_repo

    artifact = artifacts_repo().get(artifact_id)
    user = users_repo().get_by_id(user_id)
    stop = _access_lost(artifact, user)
    if stop is not None:
        repo.withdraw(artifact_id, user_id)
        _audit(user_id, "artifact.prepared_numbers.consent_off", artifact, {"surface": "preparation", "reason": stop})
        return outcome("stopped", stop)
    assert artifact is not None and user is not None
    from src.artifacts import code_review
    from src.artifacts.code_review import reader_view

    artifact = reader_view(artifact)
    live = preparation_service()
    consent = _reconcile(live, artifact, consent)
    if consent is None or consent["state"] not in CONSENT_STATES_PREPARED:
        return outcome("skipped", (consent or {}).get("state") or "consent_withdrawn")
    if code_review.viewer_hold(artifact, artifact.get("head_version"), schedule=False):
        return outcome("skipped", "held")
    manifest = live.manifest(artifact)
    if _signed_out(manifest, user_id):
        repo.set_state(artifact_id, user_id, int(generation), "paused_signin", error_code="signed_out")
        return outcome("skipped", "signed_out")
    keys = budget_keys(artifact_id, manifest)
    before = _calls_today(keys)
    already = prepared_calls_today(artifact_id, day)
    authority = PreparationAuthority(
        artifact_id,
        user_id,
        int(generation),
        consent["computation_digest"],
        allowance=_call_cap(artifact_id) if source_names(manifest) else None,
        spent=lambda: already + max(0, _calls_today(keys) - before),
    )
    if not authority.within_allowance():
        repo.set_state(artifact_id, user_id, int(generation), "paused_capacity", error_code="capacity")
        return outcome("skipped", "capacity")
    viewer = dict(user)
    from src.request_memo import without_request_memo

    error: str | None = None
    results: dict[str, Any] = {}
    try:
        with without_request_memo():
            answer = live.refresh_viewer(artifact, viewer=viewer, join_running=False, watch=authority)
        results = (answer or {}).get("results") or {}
    except ArtifactError as exc:
        error = exc.code
    except Exception:
        log.warning("prepared numbers: a preparation of %s failed", artifact_id, exc_info=True)
        error = "preparation_failed"
    calls = max(0, _calls_today(keys) - before)
    _charge_prepared_calls(artifact_id, day, calls)
    if authority.refused is not None or not authority.holds():
        return outcome("stopped", "consent_withdrawn", calls=calls)
    if authority.over_capacity:
        repo.set_state(artifact_id, user_id, int(generation), "paused_capacity", error_code="capacity")
        return outcome("stopped", "capacity", calls=calls)
    codes = _error_codes(results) | ({error} if error else set())
    kept = False
    if error is None and _usable(results):
        kept = keep(
            live, artifact, viewer, capture(live, artifact, viewer), generation=int(generation), digest=authority.digest
        )
    ok = kept
    if codes & _BUDGET_CODES:
        state, code = "paused_budget", "budget_exhausted"
    elif codes & _SIGNIN_CODES:
        state, code = "paused_signin", "signed_out"
    elif ok:
        state, code = "active", None
    else:
        failures = int(consent.get("failure_count") or 0) + 1
        state = "paused_failures" if failures >= FAILURES_TO_PAUSE else "active"
        code = error or "preparation_failed"
    repo.record_preparation(
        artifact_id, user_id, int(generation), ok=ok, state=state, error_code=code, call_count=calls, now=_now()
    )
    _audit(
        user_id,
        "artifact.prepared_numbers.prepare",
        artifact,
        {"ok": ok, "error_code": code, "calls": calls, "queries": len(results)},
    )
    return outcome("prepared" if ok else "failed", code, calls=calls, queries=len(results))


def _access_lost(artifact: dict | None, user: dict | None) -> str | None:
    from app.artifacts.access import at_least
    from app.artifacts.reader_auth import account_usable, reader_level

    if artifact is None or artifact.get("status") == "trashed":
        return "report_gone"
    if user is None or not account_usable(user):
        return "account_inactive"
    if not at_least(reader_level(user, artifact), "read"):
        return "access_lost"
    return None


@dataclass(frozen=True)
class Candidate:
    artifact_id: str
    user_id: str
    generation: int
    last_open_at: datetime | None
    reserve: int


def working_days_between(start: datetime, end: datetime, zone: Any) -> int:
    first = start.astimezone(zone).date()
    last = end.astimezone(zone).date()
    if last <= first:
        return 0
    count = 0
    day = first + timedelta(days=1)
    while day < last:
        if day.weekday() < 5:
            count += 1
        day += timedelta(days=1)
    return count


def plan(
    consents: list[dict],
    *,
    now: datetime,
    zone: Any,
    inactive_days: int,
    cap_for: Any,
    used_for: Any,
    unmeasured_for: Any = None,
) -> tuple[list[Candidate], list[Candidate], list[dict]]:
    eligible: list[Candidate] = []
    inactive: list[dict] = []
    for consent in consents:
        if consent["state"] not in CONSENT_STATES_PREPARED:
            continue
        opened = _aware(consent.get("last_open_at"))
        if opened is None or working_days_between(opened, now, zone) >= inactive_days:
            inactive.append(consent)
            continue
        eligible.append(
            Candidate(
                artifact_id=str(consent["artifact_id"]),
                user_id=str(consent["user_id"]),
                generation=int(consent["generation"]),
                last_open_at=opened,
                reserve=_reserve(consent, unmeasured_for),
            )
        )
    eligible.sort(key=lambda c: c.last_open_at or datetime.min.replace(tzinfo=UTC), reverse=True)
    chosen: list[Candidate] = []
    skipped: list[Candidate] = []
    reserved: dict[str, int] = {}
    for candidate in eligible:
        cap = cap_for(candidate.artifact_id)
        used = reserved.setdefault(candidate.artifact_id, int(used_for(candidate.artifact_id)))
        if cap is not None and used + candidate.reserve > int(cap):
            skipped.append(candidate)
            continue
        reserved[candidate.artifact_id] = used + candidate.reserve
        chosen.append(candidate)
    return chosen, skipped, inactive


def _reserve(consent: dict, unmeasured_for: Any) -> int:
    measured = consent.get("last_call_count")
    if measured is not None and int(measured) > 0:
        return int(measured)
    if unmeasured_for is None:
        return int(measured or 0)
    return int(unmeasured_for(str(consent["artifact_id"])))


def unmeasured_reserve(artifact_id: str) -> int:
    from app.instance_config import artifacts_limits
    from src.artifacts import certified_entries
    from src.artifacts.live_data import live_data_service
    from src.artifacts.mcp_fetch import fetch_limits
    from src.repositories import artifacts_repo

    pages = max(1, int(fetch_limits(artifacts_limits()).max_pages))
    try:
        artifact = artifacts_repo().get(artifact_id)
        manifest = live_data_service().manifest(artifact) if artifact is not None else None
    except Exception:
        manifest = None
    if manifest is None:
        return pages
    calls = len(getattr(manifest, "fetches", ()) or ())
    for query in manifest.queries:
        if certified_entries.reads_inputs(query):
            calls += len((certified_entries.current(query).definition or {}).get("inputs") or [])
    return pages * calls


def window(now: datetime) -> tuple[bool, str, Any]:
    from zoneinfo import ZoneInfo

    from app.instance_config import get_value

    name = str(get_value("artifacts", "prepared_numbers", "timezone", default="UTC") or "UTC")
    try:
        zone = ZoneInfo(name)
    except Exception:
        zone = ZoneInfo("UTC")
    start = str(get_value("artifacts", "prepared_numbers", "window_start", default="05:00") or "05:00")
    try:
        hour, minute = (int(part) for part in start.split(":", 1))
    except ValueError:
        hour, minute = 5, 0
    local = now.astimezone(zone)
    opens = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    inside = local.weekday() < 5 and opens <= local < opens + timedelta(hours=2)
    return inside, local.date().isoformat(), zone


def inactive_working_days() -> int:
    from app.instance_config import get_value

    try:
        return max(1, min(30, int(get_value("artifacts", "prepared_numbers", "inactive_working_days", default=3))))
    except (TypeError, ValueError):
        return 3


def _call_cap(artifact_id: str) -> int | None:
    from app.instance_config import artifacts_limits
    from src.artifacts.mcp_fetch import fetch_limits

    daily = int(fetch_limits(artifacts_limits()).max_calls_per_day)
    return None if daily <= 0 else daily // 2


def sweep(now: datetime | None = None) -> dict[str, int]:
    now = now or _now()
    repo = _repo()
    if not enabled():
        return {"withdrawn": int(repo.withdraw_everything()) if repo.has_any() else 0}
    expired = int(repo.delete_expired(now))
    dropped = int(repo.withdraw_unservable())
    from src.repositories import artifacts_repo, users_repo

    artifacts_by_id: dict[str, Any] = {}
    users_by_id: dict[str, Any] = {}
    after: tuple[str, str] | None = None
    while True:
        page = repo.consent_page(after, SWEEP_PAGE)
        if not page:
            break
        for consent in page:
            artifact_id, user_id = str(consent["artifact_id"]), str(consent["user_id"])
            if artifact_id not in artifacts_by_id:
                artifacts_by_id[artifact_id] = artifacts_repo().get(artifact_id)
            if user_id not in users_by_id:
                users_by_id[user_id] = users_repo().get_by_id(user_id)
            if _access_lost(artifacts_by_id[artifact_id], users_by_id[user_id]) is not None:
                repo.withdraw(artifact_id, user_id)
                dropped += 1
        after = (str(page[-1]["artifact_id"]), str(page[-1]["user_id"]))
    return {"expired": expired, "withdrawn": dropped}


def schedule(now: datetime | None = None) -> dict[str, Any]:
    now = now or _now()
    swept = sweep(now)
    if not enabled():
        return {"status": "skipped", "reason": "prepared_numbers_disabled", **swept}
    inside, day, zone = window(now)
    if not inside:
        return {"status": "idle", **swept}
    repo = _repo()
    chosen, skipped, inactive = plan(
        [consent for consent in repo.list_consents() if consent.get("planned_on") != day],
        now=now,
        zone=zone,
        inactive_days=inactive_working_days(),
        cap_for=_call_cap,
        used_for=lambda artifact_id: prepared_calls_today(artifact_id, day),
        unmeasured_for=unmeasured_reserve,
    )
    for consent in inactive:
        repo.set_state(
            str(consent["artifact_id"]), str(consent["user_id"]), int(consent["generation"]), "paused_inactive"
        )
    for candidate in skipped:
        repo.set_state(
            candidate.artifact_id, candidate.user_id, candidate.generation, "paused_capacity", error_code="capacity"
        )
    from src.repositories import jobs_repo

    jobs = jobs_repo()
    enqueued = 0
    for candidate in chosen:
        key = f"{PREPARE_PAIR_KIND}:{candidate.artifact_id}:{candidate.user_id}:{day}"
        if not repo.mark_planned(candidate.artifact_id, candidate.user_id, candidate.generation, day):
            continue
        try:
            row = jobs.enqueue(
                PREPARE_PAIR_KIND,
                {
                    "artifact_id": candidate.artifact_id,
                    "user_id": candidate.user_id,
                    "generation": candidate.generation,
                    "day": day,
                },
                idempotency_key=key,
                require_sql=_ONCE_A_DAY,
                require_params={"once_kind": PREPARE_PAIR_KIND, "once_key": key},
            )
        except Exception:
            log.warning("prepared numbers: could not enqueue a preparation", exc_info=True)
            repo.release_planned(candidate.artifact_id, candidate.user_id, candidate.generation, day)
            continue
        if row is not None and not row.get("deduped"):
            enqueued += 1
    return {
        "status": "ok",
        "enqueued": enqueued,
        "capacity": len(skipped),
        "inactive": len(inactive),
        **swept,
    }


SWEEP_PAGE = 500
PREPARE_KIND = "artifacts-prepare"
_ONCE_A_DAY = "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :once_kind AND idempotency_key = :once_key)"
PREPARE_PAIR_KIND = "artifacts-prepare-pair"
