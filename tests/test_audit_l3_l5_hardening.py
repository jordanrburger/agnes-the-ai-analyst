"""Regression test for a remaining incident-class audit finding.

L3 — Jira attachment download: SSRF via the webhook-supplied ``content`` URL.
This test pins the fix so the bound isn't quietly widened later.
"""

from __future__ import annotations

import pytest

# ---------------------------------------------------------------------------
# L3 — Jira attachment SSRF guard
# ---------------------------------------------------------------------------


@pytest.fixture
def jira_svc(monkeypatch, tmp_path):
    from connectors.jira.service import JiraService

    svc = JiraService()
    # The configured Jira host is the ONLY legitimate attachment origin.
    svc.domain = "acme.atlassian.net"
    svc.email = "bot@example.com"
    svc.api_token = "token"
    svc.attachments_dir = tmp_path / "attachments"
    return svc


@pytest.mark.parametrize(
    "url",
    [
        "https://acme.atlassian.net/rest/api/3/attachment/content/1",
        "https://ACME.Atlassian.NET/rest/api/3/attachment/content/1",  # case-insensitive host
        "https://api.atlassian.com/ex/jira/cloud-id/rest/api/3/attachment/content/1",
    ],
)
def test_attachment_url_allowed_for_jira_hosts(jira_svc, url):
    assert jira_svc._attachment_url_allowed(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://169.254.169.254/latest/meta-data/",  # cloud metadata
        "https://10.0.0.5/internal",  # private range
        "https://localhost/admin",
        "https://evil.example.com/collect",  # unrelated host
        "https://acme.atlassian.net@evil.example.com/x",  # userinfo trick -> host is evil
        "https://evil.example.com/?x=acme.atlassian.net",  # host in query, not authority
        "http://acme.atlassian.net/rest/api/3/attachment/content/1",  # non-https
        "file:///etc/passwd",
        "not a url",
        "",
    ],
)
def test_attachment_url_rejected_for_everything_else(jira_svc, url):
    assert jira_svc._attachment_url_allowed(url) is False


def test_download_attachment_refuses_ssrf_url_without_fetching(jira_svc, monkeypatch):
    """A webhook-supplied internal URL must be refused BEFORE any HTTP call."""
    import connectors.jira.service as svc_mod

    def _boom(*a, **k):  # any HTTP client construction is a failure here
        raise AssertionError("download_attachment must not fetch a disallowed URL")

    monkeypatch.setattr(svc_mod.httpx, "Client", _boom)

    out = jira_svc.download_attachment(
        {
            "content": "https://169.254.169.254/latest/meta-data/",
            "filename": "evil.txt",
            "size": 10,
            "id": "1",
        },
        "PROJ-1",
    )
    assert out is None
