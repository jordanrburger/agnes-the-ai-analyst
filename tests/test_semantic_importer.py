"""Importing already-fetched Ossie documents: content-hash no-op, invalid
documents stored without aborting the run, scoped prune of dropped models.

Fetching (git clone / upload / connection) is Task 9's `transports.py`; this
module exercises the pipeline with documents passed in directly.

Reuses the `e2e_env` DATA_DIR-isolation fixture from `tests/conftest.py`
under the `system_db` name the plan assumed, the same adaptation
`tests/test_semantic_projection.py` made for Task 7 — `tests/conftest.py` has
no fixture literally named `system_db`.
"""

import pytest

from src.repositories import semantic_model_repo
from src.semantic.importer import import_documents


@pytest.fixture
def system_db(e2e_env):
    return e2e_env


SOURCE = {"id": "s1", "kind": "upload", "adapter": "native", "source": "git", "source_ref": "repo-a"}


NAMED = {**SOURCE, "name": "Retail repo"}


def _doc(slug, metric="revenue"):
    return (
        "version: '0.2.0.dev0'\n"
        "semantic_model:\n"
        f"  - name: {slug}\n"
        "    datasets:\n"
        "      - name: orders\n"
        "        source: db.public.orders\n"
        "    metrics:\n"
        f"      - name: {metric}\n"
        "        expression:\n"
        "          dialects:\n"
        "            - dialect: ANSI_SQL\n"
        "              expression: SUM(amount)\n"
    )


def test_unchanged_document_is_a_no_op_write(system_db):
    """Re-importing identical content must not bump updated_at."""
    import_documents(SOURCE, [_doc("retail")])
    first = semantic_model_repo().get_by_slug("retail")["updated_at"]

    report = import_documents(SOURCE, [_doc("retail")])

    assert report.models_unchanged == 1
    assert report.models_written == 0
    assert semantic_model_repo().get_by_slug("retail")["updated_at"] == first


def _doc_with_description(slug, description, metric="revenue"):
    return (
        "version: '0.2.0.dev0'\n"
        "semantic_model:\n"
        f"  - name: {slug}\n"
        f'    description: "{description}"\n'
        "    datasets:\n"
        "      - name: orders\n"
        "        source: db.public.orders\n"
        "    metrics:\n"
        f"      - name: {metric}\n"
        "        expression:\n"
        "          dialects:\n"
        "            - dialect: ANSI_SQL\n"
        "              expression: SUM(amount)\n"
    )


def test_a_freshly_synced_model_projects_the_documents_description_onto_the_row(system_db):
    """#1955: the row's own `description` column used to stay NULL for every
    model a sync wrote, so an imported model with no manual edit rendered
    with no subtitle in the Library even though its document has one. A
    fresh import now projects the document's (first) model-level
    description onto the row."""
    import_documents(SOURCE, [_doc_with_description("retail", "Retail domain: orders and customers.")])

    row = semantic_model_repo().get_by_slug("retail")
    assert row["description"] == "Retail domain: orders and customers."


def test_a_document_with_no_description_still_stores_none(system_db):
    """No regression for the common case: a document that declares no
    description keeps storing NULL, not an empty string or the slug."""
    import_documents(SOURCE, [_doc("retail")])

    row = semantic_model_repo().get_by_slug("retail")
    assert row["description"] is None


def test_invalid_document_is_stored_with_its_errors_and_does_not_abort_the_run(system_db):
    """One bad file must not cost the sync its good files."""
    report = import_documents(SOURCE, [_doc("retail"), "semantic_model: [oops"])

    assert report.models_written == 1
    assert len(report.invalid) == 1
    assert semantic_model_repo().get_by_slug("retail") is not None


def test_document_dropped_upstream_is_pruned(system_db):
    import_documents(SOURCE, [_doc("retail"), _doc("finance")])
    dropped = semantic_model_repo().get_by_slug("finance")["id"]

    report = import_documents(SOURCE, [_doc("retail")])

    assert report.models_pruned == [dropped]
    assert semantic_model_repo().get_by_slug("finance") is None
    assert semantic_model_repo().get_by_slug("retail") is not None


