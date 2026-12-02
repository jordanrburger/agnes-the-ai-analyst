from __future__ import annotations

import copy
import hashlib
from typing import Any

from src.artifacts import composed as model
from src.artifacts import composed_content as grammar
from src.artifacts.composed_publish import Built, ComposedArtifacts, Loaded, receipt_parts
from src.artifacts.edit_ops import (
    FIELDS,
    MAX_BLOCK_ID_CHARS,
    MAX_HTML_CHARS,
    MAX_POINTER_CHARS,
    accepted,
    error_extra,
    example,
)
from src.artifacts.errors import ArtifactError

OPS = ("set_text", "insert_block", "delete_block", "set_block", "set_data", "put_data", "patch_part")
TAKE_ROLES = ("design", "behaviour")
NOTICE = (
    "The receipt compares part hashes: only the parts marked changed differ from the source version. "
    "How the page looks has not been checked."
)


def _invalid(message: str, **extra: Any) -> ArtifactError:
    return ArtifactError("invalid_edit", 422, message, extra=extra or None)


def _text(item: dict, key: str, index: int, *, limit: int, empty: bool = True) -> str:
    from src.artifacts.artifact_edit import _storable

    value = item.get(key)
    if not isinstance(value, str) or (not empty and not value) or len(value) > limit:
        raise _invalid(f"Operation {index + 1} needs {key} as text of at most {limit} characters", operation=index)
    _storable(value, f"Operation {index + 1} {key}")
    return value


def _block_id(item: dict, key: str, index: int) -> str:
    value = _text(item, key, index, limit=MAX_BLOCK_ID_CHARS, empty=False)
    if not grammar.ID_RE.fullmatch(value):
        raise _invalid(f"Operation {index + 1} has an invalid block id", operation=index)
    return value


def validate_op(index: int, item: dict) -> dict[str, Any]:
    from src.artifacts.artifact_edit import MAX_TEXT_CHARS

    kind = item["op"]
    required, optional = FIELDS[kind]
    unknown = sorted(set(item) - required - optional - {"op"})
    if unknown:
        raise _invalid(
            f"Operation {index + 1} has fields {kind} does not take: {', '.join(unknown)}. "
            f"{accepted(kind)}, for example {example(kind)}",
            **error_extra(index, kind),
        )
    missing = sorted(required - set(item))
    if missing:
        raise _invalid(
            f"Operation {index + 1} needs {', '.join(missing)}. {accepted(kind)}, for example {example(kind)}",
            **error_extra(index, kind),
        )
    out: dict[str, Any] = {"op": kind}
    if kind in ("set_text", "delete_block", "set_block"):
        out["block_id"] = _block_id(item, "block_id", index)
    if kind == "set_text":
        out["text"] = _text(item, "text", index, limit=MAX_TEXT_CHARS)
    if kind in ("insert_block", "set_block"):
        out["html"] = _text(item, "html", index, limit=MAX_HTML_CHARS, empty=False)
    if kind == "insert_block":
        for key in ("after", "before"):
            if item.get(key) is not None:
                out[key] = _block_id(item, key, index)
        if "after" in out and "before" in out:
            raise _invalid(f"Operation {index + 1} takes after or before, not both", operation=index)
    if kind in ("set_data", "put_data"):
        out["dataset"] = model.check_dataset_name(item.get("dataset"))
    if kind == "set_data":
        pointer = item.get("json_pointer")
        if (
            not isinstance(pointer, str)
            or len(pointer) > MAX_POINTER_CHARS
            or (pointer and not pointer.startswith("/"))
        ):
            raise _invalid(f"Operation {index + 1} needs a json_pointer such as /2/weeks", operation=index)
        out["json_pointer"] = pointer
        out["value"] = model.check_dataset(out["dataset"], item.get("value"))
    if kind == "put_data":
        out["json"] = model.check_dataset(out["dataset"], item.get("json"))
    if kind == "patch_part":
        part = item.get("part")
        if part not in TAKE_ROLES:
            raise _invalid(f"Operation {index + 1} patches design or behaviour only", operation=index)
        out["part"] = part
        out["old"] = _text(item, "old", index, limit=MAX_HTML_CHARS, empty=False)
        out["new"] = _text(item, "new", index, limit=MAX_HTML_CHARS)
    return out


def validate_take(take: Any) -> dict[str, int] | None:
    if take is None:
        return None
    if not isinstance(take, dict) or not take or set(take) - set(TAKE_ROLES):
        raise _invalid("take maps design and/or behaviour to a version number")
    out: dict[str, int] = {}
    for role, number in take.items():
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise _invalid(f"take.{role} must be a version number from 1")
        out[role] = number
    return out


