from __future__ import annotations

import hashlib
import importlib.util
import json
from html.parser import HTMLParser

import pytest

from tests.db_pg.test_knowledge_import_run_pg import (  # noqa: F401
    _drain,
    _inventoried,
    _run,
    _sql,
    world,
)
from tests.db_pg.test_knowledge_imports_pg import (  # noqa: F401
    BASE,
    _vault_key,
    env,
)
from tests.test_knowledge_import_pilot import PDF, PNG, PNG2

COUNTS = {
    "artifacts": "SELECT count(*) AS n FROM artifacts",
    "versions": "SELECT count(*) AS n FROM artifact_versions",
    "page_versions": "SELECT count(*) AS n FROM artifact_page_versions",
    "threads": "SELECT count(*) AS n FROM artifact_comment_threads",
    "replies": "SELECT count(*) AS n FROM artifact_comment_replies",
    "assets": "SELECT count(*) AS n FROM artifact_assets",
    "touched": "SELECT max(updated_at) AS n FROM artifacts",
}


@pytest.fixture
def clean(request):
    w = request.getfixturevalue("world")
    site = w.site
    site.versions["10"][0]["body"] = "<p>Welcome</p>"
    for page_id in ("30", "31"):
        site.pages.pop(page_id)
        site.versions.pop(page_id)
    site.restricted.clear()
    return w


def _start_verify(w, import_id):
    return w.client.post(f"{BASE}/{import_id}/verifications", json={"space_id": "1"}, headers=w.admin)


def _verify(w, import_id) -> dict:
    started = _start_verify(w, import_id)
    assert started.status_code == 202, started.text
    assert started.json()["mode"] == "verify"
    _drain()
    shown = w.client.get(f"{BASE}/{import_id}/runs/{started.json()['id']}", headers=w.admin)
    assert shown.status_code == 200, shown.text
    return shown.json()


def _counts(w) -> dict:
    return {name: _sql(w, sql)[0]["n"] for name, sql in COUNTS.items()}


def _imported(w) -> str:
    import_id = _inventoried(w)
    assert _run(w, import_id)["state"] == "done"
    return import_id


def test_a_space_without_a_finished_import_cannot_be_verified_and_a_check_writes_no_artifact(clean):
    import_id = _inventoried(clean)
    refused = _start_verify(clean, import_id)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "verify_needs_import"
    assert _run(clean, import_id)["state"] == "done"
    before = _counts(clean)
    run = _verify(clean, import_id)
    assert run["state"] == "done", run
    assert run["verified_import_run_id"]
    assert run["result"]["coverage"] == "content visible to the connected account"
    assert all(run["result"]["complete"].values()), run["result"]["incomplete_reasons"]
    assert _counts(clean) == before


def test_a_blog_post_and_an_incomplete_listing_block_the_verdict(clean):
    import_id = _imported(clean)
    clean.site.blog_posts.append({"id": "900", "title": "Release notes"})
    clean.site.hook = lambda n, path, query: (403,) if path == "/api/v2/pages/21/direct-children" else None
    result = _verify(clean, import_id)["result"]
    assert result["verdict"] == "not_ready"
    assert result["totals"]["blog_posts"]["excluded"] == 1
    assert result["differences"]["blog_posts"][0]["key"] == "blog:900"
    assert result["complete"]["containers"] is False
    assert result["complete"]["blog_posts"] is True


def _by_key(result: dict) -> dict:
    return {d["key"]: d for entries in result["differences"].values() for d in entries}


def _exports(w) -> int:
    return len([1 for _, query, _ in w.site.calls if query.get("body-format") == "export_view"])


def _execute(w, sql, **params) -> None:
    import sqlalchemy as sa

    with w.engine.begin() as conn:
        conn.execute(sa.text(sql), params)


def _store():
    from src.artifacts.store import artifacts_object_store

    return artifacts_object_store()


def test_a_page_whose_version_list_is_over_the_response_limit_imports_and_verifies_ready(clean, monkeypatch):
    for version in clean.site.versions["20"]:
        version["storage"] += "<p>" + "a" * 1500 + "</p>"
    monkeypatch.setattr("src.knowledge_import.confluence_client.MAX_RESPONSE_BYTES", 3000)
    import_id = _imported(clean)
    run = _verify(clean, import_id)
    assert run["state"] == "done", run
    result = run["result"]
    assert result["verdict"] == "ready", _by_key(result)
    assert result["totals"]["versions"]["ok"] == sum(len(versions) for versions in clean.site.versions.values())


def test_a_faithful_import_is_ready_resumes_without_reading_checked_pages_again_and_its_evidence_downloads(
    clean, monkeypatch
):
    import_id = _imported(clean)
    reads_before = _exports(clean)
    monkeypatch.setattr("src.knowledge_import.run.SLICE_SECONDS", 0.0)
    run = _verify(clean, import_id)
    result = run["result"]
    assert result["verdict"] == "ready", _by_key(result)
    assert result["totals"]["pages"]["ok"] == 5
    assert result["totals"]["versions"]["ok"] == 6 and result["totals"]["content"]["ok"] == 6
    assert result["totals"]["comments"]["ok"] == 6 and result["totals"]["containers"]["ok"] == 1
    assert result["totals"]["files"]["ok"] == 3
    assert _exports(clean) - reads_before == 6
    downloaded = clean.client.get(f"{BASE}/{import_id}/runs/{run['id']}/evidence", headers=clean.admin)
    assert downloaded.status_code == 200
    lines = [json.loads(line) for line in downloaded.text.splitlines()]
    assert [lines[0]["type"], lines[-1]["type"]] == ["header", "summary"]
    assert len([x for x in lines if x["type"] == "item"]) == result["evidence"]["items"]
    assert lines[-1]["verdict"] == "ready"
    assert {t["name"] for t in lines[0]["allowed_transformations"]} >= {"whitespace", "macro_note"}
    kept = [k for k in _store().objects if "/verifications/" in k]
    assert len(kept) == 1 and "/evidence-" in kept[0]


