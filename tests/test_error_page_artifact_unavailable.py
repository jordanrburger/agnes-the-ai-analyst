from __future__ import annotations

import pytest

from app.web.error_page import error_page_payload

_READER = {"id": "u1", "email": "reader@example.com"}


@pytest.mark.parametrize("path", ["/artifacts/Zz9NoSuchArtifact000000", "/artifacts/sheet/Zz9NoSuchArtifact000000"])
def test_an_artifact_that_cannot_be_opened_offers_request_access(path):
    page = error_page_payload(path, _READER, 404, "artifact_not_found")

    assert page["reason"] == {"kind": "artifact_unavailable", "share": "Zz9NoSuchArtifact000000"}


def test_other_pages_keep_the_plain_not_found():
    assert error_page_payload("/artifacts/abc/ask", _READER, 404, "artifact_not_found")["reason"] is None
    assert error_page_payload("/agents/abc", _READER, 404, "agent_not_found")["reason"] is None
    assert error_page_payload("/artifacts/open", _READER, 404, "artifact_not_found")["reason"] is None
    assert error_page_payload("/artifacts/handoff", _READER, 404, "artifact_not_found")["reason"] is None


def test_a_signed_out_visitor_gets_no_request_button():
    assert error_page_payload("/artifacts/abc", None, 404, "artifact_not_found")["reason"] is None
