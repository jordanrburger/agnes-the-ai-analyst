from __future__ import annotations

import io
import shutil
import zipfile

from app.utils import get_store_dir
from src.db import get_system_db
from tests.helpers.auth import grant_admin
from tests.test_store_content_system_kind import _create, _style_payload
from tests.test_store_content_systems import (  # noqa: F401
    _generated,
    _login,
    _payload,
    _upload,
    client,
)


def _admin(client):  # noqa: F811
    user_id, headers = _login(client)
    conn = get_system_db()
    grant_admin(conn, user_id)
    conn.close()
    return headers


def _bundle(client, headers, extra=None):  # noqa: F811
    raw = client.get("/api/store/bundle.zip", headers=headers)
    assert raw.status_code == 200, raw.text
    if not extra:
        return raw.content
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw.content)) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item.filename))
        for name, data in extra.items():
            dst.writestr(name, data)
    return out.getvalue()


def _import(client, headers, bundle, mode="replace"):  # noqa: F811
    return client.post(
        "/api/store/import-bundle",
        files={"file": ("b.zip", bundle, "application/zip")},
        data={"mode": mode},
        headers=headers,
    )


def _style_history(entity_id):
    skill_md, payload = _generated(_style_payload())
    base = f"entities/{entity_id}/versions/v9/plugin/skills/plain-style"
    return {f"{base}/SKILL.md": skill_md, f"{base}/content-system.json": payload}


def _fresh_import(client, headers, entity_id, extra):  # noqa: F811
    bundle = _bundle(client, headers, extra)
    conn = get_system_db()
    conn.execute("DELETE FROM store_entities WHERE id = ?", [entity_id])
    conn.close()
    shutil.rmtree(get_store_dir() / entity_id, ignore_errors=True)
    return _import(client, headers, bundle, mode="merge")


def _plain_history(entity_id):
    base = f"entities/{entity_id}/versions/v0/plugin/skills/old-plain"
    body = "Write one friendly greeting for the person the user names. " * 6
    description = "Use this skill when the user wants a short greeting written, and it writes one greeting."
    return {f"{base}/SKILL.md": f"---\nname: old-plain\ndescription: {description}\n---\n\n# Old\n\n{body}\n"}


def _structure_history(entity_id):
    skill_md, payload = _generated(_payload())
    base = f"entities/{entity_id}/versions/v0/plugin/skills/incident-review"
    return {f"{base}/SKILL.md": skill_md, f"{base}/content-system.json": payload}


def test_a_history_that_starts_plain_and_becomes_a_content_system_imports(client):  # noqa: F811
    headers = _admin(client)
    entity_id = _create(client, headers, _payload())
    resp = _fresh_import(client, headers, entity_id, _plain_history(entity_id))
    assert resp.status_code == 200, resp.text
    assert resp.json()["imported"] == 1


def test_a_history_that_drops_the_payload_is_refused(client):  # noqa: F811
    headers = _admin(client)
    description = "Use this skill when the user wants a short greeting written, and it writes one greeting."
    body = "Write one friendly greeting for the person the user names. " * 6
    plain_skill = f"---\nname: plain-one\ndescription: {description}\n---\n\n# Plain\n\n{body}\n"
    created = _upload(client, headers, {"plain-one/SKILL.md": plain_skill})
    assert created.status_code == 201, created.text
    entity_id = created.json()["id"]
    resp = _fresh_import(client, headers, entity_id, _structure_history(entity_id))
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "content_system_kind_changed"


def test_a_history_that_moves_from_structure_to_style_is_refused(client):  # noqa: F811
    headers = _admin(client)
    entity_id = _create(client, headers, _style_payload())
    resp = _fresh_import(client, headers, entity_id, _structure_history(entity_id))
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "content_system_kind_changed"


def test_a_replace_import_over_an_existing_content_system_works(client):  # noqa: F811
    headers = _admin(client)
    _create(client, headers, _payload())
    resp = _import(client, headers, _bundle(client, headers))
    assert resp.status_code == 200, resp.text
    assert resp.json()["replaced"] == 1


def test_a_replace_import_over_an_existing_plain_skill_works(client):  # noqa: F811
    headers = _admin(client)
    description = "Use this skill when the user wants a short greeting written, and it writes one greeting."
    body = "# Greeting\n\n" + "Write one friendly greeting for the person the user names. " * 6
    plain_skill = f"---\nname: plain-one\ndescription: {description}\n---\n\n{body}\n"
    created = _upload(client, headers, {"plain-one/SKILL.md": plain_skill})
    assert created.status_code == 201, created.text
    resp = _import(client, headers, _bundle(client, headers))
    assert resp.status_code == 200, resp.text
    assert resp.json()["replaced"] == 1


def test_an_import_whose_history_mixes_kinds_is_refused(client):  # noqa: F811
    headers = _admin(client)
    entity_id = _create(client, headers, _payload())
    resp = _import(client, headers, _bundle(client, headers, _style_history(entity_id)))
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "content_system_kind_changed"


def test_a_fresh_import_whose_history_mixes_kinds_is_refused(client):  # noqa: F811
    headers = _admin(client)
    entity_id = _create(client, headers, _payload())
    bundle = _bundle(client, headers, _style_history(entity_id))
    conn = get_system_db()
    conn.execute("DELETE FROM store_entities WHERE id = ?", [entity_id])
    conn.close()
    shutil.rmtree(get_store_dir() / entity_id, ignore_errors=True)
    resp = _import(client, headers, bundle, mode="merge")
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "content_system_kind_changed"