def test_changes_after_the_import_show_as_missing_or_different_items(clean):
    import_id = _imported(clean)
    site = clean.site
    site.versions["21"][0]["body"] = "<p>child edited 42</p>"
    site.versions["21"].append(
        {"number": 2, "createdAt": "2024-05-01T00:00:00Z", "authorId": "u1", "body": "<p>child v2</p>"}
    )
    site.pages["21"]["version"]["number"] = 2
    next(c for c in site.comments["20"] if c["id"] == "c5")["body"] = "<p>footer changed</p>"
    _execute(clean, "DELETE FROM artifact_pages WHERE title = 'Grandchild'")
    blob = _sql(
        clean,
        "SELECT v.html_key FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id "
        "WHERE a.title = 'In folder'",
    )[0]["html_key"]
    _store().objects.pop(blob)
    home_source = _sql(
        clean,
        "SELECT source_key FROM artifact_versions WHERE imported_original_id LIKE '%:10:v1' "
        "UNION ALL SELECT source_key FROM artifact_page_versions WHERE imported_original_id LIKE '%:10:v1'",
    )[0]["source_key"]
    _store().objects.pop(home_source)
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert result["verdict"] == "not_ready"
    assert found["content:10:v1"]["detail"] == "The stored page source is missing."
    assert found["page:22"]["status"] == "missing"
    assert found["page:21"]["changed_since_import"] is True
    assert found["version:21:v2"]["status"] == "missing"
    assert found["content:21:v1"]["status"] == "different"
    assert [f["check"] for f in found["content:21:v1"]["findings"]] == ["text", "numbers"]
    assert found["content:41:v1"]["status"] == "missing"
    assert found["comment:c5"]["status"] == "different"


def test_a_flattened_reply_and_a_link_back_to_confluence_are_reported(clean):
    site = clean.site
    site.comments["20"].append(
        {
            "id": "c7",
            "kind": "footer",
            "createdAt": "2024-02-08T00:00:00Z",
            "body": "<p>deeper</p>",
            "page": "20",
            "parent": "c6",
        }
    )
    site.versions["21"][0]["body"] = (
        '<p>See <a href="https://acme.atlassian.net/wiki/x/a+b">other</a> and '
        '<a href="https://acme.atlassian.net/wiki/spaces/ENG/pages/22/Grandchild">grandchild</a>.</p>'
    )
    import_id = _imported(clean)
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert found["comment:c7"]["detail"] == "reply depth not preserved"
    assert found["link:21:v1:https://acme.atlassian.net/wiki/x/a+b"]["status"] == "different"
    assert result["totals"]["links"] == {"ok": 1, "missing": 0, "different": 1, "unverified": 0, "excluded": 0}
    assert result["verdict"] == "not_ready"


def test_mentions_confluence_screens_icons_jira_and_links_into_other_spaces(clean):
    site = clean.site
    site.versions["21"][0]["body"] = (
        "<p>Ask "
        '<a href="https://acme.atlassian.net/wiki/people/u1?ref=confluence" class="confluence-userlink user-mention" '
        'data-account-id="u1">Ada Lovelace</a> about '
        '<a href="/wiki/label/ENG/roadmap">roadmap</a>, '
        '<img class="expand-control-image" src="/wiki/images/icons/grey_arrow_down.png">'
        '<a href="https://acme.atlassian.net/browse/ENG-7">ENG-7</a>, '
        '<a href="https://acme.atlassian.net/wiki/spaces/OPS/pages/700/Runbook">runbook</a> and '
        '<a href="https://acme.atlassian.net/wiki/spaces/ENG/pages/999/Gone">gone</a>, '
        '<a href="/wiki/display/ENG/Grandchild">display</a>, '
        '<a href="/wiki/spaces/ENG/blog/2026/11/11/900/News">news</a>, '
        '<a href="https://acme.atlassian.net/wiki/spaces/ENG/database/77">table</a> '
        '<img src="/wiki/images/icons/status/done.png" alt="(done)"> '
        '<img src="/wiki/images/icons/arrow_up.png" alt="Increasing"> '
        '<img src="/wiki/images/icons/accept.png">.</p>'
    )
    site.blog_posts.append({"id": "900", "title": "News"})
    site.comments["20"].append(
        {
            "id": "c8",
            "kind": "footer",
            "createdAt": "2024-02-09T00:00:00Z",
            "body": '<p>hi <ac:link><ri:user ri:account-id="u404" /></ac:link> and '
            '<a href="https://other.example.com/wiki/people/u1">profile</a></p>',
            "page": "20",
        }
    )
    site.other_pages["700"] = {"id": "700", "title": "Runbook", "status": "current", "spaceId": "2"}
    next(c for c in site.comments["20"] if c["id"] == "c5")["body"] = (
        '<p>ping <ac:link><ri:user ri:account-id="u2" /></ac:link></p>'
    )
    next(c for c in site.comments["20"] if c["id"] == "c6")["body"] = (
        '<p>See <a href="https://acme.atlassian.net/wiki/spaces/ENG/pages/22/Grandchild">grandchild</a>, '
        '<a href="/wiki/x/FQ">short</a>, <a href="/wiki/pages/viewpage.action?pageId=21">child</a>, '
        '<a href="/wiki/download/attachments/20/report.pdf?version=1">report</a> and '
        '<a href="/wiki/label/ENG/roadmap">roadmap</a>.</p>'
    )
    import_id = _imported(clean)
    html = (
        _store()
        .objects[
            _sql(
                clean,
                "SELECT html_key FROM artifact_page_versions WHERE imported_original_id LIKE :p "
                "UNION ALL SELECT html_key FROM artifact_versions WHERE imported_original_id LIKE :p",
                p="%:21:v1",
            )[0]["html_key"]
        ]
        .decode()
    )
    assert "@Ada Lovelace" in html and "/wiki/people/" not in html
    assert "/wiki/label/" not in html and "roadmap" in html and "grey_arrow_down" not in html
    assert "https://acme.atlassian.net/browse/ENG-7" in html
    assert 'href="/p/confluence/cloud-1/22"' in html and 'href="/p/confluence/cloud-1/900"' in html
    assert 'href="https://acme.atlassian.net/wiki/spaces/ENG/database/77"' in html
    assert "(done)" in html and "status/done.png" not in html
    assert "Increasing" in html and "[accept]" in html and "accept.png" not in html
    other = _sql(clean, "SELECT body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:c8")
    assert other[0]["body"] == "hi @user:u404 and [profile](https://other.example.com/wiki/people/u1)"
    body = _sql(clean, "SELECT body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:c5")
    assert body[0]["body"] == "ping @Grace Hopper"
    reply = _sql(clean, "SELECT body FROM artifact_comment_replies WHERE imported_original_id LIKE :p", p="%:c6")
    pdf = hashlib.sha256(PDF).hexdigest()
    assert reply[0]["body"] == (
        "See [grandchild](/p/confluence/cloud-1/22), [short](/p/confluence/cloud-1/21), "
        f"[child](/p/confluence/cloud-1/21), [report](agnes-asset:{pdf}) and roadmap."
    )
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert "content:21:v1" not in found and "comment:c5" not in found and "comment:c6" not in found
    assert not [k for k in found if k.startswith("link:comment:c6:")]
    assert result["totals"]["links"]["ok"] >= 3
    reported = [k for k in found if k.startswith("link:21:v1:https://acme.atlassian.net/")]
    assert reported == ["link:21:v1:https://acme.atlassian.net/wiki/spaces/ENG/database/77"]
    assert found[reported[0]]["detail"] == "Link to Confluence"
    assert found["link:21:v1:/p/confluence/cloud-1/900"]["detail"] == (
        "A blog post of this Space; blog posts are not imported"
    )
    assert "link:21:v1:/p/confluence/cloud-1/22" not in found
    icons = [k for k in found if k.startswith("icon:21:v1:")]
    assert icons == ["icon:21:v1:0:accept"]
    assert found[icons[0]]["detail"] == "Icon without text replaced by its file name"
    assert found["comment:c8"]["status"] == "unverified"
    assert found["comment:c8"]["detail"] == "A mention could not be resolved to a name."
    assert found["link:21:v1:/p/confluence/cloud-1/700"]["status"] == "excluded"
    assert found["link:21:v1:/p/confluence/cloud-1/700"]["detail"] == "In Space OPS, not imported yet"
    assert found["link:21:v1:/p/confluence/cloud-1/700"]["category"] == "space_links"
    assert found["link:21:v1:/p/confluence/cloud-1/999"]["detail"] == "Target page does not exist in Confluence"
    assert result["totals"]["space_links"]["excluded"] == 1
    assert result["verdict"] == "not_ready"


