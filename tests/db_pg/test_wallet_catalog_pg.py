from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from src.wallet import catalog, discovery
from src.wallet.networks import BASE, BASE_SEPOLIA
from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 10, 3, 12, 0, tzinfo=UTC)
PAY_TO = "0x52E29e0d2Aa49bfBfC548C0A9F2196F4aa51f3ea"


def _item(
    resource: str,
    description: str,
    amount: str = "3000",
    network: str = BASE_SEPOLIA.caip2,
    updated: str = "2026-10-01T00:00:00Z",
) -> dict:
    asset = BASE.usdc if network == BASE.caip2 else BASE_SEPOLIA.usdc
    return {
        "resource": resource,
        "type": "http",
        "accepts": [{"scheme": "exact", "network": network, "amount": amount, "asset": asset, "payTo": PAY_TO}],
        "description": description,
        "extensions": {"bazaar": {"info": {"input": {"method": "GET"}}}},
        "lastUpdated": updated,
    }


class FakeCatalog:
    def __init__(self, pages: list[list[dict]], fail_at: int | None = None):
        self.pages = pages
        self.fail_at = fail_at
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        offset = int(request.url.params["offset"])
        limit = int(request.url.params["limit"])
        index = len(self.requests) - 1
        if self.fail_at is not None and index >= self.fail_at:
            return httpx.Response(502, json={"error": "down"})
        items = self.pages[index] if index < len(self.pages) else []
        total = sum(len(p) for p in self.pages)
        body = {"items": items, "pagination": {"limit": limit, "offset": offset, "total": total}, "x402Version": 2}
        return httpx.Response(200, content=json.dumps(body), headers={"Content-Type": "application/json"})


@pytest.fixture
def repo(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.wallet_pg import WalletPgRepository

    repo = WalletPgRepository(pg_engine)
    monkeypatch.setattr(discovery, "wallet_repo", lambda: repo)
    monkeypatch.setattr(catalog, "get_value", lambda section, key, default=None: default)
    return repo


def _serve(monkeypatch, fake: FakeCatalog) -> None:
    monkeypatch.setattr(catalog, "_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handler)))


def _resources() -> set[str]:
    return {s.resource for s in discovery.discover("", BASE_SEPOLIA, None, 100)}


def _stored(repo) -> set[str]:
    with repo._engine.connect() as conn:
        return {r[0] for r in conn.exec_driver_sql("SELECT resource FROM x402_services").all()}


def _sync(repo, at=NOW):
    return catalog.sync_catalog(repo, at)


def test_sync_reads_every_page_and_upserts(repo, monkeypatch):
    fake = FakeCatalog(
        [
            [_item(f"https://p0-{i}.example/x", "data") for i in range(3)],
            [_item(f"https://p1-{i}.example/x", "data") for i in range(3)],
            [_item("https://p2-0.example/x", "data")],
        ]
    )
    monkeypatch.setattr(catalog, "PAGE_SIZE", 3)
    _serve(monkeypatch, fake)
    report = _sync(repo)
    assert report.status == "ok"
    assert report.items == 7
    assert len(fake.requests) == 3
    assert [r.url.params["offset"] for r in fake.requests] == ["0", "3", "6"]
    assert fake.requests[0].url.params["type"] == "http"
    assert fake.requests[0].url.params["limit"] == "3"
    assert len(_resources()) == 7
    status = repo.x402_catalog_status()
    assert status["last_success_at"] == NOW
    assert status["item_count"] == 7
    assert status["last_error"] is None


def test_resync_updates_rows_and_removes_stale_ones_after_full_success(repo, monkeypatch):
    monkeypatch.setattr(catalog, "PAGE_SIZE", 2)
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "old"), _item("https://gone.example/x", "x")]]))
    _sync(repo)
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "new", amount="1000")]]))
    report = _sync(repo, NOW + timedelta(hours=1))
    assert report.status == "ok"
    services = discovery.discover("", BASE_SEPOLIA, None, 10)
    assert [(s.resource, s.description, s.price_usd) for s in services] == [("https://a.example/x", "new", "0.001")]


def test_partial_failure_keeps_previous_rows_and_records_failure(repo, monkeypatch):
    monkeypatch.setattr(catalog, "PAGE_SIZE", 2)
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "a"), _item("https://b.example/x", "b")]]))
    _sync(repo)
    later = NOW + timedelta(hours=1)
    fake = FakeCatalog(
        [[_item("https://c.example/x", "c"), _item("https://d.example/x", "d")], [_item("https://e.example/x", "e")]],
        fail_at=1,
    )
    _serve(monkeypatch, fake)
    report = _sync(repo, later)
    assert report.status == "failed"
    assert _resources() == {"https://a.example/x", "https://b.example/x"}
    assert _stored(repo) == {"https://a.example/x", "https://b.example/x"}
    status = repo.x402_catalog_status()
    assert status["last_success_at"] == NOW
    assert status["last_failure_at"] == later
    assert "502" in status["last_error"]


