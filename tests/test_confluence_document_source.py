from __future__ import annotations

import hashlib

import httpx
import pytest

from connectors.confluence.source import ConfluenceDocumentSource, ConfluenceSourceError
from src.ingest.source_sync import IngestOutcome, sync_documents


class _Sink:
    def __init__(self):
        self.documents = {}

    def ingest(self, collection_id, document):
        outcome = "updated" if document.stable_id in self.documents else "added"
        self.documents[document.stable_id] = document
        return IngestOutcome(document.stable_id, outcome)

    def delete(self, collection_id, stable_id):
        return self.documents.pop(stable_id, None) is not None


def _page(page_id):
    return {
        "id": page_id,
        "spaceId": "100",
        "title": f"Operating handbook {page_id}",
        "status": "current",
        "version": {"number": 1, "createdAt": "2026-11-24T10:30:00Z"},
        "body": {
            "storage": {
                "value": (
                    '<h1>Operating limits</h1><ac:structured-macro ac:name="info">'
                    "<ac:rich-text-body><p>Pressure 20</p></ac:rich-text-body></ac:structured-macro>"
                    '<ac:structured-macro ac:name="include"><ac:parameter>hidden config</ac:parameter>'
                    "</ac:structured-macro>"
                    '<ac:structured-macro ac:name="code"><ac:plain-text-body>'
                    "<![CDATA[Full Load: Period from < 30 days]]></ac:plain-text-body></ac:structured-macro>"
                    '<ac:structured-macro ac:name="status"><ac:parameter ac:name="title">Released</ac:parameter>'
                    "</ac:structured-macro>"
                )
            }
        },
    }


def test_confluence_sync_reconciles_attachment_versions_and_revoked_pages():
    attachment_version = 1
    attachment_download_status = 200
    admitted = {"123", "456"}
    inventory = None
    cursor = None
    sink = _Sink()
    page = "confluence:demo:example.atlassian.net:alice:page:123"
    attached = "confluence:demo:example.atlassian.net:alice:attachment:att99"
    requests: list[str] = []

    def attachment():
        return {
            "id": "att99",
            "pageId": "123",
            "title": "limits.txt",
            "status": "current",
            "version": {"number": attachment_version, "createdAt": f"2026-11-24T10:3{attachment_version}:00Z"},
            "mediaType": "text/plain",
        }

    def api(request):
        if request.url.path == "/wiki/rest/api/user/current":
            return httpx.Response(200, json={"accountId": "alice"})
        path = request.url.path
        requests.append(path)
        assert request.headers["authorization"] == "Bearer fixture"
        if path == "/wiki/api/v2/spaces/100/pages":
            if request.url.params.get("cursor") == "next":
                return httpx.Response(200, json={"results": [_page("456")]})
            return httpx.Response(
                200,
                json={"results": [_page("123")]},
                headers={"Link": '</wiki/api/v2/spaces/100/pages?cursor=next>; rel="next"'},
            )
        if path.endswith("/attachments"):
            return httpx.Response(200, json={"results": [attachment()] if "/123/" in path else []})
        if path == "/wiki/api/v2/attachments/att99":
            return httpx.Response(200, json=attachment())
        if path.endswith("/download"):
            assert request.url.params["version"] == str(attachment_version)
            return httpx.Response(302, headers={"Location": "https://media.example.net/file?sig=fixture"})
        return httpx.Response(200, json=_page(path.rsplit("/", 1)[1]))

    def binary(request):
        assert request.url.host == "media.example.net"
        assert "authorization" not in request.headers
        return httpx.Response(attachment_download_status, text=f"Temperature {attachment_version * 10}")

    with httpx.Client(transport=httpx.MockTransport(api), headers={"Authorization": "Bearer fixture"}) as client:

        def open_source():
            return ConfluenceDocumentSource(
                client,
                "https://example.atlassian.net",
                "demo",
                ["100"],
                lambda row: row["id"] in admitted,
                reader_account_id="alice",
                previous_inventory=inventory,
                download_hosts=["media.example.net"],
                download_transport=httpx.MockTransport(binary),
            )

        def sync():
            nonlocal inventory, cursor
            source = open_source()
            result = sync_documents(source, "test", cursor, sink=sink)
            _, inventory = source.completed_checkpoint()
            cursor = result.cursor
            assert result.failed == {}
            return result

        first = sync()
        assert first.added == 3
        assert "# Operating limits" in sink.documents[page].markdown
        assert "Pressure 20" in sink.documents[page].markdown
        assert "Confluence macro unavailable: include" in sink.documents[page].markdown
        assert "hidden config" not in sink.documents[page].markdown
        assert "Full Load: Period from < 30 days" in sink.documents[page].markdown
        assert "Released" in sink.documents[page].markdown
        assert sink.documents[attached].markdown == "Temperature 10"
        assert sink.documents[attached].source_sha256 == hashlib.sha256(b"Temperature 10").hexdigest()
        assert sink.documents[attached].path.endswith("Operating handbook 123 [123]/Attachments/limits.txt [att99]")

        requests.clear()
        second = sync()
        assert (second.added, second.updated, second.deleted) == (0, 0, 0)
        assert "/wiki/rest/api/content/123/child/attachment/att99/download" not in requests

        replay = open_source()
        assert list(replay.changes(cursor)) == []
        replay.validate_cached(attached)
        attachment_download_status = 403
        with pytest.raises(ConfluenceSourceError, match="Confluence attachment download returned 403"):
            replay.validate_cached(attached)
        attachment_download_status = 200

        attachment_version = 2
        assert sync().updated == 1
        assert sink.documents[attached].markdown == "Temperature 20"

        admitted.remove("123")
        assert sync().deleted == 2
        assert set(sink.documents) == {"confluence:demo:example.atlassian.net:alice:page:456"}


