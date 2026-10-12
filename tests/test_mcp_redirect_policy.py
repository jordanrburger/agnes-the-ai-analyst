import pytest
from pydantic import AnyUrl

from app.auth.mcp_redirect_policy import mcp_redirect_uri_allowed_by_allowlist


@pytest.mark.parametrize(
    "uri",
    [
        "http://127.0.0.1:33418/callback",
        "http://localhost:9999/callback",
        "http://[::1]:8080/cb",
        "https://LOCALHOST/path?x=1",
        "http://127.0.0.1",
    ],
)
def test_loopback_always_allowed(uri):
    assert mcp_redirect_uri_allowed_by_allowlist(uri, [])
    assert mcp_redirect_uri_allowed_by_allowlist(str(AnyUrl(uri)), [])


@pytest.mark.parametrize(
    ("uri", "entry", "allowed"),
    [
        ("https://claude.ai:443/api/mcp/auth_callback", "https://claude.ai/api/mcp/auth_callback", True),
        ("https://CLAUDE.AI/api/mcp/auth_callback?state=one", "https://claude.ai/api/mcp/auth_callback", True),
        ("https://claude.ai:444/api/mcp/auth_callback", "https://claude.ai/api/mcp/auth_callback", False),
        ("http://example.com:80/cb", "http://example.com/cb", True),
        ("https://example.com/cb", "https://example.com:443/cb", True),
        ("https://chatgpt.com/connector/oauth/abc123", "https://chatgpt.com/connector/oauth/", True),
        ("https://chatgpt.com/connector/oauth", "https://chatgpt.com/connector/oauth/", False),
        ("https://claude.ai/api/mcp/auth_callback/", "https://claude.ai/api/mcp/auth_callback", False),
        ("https://claude.ai/api/mcp/auth_callback-extra", "https://claude.ai/api/mcp/auth_callback", False),
        ("https://example.com:0/", "https://example.com", False),
        ("https://example.com/", "https://example.com", True),
        ("https://example.com", "https://example.com", True),
        ("https://example.com/other", "https://example.com", False),
        ("cursor://anysphere.cursor-mcp/oauth/abc", "cursor://anysphere.cursor-mcp/oauth/", True),
        ("cursor://other/oauth/abc", "cursor://anysphere.cursor-mcp/oauth/", False),
        ("http://claude.ai/api/mcp/auth_callback", "https://claude.ai/api/mcp/auth_callback", False),
        ("https://claude.ai.evil.example/api/mcp/auth_callback", "https://claude.ai/api/mcp/auth_callback", False),
        ("https://claude.ai@evil.example/x", "https://evil.example/x", False),
        ("https://claude.ai/api/mcp/auth_callback#f", "https://claude.ai/api/mcp/auth_callback", False),
        ("https://claude.ai/api/mcp/auth_callback#", "https://claude.ai/api/mcp/auth_callback", False),
        ("javascript:alert(1)", "javascript:alert(1)", False),
        ("data:text/html,x", "data:text/html,x", False),
        ("file:///x", "file:///x", False),
        ("https:///cb", "https:///cb", False),
        ("http://localhost@evil.example/cb", "http://evil.example/cb", False),
        ("http://localhost/cb#f", "http://localhost/cb", False),
        ("http://[::1", "http://[::1", False),
        ("http://localhost:bad/cb", "http://localhost/cb", False),
        ("https://claude.ai:99999/cb", "https://claude.ai/cb", False),
        ("https://claude.ai/api/mcp/auth_callback", "https://[invalid/cb", False),
    ],
)
def test_redirect_allowlist_matching(uri, entry, allowed):
    assert mcp_redirect_uri_allowed_by_allowlist(uri, [entry]) is allowed


@pytest.mark.parametrize(
    "uri",
    [
        "https://chatgpt.com/connector/oauth/../../x",
        "https://chatgpt.com/connector/oauth/./x",
        "https://chatgpt.com/connector/oauth/%2e%2e/x",
        "https://chatgpt.com/connector/oauth/%2E%2E/x",
        "https://chatgpt.com/connector/oauth/..%2f..%2fx",
        "https://chatgpt.com/connector/oauth/a%5cb",
        "cursor://anysphere.cursor-mcp/oauth/../../x",
    ],
)
def test_prefix_entry_refuses_dot_segments_and_encoded_separators(uri):
    allowlist = ["https://chatgpt.com/connector/oauth/", "cursor://anysphere.cursor-mcp/oauth/"]
    assert not mcp_redirect_uri_allowed_by_allowlist(uri, allowlist)


def test_entry_with_query_requires_the_same_query():
    allowlist = ["https://client.example/cb?tenant=a"]
    assert mcp_redirect_uri_allowed_by_allowlist("https://client.example/cb?tenant=a", allowlist)
    assert not mcp_redirect_uri_allowed_by_allowlist("https://client.example/cb?tenant=b", allowlist)
