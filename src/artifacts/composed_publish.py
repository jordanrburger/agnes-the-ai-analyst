from __future__ import annotations

import hashlib
import logging
import re
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.artifacts import composed as model
from src.artifacts import composed_content as grammar
from src.artifacts.errors import ArtifactError, InvalidState, NotFound, StorageFailed
from src.artifacts.sections import COMPOSED_READING

log = logging.getLogger(__name__)

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
SWEEP_BATCH = 500
PART_PAGE_CHARS = 100_000
MAX_PART_PAGE_CHARS = 200_000
PART_MEDIA = {
    "design": "application/json",
    "behaviour": "text/javascript",
    "content": "text/html",
    "data": "application/json",
}


class LookLocked(InvalidState):
    CODE = "look_locked"
    STATUS = 409


class ComposedDisabled(NotFound):
    CODE = "artifact_content_and_design_separation_disabled"
    STATUS = 404


def require_enabled() -> None:
    from src.artifacts.artifact_edit import enabled

    if not enabled():
        raise ComposedDisabled("Composed artifacts are turned off on this instance")


def parts_prefix(artifact_id: str) -> str:
    return f"artifacts/{artifact_id}/parts/"


def part_key(artifact_id: str, sha256: str) -> str:
    return f"{parts_prefix(artifact_id)}{sha256}"


def is_part_key(key: str) -> bool:
    pieces = key.split("/")
    return len(pieces) == 4 and pieces[0] == "artifacts" and pieces[2] == "parts" and bool(_SHA_RE.match(pieces[3]))


def _repo() -> Any:
    from src.repositories import artifact_parts_repo

    return artifact_parts_repo()


def optional_repo() -> Any:
    from src.repository_errors import RequiresPostgresBackend

    try:
        return _repo()
    except RequiresPostgresBackend:
        return None


def _parts() -> Any:
    from src.repositories.artifact_parts_pg import ArtifactPartsPgRepository

    return ArtifactPartsPgRepository


def _look_locked(message: str) -> LookLocked:
    return LookLocked(
        message,
        hint="the owner locked the design and behaviour of this artifact; change text and data only, or ask the "
        "owner to unlock it",
    )


def enforce_look(conn: Any, artifact_id: str, look: tuple[str, str] | None) -> None:
    from src.artifacts.artifact_edit import enabled

    if not enabled() or optional_repo() is None:
        return
    lock = _parts().lock_in(conn, artifact_id)
    if lock is None:
        return
    if look is None:
        raise _look_locked("this artifact's look is locked; only a composed version with the locked parts publishes")
    if tuple(look) != (lock["design_sha256"], lock["behaviour_sha256"]):
        raise _look_locked("this edit would change the locked design or behaviour part")


def enforce_head_look(conn: Any, artifact_id: str, head: int | None) -> None:
    from src.artifacts.artifact_edit import enabled

    if head is None or not enabled() or optional_repo() is None:
        return
    lock = _parts().lock_in(conn, artifact_id)
    if lock is None:
        return
    if _parts().look_in(conn, artifact_id, int(head)) != (lock["design_sha256"], lock["behaviour_sha256"]):
        raise _look_locked(
            f"v{head} does not have the locked design and behaviour parts, so it cannot be the version readers see"
        )


def settle_reservation(artifacts: Any, token: str) -> None:
    from src.artifacts.artifact_edit import ArtifactEditor

    try:
        ArtifactEditor(artifacts)._settle(token)
    except Exception:
        log.exception("artifacts: could not settle the reservation of a failed composed publish")


def collect_rowless_part(store: Any, key: str) -> bool:
    repo = optional_repo()
    if repo is None:
        return False
    pieces = key.split("/")
    return repo.collect_rowless(pieces[1], pieces[3], lambda: store.delete_object(key))


def sweep_parts(*, store: Any, grace_seconds: int) -> int:
    repo = optional_repo()
    if repo is None:
        return 0
    removed = 0
    for artifact_id, sha in repo.unreferenced_before(grace_seconds, SWEEP_BATCH):
        key = part_key(artifact_id, sha)
        try:
            if repo.collect(artifact_id, sha, grace_seconds, lambda key=key: store.delete_object(key)):
                removed += 1
        except Exception:
            log.exception("artifacts: could not collect the unused part %s", key)
    return removed