JIRA_WAITING = (
    '<span class="jira-issue conf-macro output-block" data-jira-key="ENG-7" data-macro-name="jira">'
    '<a href="https://acme.atlassian.net/browse/ENG-7" class="jira-issue-key">'
    '<span class="aui-icon issue-placeholder"></span>ENG-7</a> - <span class="summary">Getting issue details...</span> '
    '<span class="aui-lozenge issue-placeholder">STATUS</span></span>'
)
JIRA_RENDERED = (
    '<span class="confluence-jim-macro jira-issue" data-jira-key="ENG-7" data-macro-name="jira">'
    '<a href="https://acme.atlassian.net/browse/ENG-7?src=confmacro" class="jira-issue-key">ENG-7</a> - '
    '<span class="summary">Fix the login form</span> <span class="aui-lozenge">Done</span></span>'
)


def test_jira_macros_old_version_ids_text_fragments_container_links_deactivated_mentions_and_comment_code(clean):
    site = clean.site
    first = site.versions["20"][0]
    first["body"] += (
        f"<p>Track {JIRA_WAITING} and read "
        '<a href="/wiki/pages/viewpage.action?pageId=2201">the old grandchild</a>, '
        '<a href="https://acme.atlassian.net/wiki/spaces/ENG/pages/22/Grandchild#:~:text=grand">a quote</a>, '
        '<a href="https://acme.atlassian.net/wiki/spaces/ENG/pages/21/Child#Steps">steps</a> and '
        '<a href="https://acme.atlassian.net/wiki/spaces/ENG/database/77">the table</a>.</p>'
    )
    site.historical["2201"] = "22"
    site.search_extra.append({"id": "77", "type": "database", "title": "Table"})
    root = next(c for c in site.comments["20"] if c["id"] == "c5")
    root["body"] = (
        '<p>Ask <ac:link><ri:user ri:account-id="u404" /></ac:link> about '
        '<ac:link ac:anchor="Steps"><ri:page ri:content-title="Child" />'
        "<ac:plain-text-link-body><![CDATA[the steps]]></ac:plain-text-link-body></ac:link> and "
        '<a href="https://acme.atlassian.net/wiki/spaces/ENG/pages/22">https://acme.atlassian.net/wiki/spaces/ENG/pages/22</a>.</p>'
    )
    root["adf"] = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "mention", "attrs": {"id": "u404", "text": "@Sam Doe (Deactivated)"}}],
            }
        ],
    }
    reply = next(c for c in site.comments["20"] if c["id"] == "c6")
    reply["body"] = (
        '<p>Logs in <a href="https://chat.example.com/archives/C1/p2">https://chat.example.com/archives/C1/p2</a></p>'
        '<ac:structured-macro ac:name="code" ac:schema-version="1"><ac:parameter ac:name="language">json</ac:parameter>'
        '<ac:parameter ac:name="theme">Midnight</ac:parameter>'
        '<ac:plain-text-body><![CDATA[{"level": -2, "ok": true}]]></ac:plain-text-body></ac:structured-macro><p />'
    )
    import_id = _imported(clean)
    html = _store().objects[_guide_revision(clean, 1)["html_key"]].decode()
    links = _links(html)
    assert links["ENG-7"] == ["https://acme.atlassian.net/browse/ENG-7"]
    assert "Track ENG-7 and read" in _text(html) and "Getting issue details" not in html
    assert links["the old grandchild"] == ["/p/confluence/cloud-1/22"]
    assert links["a quote"] == ["/p/confluence/cloud-1/22"]
    assert links["steps"] == ["/p/confluence/cloud-1/21#Steps"]
    thread = _sql(clean, "SELECT body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:c5")
    assert thread[0]["body"] == (
        "Ask @Sam Doe (Deactivated) about [the steps](/p/confluence/cloud-1/21#Steps) and "
        "[https://acme.atlassian.net/wiki/spaces/ENG/pages/22](/p/confluence/cloud-1/22)."
    )
    code = _sql(clean, "SELECT body FROM artifact_comment_replies WHERE imported_original_id LIKE :p", p="%:c6")
    assert code[0]["body"] == (
        "Logs in [https://chat.example.com/archives/C1/p2](https://chat.example.com/archives/C1/p2)\n\n"
        '```json\n{"level": -2, "ok": true}\n```'
    )
    first["body"] = first["body"].replace(JIRA_WAITING, JIRA_RENDERED)
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert "content:20:v1" not in found and "comment:c5" not in found and "comment:c6" not in found
    assert not [k for k in found if k.startswith(("link:20:v1:/p/", "link:comment:"))]
    table = found["link:20:v1:https://acme.atlassian.net/wiki/spaces/ENG/database/77"]
    assert table["status"] == "excluded" and table["container"] == "77"
    assert found["container:77"]["status"] == "excluded"
    assert {"jira_issue", "jira_link_source", "text_fragment", "historical_version_link"} <= set(
        result["allowed_transformations"]
    )
    _rewrite(clean, _guide_revision(clean, 1), lambda html: html.replace(">ENG-7</a>", ">ENG-8</a>"))
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["content:20:v1"]["status"] == "different"


