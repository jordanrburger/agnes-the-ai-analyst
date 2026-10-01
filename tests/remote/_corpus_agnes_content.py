from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import re
import time
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from tests.remote._corpus import ZIP_DATE, corpus_path, entries

SECTION = "agnes"
STORE_KINDS = ("store_skill", "store_agent", "store_plugin")
STORE_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
AGENT_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
DESIGN_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
DESIGN_SLUG_MAX = 40
ARTIFACT_TITLE_MAX = 500
PLACEHOLDER_RE = re.compile(r"^\{(data_package|collection|memory_domain):([a-z0-9-]+)\}$")
PLUGIN_JSON = ".claude-plugin/plugin.json"
ZIP_MODE = 0o644 << 16
DOC_ASSETS = ("agnes/store/assets/guide.pdf", "agnes/store/assets/guide.md")
PHOTO_ASSET = "agnes/store/assets/cover.png"
TXT_DOC_NAME = "guide-notes.txt"
ARTIFACT_VISIBILITY = "instance"
ENV_REVIEW_S = "AGNES_RC_STORE_REVIEW_S"
ENV_INGEST_S = "AGNES_RC_INGEST_TIMEOUT_S"
DEFAULT_REVIEW_S = 240.0
DEFAULT_INGEST_S = 300.0

Resolver = Callable[[str, str], str]


def env_seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    value = float(raw)
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {raw!r}")
    return value


def review_timeout_s() -> float:
    return env_seconds(ENV_REVIEW_S, DEFAULT_REVIEW_S)


def ingest_timeout_s() -> float:
    return env_seconds(ENV_INGEST_S, DEFAULT_INGEST_S)


def poll(check: Callable[[], Any], *, timeout_s: float, interval_s: float) -> Any:
    deadline = time.monotonic() + timeout_s
    while True:
        result = check()
        if result:
            return result
        if time.monotonic() >= deadline:
            return result
        time.sleep(interval_s)


def agnes_entries(kind: str) -> list[dict]:
    return [e for e in entries(SECTION) if e.get("kind") == kind]


def agnes_entry(kind: str, **match: Any) -> dict:
    found = [e for e in agnes_entries(kind) if all(e.get(k) == v for k, v in match.items())]
    if len(found) != 1:
        raise LookupError(f"expected one {kind} entry matching {match}, found {len(found)}")
    return found[0]


def store_entries() -> list[dict]:
    return [e for kind in STORE_KINDS for e in agnes_entries(kind)]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def slug_base(prefix: str) -> str:
    base = re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9-]+", "-", prefix.lower())).strip("-")
    if not base:
        raise ValueError(f"prefix {prefix!r} has no slug characters")
    return base


def prefixed_slug(prefix: str, value: str) -> str:
    return f"{slug_base(prefix)}-{value}"


def prefixed_label(prefix: str, value: str) -> str:
    return f"{prefix.rstrip('-').rstrip()}-{value}"


def planted_tokens(entry: dict) -> list[str]:
    return [p["token"] for p in entry.get("planted") or [] if not p.get("visual")]


def store_name(entry: dict, *, prefix: str) -> str:
    name = prefixed_slug(prefix, entry["name"])
    if not STORE_NAME_RE.match(name):
        raise ValueError(f"store name {name!r} does not match {STORE_NAME_RE.pattern}")
    return name


def bundle_members(entry: dict) -> dict[str, bytes]:
    root = corpus_path(entry["bundle_root"])
    return {rel: (root / rel).read_bytes() for rel in entry["bundle_files"]}