@dataclass(frozen=True)
class Loaded:
    parts: model.Parts
    manifest: dict[str, Any]
    manifest_sha256: str
    rows: list[dict[str, Any]]


@dataclass(frozen=True)
class Built:
    parts: model.Parts
    html: str
    markdown: str
    manifest: dict[str, Any]
    blobs: dict[tuple[str, str], bytes]

    @property
    def look(self) -> tuple[str, str]:
        return self.manifest["design"], self.manifest["behaviour"]


class ComposedArtifacts:
    def __init__(self, artifacts: Any):
        self.artifacts = artifacts

    def canonical(self, parts: model.Parts) -> model.Parts:
        system = parts.design.get("system")
        if not system:
            return parts
        ref = self.artifacts._check_design_system_ref(system, self.artifacts.design_systems)
        return parts if ref == system else parts.with_(design={**parts.design, "system": ref})

    def check_bindings(self, parts: model.Parts) -> None:
        root = grammar.parse(parts.content)
        grammar.check_ids(root)
        missing = sorted(grammar.datasets_used(root) - set(parts.data))
        if missing:
            raise ArtifactError(
                "invalid_parts",
                422,
                f"the content names datasets that do not exist: {', '.join(missing)}",
                hint="add the datasets to data, or change the component's data attribute",
                extra={"missing_datasets": missing},
            )

    def check_reading_size(self, markdown: str) -> None:
        from app.instance_config import artifacts_limits
        from src.artifacts.errors import TooLarge

        size = len(markdown.encode("utf-8"))
        cap = int(artifacts_limits()["max_html_bytes"])
        if size > cap:
            raise TooLarge(
                f"the reading Markdown derived from the content and the datasets is {size} bytes, over the {cap} "
                "byte limit",
                hint="shorten the content or the datasets, or ask an admin to raise artifacts.limits.max_html_bytes",
            )

    def build(self, parts: model.Parts, title: str) -> Built:
        parts = parts.with_(
            design=model.canonical_value(parts.design),
            data={name: model.canonical_value(value) for name, value in parts.data.items()},
        )
        self.check_bindings(parts)
        model.check_sizes(parts)
        design = model.resolve_design(parts.design, self.artifacts.design_systems, self.artifacts.store)
        page = model.compile_html(parts, title, design)
        markdown = model.reading_markdown(parts, title)
        self.check_reading_size(markdown)
        output = hashlib.sha256(page.encode("utf-8")).hexdigest()
        manifest = model.manifest_of(parts, output)
        blobs = dict(parts.encoded())
        blobs[("manifest", "")] = model.canonical_json(manifest)
        return Built(parts=parts, html=page, markdown=markdown, manifest=manifest, blobs=blobs)

    def manifest_row(self, artifact_id: str, number: int) -> list[dict[str, Any]] | None:
        repo = optional_repo()
        if repo is None:
            return None
        rows = repo.version_parts(artifact_id, number)
        if not any(row["role"] == "manifest" for row in rows):
            return None
        return rows

    def is_composed(self, artifact_id: str, number: int) -> bool:
        repo = optional_repo()
        return repo is not None and bool(repo.composed_versions(artifact_id, [number]))

    def _blob(self, artifact_id: str, sha: str) -> bytes:
        raw = self.artifacts.store.get_bytes(part_key(artifact_id, sha))
        if raw is None:
            raise StorageFailed("a part of this version is unavailable")
        if hashlib.sha256(raw).hexdigest() != sha:
            raise StorageFailed("a part of this version does not match its recorded hash")
        return raw

    def load(self, artifact_id: str, number: int) -> Loaded | None:
        import json

        rows = self.manifest_row(artifact_id, number)
        if rows is None:
            return None
        by_role: dict[tuple[str, str], str] = {(row["role"], row["name"]): row["sha256"] for row in rows}
        manifest_sha = by_role[("manifest", "")]
        manifest = json.loads(self._blob(artifact_id, manifest_sha).decode("utf-8"))
        data = {
            name: json.loads(self._blob(artifact_id, sha).decode("utf-8"))
            for name, sha in sorted((manifest.get("data") or {}).items())
        }
        parts = model.Parts(
            design=json.loads(self._blob(artifact_id, manifest["design"]).decode("utf-8")),
            behaviour=self._blob(artifact_id, manifest["behaviour"]).decode("utf-8"),
            content=self._blob(artifact_id, manifest["content"]).decode("utf-8"),
            data=data,
        )
        return Loaded(parts=parts, manifest=manifest, manifest_sha256=manifest_sha, rows=rows)

    def entries(self, built: Built) -> list[tuple[str, str, str, bytes]]:
        return [
            (role, name, hashlib.sha256(data).hexdigest(), data) for (role, name), data in sorted(built.blobs.items())
        ]

    def stage(self, artifact_id: str, built: Built) -> list[str]:
        from src.artifacts.service import _md5

        store = self.artifacts.store
        uploaded: list[str] = []
        try:
            for _, _, sha, data in self.distinct(built):
                key = part_key(artifact_id, sha)
                if store.last_modified(key) is None:
                    store.put_bytes(key, data, _md5(data))
                    uploaded.append(key)
        except Exception as exc:
            self.discard(artifact_id, uploaded)
            raise StorageFailed(
                "could not store the parts; nothing was published",
                hint="the object store rejected the upload — retry, and check artifacts.object_store",
            ) from exc
        return uploaded

    def distinct(self, built: Built) -> list[tuple[str, str, str, bytes]]:
        seen: set[str] = set()
        out: list[tuple[str, str, str, bytes]] = []
        for entry in self.entries(built):
            if entry[2] not in seen:
                seen.add(entry[2])
                out.append(entry)
        return out

    def _store_parts(
        self, conn: Any, artifact_id: str, number: int, built: Built, token: str, uploaded: list[str]
    ) -> None:
        from src.artifacts.service import _md5

        store = self.artifacts.store
        for role, _, sha, data in self.distinct(built):
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"artifact-part:{artifact_id}:{sha}"},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_parts (artifact_id, sha256, role, bytes, claim_token) "
                    "VALUES (:artifact, :sha, :role, :size, :token) "
                    "ON CONFLICT (artifact_id, sha256) DO UPDATE SET claim_token = EXCLUDED.claim_token, "
                    "claimed_at = now()"
                ),
                {"artifact": artifact_id, "sha": sha, "role": role, "size": len(data), "token": token},
            )
            key = part_key(artifact_id, sha)
            if store.last_modified(key) is None:
                store.put_bytes(key, data, _md5(data))
                uploaded.append(key)
        _parts().record_version(
            conn, artifact_id, number, [(role, name, sha) for role, name, sha, _ in self.entries(built)]
        )

    def recorder(
        self,
        built: Built,
        token: str,
        uploaded: list[str],
        then: Callable[[Any, str, int], None] | None = None,
    ) -> Callable[[Any, str, int], None]:
        def record(conn: Any, artifact_id: str, number: int) -> None:
            stored = conn.execute(
                sa.text("SELECT html_sha256 FROM artifact_versions WHERE artifact_id = :id AND number = :number"),
                {"id": artifact_id, "number": number},
            ).scalar()
            if stored != built.manifest["output_sha256"]:
                raise InvalidState("the stored page differs from the compiled parts; nothing was published")
            self._store_parts(conn, artifact_id, number, built, token, uploaded)
            if then is not None:
                then(conn, artifact_id, number)

        return record

    def discard(self, artifact_id: str | None, uploaded: list[str]) -> None:
        store = self.artifacts.store
        for key in uploaded:
            try:
                collect_rowless_part(store, key)
            except Exception:
                log.exception("artifacts: could not remove the unused part %s; the reconcile pass will", key)

    def attach_imported(
        self, artifact_id: str, number: int, blobs: dict[str, bytes], html_sha256: str, title: str
    ) -> bool:
        if optional_repo() is None:
            return False
        built = self._imported_build(blobs, html_sha256, title)
        if built is None:
            return False
        uploaded = self.stage(artifact_id, built)
        try:
            with self.artifacts.repo.engine.begin() as conn:
                self._store_parts(conn, artifact_id, number, built, "import", uploaded)
        except Exception:
            self.discard(artifact_id, uploaded)
            raise
        return True

    def _imported_build(self, blobs: dict[str, bytes], html_sha256: str, title: str) -> Built | None:
        import json

        try:
            data = {
                label[len("data-") :]: json.loads(raw.decode("utf-8"))
                for label, raw in blobs.items()
                if label.startswith("data-")
            }
            raw_parts = {
                "design": json.loads(blobs["design"].decode("utf-8")),
                "behaviour": blobs["behaviour"].decode("utf-8"),
                "content": blobs["content"].decode("utf-8"),
                "data": data,
            }
            built = self.build(self.canonical(model.parse_parts(raw_parts)), title)
        except (ArtifactError, KeyError, ValueError, TypeError, UnicodeDecodeError):
            return None
        if built.manifest["output_sha256"] != html_sha256:
            return None
        return built

    def content(self, built: Built) -> dict[str, Any]:
        return {"html": built.html, "markdown_source": built.markdown}

    def create(self, *, actor: Any, raw_parts: Any, title: str | None, **kwargs: Any) -> dict:
        from src.artifacts import ids

        require_enabled()
        parts = self.canonical(model.parse_parts(raw_parts))
        effective = title or _content_title(parts) or "Untitled artifact"
        built = self.build(parts, effective)
        token = kwargs.pop("publish_token", None) or f"cmp:{uuid.uuid4().hex}"
        artifact_id = ids.new_id()
        uploaded = self.stage(artifact_id, built)
        design_ref = parts.design.get("system")
        try:
            created = self.artifacts.create(
                actor=actor,
                title=title,
                content=self.content(built),
                design_system_ref=design_ref,
                publish_token=token,
                in_version_txn=self.recorder(built, token, uploaded, kwargs.pop("in_version_txn", None)),
                artifact_id=artifact_id,
                section_source_kind=COMPOSED_READING,
                **kwargs,
            )
        except Exception:
            settle_reservation(self.artifacts, token)
            self.discard(artifact_id, uploaded)
            raise
        return {**created, "composed": receipt_parts(None, built)}

    def update(self, *, actor: Any, artifact_id: str, raw_parts: Any, **kwargs: Any) -> dict:
        from src.artifacts.content_access import ArtifactContentAccess

        from src.workflows.lifecycle import refuse_generic_publish

        require_enabled()
        artifact = self.artifacts._require(artifact_id)
        refuse_generic_publish(artifact_id)
        self.artifacts._refuse_if_finalized(artifact)
        self.artifacts._refuse_if_trashed(artifact)
        ArtifactContentAccess(self.artifacts).require_edit(actor, artifact)
        written, built = self.submit(actor=actor, artifact_id=artifact_id, parts=model.parse_parts(raw_parts), **kwargs)
        return {**written, "composed": receipt_parts(None, built)}

    def prepare(self, artifact_id: str, parts: model.Parts, title: str) -> Built:
        require_enabled()
        built = self.build(self.canonical(parts), title)
        self.precheck_look(artifact_id, built.look)
        return built

    def submit(
        self,
        *,
        actor: Any,
        artifact_id: str,
        parts: model.Parts,
        base_version: int,
        title: str | None,
        note: str | None,
        **kwargs: Any,
    ) -> tuple[dict, Built]:
        base = self.artifacts.repo.get_version(artifact_id, base_version) or {}
        effective = title or base.get("title") or _content_title(parts) or "Untitled artifact"
        built = self.prepare(artifact_id, parts, effective)
        written = self.publish(
            actor=actor,
            artifact_id=artifact_id,
            built=built,
            base_version=base_version,
            title=title,
            note=note,
            **kwargs,
        )
        return written, built

    def publish(
        self,
        *,
        actor: Any,
        artifact_id: str,
        built: Built,
        base_version: int,
        title: str | None,
        note: str | None,
        publish_token: str | None = None,
        in_version_txn: Callable[[Any, str, int], None] | None = None,
        **kwargs: Any,
    ) -> dict:
        from src.artifacts.service import RefChange

        base = self.artifacts.repo.get_version(artifact_id, base_version) or {}
        token = publish_token or f"cmp:{uuid.uuid4().hex}"
        uploaded = self.stage(artifact_id, built)
        design_ref = built.parts.design.get("system")
        if design_ref == base.get("design_system_ref"):
            change = RefChange("omitted")
        elif design_ref:
            change = RefChange("replace", design_ref)
        else:
            change = RefChange("clear")
        try:
            return self.artifacts.submit_version(
                actor=actor,
                artifact_id=artifact_id,
                content=self.content(built),
                note=note,
                base_version=base_version,
                title=title,
                design_system_ref=change,
                publish_token=token,
                in_version_txn=self.recorder(built, token, uploaded, in_version_txn),
                look=built.look,
                section_source_kind=COMPOSED_READING,
                **kwargs,
            )
        except Exception:
            settle_reservation(self.artifacts, token)
            self.discard(artifact_id, uploaded)
            raise

    def precheck_look(self, artifact_id: str, look: tuple[str, str] | None) -> None:
        repo = optional_repo()
        lock = repo.lock(artifact_id) if repo is not None else None
        if lock is None:
            return
        if look is None or tuple(look) != (lock["design_sha256"], lock["behaviour_sha256"]):
            raise _look_locked("this edit would change the locked design or behaviour part")

    def lock_state(self, artifact_id: str) -> dict[str, Any]:
        repo = optional_repo()
        lock = repo.lock(artifact_id) if repo is not None else None
        if lock is None:
            return {"locked": False}
        return {
            "locked": True,
            "design_sha256": lock["design_sha256"],
            "behaviour_sha256": lock["behaviour_sha256"],
            "version": int(lock["version"]),
            "locked_at": lock["locked_at"].isoformat() if lock.get("locked_at") else None,
        }

    def set_lock(self, *, actor: Any, artifact_id: str, locked: bool) -> dict[str, Any]:
        require_enabled()
        artifacts = self.artifacts
        artifact = artifacts.repo.get(artifact_id)
        if artifact is None:
            raise NotFound("Artifact not found")
        from app.artifacts.access import at_least
        from src.artifacts.errors import InsufficientLevel

        if not at_least(artifacts._level(actor, artifact), "owner"):
            raise InsufficientLevel("Only the owner can lock or unlock the look of an artifact")
        artifacts._refuse_if_trashed(artifact)
        with artifacts.repo.engine.begin() as conn:
            current = artifacts.repo.get_in(conn, artifact_id, for_update=True)
            if current is None:
                raise NotFound("Artifact not found")
            self._require_owner(actor, current)
            if not locked:
                _parts().clear_lock(conn, artifact_id)
                return {"artifact_id": artifact_id, "locked": False}
            head = current.get("head_version")
            if head is None:
                raise NotFound("The artifact has no published version")
            number = int(head)
        loaded = self.load(artifact_id, number)
        if loaded is None:
            raise ArtifactError(
                "not_composed",
                409,
                f"v{number}, the version readers see, is not composed; only design and behaviour parts can be locked",
                hint="publish the artifact with parts first",
            )
        with artifacts.repo.engine.begin() as conn:
            current = artifacts.repo.get_in(conn, artifact_id, for_update=True)
            if current is None:
                raise NotFound("Artifact not found")
            self._require_owner(actor, current)
            if current.get("head_version") != number:
                raise ArtifactError(
                    "publish_in_progress",
                    409,
                    "The version readers see changed meanwhile",
                    hint="retry in a moment",
                )
            _parts().set_lock(
                conn,
                artifact_id,
                design=loaded.manifest["design"],
                behaviour=loaded.manifest["behaviour"],
                version=number,
                user_id=artifacts._user_id(actor, required=False),
            )
        return {"artifact_id": artifact_id, **self.lock_state(artifact_id)}

    def _require_owner(self, actor: Any, artifact: dict) -> None:
        from app.artifacts.access import at_least
        from src.artifacts.errors import InsufficientLevel

        if not at_least(self.artifacts._level(actor, artifact), "owner"):
            raise InsufficientLevel("Only the owner can lock or unlock the look of an artifact")

    def outline(
        self,
        artifact_id: str,
        number: int,
        loaded: Loaded,
        html_sha256: str | None,
        cursor: str | None = None,
        limit: int = 200,
        sections: list[dict] | None = None,
    ) -> dict[str, Any]:
        from src.artifacts.span_sections import composed_sections
        from src.artifacts.text_edit import outline_cursor, outline_offset

        offset = outline_offset(cursor, number)
        root = grammar.parse(loaded.parts.content)
        blocks = grammar.blocks(root)
        addresses = composed_sections(root, sections, *model.generated_headings(loaded.parts))
        counts = Counter(block["text"] for block in blocks)
        seen: Counter[str] = Counter()
        for block in blocks:
            text = block["text"]
            seen[text] += 1
            block["duplicates"] = counts[text] if text else 1
            block["occurrence"] = seen[text] if text else 1
            block["section_id"] = addresses.get(block["id"])
        page = blocks[offset : offset + limit]
        more = offset + len(page) < len(blocks)
        sizes = {(row["role"], row["name"]): int(row["bytes"]) for row in loaded.rows}
        datasets = []
        for name in sorted(loaded.parts.data):
            value = loaded.parts.data[name]
            entry: dict[str, Any] = {
                "name": name,
                "sha256": loaded.manifest["data"][name],
                "bytes": sizes.get(("data", name), 0),
                "schema": model.schema_of(value),
            }
            if isinstance(value, list):
                entry["rows"] = len(value)
            datasets.append(entry)
        parts = [
            {"part": role, "sha256": loaded.manifest[role], "bytes": sizes.get((role, ""), 0)}
            for role in ("design", "behaviour", "content")
        ]
        return {
            "artifact_id": artifact_id,
            "version": number,
            "kind": "composed",
            "html_sha256": html_sha256,
            "manifest_sha256": loaded.manifest_sha256,
            "design_system": loaded.manifest.get("design_system"),
            "parts": parts,
            "datasets": datasets,
            "look_lock": self.lock_state(artifact_id),
            "total_blocks": len(blocks),
            "data": page,
            "has_more": more,
            "next_cursor": outline_cursor(offset + len(page), number) if more else None,
        }

    def part(
        self, loaded: Loaded, part: str, name: str | None, offset: int = 0, limit: int = PART_PAGE_CHARS
    ) -> dict[str, Any]:

        if part == "data":
            if not name or name not in loaded.parts.data:
                raise ArtifactError(
                    "part_not_found",
                    404,
                    "Name an existing dataset with name",
                    extra={"datasets": sorted(loaded.parts.data)},
                )
            value: Any = loaded.parts.data[name]
            sha = loaded.manifest["data"][name]
        elif part in ("design", "behaviour", "content"):
            if name:
                raise ArtifactError("part_not_found", 404, f"the {part} part has no named entries")
            value = getattr(loaded.parts, part)
            sha = loaded.manifest[part]
        elif part == "manifest":
            value, sha = loaded.manifest, loaded.manifest_sha256
        else:
            raise ArtifactError(
                "part_not_found",
                404,
                "part must be design, behaviour, content, data or manifest",
            )
        text = value if part in ("behaviour", "content") else model.canonical_json(value).decode("utf-8")
        chunk = text[offset : offset + limit]
        end = offset + len(chunk)
        return {
            "part": part,
            "name": name,
            "sha256": sha,
            "media_type": PART_MEDIA.get(part, "application/json"),
            "total_chars": len(text),
            "offset": offset,
            "text": chunk,
            "next_offset": end if end < len(text) else None,
        }


def receipt_parts(before: model.Parts | None, built: Built) -> dict[str, Any]:
    after = built.parts.hashes()
    prior = before.hashes() if before is not None else None
    out: dict[str, Any] = {}
    for role in ("design", "behaviour", "content"):
        old = prior[role] if prior else None
        out[role] = {"before_sha256": old, "after_sha256": after[role], "changed": old != after[role]}
    names = sorted(set(after["data"]) | set(prior["data"] if prior else {}))
    out["data"] = {
        name: {
            "before_sha256": (prior["data"].get(name) if prior else None),
            "after_sha256": after["data"].get(name),
            "changed": (prior["data"].get(name) if prior else None) != after["data"].get(name),
        }
        for name in names
    }
    out["html"] = {"after_sha256": built.manifest["output_sha256"]}
    return out


def _content_title(parts: model.Parts) -> str | None:
    root = grammar.parse(parts.content)
    for element in grammar.walk(root):
        if element.tag == "h1":
            text = " ".join(grammar.text_of(element).split())
            return text[:500] or None
    return None
