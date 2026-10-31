from app.api.semantic_models import readable_semantic_model_rows
from app.library_model import _human_size

LIBRARY_COLLECTIONS_FETCH_CAP = 5000

LIBRARY_ENTITY_FACET_LIMIT = 25


def humanbytes(value, precision: int = 2) -> str:
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return "0 B"
    if n < 1024:
        return f"{n} B"
    kb = n / 1024
    if kb < 1024:
        return f"{kb:.{precision}f} KB"
    mb = kb / 1024
    if mb < 1024:
        return f"{mb:.{precision}f} MB"
    gb = mb / 1024
    if gb < 1024:
        return f"{gb:.{precision}f} GB"
    tb = gb / 1024
    return f"{tb:.{precision}f} TB"


def catalog_card_upload(c: dict) -> dict:
    n = c.get("file_count", 0) or 0
    fact_count = c.get("fact_count", 0) or 0
    fact_suffix = f" · {fact_count} fact{'s' if fact_count != 1 else ''}" if fact_count else ""
    ff = c.get("first_file") or None
    if n == 1 and ff:
        size = _human_size(ff.get("size_bytes") or 0)
        fname = ff.get("filename")
        meta = (f"{fname} · {size}" if fname else size) + fact_suffix
        return {
            "kind": "library",
            "glyph": "doc",
            "kind_label": "File",
            "title": c["name"] or fname,
            "href": f"/library/{c['slug']}",
            "curator": None,
            "category": None,
            "description": c.get("description") or "A private file — searchable by your agents.",
            "tags": [],
            "meta_icon": "doc",
            "meta_text": meta,
            "action": {"mode": "link", "href": f"/library/{c['slug']}", "label": "Open"},
        }
    return {
        "kind": "library",
        "glyph": "library",
        "kind_label": "Collection",
        "title": c["name"],
        "href": f"/library/{c['slug']}",
        "curator": None,
        "category": None,
        "description": c.get("description") or "A private collection of files — searchable by your agents.",
        "tags": [],
        "meta_icon": "doc",
        "meta_text": f"{n} file{'s' if n != 1 else ''}" + fact_suffix,
        "action": {"mode": "link", "href": f"/library/{c['slug']}", "label": "Open"},
    }


def catalog_card_stack_artefact(
    col: dict,
    *,
    visibility: str,
    visibility_label: str,
    owner_label: str,
    accessible: bool,
) -> dict:
    n = col.get("file_count", 0) or 0
    ff = col.get("first_file") or None
    rid = col["id"]
    if n == 1 and ff:
        size = _human_size(ff.get("size_bytes") or 0)
        fname = ff.get("filename")
        meta_text = f"{fname} · {size}" if fname else size
        kind_label = "File"
        title = col.get("name") or fname
        glyph = "doc"
    else:
        meta_text = f"{n} file{'s' if n != 1 else ''}"
        kind_label = "Collection"
        title = col.get("name")
        glyph = "library"

    description = col.get("description") or ""
    if not accessible:
        description = "You no longer have access to this artifact."

    c: dict = {
        "kind": "library",
        "glyph": glyph,
        "kind_label": kind_label,
        "title": title,
        "href": f"/library/{col.get('slug')}",
        "curator": None,
        "category": None,
        "shared_by": None,
        "description": description,
        "tags": [],
        "meta_icon": "doc",
        "meta_text": meta_text,
        "unavailable": not accessible,
        "action": {"mode": "stack", "remove_url": f"/api/stack/artefacts/{rid}"},
    }
    from app.services.artefact_access import VISIBILITY_LABELS

    if visibility in ("workspace", "private"):
        c["category"] = VISIBILITY_LABELS[visibility]
    elif owner_label == "You":
        c["category"] = VISIBILITY_LABELS["shared"]
    else:
        c["shared_by"] = owner_label
    return c


def has_readable_semantic_model(user: dict, conn, *, surface: str, rows: list[dict] | None = None) -> bool:
    if rows is None:
        rows = readable_semantic_model_rows(user, conn, surface=surface)
    return bool(rows)


def entity_facet_token(value: str) -> str:
    return value.replace("|", " ")