def test_two_documents_in_one_import_keep_both_their_metrics(system_db):
    """Projection prunes per (source, source_ref), so projecting document by
    document under one origin makes each call delete the previous one's rows.

    The pipeline must project all valid documents of a call together. This
    asserts projected CONTENT — a count- or model-row-only assertion passes
    even when the data loss is happening.
    """
    from src.repositories import metric_repo

    import_documents(SOURCE, [_doc("retail", "revenue"), _doc("finance", "cost")])

    names = {m["name"] for m in metric_repo().list()}
    assert names >= {"revenue", "cost"}


def test_duplicate_model_names_in_one_import_are_disambiguated_not_dropped(system_db):
    """Two documents declaring the same model name must BOTH be stored.

    The row id derives from the slug, so without disambiguation the later
    document overwrites the earlier one. Treating the second as `invalid`
    (the first fix) traded silent overwrite for silent loss of a different
    kind: the document was never stored, the run was permanently `partial`
    (which narrows every subsequent prune), and a previously-stored
    `slug-<id>` row was deleted by `delete_missing`. The composer this
    pipeline replaced disambiguated instead — `slug-<stable id>` — and so
    does this.
    """
    report = import_documents(SOURCE, [_doc("retail", "revenue"), _doc("retail", "other")])

    slugs = sorted(r["slug"] for r in semantic_model_repo().list_all())
    assert len(slugs) == 2, slugs
    assert slugs[0] == "retail"  # first occurrence keeps the clean slug
    assert slugs[1].startswith("retail-")
    assert report.models_written == 2
    assert report.invalid == []


def test_a_disambiguated_duplicate_survives_the_next_sync(system_db):
    """The suffix is derived from the model, not from arrival order, so the
    same batch re-imported is a no-op — not a prune-and-recreate."""
    documents = [_doc("retail", "revenue"), _doc("retail", "other")]
    import_documents(SOURCE, documents)
    before = {r["slug"] for r in semantic_model_repo().list_all()}

    report = import_documents(SOURCE, documents)

    assert report.models_pruned == []
    assert report.models_unchanged == 2
    assert {r["slug"] for r in semantic_model_repo().list_all()} == before


def test_a_duplicate_name_with_a_stable_upstream_id_is_keyed_on_that_id(system_db):
    """A connector-composed document carries the upstream object's own id
    (`custom_extensions[AGNES].metastore_id`) — the same key the projection
    scopes its row ids on. Disambiguating on it keeps the stored document and
    its projection talking about the same model."""
    import json

    def _doc_with_id(model_id):
        return (
            "version: '0.2.0.dev0'\n"
            "semantic_model:\n"
            "  - name: retail\n"
            "    custom_extensions:\n"
            "      - vendor_name: AGNES\n"
            f"        data: '{json.dumps({'metastore_id': model_id})}'\n"
            "    datasets:\n"
            "      - name: orders\n"
            "        source: db.public.orders\n"
        )

    import_documents(SOURCE, [_doc_with_id("m-1"), _doc_with_id("m-2")])

    slugs = sorted(r["slug"] for r in semantic_model_repo().list_all())
    assert slugs == ["retail", "retail-m-2"]


def _doc_with_upstream_id(model_id, metric="revenue"):
    import json

    return (
        "version: '0.2.0.dev0'\n"
        "semantic_model:\n"
        "  - name: retail\n"
        "    custom_extensions:\n"
        "      - vendor_name: AGNES\n"
        f"        data: '{json.dumps({'metastore_id': model_id})}'\n"
        "    datasets:\n"
        "      - name: orders\n"
        "        source: db.public.orders\n"
        "    metrics:\n"
        f"      - name: {metric}\n"
        "        expression:\n"
        "          dialects:\n"
        "            - dialect: ANSI_SQL\n"
        "              expression: SUM(amount)\n"
    )


