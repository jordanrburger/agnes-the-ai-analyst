from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass, field

from tests.remote import _corpus_broken as broken

BUNDLE_FORMAT = 1
BUNDLE_DATE = (1980, 1, 1, 0, 0, 0)
MANIFEST = "manifest.json"
PLUGIN_JSON = ".claude-plugin/plugin.json"
ENTITY_ID_LEN = 32
BUNDLE_KINDS = (
    "valid",
    "no_manifest",
    "manifest_not_json",
    "format_2",
    "entries_dict",
    "entry_without_id",
    "missing_dir",
    "unknown_owner",
)
BUNDLE_EXPECTED_DETAIL = {
    "no_manifest": "manifest_missing",
    "manifest_not_json": "manifest_invalid",
    "format_2": "manifest_unsupported_format",
    "entries_dict": "manifest_entries_invalid",
}
SKILL_FILE_KINDS = ("bom", "non_utf8", "missing_description", "zip_renamed")
PHOTO_KINDS = ("jpeg_as_png", "svg_as_png", "tiny_webp", "gif", "png_exact")


@dataclass(frozen=True)
class BundleVariant:
    kind: str
    data: bytes
    entity_ids: tuple[str, ...]
    with_dir: tuple[str, ...]
    tokens: dict[str, str] = field(default_factory=dict)


def entity_id_for(prefix: str, label: str) -> str:
    return hashlib.sha256(f"{prefix}{label}".encode()).hexdigest()[:ENTITY_ID_LEN]


def skill_md(name: str, description: str, token: str) -> bytes:
    return (
        f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\nThe skill verification code is {token}.\n"
    ).encode()


def skill_members(name: str, *, description: str, token: str, references: int = 1) -> dict[str, bytes]:
    members = {"SKILL.md": skill_md(name, description, token)}
    for index in range(references):
        members[f"references/ref-{index + 1}.md"] = (
            f"# Reference {index + 1}\n\nReference {token}-R{index + 1}.\n".encode()
        )
    return members


def reference_tokens(token: str, references: int) -> list[str]:
    return [f"{token}-R{index + 1}" for index in range(references)]


def zip_members(members: dict[str, bytes], *, date_time: tuple[int, ...] = BUNDLE_DATE) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(filename=name, date_time=date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, members[name])
    return buf.getvalue()


def skill_zip(name: str, *, description: str, token: str, references: int = 1) -> bytes:
    return zip_members(skill_members(name, description=description, token=token, references=references))


def skill_file_variant(kind: str, *, name: str, token: str) -> tuple[str, bytes]:
    body = skill_md(name, f"Broken store skill {token}", token)
    if kind == "bom":
        return f"{name}.skill", broken.UTF8_BOM + body
    if kind == "non_utf8":
        return f"{name}.skill", body.decode().replace(token, f"{token} Größe").encode("latin-1")
    if kind == "missing_description":
        return f"{name}.skill", f"---\nname: {name}\n---\n\n# {name}\n\nCode {token}.\n".encode()
    if kind == "zip_renamed":
        return f"{name}.skill", skill_zip(name, description=f"Broken store skill {token}", token=token)
    raise ValueError(f"skill_file_variant supports {SKILL_FILE_KINDS}, got {kind!r}")


def photo_variant(kind: str, *, token: str, nbytes: int = 0) -> tuple[str, bytes]:
    if kind in ("jpeg_as_png", "svg_as_png", "tiny_webp"):
        return broken.impostor(kind, token=token)
    if kind == "gif":
        return "cover.gif", broken.valid_bytes("gif", token)
    if kind == "png_exact":
        return "cover.png", broken.png_of_size(nbytes, token=token)
    raise ValueError(f"photo_variant supports {PHOTO_KINDS}, got {kind!r}")


def bundle_entry(
    entity_id: str,
    *,
    name: str,
    owner_email: str,
    owner_username: str,
    description: str,
    version: str = "1",
    entity_type: str = "skill",
) -> dict:
    return {
        "entity_id": entity_id,
        "type": entity_type,
        "name": name,
        "description": description,
        "category": None,
        "version": version,
        "owner_user_id": f"bundle-{entity_id[:12]}",
        "owner_email": owner_email,
        "owner_username": owner_username,
        "install_count": 0,
        "file_size": 0,
        "photo_path": None,
        "video_url": None,
        "doc_paths": [],
        "created_at": None,
        "updated_at": None,
    }


