from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.knowledge_repository import paths as kr_paths
from src.knowledge_repository import privacy, storage
from src.knowledge_repository.indexer import link_key
from src.knowledge_repository.reader import RepositoryReader
from src.search.words import words

ORIGIN = "knowledge_repository"
ORIGIN_LABEL = "your repository"
PAGE_CHARS = 20_000
MAX_K = 25
_SNIPPET_CHARS = 320
_MAX_PATH_CHARS = 1024


class RepositoryReadError(Exception):
    def __init__(self, code: str, status: int, message: str, extra: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.message = message
        self.extra = extra or {}


def _index() -> Any:
    from src.repositories import knowledge_repository_index_repo

    return knowledge_repository_index_repo()


def _snippet(text: str, query: str) -> str:
    flat = " ".join(text.split())
    terms = [t for t in words(query) if len(t) > 1]
    lowered = flat.lower()
    hits = [lowered.find(t) for t in terms if lowered.find(t) >= 0]
    start = max(0, min(hits) - _SNIPPET_CHARS // 3) if hits else 0
    piece = flat[start : start + _SNIPPET_CHARS]
    return ("…" if start else "") + piece + ("…" if start + _SNIPPET_CHARS < len(flat) else "")


def query_vector(query: str, candidates: list[dict[str, Any]]) -> list[float] | None:
    from app.switches import switch_value
    from src.ingest.embeddings import embed_builtin_query

    if switch_value("knowledge_repository_search_index") and not any(c.get("embedding") for c in candidates):
        return None
    return embed_builtin_query(query)


class _LiveLabels:
    def __init__(
        self,
        user_id: str,
        principals: tuple[str, ...] | None = None,
        narrow: Callable[[str, tuple[str, ...]], tuple[str, ...]] | None = None,
    ) -> None:
        self.user_id = user_id
        self.principals = principals
        self.narrow = narrow
        self.head = storage.head(user_id)
        self.blobs = storage.tree_blobs(user_id, self.head) if self.head else {}
        entry = self.blobs.get(privacy.POLICY_PATH)
        self.policy = privacy.policy_from_bytes(storage.read_blob(user_id, entry[0]) if entry else None)
        self._seen: dict[str, bool] = {}
        self._labels: dict[str, privacy.Label] = {}

    def prime(self, paths: list[str]) -> None:
        unseen = [p for p in dict.fromkeys(paths) if p not in self._seen]
        present = {p: self.blobs[p][0] for p in unseen if p in self.blobs}
        heads = storage.read_blob_heads(self.user_id, list(present.values()), privacy.HEAD_BYTES)
        for path in unseen:
            sha = present.get(path)
            if sha is None or sha not in heads:
                self._seen[path] = False
                continue
            label = privacy.classify(path, privacy.decode_head(heads[sha]), self.policy)
            self._labels[path] = label
            self._seen[path] = (
                label.visibility == "normal"
                and not label.local_only
                and (self.principals is None or bool(self.admits(path, label)))
            )

    def admits(self, path: str, label: privacy.Label) -> tuple[str, ...]:
        admitted = privacy.scope_admits(label.federation_scope, self.principals or ())
        return self.narrow(path, admitted) if self.narrow is not None else admitted

    def normal(self, path: str) -> bool:
        if path not in self._seen:
            self.prime([path])
        return self._seen[path]

    def label(self, path: str) -> privacy.Label | None:
        self.normal(path)
        return self._labels.get(path)

    def blob_sha(self, path: str) -> str | None:
        entry = self.blobs.get(path)
        return entry[0] if entry else None

    def tree_resolver(self) -> _Resolver:
        return _Resolver([p for p in self.blobs if p.lower().endswith(".md")])


def _index_pending(reader: RepositoryReader) -> bool:
    from src.knowledge_repository.indexer import ensure_current
    from src.repositories import knowledge_repositories_repo

    user_id = reader.require_content()
    return not ensure_current(user_id, knowledge_repositories_repo().get(reader=RepositoryReader.owner(user_id)))


def search(
    reader: RepositoryReader,
    query: str,
    *,
    path_prefix: str | None = None,
    note_type: str | None = None,
    k: int = 10,
) -> dict[str, Any]:
    from src.ingest.retrieval import rank_chunks, retrieval_mode

    k = max(1, min(int(k), MAX_K))
    prefix = normalize_path(path_prefix, allow_folder=True) if path_prefix else None
    pending = _index_pending(reader)
    candidates = _index().search_candidates(
        reader=reader, query=query, path_prefix=prefix, note_type=(note_type or "").strip() or None
    )
    if reader.normal_notes_only and candidates:
        live = _LiveLabels(reader.require_content())
        live.prime([chunk["path"] for chunk in candidates])
        candidates = [chunk for chunk in candidates if live.normal(chunk["path"])]
    ranked, confidence = (
        rank_chunks(candidates, query, k=k, q_vec=query_vector(query, candidates), builtin_vectors=True)
        if candidates
        else ([], "low")
    )
    results = [
        {
            "path": chunk["path"],
            "title": chunk.get("title"),
            "section": chunk.get("section_path"),
            "snippet": _snippet(chunk.get("text") or "", query),
            "type": chunk.get("type"),
            "kind": chunk.get("kind"),
            "visibility": chunk.get("visibility"),
            "commit": chunk.get("commit_sha"),
            "score": round(float(score), 4),
            "origin": ORIGIN,
            "origin_label": ORIGIN_LABEL,
        }
        for score, chunk in ranked
    ]
    return {
        "source": "server",
        "scope": ORIGIN,
        "query": query,
        "retrieval_mode": retrieval_mode(builtin=True),
        "confidence": confidence,
        "private_notes_excluded": reader.normal_notes_only,
        "index_pending": pending,
        "results": results,
    }


def normalize_path(raw: str | None, *, allow_folder: bool = False) -> str:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > _MAX_PATH_CHARS:
        raise RepositoryReadError("invalid_path", 422, "Give a path inside your repository, such as notes/topic.md")
    text = raw.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    folder = allow_folder and text.endswith("/")
    parts = text.strip("/").split("/") if not text.startswith("/") else []
    if not parts or any(part in ("", ".", "..") for part in parts) or any(c in text for c in ("\x00", "\n", "\r")):
        raise RepositoryReadError(
            "invalid_path", 422, "A path is relative to the repository root, with no '..' and no empty segment"
        )
    return "/".join(parts) + ("/" if folder else "")


def _blob_at_head(user_id: str, path: str) -> tuple[str, str, int] | None:
    head = storage.head(user_id)
    if head is None:
        return None
    entry = storage.tree_blobs(user_id, head).get(path)
    if entry is None:
        return None
    return head, entry[0], entry[1]


def read(reader: RepositoryReader, path: str, *, offset: int = 0) -> dict[str, Any]:
    user_id = reader.require_content()
    clean = normalize_path(path)
    not_found = RepositoryReadError(
        "file_not_found", 404, "No such file in your repository. Search it with knowledge_repository_search"
    )
    if kr_paths.is_local_only(clean, _local_only_paths(reader)):
        raise not_found
    found = _blob_at_head(user_id, clean)
    if found is None:
        raise not_found
    head, blob_sha, size = found
    indexed = _index().file(reader=reader, path=clean)
    policy_blob = storage.tree_blobs(user_id, head).get(privacy.POLICY_PATH)
    policy = privacy.policy_from_bytes(storage.read_blob(user_id, policy_blob[0]) if policy_blob else None)
    if privacy.classify(clean, None, policy).local_only:
        raise not_found
    data = storage.read_blob(user_id, blob_sha)
    if b"\x00" in data[:8000]:
        raise RepositoryReadError("binary_file", 415, "That file is not text, so it is not read here")
    text = data.decode("utf-8", errors="replace")
    live_label = privacy.classify(clean, privacy.decode_head(data), policy)
    if reader.normal_notes_only and live_label.visibility != "normal":
        raise not_found
    label = live_label.to_json()
    title = indexed.get("title") if indexed is not None and indexed.get("blob_sha") == blob_sha else None
    try:
        frontmatter = privacy.parse_frontmatter(text) or {}
    except privacy.Unparseable:
        frontmatter = {}
    start = max(0, int(offset))
    page = text[start : start + PAGE_CHARS]
    end = start + len(page)
    return {
        "path": clean,
        "title": title,
        "commit": head,
        "blob_sha": blob_sha,
        "size_bytes": size,
        "visibility": label.get("visibility"),
        "label": label,
        "frontmatter": _plain(frontmatter),
        "offset": start,
        "text": page,
        "next_offset": end if end < len(text) else None,
        "total_chars": len(text),
        "origin": ORIGIN,
        "origin_label": ORIGIN_LABEL,
    }


def _local_only_paths(reader: RepositoryReader) -> list[str]:
    from src.repositories import knowledge_repositories_repo

    row = knowledge_repositories_repo().get(reader=RepositoryReader.owner(reader.require_content()))
    return list(row["local_only_paths"]) if row else []


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


@dataclass(frozen=True)
class _Resolver:
    paths: list[str]

    @staticmethod
    def _bare(path: str) -> str:
        return (path[:-3] if path.lower().endswith(".md") else path).lower()

    def resolve(self, key: str) -> str | None:
        if "/" in key:
            found = [p for p in self.paths if self._bare(p) == key or self._bare(p).endswith("/" + key)]
        else:
            found = [p for p in self.paths if self._bare(p).rsplit("/", 1)[-1] == key]
        return found[0] if len(found) == 1 else None

    def keys_for(self, path: str) -> list[str]:
        parts = self._bare(path).split("/")
        keys = ["/".join(parts[i:]) for i in range(len(parts))]
        return [key for key in keys if self.resolve(key) == path]


def links(reader: RepositoryReader, path: str) -> dict[str, Any]:
    reader.require_content()
    clean = normalize_path(path)
    index = _index()
    resolver = _Resolver(index.all_paths(reader=reader))
    if clean not in resolver.paths:
        key = link_key(clean)
        resolved = resolver.resolve(key) if key else None
        if resolved is None:
            raise RepositoryReadError(
                "file_not_found",
                404,
                "No such note in your repository's index. Search it with knowledge_repository_search",
            )
        clean = resolved
    live = _LiveLabels(reader.require_content()) if reader.normal_notes_only else None
    if live is not None and not live.normal(clean):
        raise RepositoryReadError(
            "file_not_found", 404, "No such note in your repository's index. Search it with knowledge_repository_search"
        )
    rows = index.link_rows(reader=reader, path=clean, keys=resolver.keys_for(clean))
    outgoing = [
        {"target": row["target"], "link_text": row["link_text"], "path": resolver.resolve(row["target"])}
        for row in rows["outgoing"]
    ]
    incoming = [
        {"path": row["from_path"], "title": row.get("title"), "link_text": row["link_text"]} for row in rows["incoming"]
    ]
    if live is not None:
        whole_tree = live.tree_resolver()
        targets = {link["target"]: whole_tree.resolve(link["target"]) for link in outgoing}
        live.prime([path for path in targets.values() if path] + [link["path"] for link in incoming])
        outgoing = [
            {**link, "path": targets[link["target"]]}
            for link in outgoing
            if targets[link["target"]] is not None and live.normal(targets[link["target"]])
        ]
        incoming = [link for link in incoming if live.normal(link["path"])]
    return {
        "path": clean,
        "outgoing": outgoing,
        "incoming": incoming,
        "origin": ORIGIN,
        "origin_label": ORIGIN_LABEL,
    }
