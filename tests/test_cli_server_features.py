import httpx

from cli.lib import server_features as sf


def _config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.yaml").write_text("server: http://localhost:9\n", encoding="utf-8")


def test_fetch_reads_the_accepts_header(monkeypatch):
    resp = httpx.Response(200, headers={"X-Agnes-Accepts": "session-gzip, claude-http-mcp"})
    monkeypatch.setattr(sf, "api_get", lambda path, timeout: resp)
    assert sf.fetch_server_features() == {"session-gzip", "claude-http-mcp"}


def test_fetch_returns_none_on_any_failure(monkeypatch):
    def boom(path, timeout):
        raise RuntimeError("down")

    monkeypatch.setattr(sf, "api_get", boom)
    assert sf.fetch_server_features() is None


def test_refresh_stores_the_sorted_list_and_failure_keeps_the_cache(tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch)
    monkeypatch.setattr(sf, "fetch_server_features", lambda: {"b", "a"})
    assert sf.refresh_server_features() == {"a", "b"}
    assert sf.cached_server_features() == {"a", "b"}
    monkeypatch.setattr(sf, "fetch_server_features", lambda: None)
    assert sf.refresh_server_features() == {"a", "b"}


def test_an_empty_header_clears_the_cache(tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch)
    monkeypatch.setattr(sf, "fetch_server_features", lambda: {"a"})
    sf.refresh_server_features()
    monkeypatch.setattr(sf, "fetch_server_features", lambda: set())
    assert sf.refresh_server_features() == set()
    assert sf.cached_server_features() == set()


def test_no_cache_means_no_features(tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch)
    assert sf.cached_server_features() == set()


def test_the_cache_belongs_to_the_server_it_was_read_from(tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch)
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    monkeypatch.setattr(sf, "fetch_server_features", lambda: {"mcp-fast-start-windows"})
    sf.refresh_server_features()
    assert sf.cached_server_features() == {"mcp-fast-start-windows"}
    monkeypatch.setenv("AGNES_SERVER", "https://other.example.com")
    assert sf.cached_server_features() == set()
    monkeypatch.setenv("AGNES_SERVER", "http://localhost:9/")
    assert sf.cached_server_features() == {"mcp-fast-start-windows"}


def test_a_list_stored_without_its_server_is_not_trusted(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.yaml").write_text(
        "server: http://localhost:9\nserver_features:\n  - mcp-fast-start-windows\n", encoding="utf-8"
    )
    assert sf.cached_server_features() == set()


def test_another_spelling_of_the_same_server_keeps_the_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.yaml").write_text("server: https://agnes.example.com\n", encoding="utf-8")
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    monkeypatch.setattr(sf, "fetch_server_features", lambda: {"mcp-fast-start-windows"})
    sf.refresh_server_features()
    for same in ("https://AGNES.EXAMPLE.COM:443", "https://agnes.example.com/"):
        monkeypatch.setenv("AGNES_SERVER", same)
        assert sf.cached_server_features() == {"mcp-fast-start-windows"}
    for other in ("https://agnes.example.com:8443", "http://agnes.example.com", "https://other.example.com"):
        monkeypatch.setenv("AGNES_SERVER", other)
        assert sf.cached_server_features() == set()


def test_a_malformed_stored_server_is_not_trusted(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.yaml").write_text(
        "server: http://localhost:9\nserver_features:\n  server: 7\n  accepts:\n    - mcp-fast-start-windows\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    assert sf.cached_server_features() == set()