def test_a_jira_link_keeps_its_own_host_and_comment_code_is_compared_exactly(clean):
    site = clean.site
    site.versions["20"][0]["body"] += (
        '<p>Ticket <a data-jira-key="ENG-9" href="https://jira.other.example/browse/ENG-9?src=confmacro">ENG-9</a> '
        'and <span class="jira-issue" data-jira-key="ENG-10"><span>ENG-10</span></span>.</p>'
    )
    code = 'if balance > limit:\n    home = "https://acme.atlassian.net/wiki/spaces/ENG/pages/21"\n    fence = """\n```\n"""'
    next(c for c in site.comments["20"] if c["id"] == "c5")["body"] = (
        '<p>Check</p><ac:structured-macro ac:name="code"><ac:parameter ac:name="language">python</ac:parameter>'
        '<ac:parameter ac:name="title">Rules</ac:parameter>'
        f"<ac:plain-text-body><![CDATA[{code}]]></ac:plain-text-body></ac:structured-macro>"
    )
    next(c for c in site.comments["20"] if c["id"] == "c6")["body"] = (
        "<p><strong>Example</strong></p><pre>x &gt; y</pre>"
    )
    import_id = _imported(clean)
    revision = _guide_revision(clean, 1)
    html = _store().objects[revision["html_key"]].decode()
    links = _links(html)
    assert links["ENG-9"] == ["https://jira.other.example/browse/ENG-9"]
    assert "ENG-10" not in links and "Ticket ENG-9 and ENG-10." in _text(html)
    thread = _sql(
        clean, "SELECT id, body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:comment:c5"
    )[0]
    assert thread["body"] == f"Check\n\n**Rules**\n````python\n{code}\n````"
    reply = _sql(clean, "SELECT body FROM artifact_comment_replies WHERE imported_original_id LIKE :p", p="%:c6")
    assert reply[0]["body"] == "**Example**\n\n```\nx > y\n```"
    found = _by_key(_verify(clean, import_id)["result"])
    assert "content:20:v1" not in found and "comment:c5" not in found and "comment:c6" not in found
    assert not [k for k in found if k.startswith("link:comment:c5:")]
    _execute(
        clean,
        "UPDATE artifact_comment_threads SET body = :b WHERE id = :i",
        b=f"Check\n\n**Rules**\n````python\n{code}\n`````  ".replace("\n", "\r\n"),
        i=thread["id"],
    )
    assert "comment:c5" not in _by_key(_verify(clean, import_id)["result"])
    _execute(
        clean,
        "UPDATE artifact_comment_threads SET body = :b WHERE id = :i",
        b=thread["body"] + "\n\n``x [label](https://elsewhere.example/a)`",
        i=thread["id"],
    )
    assert "The links differ." in _by_key(_verify(clean, import_id)["result"])["comment:c5"]["detail"]
    _rewrite(clean, revision, lambda text: text.replace("jira.other.example", "acme.atlassian.net"))
    _execute(
        clean,
        "UPDATE artifact_comment_threads SET body = :b WHERE id = :i",
        b=thread["body"].replace("balance > limit", "balance < limit"),
        i=thread["id"],
    )
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["content:20:v1"]["status"] == "different"
    assert found["comment:c5"]["detail"] == "The code differs."
    _execute(
        clean,
        "UPDATE artifact_comment_threads SET body = :b WHERE id = :i",
        b=thread["body"].replace("````", "```"),
        i=thread["id"],
    )
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["comment:c5"]["detail"] == "The code differs."


def test_a_swapped_file_a_missing_file_blob_and_a_comment_on_a_file_are_reported(clean):
    import hashlib

    clean.site.attachment_comments["att2"] = ["fc1"]
    import_id = _imported(clean)
    pdf, png, png2 = (hashlib.sha256(data).hexdigest() for data in (PDF, PNG, PNG2))
    latest = _sql(
        clean,
        "SELECT v.artifact_id, v.number, v.html_key FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id "
        "WHERE a.title = 'Guide' AND v.imported_original_id LIKE '%:20:v2'",
    )[0]
    store = _store()
    html = store.objects[latest["html_key"]].replace(f"agnes-asset:{pdf}".encode(), f"agnes-asset:{png2}".encode())
    store.objects[latest["html_key"]] = html
    _execute(
        clean,
        "UPDATE artifact_versions SET html_sha256 = :s WHERE artifact_id = :a AND number = :n",
        s=hashlib.sha256(html).hexdigest(),
        a=latest["artifact_id"],
        n=latest["number"],
    )
    key = _sql(clean, "SELECT object_key FROM artifact_assets WHERE sha256 = :s", s=png)[0]["object_key"]
    store.objects.pop(key)
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert found["file:att2:v1"]["status"] == "different"
    assert found["file:att1:v1"]["status"] == "missing"
    assert found["file:att1:v1"]["detail"] == "The stored file bytes are missing."
    assert found["attachment_comment:fc1"]["status"] == "excluded"
    assert result["totals"]["files"]["ok"] == 1
    assert result["verdict"] == "not_ready"


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: dict[str, list[str]] = {}
        self.open: list[tuple[str, list[str]]] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.open.append((dict(attrs).get("href") or "", []))

    def handle_endtag(self, tag):
        if tag == "a" and self.open:
            href, label = self.open.pop()
            self.links.setdefault("".join(label).strip(), []).append(href)

    def handle_data(self, data):
        self.text.append(data)
        for _, label in self.open:
            label.append(data)


def _links(html: str) -> dict[str, list[str]]:
    parser = _Anchors()
    parser.feed(html)
    return parser.links


def _text(html: str) -> str:
    parser = _Anchors()
    parser.feed(html)
    return " ".join("".join(parser.text).split())


def _guide_revision(w, number: int) -> dict:
    return _sql(
        w,
        "SELECT v.artifact_id, v.number, v.html_key FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id "
        f"WHERE a.title = 'Guide' AND v.imported_original_id LIKE '%:20:v{number}'",
    )[0]


def _rewrite(w, revision: dict, change) -> None:
    store = _store()
    html = change(store.objects[revision["html_key"]].decode())
    store.objects[revision["html_key"]] = html.encode()
    _execute(
        w,
        "UPDATE artifact_versions SET html_sha256 = :s WHERE artifact_id = :a AND number = :n",
        s=hashlib.sha256(html.encode()).hexdigest(),
        a=revision["artifact_id"],
        n=revision["number"],
    )