def entity_files(entity_id: str, name: str, members: dict[str, bytes]) -> dict[str, bytes]:
    root = f"entities/{entity_id}/plugin"
    files = {f"{root}/{PLUGIN_JSON}": json.dumps({"name": name, "version": "1.0.0"}).encode()}
    for rel, data in members.items():
        files[f"{root}/skills/{name}/{rel}"] = data
    return files


def manifest(entries: list) -> dict:
    return {
        "format": BUNDLE_FORMAT,
        "generated_at": "2026-10-01T08:00:00Z",
        "entry_count": len(entries),
        "entries": entries,
    }


def bundle_zip(manifest_body: bytes | None, files: dict[str, bytes]) -> bytes:
    members = dict(files)
    if manifest_body is not None:
        members[MANIFEST] = manifest_body
    return zip_members(members)


def read_manifest(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return json.loads(archive.read(MANIFEST))


def entity_dirs(data: bytes) -> set[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {e for e in (_entity_of(n) for n in archive.namelist()) if e}


def _entity_of(arcname: str) -> str | None:
    parts = arcname.split("/")
    return parts[1] if len(parts) > 2 and parts[0] == "entities" else None


def subset_bundle(data: bytes, entity_ids: set[str]) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        body = json.loads(archive.read(MANIFEST))
        kept = [e for e in body.get("entries") or [] if e.get("entity_id") in entity_ids]
        files = {
            info.filename: archive.read(info)
            for info in archive.infolist()
            if not info.is_dir() and _entity_of(info.filename) in entity_ids
        }
    body["entries"] = kept
    body["entry_count"] = len(kept)
    return bundle_zip(json.dumps(body, indent=2).encode(), files)


def bundle_variant(kind: str, *, prefix: str, owner_email: str, owner_username: str) -> BundleVariant:
    if kind not in BUNDLE_KINDS:
        raise ValueError(f"bundle_variant supports {BUNDLE_KINDS}, got {kind!r}")
    slug = "".join(c if c.isalnum() else "-" for c in prefix.lower()).strip("-")
    ids = (entity_id_for(prefix, f"{kind}-a"), entity_id_for(prefix, f"{kind}-b"))
    names = (f"{slug}-{kind.replace('_', '-')}-a", f"{slug}-{kind.replace('_', '-')}-b")
    tokens = {ids[i]: f"BUNDLE-{ids[i][:8].upper()}" for i in range(2)}
    email = f"{slug}-unknown-owner@example.com" if kind == "unknown_owner" else owner_email
    entries = [
        bundle_entry(
            ids[i],
            name=names[i],
            owner_email=email,
            owner_username=owner_username,
            description=f"Broken bundle entry {tokens[ids[i]]}",
        )
        for i in range(2)
    ]
    files: dict[str, bytes] = {}
    for i in range(2):
        files.update(
            entity_files(
                ids[i], names[i], skill_members(names[i], description=entries[i]["description"], token=tokens[ids[i]])
            )
        )
    with_dir = ids
    body: bytes | None = json.dumps(manifest(entries), indent=2).encode()
    if kind == "no_manifest":
        body = None
    elif kind == "manifest_not_json":
        body = b"{not json"
    elif kind == "format_2":
        body = json.dumps({**manifest(entries), "format": 2}).encode()
    elif kind == "entries_dict":
        body = json.dumps({**manifest(entries), "entries": {e["entity_id"]: e for e in entries}}).encode()
    elif kind == "entry_without_id":
        stripped = [{k: v for k, v in entries[1].items() if k != "entity_id"}]
        body = json.dumps(manifest([entries[0], *stripped])).encode()
    elif kind == "missing_dir":
        files = {k: v for k, v in files.items() if not k.startswith(f"entities/{ids[1]}/")}
        with_dir = (ids[0],)
    return BundleVariant(kind, bundle_zip(body, files), ids, with_dir, tokens)