def _grant_to_new_group(model_id, group_name):
    from src.repositories import resource_grants_repo, user_groups_repo

    group = user_groups_repo().create(name=group_name, description="", created_by="test")
    gid = group["id"] if isinstance(group, dict) else group
    resource_grants_repo().create(
        group_id=gid, resource_type="semantic_model", resource_id=model_id, assigned_by="test"
    )


def _granted_ids():
    from src.repositories import resource_grants_repo

    return {g["resource_id"] for g in resource_grants_repo().list_all(resource_type="semantic_model")}


def test_a_same_named_model_keeps_its_id_when_the_one_before_it_is_removed(system_db):
    """Two models named `retail` are stored as `retail` and `retail-m-2`. When
    the first leaves the source, the second must stay at `retail-m-2`: moving
    it onto `retail` would hand it the grants set on the removed model."""
    import_documents(SOURCE, [_doc_with_upstream_id("m-1"), _doc_with_upstream_id("m-2", "cost")])
    _grant_to_new_group("git/repo-a/retail", "Team X")
    _grant_to_new_group("git/repo-a/retail-m-2", "Team Y")

    import_documents(SOURCE, [_doc_with_upstream_id("m-2", "cost")])

    assert [r["slug"] for r in semantic_model_repo().list_all()] == ["retail-m-2"]
    assert _granted_ids() == {"git/repo-a/retail-m-2"}


def test_a_new_model_taking_a_freed_id_does_not_inherit_the_previous_models_access(system_db):
    """The clean `retail` row is overwritten by a different upstream model in
    the same run that keeps `retail-m-2`; the grants on that id belonged to the
    model that was replaced."""
    import_documents(SOURCE, [_doc_with_upstream_id("m-1"), _doc_with_upstream_id("m-2", "cost")])
    _grant_to_new_group("git/repo-a/retail", "Team X")
    _grant_to_new_group("git/repo-a/retail-m-2", "Team Y")

    import_documents(SOURCE, [_doc_with_upstream_id("m-3", "margin"), _doc_with_upstream_id("m-2", "cost")])

    assert sorted(r["slug"] for r in semantic_model_repo().list_all()) == ["retail", "retail-m-2"]
    assert _granted_ids() == {"git/repo-a/retail-m-2"}


def test_models_arriving_in_another_order_keep_their_ids_and_a_repeat_sync_writes_nothing(system_db):
    import_documents(SOURCE, [_doc_with_upstream_id("m-1"), _doc_with_upstream_id("m-2", "cost")])

    report = import_documents(SOURCE, [_doc_with_upstream_id("m-2", "cost"), _doc_with_upstream_id("m-1")])

    assert sorted(r["slug"] for r in semantic_model_repo().list_all()) == ["retail", "retail-m-2"]
    assert report.models_written == 0
    assert report.models_pruned == []
    assert report.models_unchanged == 2


def test_a_model_renamed_upstream_follows_its_new_name(system_db):
    import_documents(SOURCE, [_doc_with_upstream_id("m-1")])

    import_documents(SOURCE, [_doc_with_upstream_id("m-1").replace("name: retail", "name: wholesale")])

    assert [r["slug"] for r in semantic_model_repo().list_all()] == ["wholesale"]


def test_a_hyphenated_slug_is_not_kept_when_the_model_is_renamed_to_its_prefix(system_db):
    import_documents(SOURCE, [_doc_with_upstream_id("m-1").replace("name: retail", "name: retail-eu")])

    import_documents(SOURCE, [_doc_with_upstream_id("m-1")])

    assert [r["slug"] for r in semantic_model_repo().list_all()] == ["retail"]


