"""Design systems + versions — repository contract, on Postgres.

PG-only tables (A3 ratchet), same bootstrap as
``tests/db_pg/test_artifacts_pg.py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _upgrade


@pytest.fixture
def repo(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid, email in (("u1", "a@example.com"), ("u2", "b@example.com")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :email, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "email": email},
            )

    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    return DesignSystemsPgRepository(pg_engine)


def test_create_allocates_a_prefixed_id(repo):
    ds = repo.create(slug="house", name="House style", description="ours", owner_user_id="u1")
    assert ds["id"].startswith("ds_") and len(ds["id"]) > 20
    assert ds["next_version"] == 1 and ds["head_version"] is None
    assert ds["slug"] == "house" and ds["forked_from"] is None


def test_get_accepts_an_id_or_a_slug(repo):
    ds = repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    assert repo.get(ds["id"])["slug"] == "house"
    assert repo.get("house")["id"] == ds["id"]
    assert repo.get("nope") is None


def test_fork_provenance_round_trips(repo):
    repo.create(slug="base", name="Base", description=None, owner_user_id="u1")
    fork = repo.create(
        slug="fork", name="Fork", description=None, owner_user_id="u2", forked_from={"slug": "base", "version": 2}
    )
    assert repo.get(fork["id"])["forked_from"] == {"slug": "base", "version": 2}


def test_duplicate_slug_is_refused_by_the_database(repo):
    repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    with pytest.raises(sa.exc.IntegrityError):
        repo.create(slug="house", name="Other", description=None, owner_user_id="u2")


def test_list_filters_by_owner(repo):
    mine = repo.create(slug="mine", name="Mine", description=None, owner_user_id="u1")
    theirs = repo.create(slug="theirs", name="Theirs", description=None, owner_user_id="u2")
    assert {d["id"] for d in repo.list()} == {mine["id"], theirs["id"]}
    assert [d["id"] for d in repo.list(owner_user_id="u1")] == [mine["id"]]
    assert repo.count_for_owner("u1") == 1 and repo.count_for_owner("u9") == 0


def test_update_meta_is_partial(repo):
    ds = repo.create(slug="house", name="House", description="old", owner_user_id="u1")
    assert repo.update_meta(ds["id"], name="Renamed")["description"] == "old"
    assert repo.update_meta(ds["id"], description="new")["name"] == "Renamed"


def test_versions_allocate_monotonically_and_move_the_head(repo):
    ds = repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    with repo.engine.begin() as conn:
        n1 = repo.allocate_version_number(conn, ds["id"])
        v1 = repo.add_version(
            conn, ds["id"], n1, bundle_key="k/v1.json", bundle_sha256="a", bundle_bytes=10, author_user_id="u1"
        )
        n2 = repo.allocate_version_number(conn, ds["id"])
        repo.add_version(
            conn, ds["id"], n2, bundle_key="k/v2.json", bundle_sha256="b", bundle_bytes=20, author_user_id="u1"
        )
    assert (n1, n2) == (1, 2) and v1["number"] == 1
    assert repo.get(ds["id"])["head_version"] == 2
    assert [v["number"] for v in repo.list_versions(ds["id"])] == [2, 1]
    assert repo.get_version(ds["id"], 1)["bundle_key"] == "k/v1.json"
    assert repo.get_version(ds["id"], 9) is None


def test_delete_version_returns_its_key_and_reseats_the_head(repo):
    ds = repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    with repo.engine.begin() as conn:
        for i, key in ((1, "k/v1.json"), (2, "k/v2.json")):
            n = repo.allocate_version_number(conn, ds["id"])
            assert n == i
            repo.add_version(conn, ds["id"], n, bundle_key=key, bundle_sha256="s", bundle_bytes=1, author_user_id="u1")
    gone = repo.delete_version(ds["id"], 2)
    assert gone["bundle_key"] == "k/v2.json"
    assert repo.get(ds["id"])["head_version"] == 1
    assert repo.get_version(ds["id"], 2) is None


def test_delete_returns_every_bundle_key(repo):
    ds = repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    with repo.engine.begin() as conn:
        for key in ("k/v1.json", "k/v2.json"):
            n = repo.allocate_version_number(conn, ds["id"])
            repo.add_version(conn, ds["id"], n, bundle_key=key, bundle_sha256="s", bundle_bytes=1, author_user_id="u1")
    keys = repo.delete(ds["id"])
    assert sorted(keys) == ["k/v1.json", "k/v2.json"]
    assert repo.get(ds["id"]) is None


def test_public_gallery_walk_reaches_older_systems(repo, shared_app, tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from urllib.parse import parse_qs, urlparse

    from fastapi.testclient import TestClient

    from app.cursor import decode_key_cursor, encode_key_cursor
    from src import db_pg

    with monkeypatch.context() as isolated:
        isolated.setenv("DATA_DIR", str(tmp_path))
        isolated.setenv("DATABASE_URL", repo.engine.url.render_as_string(hide_password=False))
        db_pg.dispose()
        state = tmp_path / "state"
        state.mkdir(exist_ok=True)
        (state / "instance.yaml").write_text("artifacts:\n  enabled: true\n  host: artifacts.localhost\n")
        systems = [
            repo.create(slug=f"gallery-{i}", name=f"Gallery {i}", description=None, owner_user_id="u1")
            for i in range(220)
        ]
        timestamp = datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=UTC)
        with repo.engine.begin() as conn:
            conn.execute(sa.text("UPDATE design_systems SET updated_at = :ts"), {"ts": timestamp})
        client = TestClient(shared_app, base_url="http://artifacts.localhost")
        first = client.get("/ds?format=json")
        assert first.status_code == 200
        page = first.json()
        with repo.engine.connect() as conn:
            expected = list(conn.execute(sa.text("SELECT id FROM design_systems ORDER BY updated_at DESC, id")).scalars())
        assert [row["id"] for row in page["design_systems"]] == expected[:200]
        cursor = page["next_cursor"]
        assert decode_key_cursor(cursor, parts=3) == ("/ds", timestamp.isoformat(), expected[199])
        second = client.get("/ds", params={"format": "json", "cursor": cursor})
        assert second.status_code == 200
        assert [row["id"] for row in second.json()["design_systems"]] == expected[200:]
        assert second.json()["next_cursor"] is None
        combined_ids = [row["id"] for row in page["design_systems"] + second.json()["design_systems"]]
        assert len(combined_ids) == len(systems)
        assert set(combined_ids) == {row["id"] for row in systems}
        from html.parser import HTMLParser

        class NextLink(HTMLParser):
            href = None

            def handle_starttag(self, tag, attrs):
                values = dict(attrs)
                if tag == "a" and values.get("rel") == "next":
                    self.href = values["href"]

        links = NextLink()
        links.feed(client.get("/ds").text)
        assert links.href is not None
        assert parse_qs(urlparse(links.href).query)["cursor"] == [cursor]
        assert client.get(links.href).status_code == 200
        for invalid in (
            "",
            "junk",
            "x" * 513,
            encode_key_cursor(["/elsewhere", timestamp.isoformat(), expected[199]]),
            encode_key_cursor(["/ds", "2026-01-01", expected[199]]),
            encode_key_cursor(["/ds", timestamp.isoformat(), "ds_\x00"]),
        ):
            for format in ("html", "json"):
                rejected = client.get("/ds", params={"format": format, "cursor": invalid})
                assert rejected.status_code == 400
                assert rejected.json()["detail"]["error"] == "invalid_cursor"
        boundary = encode_key_cursor(["/ds", timestamp.isoformat(), expected[-1]])
        assert client.get("/ds", params={"format": "json", "cursor": boundary}).json() == {
            "design_systems": [],
            "next_cursor": None,
        }
        db_pg.dispose()