def test_an_image_pointing_at_the_wrong_file_version_and_a_file_listed_on_the_wrong_page_version(clean):
    import_id = _imported(clean)
    png, png2, pdf = (hashlib.sha256(data).hexdigest() for data in (PNG, PNG2, PDF))
    entry = f'<li><a class="import-file" href="agnes-asset:{pdf}">report.pdf</a> (version 1)</li>'
    second, first = _guide_revision(clean, 2), _guide_revision(clean, 1)
    _rewrite(
        clean,
        second,
        lambda html: html.replace(f'src="agnes-asset:{png2}"', f'src="agnes-asset:{png}"', 1).replace(entry, ""),
    )
    _rewrite(clean, first, lambda html: html.replace("<ul>", "<ul>" + entry, 1))
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["content:20:v2"]["status"] == "different"
    assert [f["check"] for f in found["content:20:v2"]["findings"]] == ["images"]
    assert found["file:att2:v1"]["detail"] == "Listed on page version 1 instead of version 2."


def test_a_changed_sign_and_a_changed_link_in_a_comment_are_differences(clean):
    next(c for c in clean.site.comments["20"] if c["id"] == "c5")["body"] = (
        '<p>limit -100 see <a href="https://example.com/a">a</a></p>'
    )
    import_id = _imported(clean)
    thread = _sql(
        clean, "SELECT id, body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:comment:c5"
    )[0]
    assert "-100" in thread["body"]
    _execute(
        clean,
        "UPDATE artifact_comment_threads SET body = :b WHERE id = :i",
        b=thread["body"].replace("-100", "100").replace("example.com/a", "example.com/b"),
        i=thread["id"],
    )
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["comment:c5"]["detail"] == "The body differs.; The links differ."


def test_a_whiteboard_no_page_leads_to_is_found_and_a_failed_space_search_is_incomplete(clean):
    import_id = _imported(clean)
    clean.site.search_extra.append({"id": "77", "type": "whiteboard", "title": "Board"})
    result = _verify(clean, import_id)["result"]
    assert _by_key(result)["container:77"]["status"] == "excluded"
    assert result["complete"]["containers"] is True
    clean.site.hook = lambda n, path, query: (400,) if path == "/rest/api/search" else None
    result = _verify(clean, import_id)["result"]
    assert result["complete"]["containers"] is False
    assert "did not list the folders" in result["incomplete_reasons"]["containers"][0]
    assert result["verdict"] == "not_ready"


def test_a_comment_edit_and_a_trashed_artifact_during_the_check_are_seen_before_the_verdict(clean):
    import_id = _imported(clean)
    reads = {"pages": 0}

    def during(n, path, query):
        if path == "/api/v2/spaces/1/pages" and "cursor" not in query:
            reads["pages"] += 1
            if reads["pages"] == 3:
                comment = next(c for c in clean.site.comments["20"] if c["id"] == "c5")
                comment.update({"body": "<p>edited meanwhile</p>", "editedAt": "2024-03-01T00:00:00Z"})
                _execute(clean, "UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE title = 'In folder'")
        return None

    clean.site.hook = during
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert reads["pages"] == 4
    assert found["comment:c5"]["status"] == "different"
    assert found["page:20"]["changed_since_import"] is True
    assert found["page:41"]["detail"] == "Only in the trash."
    assert result["verdict"] == "not_ready"


def test_an_interrupted_revalidation_starts_over_and_sees_a_late_comment_and_a_new_page(clean, monkeypatch):
    from src.knowledge_import import verify_source
    from src.knowledge_import.confluence_client import ConfluenceError

    import_id = _imported(clean)
    monkeypatch.setattr("src.knowledge_import.run.SLICE_SECONDS", 0.0)
    state = {"lists": 0, "interrupted": False}

    def count(n, path, query):
        if path == "/api/v2/spaces/1/pages" and "cursor" not in query:
            state["lists"] += 1
        return None

    real = verify_source.page_marker

    def marker(client, page_id, tick=None):
        if state["lists"] >= 4 and not state["interrupted"]:
            state["interrupted"] = True
            clean.site.comments["20"].append(
                {"id": "c9", "kind": "footer", "createdAt": "2024-02-09T00:00:00Z", "body": "<p>late</p>", "page": "20"}
            )
            clean.site.add_page("50", "Late page", parent="10", body="<p>late page</p>")
            raise ConfluenceError("unreachable")
        return real(client, page_id, tick)

    clean.site.hook = count
    monkeypatch.setattr(verify_source, "page_marker", marker)
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert state["interrupted"] and state["lists"] == 6
    assert found["comment:c9"]["status"] == "missing"
    assert found["page:20"]["changed_since_import"] is True
    assert found["page:50"]["status"] == "missing"
    assert found["page:50"]["changed_since_import"] is True
    assert result["verdict"] == "not_ready"


def test_a_reply_added_after_its_page_was_checked_is_seen(clean):
    import_id = _imported(clean)
    reads = {"pages": 0}

    def during(n, path, query):
        if path == "/api/v2/spaces/1/pages" and "cursor" not in query:
            reads["pages"] += 1
            if reads["pages"] == 3:
                clean.site.comments["20"].append(
                    {
                        "id": "c10",
                        "kind": "footer",
                        "createdAt": "2024-02-10T00:00:00Z",
                        "body": "<p>late reply</p>",
                        "page": "20",
                        "parent": "c6",
                    }
                )
        return None

    clean.site.hook = during
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["comment:c10"]["status"] == "missing"
    assert found["page:20"]["changed_since_import"] is True


def test_a_wrong_file_behind_a_comment_file_link_is_a_difference(clean):
    next(c for c in clean.site.comments["20"] if c["id"] == "c6")["body"] = (
        '<p>See <a href="/wiki/download/attachments/20/report.pdf?version=1">report</a></p>'
    )
    import_id = _imported(clean)
    pdf, png = (hashlib.sha256(data).hexdigest() for data in (PDF, PNG))
    reply = _sql(clean, "SELECT id, body FROM artifact_comment_replies WHERE imported_original_id LIKE :p", p="%:c6")
    assert reply[0]["body"] == f"See [report](agnes-asset:{pdf})"
    assert "comment:c6" not in _by_key(_verify(clean, import_id)["result"])
    _execute(
        clean,
        "UPDATE artifact_comment_replies SET body = :b WHERE id = :i",
        b=f"See [report](agnes-asset:{png})",
        i=reply[0]["id"],
    )
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["comment:c6"]["detail"] == "The links differ."