def _tokens(pointer: str) -> list[str]:
    return [token.replace("~1", "/").replace("~0", "~") for token in pointer.split("/")[1:]]


def set_pointer(document: Any, pointer: str, value: Any, *, index: int) -> Any:
    if pointer == "":
        return value
    tokens = _tokens(pointer)
    target = document
    for token in tokens[:-1]:
        target = _step(target, token, pointer, index)
    last = tokens[-1]
    if isinstance(target, dict):
        target[last] = value
    elif isinstance(target, list):
        if last == "-":
            target.append(value)
        elif last.isdigit() and int(last) <= len(target) and not (len(last) > 1 and last.startswith("0")):
            position = int(last)
            if position == len(target):
                target.append(value)
            else:
                target[position] = value
        else:
            raise _invalid(f"Operation {index + 1}: {pointer} points past the end of a list", operation=index)
    else:
        raise _invalid(f"Operation {index + 1}: {pointer} does not point into an object or list", operation=index)
    return document


def _step(target: Any, token: str, pointer: str, index: int) -> Any:
    if isinstance(target, dict) and token in target:
        return target[token]
    if isinstance(target, list) and token.isdigit() and int(token) < len(target):
        return target[int(token)]
    raise _invalid(f"Operation {index + 1}: {pointer} does not exist in the dataset", operation=index)


def _patch(text: str, old: str, new: str, *, index: int, part: str) -> str:
    count = text.count(old)
    if count != 1:
        raise ArtifactError(
            "text_not_found" if count == 0 else "text_ambiguous",
            422,
            f"Operation {index + 1}: the {part} part contains old {count} times; it must occur exactly once",
            hint="send a longer old that occurs once",
            extra={"operation": index, "occurrences": count},
        )
    return text.replace(old, new, 1)


def apply(parts: model.Parts, ops: list[dict[str, Any]], *, allow_unchanged: bool = False) -> tuple[model.Parts, int]:
    from src.artifacts import text_edit
    from src.artifacts.text_edit import Replacement

    root = grammar.parse(parts.content)
    design = copy.deepcopy(parts.design)
    behaviour = parts.behaviour
    data = copy.deepcopy(parts.data)
    text_changes = 0
    for index, op in enumerate(ops):
        kind = op["op"]
        try:
            if kind == "replace_text":
                if "span" in op:
                    raise _invalid(
                        f"Operation {index + 1}: span ids belong to legacy HTML versions; use set_text with a block id",
                        operation=index,
                    )
                planned = text_edit.plan(
                    grammar.serialize(root),
                    None,
                    [Replacement(new=op["new"], old=op["old"])],
                    allow_unchanged=allow_unchanged,
                )
                root = grammar.parse(planned.html)
                text_changes += planned.text_changes
            elif kind == "set_text":
                grammar.set_text(root, op["block_id"], op["text"])
                text_changes += 1
            elif kind == "insert_block":
                grammar.insert_block(root, op["html"], after=op.get("after"), before=op.get("before"))
            elif kind == "delete_block":
                grammar.delete_block(root, op["block_id"])
            elif kind == "set_block":
                grammar.set_block(root, op["block_id"], op["html"])
            elif kind == "set_data":
                if op["dataset"] not in data:
                    raise _invalid(f"Operation {index + 1}: no dataset {op['dataset']}", operation=index)
                data[op["dataset"]] = set_pointer(data[op["dataset"]], op["json_pointer"], op["value"], index=index)
            elif kind == "put_data":
                if op["json"] is None:
                    if op["dataset"] not in data:
                        raise _invalid(f"Operation {index + 1}: no dataset {op['dataset']}", operation=index)
                    del data[op["dataset"]]
                else:
                    data[op["dataset"]] = op["json"]
            elif kind == "patch_part":
                if op["part"] == "design":
                    css = _patch(str(design.get("css") or ""), op["old"], op["new"], index=index, part="design")
                    model.check_css(css, "design.css")
                    design["css"] = css
                else:
                    behaviour = _patch(behaviour, op["old"], op["new"], index=index, part="behaviour")
                    model.check_behaviour(behaviour)
            grammar.check_depth(root)
            grammar.assign_ids(root)
            grammar.check_ids(root)
        except ArtifactError as exc:
            exc.extra.setdefault("operation", index)
            raise
    if len(data) > model.MAX_DATASETS:
        raise _invalid(f"at most {model.MAX_DATASETS} datasets")
    data = {name: model.canonical_value(value) for name, value in data.items()}
    return model.Parts(design=design, behaviour=behaviour, content=grammar.serialize(root), data=data), text_changes