@pytest.mark.parametrize("status", [429, 503])
def test_partial_confluence_inventory_never_emits_deletions(status):
    def api(request):
        if request.url.path == "/wiki/rest/api/user/current":
            return httpx.Response(200, json={"accountId": "alice"})
        if request.url.params.get("cursor"):
            return httpx.Response(status)
        return httpx.Response(
            200,
            json={"results": [], "_links": {"next": "/wiki/api/v2/spaces/100/pages?cursor=next"}},
        )

    with httpx.Client(transport=httpx.MockTransport(api)) as client:
        source = ConfluenceDocumentSource(
            client,
            "https://example.atlassian.net",
            "demo",
            ["100"],
            lambda row: True,
            reader_account_id="alice",
            previous_inventory={"confluence:demo:example.atlassian.net:alice:page:789": "previous"},
        )
        changes = source.changes("previous")
        with pytest.raises(ConfluenceSourceError, match=f"returned {status}"):
            next(changes)
        with pytest.raises(ConfluenceSourceError, match="not been fully read"):
            source.completed_checkpoint()


def test_confluence_rejects_pagination_off_the_configured_site():
    def api(request):
        if request.url.path == "/wiki/rest/api/user/current":
            return httpx.Response(200, json={"accountId": "alice"})
        assert request.url.host == "example.atlassian.net"
        return httpx.Response(
            200,
            json={
                "results": [],
                "_links": {"next": "https://elsewhere.atlassian.net/wiki/api/v2/spaces/100/pages?cursor=x"},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(api)) as client:
        source = ConfluenceDocumentSource(
            client, "https://example.atlassian.net", "demo", ["100"], lambda row: True, reader_account_id="alice"
        )
        with pytest.raises(ConfluenceSourceError, match="invalid pagination URL"):
            next(source.changes(None))


def test_missing_space_retracts_known_pages_but_outage_keeps_checkpoint():
    from connectors.confluence.source import ConfluenceSourceError

    stable_id = "confluence:demo:example.atlassian.net:alice:page:123"
    status_code = 503

    def respond(request):
        if request.url.path == "/wiki/rest/api/user/current":
            return httpx.Response(200, json={"accountId": "alice"})
        assert request.url.path == "/wiki/api/v2/spaces/100/pages"
        return httpx.Response(status_code)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        source = ConfluenceDocumentSource(
            client,
            "https://example.atlassian.net",
            "demo",
            ["100"],
            lambda _: True,
            reader_account_id="alice",
            previous_inventory={stable_id: "origin"},
        )
        with pytest.raises(ConfluenceSourceError, match="503"):
            list(source.changes("old"))
        with pytest.raises(ConfluenceSourceError, match="not been fully read"):
            source.completed_checkpoint()

        status_code = 404
        [deleted] = list(source.changes("old"))
        assert deleted.stable_id == stable_id and deleted.deleted
        assert source.completed_checkpoint()[1] == {}


def test_two_confluence_readers_keep_distinct_projections_of_the_same_page():
    visible = {"alice": ["123", "456"], "bob": ["123", "789"]}

    def transport(reader):
        def api(request):
            path = request.url.path
            if path.endswith("/user/current"):
                return httpx.Response(200, json={"accountId": reader})
            if path.endswith("/spaces/100/pages"):
                return httpx.Response(200, json={"results": [_page(page_id) for page_id in visible[reader]]})
            if path.endswith("/attachments"):
                return httpx.Response(200, json={"results": []})
            page_id = path.rsplit("/", 1)[1]
            assert page_id in visible[reader]
            return httpx.Response(200, json=_page(page_id))

        return httpx.MockTransport(api)

    def source(client, reader, known=None):
        return ConfluenceDocumentSource(
            client,
            "https://example.atlassian.net",
            "demo",
            ["100"],
            reader_account_id=reader,
            previous_inventory=known,
        )

    sink = _Sink()
    with (
        httpx.Client(transport=transport("alice")) as alice_client,
        httpx.Client(transport=transport("bob")) as bob_client,
    ):
        first = source(alice_client, "alice")
        other = source(bob_client, "bob")
        for projection in (first, other):
            assert sync_documents(projection, "demo", sink=sink).added == 2
        left, right = [key for key in sink.documents if key.endswith(":123")]
        first_checkpoint, first_inventory = first.completed_checkpoint()
        _, other_inventory = other.completed_checkpoint()
        assert set(first_inventory).isdisjoint(other_inventory)
        assert {first.origin_id(key) for key in first_inventory} & {
            other.origin_id(key) for key in other_inventory
        } == {
            "confluence:example.atlassian.net:page:123",
        }
        assert first.origin_id(left) == other.origin_id(right) == "confluence:example.atlassian.net:page:123"
        with pytest.raises(ValueError, match="different connection or reader"):
            source(bob_client, "bob", first_inventory)
        with pytest.raises(ConfluenceSourceError, match="different reader"):
            list(source(bob_client, "alice").changes(None))

        visible["bob"].remove("123")
        revoked = source(bob_client, "bob", other_inventory)
        assert sync_documents(revoked, "demo", sink=sink).deleted == 1
        assert set(sink.documents) == set(first_inventory) | {key for key in other_inventory if key != right}
        replay = source(alice_client, "alice", first_inventory)
        assert list(replay.changes(None)) == []
        assert replay.completed_checkpoint() == (first_checkpoint, first_inventory)
