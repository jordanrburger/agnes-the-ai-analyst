from __future__ import annotations

import base64
import hashlib
import threading

import pytest

from src.artifacts import assets as asset_service
from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _knowledge,
    _one,
    _pg,
    _service,
    _sql,
    fake_store,
)

pytestmark = pytest.mark.pg_only


@pytest.fixture
def store(request):
    return request.getfixturevalue("fake_store")


OWNER = {"id": "analyst1", "agent_id": None, "level": "owner"}
KINDS = pytest.mark.parametrize("kind", ["home", "page"])
PREFIX = "agnes-asset:"


def _png(seed: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + seed.to_bytes(4, "big") + b"\x01" * 40


def _uri(data: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _doc(*payloads: bytes) -> str:
    body = "".join(f"\n![pic {index}]({_uri(data)})\n" for index, data in enumerate(payloads))
    return f"# Doc\n\nintro text\n{body}\ntail text\n"


def _env(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    monkeypatch.setattr("src.artifacts.spaces.require_reader_enabled", lambda: None)
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def _setup(c, tok, kind: str, markdown: str) -> tuple[str, str]:
    aid = c.post("/api/artifacts", json={"markdown": markdown}, headers=tok).json()["id"]
    if kind == "home":
        return aid, "home"
    made = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Sub", "markdown": markdown}, headers=tok)
    assert made.status_code == 201, made.text
    return aid, made.json()["id"]


def _html_page(c, tok, html: str, companion: str) -> tuple[str, str]:
    aid = c.post("/api/artifacts", json={"markdown": "# Home"}, headers=tok).json()["id"]
    made = c.post(
        f"/api/artifacts/{aid}/pages",
        json={"title": "Designed", "html": html, "markdown_source": companion},
        headers=tok,
    )
    assert made.status_code == 201, made.text
    return aid, made.json()["id"]


def _converter():
    from src.artifacts.media_conversion import MediaConverter
    from src.artifacts.pages import ArtifactPagesService

    return MediaConverter(ArtifactPagesService(_service()))


def _convert(aid: str, page: str, *, base: int = 1, key: str = "key-1", actor=OWNER, note: str | None = None):
    return _converter().convert(
        actor=actor, artifact_id=aid, page_id=page, base_version=base, idempotency_key=key, note=note
    )


def _row(aid: str, page: str, number: int) -> dict:
    from src.artifacts.pages import ArtifactPagesService

    service = _service()
    if page == "home":
        return service.repo.get_version(aid, number)
    return ArtifactPagesService(service).repo.version(page, number)


def _source(aid: str, page: str, number: int) -> str:
    return _service().store.get_bytes(_row(aid, page, number)["source_key"]).decode("utf-8")


def _html(aid: str, page: str, number: int) -> str:
    return _service().store.get_bytes(_row(aid, page, number)["html_key"]).decode("utf-8")


def _live_count(aid: str, page: str) -> int:
    if page == "home":
        return _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid)
    return _one("SELECT count(*) FROM artifact_page_versions WHERE page_id = :p AND state = 'live'", p=page)


def _assets(aid: str) -> int:
    return _one("SELECT count(*) FROM artifact_assets WHERE artifact_id = :a", a=aid)


def _receipts(aid: str) -> int:
    return _one("SELECT count(*) FROM artifact_media_conversions WHERE artifact_id = :a", a=aid)


def _limits(monkeypatch, **over) -> None:
    from app import instance_config

    real = instance_config.artifacts_limits
    monkeypatch.setattr(instance_config, "artifacts_limits", lambda: {**real(), **over})


def _spawn(fn):
    out: dict = {}

    def run() -> None:
        try:
            out["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    return worker, out


@KINDS
def test_a_markdown_page_is_converted_into_one_revision_and_only_the_data_addresses_change(
    kind, state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    one, two = _png(1), _png(2)
    original = _doc(one, two, one)
    aid, page = _setup(c, tok, kind, original)

    saved = _convert(aid, page)

    assert saved["published_version"] == 2 and saved["head_version"] == 2 and saved["replayed"] is False
    assert (saved["converted"], saved["uploaded"], saved["skipped"]) == (3, 2, {})
    expected = original.replace(_uri(one), PREFIX + _sha(one)).replace(_uri(two), PREFIX + _sha(two))
    assert _source(aid, page, 2) == expected
    assert _source(aid, page, 1) == original
    assert saved["inline_bytes_removed"] == len(original.encode()) - len(expected.encode())
    assert _assets(aid) == 2 and _live_count(aid, page) == 2
    assert f'src="{PREFIX}{_sha(one)}"' in _html(aid, page, 2)


def test_the_route_answers_with_the_counts_and_is_gone_when_the_switch_is_off(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, "page", _doc(_png(3)))
    url = f"/api/artifacts/{aid}/pages/{page}/convert-media"
    body = {"base_version": 1, "idempotency_key": "route-1"}

    response = c.post(url, json=body, headers=tok)

    assert response.status_code == 200, response.text
    assert response.json()["converted"] == 1 and response.json()["published_version"] == 2
    _knowledge(monkeypatch, on=False)
    off = c.post(url, json={**body, "idempotency_key": "route-2", "base_version": 2}, headers=tok)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    replay = c.post(url, json=body, headers=tok)
    assert replay.status_code == 404
    assert _live_count(aid, page) == 2


@KINDS
def test_more_media_than_the_call_limit_is_refused_before_anything_is_uploaded(
    kind, state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(*[_png(1000 + index) for index in range(201)]))

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page)

    assert refused.value.code == "too_many_media" and refused.value.status == 413
    assert _assets(aid) == 0 and _live_count(aid, page) == 1


def test_a_page_near_the_distinct_reference_ceiling_is_refused_before_anything_is_uploaded(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts import asset_refs

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, "page", "# Seed\n")
    kept = []
    for seed in (10, 11):
        spool = asset_service.AssetSpool(10**9)
        spool.write(_png(seed))
        asset_service.upload(
            artifact_id=aid,
            actor_id="analyst1",
            spool=spool,
            filename=None,
            authorize=lambda *_: None,
            store=store,
        )
        spool.discard()
        kept.append(f"![kept]({PREFIX}{_sha(_png(seed))})")
    first = c.post(
        f"/api/artifacts/{aid}/pages/{page}/versions",
        json={"markdown": "# Seed\n" + "\n".join(kept) + _doc(_png(12), _png(13)), "base_version": 1},
        headers=tok,
    )
    assert first.status_code == 201, first.text
    before = _assets(aid)
    monkeypatch.setattr(asset_refs, "MAX_MARKERS", 3)

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page, base=2)

    assert refused.value.code == "too_many_media"
    assert _assets(aid) == before and _live_count(aid, page) == 2


def test_an_html_page_with_a_companion_keeps_its_html_and_converts_only_what_the_html_references(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    shared, only_companion = _png(20), _png(21)
    html = f'<!doctype html><html><body><h1>T</h1>\n<img src="{_uri(shared)}" alt="x">\n</body></html>'
    companion = f"# T\n\n![a]({_uri(shared)})\n\n![b]({_uri(only_companion)})\n"
    aid, page = _html_page(c, tok, html, companion)

    saved = _convert(aid, page)

    assert saved["published_version"] == 2
    assert (saved["converted"], saved["uploaded"], saved["skipped"]) == (2, 1, {"companion_only": 1})
    assert _html(aid, page, 2) == html.replace(_uri(shared), PREFIX + _sha(shared))
    assert _source(aid, page, 2) == companion.replace(_uri(shared), PREFIX + _sha(shared))
    assert _row(aid, page, 2)["source_type"] == "html"
    assert _assets(aid) == 1


def test_script_strings_comments_links_svg_and_other_types_stay_inline_and_are_counted(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    real, svg = _png(30), b"<svg xmlns='http://www.w3.org/2000/svg'/>"
    html = (
        f'<html><body><img src="{_uri(real)}">'
        f'<script>const example = "{_uri(real)}";</script>'
        f'<!-- <img src="{_uri(real)}"> -->'
        f'<textarea><img src="{_uri(real)}"></textarea>'
        f'<a href="{_uri(real)}">download</a>'
        f'<img src="{_uri(svg, "image/svg+xml")}"></body></html>'
    )
    aid, page = _html_page(c, tok, html, "# Doc\n\ntext\n")

    saved = _convert(aid, page)

    assert saved["converted"] == 1 and saved["uploaded"] == 1
    assert saved["skipped"] == {"comment": 1, "raw_text": 2, "link_target": 1, "unsupported_type": 1}
    result = _html(aid, page, 2)
    assert result == html.replace(f'<img src="{_uri(real)}">', f'<img src="{PREFIX}{_sha(real)}">', 1)
    assert result.count(_uri(real)) == 4 and _uri(svg, "image/svg+xml") in result


@KINDS
def test_a_page_without_inline_media_publishes_nothing(kind, state_backend, seeded_app_both, monkeypatch):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, "# Plain\n\n![remote](https://example.com/a.png)\n")

    saved = _convert(aid, page)

    assert saved["published_version"] is None and saved["converted"] == 0 and saved["head_version"] == 1
    assert _live_count(aid, page) == 1 and _receipts(aid) == 1 and _assets(aid) == 0


@KINDS
def test_a_base_that_is_not_the_newest_revision_is_refused_before_anything_is_uploaded(
    kind, state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(40)))
    url = f"/api/artifacts/{aid}/versions" if page == "home" else f"/api/artifacts/{aid}/pages/{page}/versions"
    assert c.post(url, json={"markdown": _doc(_png(41)), "base_version": 1}, headers=tok).status_code == 201

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page, base=1)

    assert refused.value.code == "base_not_head"
    assert _assets(aid) == 0 and _live_count(aid, page) == 2


@KINDS
def test_quota_refused_midway_publishes_nothing_and_a_retry_after_the_quota_grows_succeeds(
    kind, state_backend, seeded_app_both, monkeypatch
):
    from src.artifacts.media_conversion import MediaConverter

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    one, two = _png(50), _png(51)
    aid, page = _setup(c, tok, kind, _doc(one, two))
    _limits(monkeypatch, max_asset_bytes_per_artifact=len(one) + 10)

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page)
    assert refused.value.code == "asset_quota_exceeded"
    assert _assets(aid) == 0 and _live_count(aid, page) == 1

    real = MediaConverter._preflight
    monkeypatch.setattr(MediaConverter, "_preflight", lambda *_a, **_k: None)
    with pytest.raises(ArtifactError) as midway:
        _convert(aid, page)
    assert midway.value.code == "asset_quota_exceeded"
    assert _assets(aid) == 1 and _live_count(aid, page) == 1 and _receipts(aid) == 0

    monkeypatch.setattr(MediaConverter, "_preflight", real)
    _limits(monkeypatch, max_asset_bytes_per_artifact=10**10)
    saved = _convert(aid, page)

    assert saved["published_version"] == 2 and saved["uploaded"] == 2 and saved["converted"] == 2
    assert _assets(aid) == 2 and _live_count(aid, page) == 2