def test_a_run_that_fails_midway_never_shows_its_pages(repo, monkeypatch):
    monkeypatch.setattr(catalog, "PAGE_SIZE", 1)
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "old", amount="5000")]]))
    _sync(repo)
    later = NOW + timedelta(hours=1)
    seen_mid_run: list[set[str]] = []
    original = repo.upsert_x402_services

    def spy(rows, at):
        stored = original(rows, at)
        seen_mid_run.append({(s.resource, s.description) for s in discovery.discover("", BASE_SEPOLIA, None, 10)})
        return stored

    monkeypatch.setattr(repo, "upsert_x402_services", spy)
    fake = FakeCatalog(
        [[_item("https://a.example/x", "new", amount="1000")], [_item("https://b.example/x", "b")]], fail_at=2
    )
    fake.pages.append([_item("https://c.example/x", "c")])
    _serve(monkeypatch, fake)
    assert _sync(repo, later).status == "failed"
    assert seen_mid_run == [{("https://a.example/x", "old")}] * 2
    services = discovery.discover("", BASE_SEPOLIA, None, 10)
    assert [(s.resource, s.description, s.price_usd) for s in services] == [("https://a.example/x", "old", "0.005")]
    assert _stored(repo) == {"https://a.example/x"}
    assert repo.x402_catalog_status()["last_success_at"] == NOW


def test_a_successful_run_publishes_only_its_own_rows(repo, monkeypatch):
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "a"), _item("https://b.example/x", "b")]]))
    _sync(repo)
    _serve(monkeypatch, FakeCatalog([[_item("https://b.example/x", "b2"), _item("https://c.example/x", "c")]]))
    report = _sync(repo, NOW + timedelta(hours=1))
    assert report.status == "ok"
    assert report.stored == 2
    assert {(s.resource, s.description) for s in discovery.discover("", BASE_SEPOLIA, None, 10)} == {
        ("https://b.example/x", "b2"),
        ("https://c.example/x", "c"),
    }
    assert _stored(repo) == {"https://b.example/x", "https://c.example/x"}


def test_duplicate_listings_on_one_page_keep_the_cheapest(repo, monkeypatch):
    _serve(
        monkeypatch,
        FakeCatalog(
            [
                [
                    _item("https://a.example/x", "dear", amount="5000"),
                    _item("https://a.example/x", "cheap-old", amount="2000", updated="2026-01-01T00:00:00Z"),
                    _item("https://a.example/x", "cheap-new", amount="2000", updated="2026-09-01T00:00:00Z"),
                    _item("https://a.example/x", "cheap-undated", amount="2000", updated=""),
                    _item("https://b.example/x", "b"),
                    _item("https://b.example/x", "b"),
                ]
            ]
        ),
    )
    report = _sync(repo)
    assert report.status == "ok", report.error
    services = {s.resource: (s.description, s.price_usd) for s in discovery.discover("", BASE_SEPOLIA, None, 10)}
    assert services == {"https://a.example/x": ("cheap-new", "0.002"), "https://b.example/x": ("b", "0.003")}


def test_rows_that_collide_after_sanitizing_are_deduplicated(repo):
    good = catalog.catalog_rows(_item("https://a.example/x", "plain"))[0]
    twin = {**good, "resource": "https://a.example/x\x00", "description": "twin", "amount_atomic": 100}
    assert repo.upsert_x402_services([good, twin], NOW) == 1
    repo.finish_x402_sync(NOW, NOW)
    assert [(s.description, s.price_usd) for s in discovery.discover("", BASE_SEPOLIA, None, 10)] == [
        ("twin", "0.0001")
    ]


def test_an_older_run_finishing_late_never_replaces_a_newer_catalog(repo):
    old = catalog.catalog_rows(_item("https://old.example/x", "old"))
    new = catalog.catalog_rows(_item("https://new.example/x", "new"))
    later = NOW + timedelta(hours=1)
    repo.upsert_x402_services(old, NOW)
    repo.upsert_x402_services(new, later)
    repo.finish_x402_sync(later, later)
    assert repo.finish_x402_sync(NOW, later + timedelta(minutes=1)) == (0, 1)
    assert _resources() == {"https://new.example/x"}
    assert _stored(repo) == {"https://new.example/x"}
    assert repo.x402_catalog_status()["last_success_at"] == later


def test_empty_catalog_never_wipes_the_table(repo, monkeypatch):
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "a")]]))
    _sync(repo)
    _serve(monkeypatch, FakeCatalog([[]]))
    assert _sync(repo, NOW + timedelta(hours=1)).status == "failed"
    assert _resources() == {"https://a.example/x"}


