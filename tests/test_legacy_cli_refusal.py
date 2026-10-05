import pytest
from fastapi.testclient import TestClient

from app.legacy_cli import ERROR_CODE, legacy_cli, safe_base_url, upgrade_required_message


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app)


@pytest.mark.parametrize(
    ("user_agent", "expected"),
    [
        ("agnes/0.95.0 (darwin)", ("0.95.0", "darwin")),
        ("agnes/0.11.2 (windows)", ("0.11.2", "windows")),
        ("agnes/0.99.9", ("0.99.9", "")),
        ("agnes/1.0.0 (linux)", None),
        ("agnes/1.4.0+2026.10.37081032770 (darwin)", None),
        ("agnes/unknown (darwin)", None),
        ("python-httpx/0.28.1", None),
        ("testclient", None),
        ("", None),
    ],
)
def test_legacy_cli_detection(user_agent, expected):
    assert legacy_cli(user_agent) == expected


def test_cli_below_1_0_gets_426_with_repair_command(client):
    resp = client.get("/api/version", headers={"User-Agent": "agnes/0.95.0 (darwin)"})

    assert resp.status_code == 426
    body = resp.json()
    assert body["error"] == ERROR_CODE
    assert body["cli_version"] == "0.95.0"
    assert body["min_cli_version"] == "1.0.0"
    assert "curl -fsSL http://testserver/cli/install.sh | bash" in body["detail"]
    assert "/documentation/troubleshooting#the-cli-is-too-old-to-upgrade-itself" in body["detail"]
    assert "X-Agnes-Min-Version" not in resp.headers


def test_refusal_does_not_require_authentication(client):
    resp = client.get("/api/catalog", headers={"User-Agent": "agnes/0.95.0 (linux)"})

    assert resp.status_code == 426


@pytest.mark.parametrize("user_agent", ["agnes/1.0.0 (darwin)", "agnes/1.4.0+2026.10.1 (linux)", "Mozilla/5.0"])
def test_current_clients_pass_through(client, user_agent):
    resp = client.get("/api/version", headers={"User-Agent": user_agent})

    assert resp.status_code == 200


def test_non_api_paths_stay_reachable_for_the_repair(client):
    headers = {"User-Agent": "agnes/0.95.0 (darwin)"}

    assert client.get("/cli/latest", headers=headers).status_code == 200
    assert client.get("/cli/install.sh", headers=headers).status_code == 200


def test_configured_public_url_wins_over_request_host(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")

    resp = client.get("/api/version", headers={"User-Agent": "agnes/0.95.0 (darwin)"})

    detail = resp.json()["detail"]
    assert "curl -fsSL https://agnes.example.com/cli/install.sh | bash" in detail
    assert "testserver" not in detail


@pytest.mark.parametrize(
    "candidate",
    [
        "https://evil.example.com;rm -rf ~",
        "https://a.example.com/$(id)",
        "http://a b",
        "ftp://a.example.com",
        "http://[::1",
        "",
    ],
)
def test_unsafe_base_url_is_rejected(candidate):
    assert safe_base_url(candidate) is None


def test_unsafe_base_url_yields_no_shell_command():
    message = upgrade_required_message("0.95.0", "darwin", None)

    assert "curl" not in message
    assert "Details: /documentation/troubleshooting#" in message


def test_bracketed_host_is_quoted_for_the_shell():
    message = upgrade_required_message("0.95.0", "linux", safe_base_url("http://[::1]:8000"))

    assert "curl -fsSL 'http://[::1]:8000/cli/install.sh' | bash" in message


def test_message_explains_a_shadowing_pip_or_pipx_install():
    message = upgrade_required_message("0.95.0", "darwin", "https://agnes.example.com")

    assert "pipx uninstall agnes-the-ai-analyst" in message
    assert "pip uninstall agnes-the-ai-analyst" in message


def test_windows_message_points_to_the_guided_setup():
    message = upgrade_required_message("0.95.0", "windows", "https://agnes.example.com")

    assert "https://agnes.example.com/how-it-works#cli" in message
    assert "/cli/wheel/" not in message
    assert "install.sh" not in message


def test_loopback_pinned_origin_yields_to_a_remote_request_host(client, monkeypatch):
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setattr("app.legacy_cli.get_public_url", lambda: "http://localhost:8000")

    resp = client.get("https://agnes.example.com/api/version", headers={"User-Agent": "agnes/0.95.0 (darwin)"})

    detail = resp.json()["detail"]
    assert "curl -fsSL https://agnes.example.com/cli/install.sh | bash" in detail
    assert "localhost" not in detail


def test_loopback_pinned_origin_is_kept_for_a_local_request(client, monkeypatch):
    monkeypatch.setattr("app.legacy_cli.get_public_url", lambda: "http://127.0.0.1:8000")

    resp = client.get("http://localhost/api/version", headers={"User-Agent": "agnes/0.95.0 (darwin)"})

    assert "curl -fsSL http://127.0.0.1:8000/cli/install.sh | bash" in resp.json()["detail"]


def test_malformed_public_origin_still_returns_the_refusal(client, monkeypatch):
    monkeypatch.setattr("app.legacy_cli.get_public_url", lambda: "http://[::1")

    resp = client.get("https://agnes.example.com/api/version", headers={"User-Agent": "agnes/0.95.0 (darwin)"})

    assert resp.status_code == 426
    assert "curl -fsSL https://agnes.example.com/cli/install.sh | bash" in resp.json()["detail"]