@KINDS
def test_a_retry_after_a_lost_response_returns_the_original_counts_even_when_the_head_and_the_limits_moved(
    kind, state_backend, seeded_app_both, monkeypatch
):
    from src.artifacts.media_conversion import MediaConverter

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(60), _png(61)))
    real = MediaConverter._answer
    lost = {"armed": True}

    def lose_the_response(self, *args, **kwargs):
        if lost["armed"] and not kwargs.get("replayed"):
            lost["armed"] = False
            raise RuntimeError("connection dropped")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(MediaConverter, "_answer", lose_the_response)
    with pytest.raises(RuntimeError):
        _convert(aid, page)
    assert _live_count(aid, page) == 2

    url = f"/api/artifacts/{aid}/versions" if page == "home" else f"/api/artifacts/{aid}/pages/{page}/versions"
    assert c.post(url, json={"markdown": "# Moved on\n", "base_version": 2}, headers=tok).status_code == 201
    _limits(monkeypatch, max_media_conversions_per_call=1)

    again = _convert(aid, page)

    assert (again["published_version"], again["replayed"], again["converted"], again["uploaded"]) == (2, True, 2, 2)
    assert _live_count(aid, page) == 3 and _receipts(aid) == 1


@KINDS
def test_a_failed_object_store_publishes_nothing_and_the_same_key_succeeds_afterwards(
    kind, state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(70)))
    store.fail_put = True

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page)

    assert refused.value.code == "storage_failed"
    assert _live_count(aid, page) == 1 and _receipts(aid) == 0
    store.fail_put = False
    saved = _convert(aid, page)
    assert saved["published_version"] == 2 and saved["converted"] == 1


