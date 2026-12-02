from __future__ import annotations

import httpx
import pytest

from connectors.domino.direct import DominoReader, DominoScope, DominoSourceError


ORIGIN = "https://domino.example.org"
ALICE = "CN=Alice/O=Example"
BOB = "CN=Bob/O=Example"
ONE = "A" * 32
TWO = "B" * 32
REVISED = "C" * 32
SCOPE = DominoScope(ORIGIN, "library", "Approved", "Manual", "published", "Subject", "Body", "Number", ("Teams",))


class Domino:
    def __init__(self):
        self.subjects = {"reader-one": ALICE, "reader-two": BOB}
        self.visible = {ALICE: [ONE, TWO], BOB: [ONE]}
        self.denied = set()
        self.requests = []
        self.attachments = ["appendix.txt"]
        self.fail_final_page = False
        self.revise_during_attachment = False
        self.revision = "00000001001F442C482588DA"

    def __call__(self, request):
        assert request.method == "GET" and request.url.host == "domino.example.org"
        subject = self.subjects[request.headers["Authorization"].removeprefix("Bearer ")]
        path = request.url.path.removeprefix("/api/v1/")
        self.requests.append((subject, path))
        if path == "userinfo":
            return httpx.Response(200, json={"sub": subject, "scope": "library"})
        assert request.url.params["dataSource"] == "library"
        if path == "lists/Approved":
            start = int(request.url.params["start"])
            visible = self.visible[subject][start : start + 1]
            if self.fail_final_page and not visible:
                return httpx.Response(503)
            return httpx.Response(200, json=[{"@unid": u, "@index": str(start + 1)} for u in visible])
        route, unid, *_ = path.split("/")
        assert unid in self.visible[subject]
        if route == "document":
            assert request.url.params["mode"] == "published" and request.url.params["richTextAs"] == "markdown"
            if (subject, unid) in self.denied:
                return httpx.Response(403)
            return httpx.Response(
                200,
                json={
                    "@meta": {"unid": unid, "revision": self.revision, "lastmodified": "2026-11-25T12:15:00Z"},
                    "Form": "Manual",
                    "Subject": "Policy",
                    "Number": "PP-01" if unid in (ONE, REVISED) else "PP-02",
                    "Teams": ["Supply", "Planning"],
                    "Body": {
                        "type": "text/markdown",
                        "encoding": "PLAIN",
                        "content": "Full text" if subject == ALICE else "Summary",
                    },
                    "Internal": "never exported",
                },
            )
        if route == "attachmentnames":
            return httpx.Response(200, json={"Files": self.attachments if subject == ALICE and unid == ONE else []})
        assert path == f"attachments/{ONE}/appendix.txt" and subject == ALICE
        if self.revise_during_attachment:
            self.revision = "00000002001F442C482588DA"
        return httpx.Response(200, text="Approved amounts", headers={"Content-Type": "text/plain"})


def _reader(api, token="reader-one", subject=ALICE, **kwargs):
    return DominoReader(
        SCOPE,
        token=token,
        expected_subject=subject,
        credential_origin=ORIGIN,
        transport=httpx.MockTransport(api),
        **kwargs,
    )


def test_reader_specific_domino_view_projection_attachment_revocation_and_revision():
    api = Domino()
    first = list(_reader(api).documents())
    second = list(_reader(api, "reader-two", BOB).documents())
    assert len(first) == 3 and len(second) == 1
    assert first[0].stable_id == second[0].stable_id and first[0].content_hash != second[0].content_hash
    assert "Full text" in first[0].markdown and "Summary" in second[0].markdown
    assert "Internal" not in first[0].markdown and "Teams: Supply, Planning" in first[0].markdown
    assert first[1].markdown == "Approved amounts" and first[1].stable_id.startswith(
        first[0].stable_id + ":attachment:"
    )
    assert first[0].source_url.endswith("dataSource=library&mode=published")
    api.denied.add((BOB, ONE))
    assert list(_reader(api, "reader-two", BOB).documents()) == []
    assert len(list(_reader(api).documents())) == 3
    api.visible[ALICE] = [REVISED]
    (revised,) = _reader(api).documents()
    assert revised.stable_id == first[0].stable_id and REVISED in revised.source_url


def test_bound_domino_origin_and_subject_are_required_before_reading_documents():
    api = Domino()
    with pytest.raises(DominoSourceError, match="different origin"):
        DominoReader(SCOPE, token="reader-one", credential_origin="https://other.example.org", expected_subject=ALICE)
    with pytest.raises(DominoSourceError, match="different reader"):
        list(_reader(api, "reader-two", ALICE).documents())
    assert api.requests == [(BOB, "userinfo")]


def test_interruptions_and_unsupported_evidence_do_not_complete_a_domino_snapshot():
    api = Domino()
    api.fail_final_page = True
    with pytest.raises(DominoSourceError, match="HTTP 503"):
        list(_reader(api).documents())
    api.fail_final_page = False
    api.revise_during_attachment = True
    with pytest.raises(DominoSourceError, match="changed during preparation"):
        next(_reader(api).documents())
    api.attachments = ["../denied.txt"]
    with pytest.raises(DominoSourceError, match="path component"):
        next(_reader(api).documents())


def test_changed_authorization_or_invalid_bearer_never_yields_or_exposes_credentials():
    api = Domino()

    def revoke_during_attachment(request):
        response = api(request)
        if "/attachments/" in request.url.path:
            api.denied.add((ALICE, ONE))
        return response

    with pytest.raises(DominoSourceError, match="HTTP 403") as failure:
        next(_reader(revoke_during_attachment).documents())
    assert failure.value.__context__ is None
    for token in ("secret\nheader", "private-token\r", "Bearer secret", "secret☃"):
        with pytest.raises(DominoSourceError, match="Invalid Domino delegated access token") as failure:
            _reader(api, token=token)
        assert token not in str(failure.value)

    def disconnect(request):
        raise httpx.RemoteProtocolError(str(request.headers["Authorization"]), request=request)

    with pytest.raises(DominoSourceError, match="could not complete") as failure:
        next(_reader(disconnect).documents())
    assert "reader-one" not in str(failure.value) and failure.value.__context__ is None
