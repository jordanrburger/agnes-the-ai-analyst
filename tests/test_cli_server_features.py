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
