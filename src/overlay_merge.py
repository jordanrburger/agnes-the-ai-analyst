from __future__ import annotations


REVIEWED_MANIFESTS_PATH = ("document_sources", "reviewed_manifests")


def deep_merge(base: dict, patch: dict, *, path: tuple[str, ...] = ()) -> dict:
    out = dict(base)
    for key, value in patch.items():
        leaf = (*path, key)
        if leaf == REVIEWED_MANIFESTS_PATH:
            if value is None:
                value = {}
            if isinstance(value, dict):
                value = {connection_id: digest for connection_id, digest in value.items() if digest is not None}
            out[key] = value
        elif value is None:
            out.pop(key, None)
        elif isinstance(value, dict):
            current = out.get(key)
            merged = deep_merge(current if isinstance(current, dict) else {}, value, path=leaf)
            if merged or not value:
                out[key] = merged
            else:
                out.pop(key, None)
        else:
            out[key] = value
    return out
