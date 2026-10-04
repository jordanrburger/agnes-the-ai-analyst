import pytest
from fastapi.testclient import TestClient

from app.legacy_cli import ERROR_CODE, legacy_cli, upgrade_required_message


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


def test_windows_message_installs_the_served_wheel(monkeypatch, tmp_path):
    wheel = tmp_path / "agnes_the_ai_analyst-1.4.0+2026.10.1-py3-none-any.whl"
    monkeypatch.setattr("app.legacy_cli._find_wheel", lambda: wheel)

    message = upgrade_required_message("0.95.0", "windows", "https://agnes.example.com")

    assert f"uv tool install --force https://agnes.example.com/cli/wheel/{wheel.name}" in message
    assert "install.sh" not in message


def test_windows_message_without_a_served_wheel_points_to_the_docs(monkeypatch):
    monkeypatch.setattr("app.legacy_cli._find_wheel", lambda: None)

    message = upgrade_required_message("0.95.0", "windows", "https://agnes.example.com")

    assert "uv tool install" not in message
    assert "https://agnes.example.com/documentation/troubleshooting#" in message
