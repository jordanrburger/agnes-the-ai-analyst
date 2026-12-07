import hashlib
import json
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only


def test_a_count_covers_every_readable_document_that_mentions_the_term_and_no_other(
    seeded_app_both, monkeypatch, tmp_path
):
    import src.repositories as repos
    from src.db_pg import get_engine
    from src.search import mentions as mention_count
    from src.search import ontology_map
    from src.semantic.document_validation import SPEC_VERSION

    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    monkeypatch.setenv("STATE_DIR", str(state))
    monkeypatch.setattr(ontology_map, "_cache", {"at": 0.0, "value": None})
    corpora = repos.file_corpora_repo()
    open_id = corpora.create(name="Open", slug="open", description=None, created_by="admin1")
    closed_id = corpora.create(name="Closed", slug="closed", description=None, created_by="admin1")
    group = repos.user_groups_repo().create(name="readers", description=None, created_by="admin1")
    repos.user_group_members_repo().add_member("analyst1", group["id"], source="admin")
    repos.resource_grants_repo().create(group["id"], "collection", open_id, assigned_by="admin1")

    def add(corpus_id, name, *texts):
        file_id = repos.corpus_files_repo().add(
            corpus_id=corpus_id, filename=name, sha256=name, file_type="txt", size_bytes=1, storage_path=name
        )
        if texts:
            repos.corpus_chunks_repo().add_many(
                [{"corpus_id": corpus_id, "file_id": file_id, "ordinal": i, "text": t} for i, t in enumerate(texts)]
            )
            repos.corpus_files_repo().set_status(file_id, status="indexed")
        return file_id

    twice = add(open_id, "a.txt", "An outage hit the payments team.", "The second outage was short.")
    once = add(open_id, "b.txt", "Incidents are listed monthly.")
    add(open_id, "c.txt", "Nothing relevant here.")
    add(closed_id, "d.txt", "An outage nobody else may see.")
    tiered_id = corpora.create(name="Tiered", slug="tiered", description=None, created_by="admin1")
    repos.resource_grants_repo().create(group["id"], "collection", tiered_id, assigned_by="admin1")
    top = repos.user_groups_repo().create(name="top-readers", description=None, created_by="admin1")
    repos.source_connections_repo().create(
        id="tiered-source",
        name="Tiered source",
        source_type="sharepoint",
        config={
            "scopes": [{"collection_id": tiered_id, "audience_classes": [{"name": "top", "group_ids": [top["id"]]}]}]
        },
    )
    add(tiered_id, "e.txt", "An outage only the top class may read.")

    client = seeded_app_both["client"]

    def search(token, *mentions, status=200, **filters):
        response = client.get(
            "/api/collections/search",
            headers={"Authorization": f"Bearer {seeded_app_both[token]}"},
            params={"q": "outage", "count_mentions": list(mentions), **filters},
        )
        if status != 200:
            assert response.status_code == status, response.text
            return None
        assert response.status_code == 200, response.text
        return response.json()["mentions"]

    (state / "instance.yaml").write_text("features:\n  collections_mention_count: false\n", encoding="utf-8")
    assert search("analyst_token", "outage") == {"status": "unavailable", "reason": "switched_off"}

    (state / "instance.yaml").write_text("features:\n  ontology_query_map: true\n", encoding="utf-8")
    ontology = {
        "semantic_model": [
            {
                "name": "vocabulary",
                "datasets": [{"name": "outage", "source": "ontology_node_type:outage"}],
                "custom_extensions": [
                    {
                        "vendor_name": "AGNES",
                        "data": {"glossary": [{"term": "outage", "see_also": ["Incidents"]}]},
                    }
                ],
            }
        ]
    }
    document = json.dumps(ontology)
    repos.semantic_model_repo().upsert(
        id="vocabulary",
        slug="vocabulary",
        name="Vocabulary",
        description=None,
        document=document,
        document_json=ontology,
        spec_version=SPEC_VERSION,
        content_hash=hashlib.sha256(document.encode()).hexdigest(),
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=datetime.now(UTC),
    )
    ontology_map.clear_cache()

    admin = search("admin_token", "outage")
    assert admin["documents"] == 4 and admin["status"] == "complete"
    assert admin["counted"] == ["outage", "Incidents"]
    assert [(row["file_id"], row["passages"]) for row in admin["listed"]][0] == (twice, 2)
    assert "outage" in admin["listed"][0]["snippet"]
    assert search("admin_token", "outage", format="pdf")["documents"] == 0
    assert search("admin_token", "outage", path_prefix="nowhere")["documents"] == 0
    search("admin_token", "!!!", status=422)
    with monkeypatch.context() as patched:
        patched.setattr(mention_count, "LISTED", 1)
        capped = search("admin_token", "outage")
    assert capped["documents"] == 4 and len(capped["listed"]) == 1

    below_top = search("analyst_token", "outage")
    assert below_top["counted"] == ["outage"] and below_top["documents"] == 1
    assert [row["file_id"] for row in below_top["listed"]] == [twice]

    reader = search("analyst_token", "payments team", "monthly")
    assert reader["documents"] == 2 and {row["file_id"] for row in reader["listed"]} == {twice, once}
    assert search("analyst_token", "nobody")["documents"] == 0
    spellings = ["payments-team", "payments team"]
    assert search("analyst_token", *spellings)["counted"] == spellings

    add(open_id, "unread.txt")
    repos.corpus_files_repo().set_status(add(open_id, "table.csv"), status="indexed")
    add(closed_id, "unread-closed.txt")
    add(tiered_id, "unread-tiered.txt")
    partial = search("analyst_token", "payments")
    assert (partial["status"], partial["reason"], partial["unread_files"], partial["documents"]) == (
        "incomplete",
        "unread_files",
        2,
        1,
    )

    from src.repositories import corpus_mentions_pg

    assert search("analyst_token", "team payments")["documents"] == 0
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE corpus_chunks SET tsv = NULL"))
    assert search("analyst_token", "payments team", "monthly")["documents"] == 2

    monkeypatch.setattr(corpus_mentions_pg, "TIMEOUT_MS", 20)
    with get_engine().connect() as blocker:
        blocker.execute(sa.text("LOCK TABLE corpus_chunks IN ACCESS EXCLUSIVE MODE"))
        from tests.helpers.read_scope import collection_scope

        late = mention_count.count_mentions(collection_scope([open_id]), ["payments"])
    assert late["status"] == "incomplete" and late["reason"] == "time_limit" and "documents" not in late