def compatibility(parts: model.Parts, taken: dict[str, Loaded], resolved_css: str) -> list[str]:
    root = grammar.parse(parts.content)
    ids = {element.get("id") for element in grammar.walk(root) if element.get("id")}
    tags = {element.tag for element in grammar.walk(root)}
    missing_ids: set[str] = set()
    missing_datasets: set[str] = set()
    changed_schemas: set[str] = set()
    missing_components: set[str] = set()
    for role, loaded in taken.items():
        css = resolved_css if role == "design" else ""
        script = parts.behaviour if role == "behaviour" else ""
        missing_ids |= model.referenced_ids(css, script) - ids
        if role != "behaviour":
            continue
        for name in model.referenced_datasets(script):
            if name not in parts.data:
                missing_datasets.add(name)
            elif name in loaded.parts.data and model.schema_of(loaded.parts.data[name]) != model.schema_of(
                parts.data[name]
            ):
                changed_schemas.add(name)
        missing_components |= model.referenced_components(script) - tags
    if missing_ids or missing_datasets or changed_schemas or missing_components:
        raise ArtifactError(
            "take_incompatible",
            422,
            "The taken parts refer to blocks, datasets or components this content does not have",
            hint="add what is missing to the content or data in the same edit, or take from another version",
            extra={
                "missing_block_ids": sorted(missing_ids),
                "missing_datasets": sorted(missing_datasets),
                "changed_dataset_schemas": sorted(changed_schemas),
                "missing_components": sorted(missing_components),
            },
        )
    if "design" not in taken:
        return []
    defined = model.css_classes(resolved_css)
    unstyled = sorted(grammar.classes(root) - defined)
    if not unstyled:
        return []
    return [f"classes the taken design has no rule for: {', '.join(unstyled[:20])}"]