def test_page_cap_is_an_incomplete_run(repo, monkeypatch):
    monkeypatch.setattr(catalog, "PAGE_SIZE", 1)
    monkeypatch.setattr(catalog, "MAX_PAGES", 2)
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "a")]]))
    _sync(repo)
    fake = FakeCatalog([[_item(f"https://n{i}.example/x", "n")] for i in range(3)])
    _serve(monkeypatch, fake)
    assert _sync(repo, NOW + timedelta(hours=1)).status == "failed"
    assert len(fake.requests) == 2
    assert "https://a.example/x" in _resources()


def test_cheapest_accept_per_network_is_kept_across_pages(repo, monkeypatch):
    monkeypatch.setattr(catalog, "PAGE_SIZE", 1)
    _serve(
        monkeypatch,
        FakeCatalog(
            [
                [_item("https://a.example/x", "a", amount="5000")],
                [_item("https://a.example/x", "a", amount="2000")],
                [_item("https://a.example/x", "a", amount="9000")],
            ]
        ),
    )
    _sync(repo)
    assert [s.price_usd for s in discovery.discover("", BASE_SEPOLIA, None, 10)] == ["0.002"]


def test_search_matches_every_word_against_description_or_resource(repo, monkeypatch):
    _serve(
        monkeypatch,
        FakeCatalog(
            [
                [
                    _item("https://api.apify.com/v2/acts/web-scraper/run-sync", "Run a web scraper actor"),
                    _item("https://x402.example/apify-proxy", "Google SERP results"),
                    _item("https://other.example/scrape", "Web scraper for news"),
                    _item("https://pct.example/x", "100% match_test"),
                ]
            ]
        ),
    )
    _sync(repo)
    found = {s.resource for s in discovery.discover("APIFY", BASE_SEPOLIA, None, 10)}
    assert found == {"https://api.apify.com/v2/acts/web-scraper/run-sync", "https://x402.example/apify-proxy"}
    both = {s.resource for s in discovery.discover("apify scraper", BASE_SEPOLIA, None, 10)}
    assert both == {"https://api.apify.com/v2/acts/web-scraper/run-sync"}
    assert {s.resource for s in discovery.discover("100%", BASE_SEPOLIA, None, 10)} == {"https://pct.example/x"}
    assert {s.resource for s in discovery.discover("h_t", BASE_SEPOLIA, None, 10)} == {"https://pct.example/x"}
    assert {s.resource for s in discovery.discover("%", BASE_SEPOLIA, None, 10)} == {"https://pct.example/x"}


def test_price_network_order_and_limit(repo, monkeypatch):
    _serve(
        monkeypatch,
        FakeCatalog(
            [
                [
                    _item("https://old.example/x", "w", amount="1000", updated="2026-01-01T00:00:00Z"),
                    _item("https://new.example/x", "w", amount="1000", updated="2026-09-01T00:00:00Z"),
                    _item("https://dear.example/x", "w", amount="900000"),
                    _item("https://main.example/x", "w", amount="10", network=BASE.caip2),
                ]
            ]
        ),
    )
    _sync(repo)
    assert [s.resource for s in discovery.discover("", BASE_SEPOLIA, None, 10)] == [
        "https://new.example/x",
        "https://old.example/x",
        "https://dear.example/x",
    ]
    assert [s.resource for s in discovery.discover("", BASE_SEPOLIA, 1000, 10)] == [
        "https://new.example/x",
        "https://old.example/x",
    ]
    assert len(discovery.discover("", BASE_SEPOLIA, None, 1)) == 1
    mainnet = discovery.discover("", BASE, None, 10)
    assert [(s.resource, s.network, s.price_usd) for s in mainnet] == [
        ("https://main.example/x", BASE.caip2, "0.00001")
    ]


def test_bad_listings_never_fail_a_page(repo, monkeypatch):
    nul = _item("https://nul.example/x\x00", "nul\x00 desc")
    nul["extensions"]["bazaar"]["note"] = "a\x00b"
    broken_desc = _item("https://surrogate.example/x", "bad \ud800 text")
    broken_desc["extensions"]["bazaar"]["note"] = "\udfff"
    broken_resource = _item("https://surrogate.example/\ud800", "x")
    _serve(monkeypatch, FakeCatalog([[nul, broken_desc, broken_resource, _item("https://ok.example/x", "ok")]]))
    report = _sync(repo)
    assert report.status == "ok", report.error
    services = {s.resource: s.description for s in discovery.discover("", BASE_SEPOLIA, None, 10)}
    assert services == {
        "https://nul.example/x": "nul desc",
        "https://surrogate.example/x": "",
        "https://ok.example/x": "ok",
    }