def test_a_different_model_written_over_an_id_loses_its_package_links(system_db):
    import_documents(SOURCE, [_doc_with_upstream_id("m-1")])
    repo = semantic_model_repo()
    repo.link_package("pkg-1", "git/repo-a/retail")

    import_documents(SOURCE, [_doc_with_upstream_id("m-3", "margin")])

    assert repo.list_packages_for_model("git/repo-a/retail") == []


def test_a_model_renamed_onto_a_removed_upstream_less_models_name_does_not_inherit_its_access(system_db):
    sales = _doc_with_upstream_id("m-2", "cost").replace("name: retail", "name: sales")
    import_documents(SOURCE, [_doc("orders"), sales])
    _grant_to_new_group("git/repo-a/orders", "Team X")
    semantic_model_repo().link_package("pkg-1", "git/repo-a/orders")

    import_documents(SOURCE, [sales.replace("name: sales", "name: orders")])

    assert [r["slug"] for r in semantic_model_repo().list_all()] == ["orders"]
    assert _granted_ids() == set()
    assert semantic_model_repo().list_packages_for_model("git/repo-a/orders") == []


def test_an_upstream_id_equal_to_the_new_name_still_tells_the_renamed_model_apart(system_db):
    sales = _doc_with_upstream_id("orders", "cost").replace("name: retail", "name: sales")
    import_documents(SOURCE, [_doc("orders"), sales])
    _grant_to_new_group("git/repo-a/orders", "Team X")

    import_documents(SOURCE, [sales.replace("name: sales", "name: orders")])

    assert _granted_ids() == set()


def test_a_keboola_sync_renaming_onto_a_removed_upstream_less_models_name_does_not_inherit_its_access(system_db):
    from connectors.keboola.semantic_layer import _store_ossie_documents

    sales = _doc_with_upstream_id("m-2", "cost").replace("name: retail", "name: sales")
    _store_ossie_documents([_doc("orders"), sales], source="keboola", source_ref="kbc")
    _grant_to_new_group("keboola/kbc/orders", "Team X")
    semantic_model_repo().link_package("pkg-1", "keboola/kbc/orders")

    _store_ossie_documents([sales.replace("name: sales", "name: orders")], source="keboola", source_ref="kbc")

    assert [r["slug"] for r in semantic_model_repo().list_all()] == ["orders"]
    assert _granted_ids() == set()
    assert semantic_model_repo().list_packages_for_model("keboola/kbc/orders") == []


def test_an_upstream_less_model_taking_the_name_of_a_renamed_model_does_not_inherit_its_access(system_db):
    orders = _doc_with_upstream_id("m-1").replace("name: retail", "name: orders")
    import_documents(SOURCE, [orders])
    _grant_to_new_group("git/repo-a/orders", "Team X")
    semantic_model_repo().link_package("pkg-1", "git/repo-a/orders")

    import_documents(SOURCE, [_doc("orders", "margin"), orders.replace("name: orders", "name: wholesale")])

    assert sorted(r["slug"] for r in semantic_model_repo().list_all()) == ["orders", "wholesale"]
    assert _granted_ids() == set()
    assert semantic_model_repo().list_packages_for_model("git/repo-a/orders") == []


def test_a_model_never_lands_on_the_slug_of_a_detached_model_it_is_not():
    """A detached row is never written by sync, so a different upstream model
    taking its slug would be silently left unstored."""
    from src.semantic.document_validation import validate_document
    from src.semantic.importer import allocate_model_slugs

    stored = validate_document(_doc_with_upstream_id("m-1")).parsed
    incoming = validate_document(_doc_with_upstream_id("m-3", "margin")).parsed
    rows = [{"slug": "retail", "document_json": stored, "sync_mode": "detached"}]

    assert allocate_model_slugs([("retail", incoming, "h" * 64)], rows) == ["retail-m-3"]
    assert allocate_model_slugs([("retail", stored, "h" * 64)], rows) == ["retail"]