class ComposedEdit:
    def __init__(self, editor: Any):
        self.editor = editor
        self.artifacts = editor.artifacts
        self.composed = ComposedArtifacts(editor.artifacts)

    def _taken(self, artifact_id: str, take: dict[str, int]) -> dict[str, Loaded]:
        out: dict[str, Loaded] = {}
        for role, number in take.items():
            self.editor._version(artifact_id, number)
            loaded = self.composed.load(artifact_id, number)
            if loaded is None:
                raise ArtifactError(
                    "take_not_composed",
                    409,
                    f"v{number} is not a composed version, so it has no {role} part to take",
                    hint="take parts from a composed version",
                )
            out[role] = loaded
        return out

    def plan(
        self,
        artifact_id: str,
        title: str,
        source: Loaded,
        ops: list[dict[str, Any]],
        take: dict[str, int] | None,
        base_version: int,
        from_version: int,
        meta_changed: bool = False,
    ) -> tuple[Built, dict[str, Any], int]:
        parts = source.parts
        taken = self._taken(artifact_id, take) if take else {}
        for role, loaded in taken.items():
            parts = parts.with_(**{role: copy.deepcopy(getattr(loaded.parts, role))})
        parts, text_changes = apply(parts, ops, allow_unchanged=meta_changed)
        resolved = model.resolve_design(parts.design, self.artifacts.design_systems, self.artifacts.store)
        warnings = compatibility(parts, taken, resolved.css)
        built = self.composed.prepare(artifact_id, parts, title)
        if built.parts.hashes() == source.parts.hashes() and not meta_changed:
            raise _invalid("The edit changes nothing")
        details = self._details(artifact_id, source, built, base_version, from_version, take, warnings)
        return built, details, text_changes

    def run(
        self,
        *,
        actor: Any,
        artifact_id: str,
        base_row: dict,
        live: int,
        source: Loaded,
        base_version: int,
        from_version: int,
        ops: list[dict[str, Any]],
        take: dict[str, int] | None,
        note: str | None,
        key: str,
        token: str,
        digest: str,
        meta: dict[str, Any] | None = None,
        changes: list[str] | None = None,
    ) -> dict:
        from src import request_memo

        changes = changes or []
        title = meta["title"] if meta is not None and "title" in meta else base_row["title"]
        built, details, text_changes = self.plan(
            artifact_id, title, source, ops, take, base_version, from_version, meta_changed=bool(changes)
        )
        if meta is not None:
            details["metadata_changed"] = changes
        request_memo.clear()
        written = self._publish(
            actor, artifact_id, base_row, live, built, note, key, token, digest, details, text_changes, meta, changes
        )
        record = self.editor_repo().get(artifact_id, token)
        if record is None or int(record["revision"]) != int(written["number"]):
            from src.artifacts.errors import StorageFailed

            raise StorageFailed("The edit receipt was not recorded")
        return self.editor._answer(artifact_id, record, replayed=False)

    @staticmethod
    def editor_repo() -> Any:
        from src.repositories import artifact_text_edits_repo

        return artifact_text_edits_repo()

    def _details(
        self,
        artifact_id: str,
        source: Loaded,
        built: Built,
        base_version: int,
        from_version: int,
        take: dict[str, int] | None,
        warnings: list[str],
    ) -> dict[str, Any]:
        parts = receipt_parts(source.parts, built)
        parts["html"]["before_sha256"] = source.manifest.get("output_sha256")
        before = grammar.structure_sha256(grammar.parse(source.parts.content))
        after = grammar.structure_sha256(grammar.parse(built.parts.content))
        details: dict[str, Any] = {
            "kind": "composed",
            "from_version": from_version,
            "base_version": base_version,
            "parts": parts,
            "design_unchanged": not parts["design"]["changed"],
            "behaviour_unchanged": not parts["behaviour"]["changed"],
            "structure_unchanged": before == after,
            "data_changed": sorted(name for name, entry in parts["data"].items() if entry["changed"]),
            "taken": take,
            "warnings": warnings,
        }
        details["markup_unchanged"] = bool(
            details["design_unchanged"] and details["behaviour_unchanged"] and details["structure_unchanged"]
        )
        if from_version != base_version:
            head = self.composed.load(artifact_id, base_version)
            if head is not None:
                details["against_base"] = {
                    "design_unchanged": head.manifest["design"] == built.manifest["design"],
                    "behaviour_unchanged": head.manifest["behaviour"] == built.manifest["behaviour"],
                }
        return details

    def _publish(
        self,
        actor: Any,
        artifact_id: str,
        row: dict,
        live: int,
        built: Built,
        note: str | None,
        key: str,
        token: str,
        digest: str,
        details: dict[str, Any],
        text_changes: int,
        meta: dict[str, Any] | None = None,
        changes: list[str] | None = None,
    ) -> dict:
        import sqlalchemy as sa

        from src import request_memo
        from src.artifacts.artifact_edit import (
            EditDisabled,
            ReceiptReplay,
            _refuse_final,
            enabled,
            fresh_actor,
            meta_publish,
            require_title_authority,
        )
        from src.artifacts.content_access import ArtifactContentAccess
        from src.artifacts.errors import InvalidState, NotFound
        from src.repositories.artifact_text_edits_pg import ReceiptConflict

        expected = hashlib.sha256(built.html.encode("utf-8")).hexdigest()

        def check(conn: Any, published_id: str, number: int) -> None:
            request_memo.clear()
            current = self.artifacts.repo.get_in(conn, published_id, for_update=True)
            if current is None:
                raise NotFound("Artifact not found")
            if not enabled():
                raise EditDisabled("Editing was turned off; nothing was published")
            self.artifacts._refuse_if_trashed(current)
            _refuse_final(current)
            ArtifactContentAccess(self.artifacts).require_edit(fresh_actor(actor), current)
            require_title_authority(self.artifacts, actor, current, meta)
            stored = conn.execute(
                sa.text("SELECT html_sha256 FROM artifact_versions WHERE artifact_id = :id AND number = :number"),
                {"id": published_id, "number": number},
            ).scalar()
            if stored != expected:
                raise InvalidState("the stored page differs from the edit; nothing was published")
            try:
                self.editor_repo().store(
                    conn,
                    published_id,
                    token,
                    key_sha256=key,
                    request_sha256=digest,
                    revision=number,
                    replacements=text_changes,
                    companion="none",
                    details=details,
                )
            except ReceiptConflict as exc:
                raise ReceiptReplay(
                    "Another request with this idempotency_key already recorded a different result",
                    hint="use a fresh idempotency_key",
                ) from exc

        def guard(conn: Any, published_id: str, number: int) -> None:
            try:
                check(conn, published_id, number)
            except ArtifactError:
                raise
            except Exception as exc:
                raise InvalidState(
                    "the edit could not be recorded; nothing was published",
                    hint="retry with the same idempotency_key",
                ) from exc

        changed = [role for role in ("design", "behaviour", "content") if details["parts"][role]["changed"]]
        changed += [f"data:{name}" for name in details["data_changed"]]
        changed += changes or []
        values = meta_publish(meta, row)
        return self.composed.publish(
            actor=actor,
            artifact_id=artifact_id,
            built=built,
            base_version=live,
            title=values["title"],
            note=note if note is not None else f"Part edit: {', '.join(changed) or 'no part changed'}",
            summary=values["summary"],
            summary_source=values["summary_source"],
            keywords=values["keywords"],
            publish_token=token,
            in_version_txn=guard,
            revision_title=row["title"],
            inherit_design=True,
        )