@KINDS
def test_a_receipt_that_cannot_be_written_aborts_the_revision_instead_of_being_swallowed(
    kind, state_backend, seeded_app_both, monkeypatch
):
    from src.repositories.artifact_media_conversions_pg import ArtifactMediaConversionsPgRepository

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(80)))

    def broken(*_a, **_k):
        raise RuntimeError("receipt table unavailable")

    real = ArtifactMediaConversionsPgRepository.store
    monkeypatch.setattr(ArtifactMediaConversionsPgRepository, "store", broken)
    with pytest.raises(ArtifactError):
        _convert(aid, page)

    assert _live_count(aid, page) == 1 and _receipts(aid) == 0
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state <> 'live'", a=aid) == 0
    monkeypatch.setattr(ArtifactMediaConversionsPgRepository, "store", real)
    assert _convert(aid, page)["published_version"] > 1
    assert _live_count(aid, page) == 2


def test_an_asset_that_vanishes_before_the_revision_is_written_publishes_nothing(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, "page", _doc(_png(90)))
    real = asset_service.upload

    def upload_then_lose_it(**kwargs):
        out = real(**kwargs)
        _sql("DELETE FROM artifact_assets WHERE artifact_id = :a", a=aid)
        return out

    monkeypatch.setattr(asset_service, "upload", upload_then_lose_it)

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page)

    assert refused.value.code == "unknown_asset"
    assert _live_count(aid, page) == 1 and _receipts(aid) == 0