def test_a_legacy_user_key_mention_takes_the_name_from_the_comment_document_when_the_counts_match(clean):
    comments = clean.site.comments["20"]
    root = next(c for c in comments if c["id"] == "c5")
    root["body"] = (
        '<p>hi <ac:link><ri:user ri:userkey="0a1b2c3d4e5f60718293a4b5c6d7e8f9" /></ac:link> could i get permission</p>'
    )
    root["adf"] = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "hi "},
                    {"type": "mention", "attrs": {"id": "acc-former", "text": "@Former user (Deleted)"}},
                    {"type": "text", "text": " could i get permission"},
                ],
            }
        ],
    }
    reply = next(c for c in comments if c["id"] == "c6")
    reply["body"] = (
        '<p>ask <ri:user ri:userkey="11111111111111111111111111111111" /> and '
        '<ri:user ri:userkey="22222222222222222222222222222222" /></p>'
    )
    reply["adf"] = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "mention", "attrs": {"id": "acc-one", "text": "@One"}}]}
        ],
    }
    comments.append(
        {
            "id": "c11",
            "kind": "footer",
            "createdAt": "2024-02-08T00:00:00Z",
            "body": '<p>hey <ri:user ri:userkey="33333333333333333333333333333333" /></p>',
            "page": "20",
            "adf_version": 4,
            "adf": {
                "type": "doc",
                "content": [
                    {"type": "paragraph", "content": [{"type": "mention", "attrs": {"id": "acc-two", "text": "@Two"}}]}
                ],
            },
        }
    )
    import_id = _imported(clean)
    thread = _sql(clean, "SELECT body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:c5")
    assert thread[0]["body"] == "hi @Former user (Deleted) could i get permission"
    answer = _sql(clean, "SELECT body FROM artifact_comment_replies WHERE imported_original_id LIKE :p", p="%:c6")
    assert answer[0]["body"] == (
        "ask @user:11111111111111111111111111111111 and @user:22222222222222222222222222222222"
    )
    edited = _sql(clean, "SELECT body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:c11")
    assert edited[0]["body"] == "hey @user:33333333333333333333333333333333"
    found = _by_key(_verify(clean, import_id)["result"])
    assert "comment:c5" not in found
    assert found["comment:c6"]["detail"] == "A mention could not be resolved to a name."
    assert found["comment:c11"]["detail"] == "A mention could not be resolved to a name."


def test_images_in_comments_import_as_the_stored_file_of_their_time_and_a_missing_one_is_reported(clean):
    clean.site.attachments["20"].append(
        {
            "id": "att3",
            "title": "new.png",
            "mediaType": "image/png",
            "versions": [
                {"number": 1, "createdAt": "2024-01-10T00:00:00Z", "bytes": PNG, "title": "old.png"},
                {"number": 2, "createdAt": "2024-01-20T00:00:00Z", "bytes": PNG2, "title": "new.png"},
            ],
        }
    )
    comments = clean.site.comments["20"]
    next(c for c in comments if c["id"] == "c5")["body"] = (
        '<ac:image ac:height="250"><ri:attachment ri:filename="diagram.png"><ri:page ri:content-title="Guide" />'
        '</ri:attachment></ac:image><ac:image><ri:attachment ri:filename="old.png" ri:version-at-save="2" />'
        "</ac:image><p>already exists</p>"
    )
    next(c for c in comments if c["id"] == "c6")["body"] = (
        '<p>before <ac:image><ri:attachment ri:filename="diagram.png" ri:version-at-save="2" /></ac:image> '
        'and <ac:image><ri:attachment ri:filename="![x](https://evil.example.com/p.png)" /></ac:image> and '
        '<ac:image><ri:attachment ri:filename="diagram.png"><ri:page ri:content-title="Child" /></ri:attachment>'
        "</ac:image></p>"
    )
    comments.append(
        {
            "id": "c12",
            "kind": "footer",
            "createdAt": "2024-02-08T00:00:00Z",
            "body": '<p>chart <ac:image><ri:url ri:value="images/chart.png" /></ac:image></p>',
            "page": "20",
        }
    )
    import_id = _imported(clean)
    png, png2 = (hashlib.sha256(data).hexdigest() for data in (PNG, PNG2))
    thread = _sql(clean, "SELECT body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:c5")
    assert thread[0]["body"] == f"![](agnes-asset:{png})![](agnes-asset:{png2})\n\nalready exists"
    reply = _sql(clean, "SELECT body FROM artifact_comment_replies WHERE imported_original_id LIKE :p", p="%:c6")
    assert reply[0]["body"] == (
        f"before ![](agnes-asset:{png2}) and "
        "(image not imported: \\!\\[x\\]\\(https\\://evil\\.example\\.com/p\\.png\\)) and "
        "(image not imported: diagram\\.png)"
    )
    chart = _sql(clean, "SELECT body FROM artifact_comment_threads WHERE imported_original_id LIKE :p", p="%:c12")
    assert chart[0]["body"] == "chart (image not imported: images/chart\\.png)"
    found = _by_key(_verify(clean, import_id)["result"])
    assert "comment:c5" not in found
    assert "The links differ." in found["comment:c6"]["detail"]
    assert "The links differ." in found["comment:c12"]["detail"]


DATABASE_FIELDS = [
    {"id": "f1", "name": "Topic", "type": "text"},
    {"id": "f2", "name": "Requestor", "type": "user"},
    {"id": "f3", "name": "Votes", "type": "number"},
]
needs_engine = pytest.mark.skipif(importlib.util.find_spec("ironcalc") is None, reason="needs the ironcalc wheel")


def _entry(entry_id, topic, users, votes, **extra):
    return {
        "id": entry_id,
        "databaseId": "50",
        "values": {
            "f1": {"type": "text", "plain": topic, "rich": None},
            "f2": {"type": "user", "value": [{"accountId": u} for u in users]},
            "f3": {"type": "number", "value": votes},
            **extra,
        },
    }


def _with_database(w, fields=DATABASE_FIELDS, entries=None):
    w.flags["artifact_sheets"] = True
    w.site.add_database(
        "50",
        "Topics",
        "22",
        fields,
        entries
        or [
            _entry("e1", "=SUM(1)", ["u1", "u2"], "3"),
            _entry("e2", "Roadmap https://acme.atlassian.net/wiki/spaces/ENG/pages/22/Grandchild.", ["u404"], None),
            _entry("e3", "", [], -0.5),
        ],
    )


DATABASE_LINKS = (
    '<p>See <a href="https://acme.atlassian.net/wiki/spaces/ENG/database/50/Topics?view=list">topics</a> and '
    '<a href="/wiki/spaces/ENG/database/50">the table</a>.</p>'
)


def _page_html(w, source_id) -> str:
    return _store().objects[_page_key(w, source_id)].decode()