def test_repository_sanitizes_rows_it_is_given(repo):
    good = catalog.catalog_rows(_item("https://ok.example/x", "ok"))[0]
    nul = {**good, "resource": "https://nul.example/x", "description": "a\x00b", "raw": '{"note": "a\\u0000b"}'}
    broken = {**good, "resource": "https://broken.example/x", "description": "\ud800"}
    repo.upsert_x402_services([good, nul, broken], NOW)
    repo.finish_x402_sync(NOW, NOW)
    services = {s.resource: s.description for s in discovery.discover("", BASE_SEPOLIA, None, 10)}
    assert services == {"https://ok.example/x": "ok", "https://nul.example/x": "ab"}


def test_short_pages_keep_paging_until_the_total(repo, monkeypatch):
    monkeypatch.setattr(catalog, "PAGE_SIZE", 3)
    fake = FakeCatalog(
        [
            [_item("https://a.example/x", "a"), _item("https://b.example/x", "b")],
            [_item("https://c.example/x", "c")],
            [_item("https://d.example/x", "d"), _item("https://e.example/x", "e")],
        ]
    )
    _serve(monkeypatch, fake)
    report = _sync(repo)
    assert report.status == "ok", report.error
    assert [r.url.params["offset"] for r in fake.requests] == ["0", "2", "3"]
    assert len(_resources()) == 5


def test_an_empty_page_before_the_total_is_an_incomplete_run(repo, monkeypatch):
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "a")]]))
    _sync(repo)
    monkeypatch.setattr(catalog, "PAGE_SIZE", 2)
    fake = FakeCatalog([[_item("https://n.example/x", "n")], [], [_item("https://m.example/x", "m")]])
    _serve(monkeypatch, fake)
    assert _sync(repo, NOW + timedelta(hours=1)).status == "failed"
    assert "https://a.example/x" in _resources()


def test_run_deadline_ends_the_run_as_incomplete(repo, monkeypatch):
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "a")]]))
    _sync(repo)
    monkeypatch.setattr(catalog, "PAGE_SIZE", 1)
    monkeypatch.setattr(catalog, "RUN_DEADLINE_S", 0)
    fake = FakeCatalog([[_item(f"https://n{i}.example/x", "n")] for i in range(3)])
    _serve(monkeypatch, fake)
    report = _sync(repo, NOW + timedelta(hours=1))
    assert report.status == "failed"
    assert "deadline" in report.error
    assert len(fake.requests) <= 1
    assert "https://a.example/x" in _resources()


def test_a_successful_sync_with_no_matching_rows_answers_an_empty_list(repo, monkeypatch):
    _serve(monkeypatch, FakeCatalog([[_item("https://main.example/x", "m", network=BASE.caip2)]]))
    assert _sync(repo).status == "ok"
    assert discovery.discover("", BASE_SEPOLIA, None, 10) == []


def test_rows_without_a_successful_sync_are_still_a_refusal(repo, monkeypatch):
    monkeypatch.setattr(catalog, "PAGE_SIZE", 1)
    _serve(
        monkeypatch, FakeCatalog([[_item("https://a.example/x", "a")], [_item("https://b.example/x", "b")]], fail_at=1)
    )
    assert _sync(repo).status == "failed"
    with pytest.raises(WalletRefused) as exc:
        discovery.discover("", BASE_SEPOLIA, None, 10)
    assert exc.value.code is Refusal.discovery_unavailable


def test_empty_table_is_a_refusal(repo):
    with pytest.raises(WalletRefused) as exc:
        discovery.discover("", BASE_SEPOLIA, None, 10)
    assert exc.value.code is Refusal.discovery_unavailable
    assert exc.value.detail == "catalog not synced yet"
    assert discovery.catalog_synced_at() is None


def test_discover_makes_no_network_call(repo, monkeypatch):
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "a")]]))
    _sync(repo)

    def no_client():
        raise AssertionError("network call on the request path")

    monkeypatch.setattr(catalog, "_client", no_client)
    assert len(discovery.discover("a", BASE_SEPOLIA, None, 10)) == 1
    assert discovery.catalog_synced_at() == NOW


def test_job_syncs_only_with_the_wallet_switch_on(repo, monkeypatch):
    from app.worker import kinds_wallet_catalog_sync as job

    monkeypatch.setattr(job, "wallet_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    _serve(monkeypatch, FakeCatalog([[_item("https://a.example/x", "a")]]))
    monkeypatch.setattr(job, "_wallet_enabled", lambda: False)
    assert job.run_wallet_catalog_sync({}) == {"status": "skipped", "reason": "wallet_disabled"}
    assert discovery.catalog_synced_at() is None
    monkeypatch.setattr(job, "_wallet_enabled", lambda: True)
    result = job.run_wallet_catalog_sync({})
    assert result["status"] == "ok"
    assert result["items"] == 1