@KINDS
def test_the_switch_going_off_between_the_uploads_or_before_the_publish_publishes_nothing(
    kind, state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(100), _png(101)))
    real = asset_service.upload
    calls: list[int] = []

    def switch_off_after(stop: int):
        def wrapped(**kwargs):
            out = real(**kwargs)
            calls.append(1)
            if len(calls) == stop:
                _knowledge(monkeypatch, on=False)
            return out

        return wrapped

    for stop in (1, 2):
        calls.clear()
        monkeypatch.setattr(asset_service, "upload", switch_off_after(stop))
        with pytest.raises(ArtifactError) as refused:
            _convert(aid, page, key=f"key-{stop}")
        assert refused.value.code == "artifact_knowledge_spaces_disabled" or refused.value.status in {403, 404}
        assert _live_count(aid, page) == 1 and _receipts(aid) == 0
        _knowledge(monkeypatch)
        monkeypatch.setattr(asset_service, "upload", real)

    assert _convert(aid, page, key="key-3")["published_version"] > 1
    assert _live_count(aid, page) == 2


@pytest.mark.parametrize("stop", [1, 2])
@KINDS
def test_access_revoked_between_the_uploads_or_before_the_publish_publishes_nothing(
    kind, stop, state_backend, seeded_app_both, monkeypatch
):
    from src.repositories import artifacts_repo, users_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(110), _png(111)))
    users_repo().create(id="editor1", email="editor@test.com", name="Editor")
    editor = {"id": "editor1", "agent_id": None}
    repo = artifacts_repo()

    def grant(levels: dict) -> None:
        with repo.engine.begin() as conn:
            repo.replace_user_grants(conn, aid, levels, actor_id="analyst1")

    grant({"editor1": "manage"})
    real = asset_service.upload
    calls: list[int] = []

    def revoke_after(**kwargs):
        out = real(**kwargs)
        calls.append(1)
        if len(calls) == stop:
            grant({})
        return out

    monkeypatch.setattr(asset_service, "upload", revoke_after)

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page, actor=editor)

    assert refused.value.status in {403, 404}
    assert _live_count(aid, page) == 1 and _receipts(aid) == 0