def _page_key(w, source_id) -> str:
    return _sql(
        w, "SELECT html_key FROM artifact_page_versions WHERE imported_original_id LIKE :p", p=f"%:{source_id}:v1"
    )[0]["html_key"]


def _stub_html(w) -> str:
    return _page_html(w, "50")


def _sheet_cells(sheet_id, area):
    from app.instance_config import artifacts_limits
    from src.artifacts.service import service
    from src.artifacts.sheets import engine

    limits = artifacts_limits()
    native = engine.rebuild_native(service().read_workbook(sheet_id), limits).native
    return [
        [None if c["value"] == "" else c["value"] for c in row]
        for row in engine.read_range(native, 0, area, limits).rows
    ]


@needs_engine
def test_a_database_becomes_a_sheet_in_its_space_and_verify_compares_every_cell(clean):
    from app.instance_config import artifacts_origin

    _with_database(clean)
    clean.site.versions["21"][0]["body"] = DATABASE_LINKS
    import_id = _imported(clean)
    child = _page_html(clean, "21")
    assert child.count('href="/p/confluence/cloud-1/50"') == 2 and "/database/50" not in child
    sheets = _sql(clean, "SELECT * FROM artifacts WHERE content_kind = 'sheet'")
    assert [(s["title"], s["origin"]) for s in sheets] == [("Topics", "confluence")]
    sheet = sheets[0]
    owners = _sql(clean, "SELECT DISTINCT owner_user_id FROM artifacts WHERE origin = 'confluence'")
    assert [o["owner_user_id"] for o in owners] == [sheet["owner_user_id"]]
    originals = _sql(clean, "SELECT imported_original_id FROM artifact_versions WHERE artifact_id = :a", a=sheet["id"])
    assert [o["imported_original_id"] for o in originals] == ["confluence:cloud-1:50"]
    assert _sql(clean, "SELECT 1 FROM artifact_space_members WHERE member_artifact_id = :a", a=sheet["id"])
    assert f'href="/p/{sheet["share_id"]}"' in _stub_html(clean)
    origin = artifacts_origin()
    assert origin
    assert _sheet_cells(sheet["id"], "A1:C4") == [
        ["Topic", "Requestor", "Votes"],
        ["=SUM(1)", "Ada Lovelace, Grace Hopper", 3],
        [f"Roadmap {origin}/p/confluence/cloud-1/22.", "Unknown user", None],
        [None, None, -0.5],
    ]
    assert _run(clean, import_id)["state"] == "done"
    assert len(_sql(clean, "SELECT id FROM artifacts WHERE content_kind = 'sheet'")) == 1
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert result["verdict"] == "ready", found
    assert result["totals"]["containers"]["ok"] == 2
    assert not [k for k in found if k.startswith("link:")]
    key = _page_key(clean, "50")
    kept = _store().objects[key]
    _store().objects[key] = kept.replace(f'href="/p/{sheet["share_id"]}"'.encode(), b'href="https://example.com"')
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["container:50"]["detail"] == (
        "The database's page does not link to its Sheet; import the Space again to repair it."
    )
    _store().objects[key] = kept
    clean.site.databases["50"]["entries"][1]["values"]["f1"]["plain"] = "Roadmap 2"
    found = _by_key(_verify(clean, import_id)["result"])
    assert found["container:50"]["status"] == "different"
    assert found["container:50"]["detail"] == "Row 3, column 1 of the Sheet differs from Confluence."


@needs_engine
def test_a_file_cell_and_a_link_into_another_space_keep_the_database_from_passing(clean):
    clean.site.other_pages["700"] = {"id": "700", "title": "Runbook", "status": "current", "spaceId": "2"}
    files = {"type": "attachment", "id": "f4", "name": "Files"}
    _with_database(
        clean,
        fields=[*DATABASE_FIELDS, files],
        entries=[
            _entry(
                "e1",
                "See https://acme.atlassian.net/wiki/spaces/OPS/pages/700/Runbook",
                [],
                7,
                f4={"type": "attachment", "value": [{"mediaId": "m1"}]},
            )
        ],
    )
    import_id = _imported(clean)
    sheet = _sql(clean, "SELECT id FROM artifacts WHERE content_kind = 'sheet'")[0]["id"]
    from app.instance_config import artifacts_origin

    assert _sheet_cells(sheet, "A2:D2") == [[f"See {artifacts_origin()}/p/confluence/cloud-1/700", None, 7, "File m1"]]
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    link = found["link:database:50:/p/confluence/cloud-1/700"]
    assert (link["category"], link["status"]) == ("space_links", "excluded")
    assert found["container:50"]["status"] == "different"
    assert found["container:50"]["detail"] == "Row 2, column 4 holds a file, which is not copied."
    assert result["verdict"] == "not_ready"


SITE_PAGE = "https://acme.atlassian.net/wiki/spaces/ENG/pages/22/Grandchild"
SHORT_LINK = "https://acme.atlassian.net/wiki/x/abc"


def _context():
    from src.knowledge_import import database

    return database.Context(
        users=None,
        titles={},
        cloud_id="c",
        origin="https://hub",
        rewrite=lambda url: "/p/confluence/c/22" if "/pages/22" in url else None,
        site_base="https://acme.atlassian.net",
    )