def zip_bytes_to(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in sorted(members):
            info = zipfile.ZipInfo(filename=rel, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = ZIP_MODE
            zf.writestr(info, members[rel])
    return path


def store_bundle_zip(entry: dict, tmp: Path, *, prefix: str, members: dict[str, bytes] | None = None) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    return zip_bytes_to(tmp / f"{store_name(entry, prefix=prefix)}.zip", members or bundle_members(entry))


def store_skill_file(entry: dict, tmp: Path, *, prefix: str) -> Path:
    if entry.get("entity_type") != "skill":
        raise ValueError("a .skill file carries a single SKILL.md, only skills can use it")
    tmp.mkdir(parents=True, exist_ok=True)
    path = tmp / f"{store_name(entry, prefix=prefix)}.skill"
    path.write_bytes(bundle_members(entry)["SKILL.md"])
    return path


def _skill_root(files: list[str]) -> PurePosixPath:
    anchors = sorted(
        (PurePosixPath(f) for f in files if PurePosixPath(f).name == "SKILL.md"), key=lambda p: len(p.parts)
    )
    if not anchors:
        raise ValueError("skill bundle has no SKILL.md")
    return anchors[0].parent


def expected_plugin_tree(entry: dict, suffixed: str) -> dict[str, str | None]:
    members = bundle_members(entry)
    kind = entry["entity_type"]
    tree: dict[str, str | None] = {PLUGIN_JSON: None}
    if kind == "skill":
        root = _skill_root(list(members))
        for rel, data in members.items():
            path = PurePosixPath(rel)
            if not path.is_relative_to(root):
                continue
            inner = path.relative_to(root).as_posix()
            tree[f"skills/{suffixed}/{inner}"] = None if inner == "SKILL.md" else sha256(data)
        return tree
    if kind == "agent":
        tree[f"agents/{suffixed}.md"] = None
        return tree
    if kind == "plugin":
        for rel, data in members.items():
            tree[rel] = None if rel == PLUGIN_JSON else sha256(data)
        return tree
    raise ValueError(f"unknown store entity type {kind!r}")


def store_doc_files(tmp: Path) -> list[Path]:
    tmp.mkdir(parents=True, exist_ok=True)
    paths = []
    for rel in DOC_ASSETS:
        target = tmp / Path(rel).name
        target.write_bytes(corpus_path(rel).read_bytes())
        paths.append(target)
    notes = tmp / TXT_DOC_NAME
    notes.write_bytes(corpus_path("agnes/store/assets/guide.md").read_bytes())
    paths.append(notes)
    return paths


def knowledge_refs(entry: dict) -> list[tuple[str, str]]:
    profile = json.loads(corpus_path(entry["path"]).read_text(encoding="utf-8"))
    refs = []
    for raw in profile["create"].get("knowledge") or []:
        match = PLACEHOLDER_RE.match(raw)
        if not match:
            raise ValueError(f"knowledge placeholder {raw!r} does not match {PLACEHOLDER_RE.pattern}")
        refs.append((match.group(1), match.group(2)))
    return refs


def all_knowledge_refs() -> list[tuple[str, str]]:
    seen: list[tuple[str, str]] = []
    for entry in agnes_entries("agent_profile"):
        for ref in knowledge_refs(entry):
            if ref not in seen:
                seen.append(ref)
    return seen


def agent_payload(entry: dict, *, prefix: str, resolve: Resolver) -> tuple[dict, dict]:
    profile = json.loads(corpus_path(entry["path"]).read_text(encoding="utf-8"))
    create = copy.deepcopy(profile["create"])
    slug = prefixed_slug(prefix, create["slug"])
    if not AGENT_SLUG_RE.match(slug):
        raise ValueError(f"agent slug {slug!r} does not match {AGENT_SLUG_RE.pattern}")
    create["slug"] = slug
    create["name"] = prefixed_label(prefix, create["name"])
    create["knowledge"] = [resolve(kind, name) for kind, name in knowledge_refs(entry)]
    return create, copy.deepcopy(profile["update"])


def design_system_payload(entry: dict, *, prefix: str) -> tuple[dict, dict]:
    doc = json.loads(corpus_path(entry["path"]).read_text(encoding="utf-8"))
    slug = prefixed_slug(prefix, doc["slug"])
    if len(slug) > DESIGN_SLUG_MAX or not DESIGN_SLUG_RE.match(slug):
        raise ValueError(f"design-system slug {slug!r} must match {DESIGN_SLUG_RE.pattern}")
    create = {"slug": slug, "name": prefixed_label(prefix, doc["name"]), "description": doc["description"]}
    return create, copy.deepcopy(doc["bundle"])


def artifact_field(entry: dict) -> str:
    return "html" if entry["format"] == "html" else "markdown"


def artifact_payload(entry: dict, *, prefix: str) -> dict:
    title = prefixed_label(prefix, entry["title"])
    if len(title) > ARTIFACT_TITLE_MAX:
        raise ValueError(f"artifact title is {len(title)} chars, the cap is {ARTIFACT_TITLE_MAX}")
    text = corpus_path(entry["path"]).read_text(encoding="utf-8")
    return {"title": title, artifact_field(entry): text, "visibility": ARTIFACT_VISIBILITY}


def revised_text(entry: dict, text: str, marker: str) -> str:
    line = f"Revision marker {marker}."
    if entry["format"] == "html":
        head, sep, tail = text.rpartition("</body>")
        if not sep:
            raise ValueError("artifact html has no </body>")
        return f"{head}<p>{line}</p>\n{sep}{tail}"
    return text.rstrip("\n") + f"\n\n{line}\n"


def zip_listing(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {info.filename: zf.read(info) for info in zf.infolist() if not info.is_dir()}


def entity_bundle_files(listing: dict[str, bytes], entity_id: str) -> tuple[dict[str, bytes], dict[str, bytes]]:
    root = f"entities/{entity_id}/"
    plugin: dict[str, bytes] = {}
    assets: dict[str, bytes] = {}
    for name, data in listing.items():
        if not name.startswith(root):
            continue
        rel = name[len(root) :]
        head, _, rest = rel.partition("/")
        if head == "plugin":
            plugin[rest] = data
        elif head == "assets":
            assets[rest] = data
    return plugin, assets