def test_a_pinned_head_is_reported_and_the_new_revision_is_not_served_as_the_head(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, _page = _setup(c, tok, "home", _doc(_png(120)))
    _service().set_head(actor=OWNER, artifact_id=aid, mode="pinned", number=1)

    saved = _convert(aid, "home")

    assert saved["published_version"] == 2 and saved["head_version"] == 1 and saved["head_pinned"] is True


def test_conversions_beyond_the_concurrency_limit_are_told_to_retry_and_the_first_one_completes(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, "page", _doc(_png(130)))
    other, other_page = _setup(c, tok, "page", _doc(_png(131)))
    _limits(monkeypatch, max_concurrent_media_conversions=1)
    entered, release = threading.Event(), threading.Event()
    real = asset_service.upload

    def gated(**kwargs):
        if kwargs["artifact_id"] == aid:
            entered.set()
            assert release.wait(30)
        return real(**kwargs)

    monkeypatch.setattr(asset_service, "upload", gated)
    worker, out = _spawn(lambda: _convert(aid, page))
    try:
        assert entered.wait(30)
        with pytest.raises(ArtifactError) as busy:
            _convert(other, other_page, key="key-other")
        assert busy.value.status == 429 and busy.value.code == "too_many_media_conversions"
    finally:
        release.set()
        worker.join(30)

    assert out["value"]["published_version"] == 2
    assert _convert(other, other_page, key="key-other")["published_version"] == 2


@KINDS
def test_two_conversions_from_the_same_base_publish_exactly_one_revision(
    kind, state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(140)))
    spool = asset_service.AssetSpool(10**9)
    spool.write(_png(140))
    asset_service.upload(
        artifact_id=aid, actor_id="analyst1", spool=spool, filename=None, authorize=lambda *_: None, store=store
    )
    spool.discard()
    gate = threading.Barrier(2)
    real = asset_service.upload

    def meet_after_upload(**kwargs):
        out = real(**kwargs)
        gate.wait(30)
        return out

    monkeypatch.setattr(asset_service, "upload", meet_after_upload)
    first, one = _spawn(lambda: _convert(aid, page, key="key-a"))
    second, two = _spawn(lambda: _convert(aid, page, key="key-b"))
    first.join(60)
    second.join(60)

    results = [one, two]
    winners = [r for r in results if "value" in r]
    losers = [r for r in results if "error" in r]
    assert len(winners) == 1 and len(losers) == 1, results
    assert isinstance(losers[0]["error"], ArtifactError)
    assert losers[0]["error"].code in {"base_not_head", "publish_in_progress"}
    assert _live_count(aid, page) == 2 and _receipts(aid) == 1


def test_an_html_page_keeps_every_byte_outside_the_replaced_values(state_backend, seeded_app_both, monkeypatch):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    pic = _png(150)
    html = (
        "<!DOCTYPE html>\r\n<html lang='cs'>\r\n\t<body>  \r\n<p>P\u0159\u00edli\u0161 \u017elu\u0165ou\u010dk\u00fd</p>\r\n"
        f"<IMG SRC='{_uri(pic)}'   ALT=x >  \r\n</body>\r\n</html>  "
    )
    aid, page = _html_page(c, tok, html, "# Doc\n\ntext\n")

    saved = _convert(aid, page)

    assert saved["converted"] == 1
    assert _html(aid, page, 2).encode("utf-8") == html.replace(_uri(pic), PREFIX + _sha(pic)).encode("utf-8")


def test_a_page_with_markup_that_cannot_be_classified_is_refused_before_any_upload(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    pic = _png(160)
    html = f'<html><body><img src="{_uri(pic)}"><img "oops"><img src="{_uri(pic)}"></body></html>'
    aid, page = _html_page(c, tok, html, "# Doc\n\ntext\n")

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page)

    assert refused.value.code == "document_not_convertible" and refused.value.status == 422
    assert "construct" in refused.value.as_dict()
    assert _assets(aid) == 0 and _live_count(aid, page) == 1 and _receipts(aid) == 0


@KINDS
def test_nothing_to_convert_is_remembered_so_a_retry_after_the_page_changed_answers_the_same(
    kind, state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, "# Plain\n\ntext\n")

    first = _convert(aid, page)
    url = f"/api/artifacts/{aid}/versions" if page == "home" else f"/api/artifacts/{aid}/pages/{page}/versions"
    assert c.post(url, json={"markdown": _doc(_png(170)), "base_version": 1}, headers=tok).status_code == 201
    again = _convert(aid, page)

    assert first["published_version"] is None and first["replayed"] is False
    assert again["published_version"] is None and again["replayed"] is True and again["converted"] == 0
    assert _receipts(aid) == 1 and _live_count(aid, page) == 2 and _assets(aid) == 0