@pytest.mark.parametrize(
    ("value", "text", "number", "lossy", "hrefs"),
    [
        ({"type": "number", "value": 3}, "3", True, 0, []),
        ({"type": "number", "value": 2.5}, "2.5", True, 0, []),
        ({"type": "select", "value": "odd"}, '{"type": "select", "value": "odd"}', False, 0, []),
        ({"type": "checkbox", "value": "yes"}, '{"type": "checkbox", "value": "yes"}', False, 0, []),
        (
            {"type": "text", "plain": None, "rich": {"type": "doc"}},
            '{"plain": null, "rich": {"type": "doc"}, "type": "text"}',
            False,
            0,
            [],
        ),
        ({"type": "text", "value": "lost"}, '{"type": "text", "value": "lost"}', False, 0, []),
        ({"type": "hyperlink", "value": [{"href": "x"}]}, '{"href": "x"}', False, 0, []),
        ({"type": "rating", "value": {"stars": 4}}, '{"type": "rating", "value": {"stars": 4}}', False, 0, []),
        (
            {"type": "text", "plain": SITE_PAGE.replace("https", "HTTPS"), "rich": None},
            "https://hub/p/confluence/c/22",
            False,
            0,
            ["/p/confluence/c/22"],
        ),
        (
            {"type": "text", "plain": "see /wiki/spaces/ENG/pages/22/Grandchild.", "rich": None},
            "see https://hub/p/confluence/c/22.",
            False,
            0,
            ["/p/confluence/c/22"],
        ),
        (
            {"type": "select", "value": [{"id": "o1", "label": SITE_PAGE}]},
            "https://hub/p/confluence/c/22",
            False,
            0,
            ["/p/confluence/c/22"],
        ),
        (
            {"type": "text", "value": SHORT_LINK},
            f'{{"type": "text", "value": "{SHORT_LINK}"}}',
            False,
            0,
            [SHORT_LINK],
        ),
        (
            {"type": "attachment", "value": {"mediaId": "m1"}},
            '{"type": "attachment", "value": {"mediaId": "m1"}}',
            False,
            1,
            [],
        ),
        ({"type": "entryLink", "value": ["e1"]}, "e1", False, 1, []),
        ({"type": "attachment", "value": [{"mediaId": "m1"}]}, "File m1", False, 1, []),
        ({"type": "attachment", "value": []}, "", False, 0, []),
        ({"type": "entryLink", "value": []}, "", False, 0, []),
        ({"type": "pageDetails", "value": None}, "", False, 0, []),
        ({"type": "number", "value": "9007199254740993"}, "9007199254740993", False, 0, []),
        ({"type": "number", "value": 9007199254740993}, "9007199254740993", False, 0, []),
        ({"type": "number", "value": "0.1"}, "0.1", True, 0, []),
        (
            {
                "type": "text",
                "plain": "Lifecycle",
                "rich": {"content": [{"marks": [{"type": "link", "attrs": {"href": SITE_PAGE}}]}]},
            },
            "Lifecycle (https://hub/p/confluence/c/22)",
            False,
            0,
            ["/p/confluence/c/22"],
        ),
        (
            {"type": "text", "plain": SITE_PAGE, "rich": {"content": [{"attrs": {"href": SITE_PAGE}}]}},
            "https://hub/p/confluence/c/22",
            False,
            0,
            ["/p/confluence/c/22"],
        ),
        (
            {"type": "hyperlink", "value": [{"label": "Read this", "href": SITE_PAGE}]},
            'Read this {"href": "https://hub/p/confluence/c/22"}',
            False,
            0,
            ["/p/confluence/c/22"],
        ),
        ({"type": "number", "value": "4", "unit": "days"}, '4 {"unit": "days"}', False, 0, []),
        (
            {"type": "text", "plain": "see //acme.atlassian.net/wiki/spaces/ENG/pages/22/Grandchild", "rich": None},
            "see https://hub/p/confluence/c/22",
            False,
            0,
            ["/p/confluence/c/22"],
        ),
        (
            {"type": "text", "plain": "see //acme.atlassian.net/wiki/x/abc", "rich": None},
            "see //acme.atlassian.net/wiki/x/abc",
            False,
            0,
            [SHORT_LINK],
        ),
    ],
)
def test_a_database_value_is_never_dropped_and_its_links_and_losses_are_recorded(value, text, number, lossy, hrefs):
    from src.knowledge_import import database

    table = database.Table()
    cell = database.render_value(value, _context(), table, 2, 1)
    assert (cell.text, cell.number, len(table.lossy), table.hrefs) == (text, number, lossy, hrefs)


@pytest.mark.parametrize(
    ("text", "stored", "same"),
    [
        ("0.1", 0.1, True),
        ("2", 2.0, True),
        ("2", 2.0000000000000004, False),
        ("9007199254740992", 9007199254740993, False),
    ],
)
def test_verify_compares_a_number_cell_exactly(text, stored, same):
    from src.knowledge_import import database

    assert database._same(database.Cell(text, number=True), stored) is same


@needs_engine
@pytest.mark.parametrize("later_fails", [False, True])
def test_a_database_cell_linking_a_database_imported_after_it_points_at_that_database_page(clean, later_fails):
    from app.instance_config import artifacts_origin

    _with_database(
        clean,
        entries=[_entry("e1", "See https://acme.atlassian.net/wiki/spaces/ENG/database/60", [], None)],
    )
    clean.site.add_database("60", "Later", "22", DATABASE_FIELDS, [_entry("e9", "Later row", [], None)])
    if later_fails:
        clean.site.hook = lambda n, path, query: (403,) if path == "/api/v2/databases/60/entries" else None
    import_id = _inventoried(clean)
    run = _run(clean, import_id)
    assert [a["root_page_id"] for a in run["artifacts"] if a["root_page_id"] in ("50", "60")] == ["50", "60"]
    first = _sql(clean, "SELECT id FROM artifacts WHERE content_kind = 'sheet' AND title = 'Topics'")[0]["id"]
    assert _sheet_cells(first, "A2:A2") == [[f"See {artifacts_origin()}/p/confluence/cloud-1/60"]]
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    assert "link:database:50:/p/confluence/cloud-1/60" not in found
    if later_fails:
        assert found["container:60"]["status"] == "missing"
        assert result["verdict"] == "not_ready"
    else:
        assert result["verdict"] == "ready", found


def test_a_cell_that_is_not_a_field_value_makes_the_database_unreadable():
    from src.knowledge_import import database

    with pytest.raises(database.DatabaseUnreadable):
        database.render_value("plain text", _context(), database.Table(), 2, 1)


def test_a_database_whose_rows_cannot_be_read_stays_a_note_and_blocks_the_verdict(clean):
    _with_database(clean)
    clean.site.hook = lambda n, path, query: (403,) if path == "/api/v2/databases/50/entries" else None
    clean.site.versions["21"][0]["body"] = DATABASE_LINKS
    import_id = _inventoried(clean)
    run = _run(clean, import_id)
    assert run["state"] == "failed"
    row = next(a for a in run["artifacts"] if a["root_page_id"] == "50")
    assert (row["state"], row["error"]) == ("failed", "forbidden")
    assert not _sql(clean, "SELECT id FROM artifacts WHERE content_kind = 'sheet'")
    assert "is not copied" in _stub_html(clean)
    assert 'href="https://acme.atlassian.net/wiki/spaces/ENG/database/50/Topics?view=list"' in _page_html(clean, "21")
    result = _verify(clean, import_id)["result"]
    found = _by_key(result)
    link = found["link:21:v1:https://acme.atlassian.net/wiki/spaces/ENG/database/50/Topics?view=list"]
    assert link["status"] == "excluded" and link["container"] == "50"
    container = found["container:50"]
    assert container["status"] == "missing"
    assert container["detail"] == (
        "This database was not converted into a Sheet: Confluence refused to list the database's rows."
    )
    assert result["verdict"] == "not_ready"