def test_a_detached_model_whose_edit_dropped_the_upstream_id_keeps_receiving_its_same_named_source_model():
    """With no id left on the detached row the source's same-named model is
    taken to be the one that was detached, so it lands on that slug and the
    importer parks it instead of projecting a second copy over the admin's edit."""
    from src.semantic.document_validation import validate_document
    from src.semantic.importer import allocate_model_slugs

    edited = validate_document(_doc("retail")).parsed
    incoming = validate_document(_doc_with_upstream_id("m-1")).parsed
    rows = [{"slug": "retail", "document_json": edited, "sync_mode": "detached"}]

    assert allocate_model_slugs([("retail", incoming, "h" * 64)], rows) == ["retail"]


def test_null_source_ref_does_not_read_across_other_refs(system_db):
    """The read scope must match the prune scope.

    `list_all(source_ref=None)` means "unfiltered", while
    `delete_missing(source_ref=None)` means "the NULL origin" — so an import
    under a NULL ref would otherwise compare its documents against rows owned
    by OTHER refs, call an identical one 'unchanged', and skip writing it to
    the origin it was actually importing into. Not reachable through today's
    callers; pinned so it cannot become reachable silently.
    """
    text = _doc("retail", "revenue")
    import_documents({"source": "manual", "source_ref": "somewhere-else"}, [text])

    report = import_documents({"source": "manual", "source_ref": None}, [text])

    assert report.models_written == 1, "identical content under another ref is not 'unchanged' here"
    assert report.models_unchanged == 0


def test_a_sync_with_an_invalid_document_keeps_the_models_and_their_package_links(system_db):
    from src.repositories import data_packages_repo

    import_documents(SOURCE, [_doc("shared")])
    model_id = semantic_model_repo().get_by_slug("shared")["id"]
    pkg_id = data_packages_repo().create(
        name="pkg", slug="pkg", description=None, icon=None, color=None, created_by="test"
    )
    semantic_model_repo().link_package(pkg_id, model_id)

    broken = import_documents(SOURCE, ["semantic_model: [oops"])

    assert broken.models_pruned == []
    assert broken.prune_skipped
    assert semantic_model_repo().list_packages_for_model(model_id) == [pkg_id]

    fixed = import_documents(SOURCE, [_doc("shared")])

    assert fixed.prune_skipped is None
    assert semantic_model_repo().list_packages_for_model(model_id) == [pkg_id]


def test_the_admin_is_notified_once_and_the_notice_resolves_on_a_clean_sync(system_db, monkeypatch):
    from src.semantic import prune_notice

    sent, resolved = [], []
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [{"id": "admin-1", "email": None}])
    monkeypatch.setattr(
        "app.notifications.publish_notification",
        lambda user, payload, **kw: sent.append((user, payload["kind"], payload["title"])),
    )
    monkeypatch.setattr(
        "app.notifications.resolve_notifications", lambda key, resolution=None, **kw: resolved.append(key)
    )

    import_documents(SOURCE, [_doc("shared")])
    import_documents(NAMED, ["semantic_model: [oops"])
    import_documents(SOURCE, [_doc("shared")])

    assert sent == [("admin-1", prune_notice.NOTICE_KIND, "Semantic sync of Retail repo kept all stored models")]
    assert resolved[-1] == "semantic_sync_prune_skipped:git/repo-a"


def test_the_notice_stays_open_when_the_clean_sync_fails_in_projection(system_db, monkeypatch):
    resolved = []
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [{"id": "admin-1", "email": None}])
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload, **kw: None)
    monkeypatch.setattr(
        "app.notifications.resolve_notifications", lambda key, resolution=None, **kw: resolved.append(key)
    )

    import_documents(SOURCE, [_doc("shared")])
    import_documents(SOURCE, ["semantic_model: [oops"])

    def _boom(*args, **kwargs):
        raise RuntimeError("projection failed")

    resolved.clear()
    monkeypatch.setattr("src.semantic.importer.project_document", _boom)
    with pytest.raises(RuntimeError):
        import_documents(SOURCE, [_doc("shared", metric="margin")])

    assert resolved == []