@KINDS
def test_a_base_ahead_of_the_newest_revision_is_a_conflict_not_a_validation_error(
    kind, state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(180)))

    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page, base=7)

    assert refused.value.code == "base_not_head" and refused.value.status == 409
    assert refused.value.extra["head_version"] == 1
    assert _assets(aid) == 0 and _live_count(aid, page) == 1


def _unfinished(aid: str, page: str) -> int:
    if page == "home":
        return _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state <> 'live'", a=aid)
    return _one("SELECT count(*) FROM artifact_page_versions WHERE page_id = :p AND state <> 'live'", p=page)


@KINDS
def test_a_conflicting_noop_receipt_stops_the_conversion_before_it_publishes(
    kind, state_backend, seeded_app_both, monkeypatch
):
    from src.artifacts.media_conversion import MediaConverter

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(190)))
    _limits(monkeypatch, max_asset_bytes=10)
    first = _convert(aid, page)
    assert first["published_version"] is None
    _limits(monkeypatch, max_asset_bytes=10_000_000)

    real = MediaConverter._replay
    calls: list[int] = []

    def blind_once(self, *args, **kwargs):
        calls.append(1)
        return None if len(calls) == 1 else real(self, *args, **kwargs)

    monkeypatch.setattr(MediaConverter, "_replay", blind_once)
    second = _convert(aid, page)

    assert second["published_version"] is None and second["replayed"] is True
    assert _live_count(aid, page) == 1 and _receipts(aid) == 1
    assert _unfinished(aid, page) == 0
    assert _convert(aid, page, key="fresh-key")["published_version"] > 1


@KINDS
def test_a_noop_receipt_is_not_written_after_the_editor_lost_access_mid_operation(
    kind, state_backend, seeded_app_both, monkeypatch
):
    from src.artifacts.media_conversion import MediaConverter
    from src.repositories import artifacts_repo, users_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(191)))
    users_repo().create(id="editor1", email="editor@test.com", name="Editor")
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, aid, {"editor1": "manage"}, actor_id="analyst1")
    _limits(monkeypatch, max_asset_bytes=10)
    real = MediaConverter._plan

    def revoke_after_plan(self, *args, **kwargs):
        out = real(self, *args, **kwargs)
        with repo.engine.begin() as conn:
            repo.replace_user_grants(conn, aid, {}, actor_id="analyst1")
        return out

    monkeypatch.setattr(MediaConverter, "_plan", revoke_after_plan)
    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page, actor={"id": "editor1", "agent_id": None})

    assert refused.value.status in {403, 404}
    assert _receipts(aid) == 0 and _live_count(aid, page) == 1


@KINDS
def test_a_noop_receipt_is_refused_when_a_revision_appeared_after_planning(
    kind, state_backend, seeded_app_both, monkeypatch
):
    from src.artifacts.media_conversion import MediaConverter

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid, page = _setup(c, tok, kind, _doc(_png(192)))
    url = f"/api/artifacts/{aid}/versions" if page == "home" else f"/api/artifacts/{aid}/pages/{page}/versions"
    _limits(monkeypatch, max_asset_bytes=10)
    real = MediaConverter._plan

    def publish_after_plan(self, *args, **kwargs):
        out = real(self, *args, **kwargs)
        assert c.post(url, json={"markdown": _doc(_png(193)), "base_version": 1}, headers=tok).status_code == 201
        return out

    monkeypatch.setattr(MediaConverter, "_plan", publish_after_plan)
    with pytest.raises(ArtifactError) as refused:
        _convert(aid, page)

    assert refused.value.status == 409 and refused.value.code == "base_not_head"
    assert _receipts(aid) == 0
    monkeypatch.setattr(MediaConverter, "_plan", real)
    _limits(monkeypatch, max_asset_bytes=10_000_000)
    assert _convert(aid, page, base=2)["published_version"] == 3
