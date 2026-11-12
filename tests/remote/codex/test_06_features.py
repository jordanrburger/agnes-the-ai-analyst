from __future__ import annotations

import secrets
import subprocess

import pytest

from tests.remote._admin import delete_action, feature_flags
from tests.remote._artifacts import remove_artifact
from tests.remote._client import brief, json_or_none
from tests.remote._seed import CLEANUP_OK_STATUSES, GRANTED_COLLECTION, SeedError
from tests.remote.codex._probe import hosted_tools, mcp_probe, probe_results, require_tools

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(6)]

ISSUES = "/api/issues"
DATA_APPS = "/api/data-apps"
ARTIFACTS = "/api/artifacts"
PACKAGE_RESOURCE = "data_package"
DRAFT_BRANCH = "cx"
AUTHORING_DENIALS = ("data_app_authoring", "denied to Build apps")


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def _resolve_issue(admin, issue_id: str):
    def run() -> None:
        response = admin.post(f"/api/admin/issues/{issue_id}/resolve", json={"resolution_note": "Codex acceptance"})
        if response.status_code not in (*CLEANUP_OK_STATUSES, 409):
            raise SeedError(brief(response))

    return run


@pytest.fixture(scope="module")
def offered(analyst_a) -> set[str]:
    return hosted_tools(analyst_a)


@pytest.mark.scenario("6.1")
def test_issue_create_read_comment(onboarded, analyst_a, admin, seeder, remote_config, offered, evidence):
    probe = analyst_a.get(f"{ISSUES}/mine")
    if probe.status_code in (404, 501):
        pytest.skip(f"issue reports are not available on this instance; {brief(probe)}")
    require_tools(offered, "report_issue", "get_issue", "issue_comment", "list_my_issues")
    driver, ws = onboarded
    title = f"{remote_config.prefix}codex issue {secrets.token_hex(2)}"
    created_run = driver.turn(
        [
            mcp_probe(
                "agnes_server",
                "report_issue",
                {"title": title, "body": "Codex acceptance report, safe to resolve.", "context": {"suite": "codex"}},
                pick=("id", "title"),
            )
        ],
        cwd=ws,
    )
    (created,) = probe_results(created_run, 1)
    assert not created.error, f"report_issue must file the report: {created.message}"
    issue_id = created.picked.get("id")
    assert issue_id, f"report_issue must return the issue id: {created.picked}"
    seeder.register_cleanup(f"codex issue ({issue_id}) resolved", _resolve_issue(admin, str(issue_id)))
    marker = f"CODEX-COMMENT-{secrets.token_hex(3).upper()}"
    steps = [
        mcp_probe("agnes_server", "get_issue", {"issue_id": issue_id}, needles=(title,)),
        mcp_probe("agnes_server", "issue_comment", {"issue_id": issue_id, "body": marker}, pick=("id",)),
        mcp_probe("agnes_server", "get_issue", {"issue_id": issue_id}, needles=(marker,)),
        mcp_probe("agnes_server", "list_my_issues", {}, needles=(issue_id,)),
    ]
    run = driver.turn(steps, cwd=ws)
    read, commented, reread, mine = probe_results(run, len(steps))
    evidence(issue=issue_id, thread=run.thread_id)
    assert not read.error and read.has(title), f"get_issue must return the report: {read.message}"
    assert not commented.error and commented.picked.get("id"), f"issue_comment must add a comment: {commented.message}"
    assert not reread.error and reread.has(marker), "the comment must be on the issue"
    assert not mine.error and mine.has(issue_id), "list_my_issues must list the new report"


GIT_CREDENTIAL_HELPER = "!f() { echo username=$CODEX_GIT_USER; echo password=$CODEX_GIT_PASS; }; f"


def _split_credential(url: str) -> tuple[str, dict]:
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    clean = urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))
    return clean, {"CODEX_GIT_USER": parts.username or "", "CODEX_GIT_PASS": parts.password or ""}


def _git(env: dict, cwd, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=codex-acceptance",
            "-c",
            "user.email=codex-acceptance@example.com",
            "-c",
            "credential.helper=",
            "-c",
            f"credential.helper={GIT_CREDENTIAL_HELPER}",
            *args,
        ],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _seed_main(driver, analyst_a, slug: str) -> None:
    credential = analyst_a.post(f"{DATA_APPS}/{slug}/git-credential")
    assert credential.status_code == 200, f"mint a push credential for {slug}; {brief(credential)}"
    url = _body(credential).get("git_clone_url")
    assert url, "the push credential must carry a clone URL"
    repo = driver.workspace(f"app-{slug}")
    (repo / "README.md").write_text("Codex acceptance data app\n")
    for args in (("init", "-q", "-b", "main"), ("add", "README.md"), ("commit", "-q", "-m", "init")):
        done = _git(driver.env, repo, *args)
        assert done.returncode == 0, f"git {args[0]}: {done.stderr[-500:]}"
    clean, secret_env = _split_credential(url)
    pushed = _git({**driver.env, **secret_env}, repo, "push", "-q", clean, "main:main")
    assert pushed.returncode == 0, f"git push to the app repo failed: {pushed.stderr[-500:].replace(url, '<url>')}"


@pytest.mark.scenario("6.2")
def test_data_app_list_create_show_and_draft(onboarded, analyst_a, seeder, remote_config, offered, evidence):
    probe = analyst_a.get(DATA_APPS)
    if probe.status_code in (404, 501):
        pytest.skip(f"data apps are not enabled on this instance; {brief(probe)}")
    require_tools(offered, "data_apps_list", "data_app_create", "data_app_get", "data_app_create_draft")
    driver, ws = onboarded
    slug = (remote_config.slug_prefix + "cx")[:30].rstrip("-") + secrets.token_hex(2)
    draft_slug = f"{slug}--{DRAFT_BRANCH}"
    seeder.register_cleanup(f"codex data app ({slug})", delete_action(analyst_a, f"{DATA_APPS}/{slug}"))
    created_run = driver.turn(
        [
            mcp_probe("agnes_server", "data_apps_list", {}, needles=("data_apps_disabled",)),
            mcp_probe(
                "agnes_server",
                "data_app_create",
                {"slug": slug, "name": f"{remote_config.prefix}codex app", "description": "Codex acceptance"},
                pick=("slug",),
                head=0,
            ),
        ],
        cwd=ws,
    )
    listed, created = probe_results(created_run, 2)
    assert not listed.error and not listed.has("data_apps_disabled"), f"data_apps_list must answer: {listed.message}"
    if created.error and any(denial in (created.message or "") for denial in AUTHORING_DENIALS):
        pytest.skip("analyst_a holds no data-app authoring grant on this instance")
    assert not created.error and created.picked.get("slug") == slug, f"data_app_create must create {slug}"
    _seed_main(driver, analyst_a, slug)
    steps = [
        mcp_probe("agnes_server", "data_app_get", {"slug": slug}, needles=(slug,)),
        mcp_probe(
            "agnes_server",
            "data_app_create_draft",
            {"slug": slug, "branch": DRAFT_BRANCH},
            pick=("slug", "branch"),
            head=0,
        ),
        mcp_probe("agnes_server", "data_app_get", {"slug": slug}, needles=(draft_slug,)),
    ]
    run = driver.turn(steps, cwd=ws)
    shown, draft, reshown = probe_results(run, len(steps))
    evidence(app=slug, draft=draft.picked.get("slug"), thread=run.thread_id)
    assert not shown.error and shown.has(slug), "data_app_get must show the new app"
    assert not draft.error, "data_app_create_draft must create a draft of the seeded app"
    assert draft.picked.get("branch") == DRAFT_BRANCH and draft.picked.get("slug") == draft_slug, (
        f"data_app_create_draft must return the draft {draft_slug}: {draft.picked}"
    )
    assert not reshown.error and reshown.has(draft_slug), "the parent app must list its draft"


@pytest.mark.scenario("6.3")
def test_artifact_create_read_delete(onboarded, admin, analyst_a_session, seeder, remote_config, offered, evidence):
    flag = feature_flags(admin).get("artifacts")
    if not flag or flag.get("effective") is not True:
        pytest.skip(f"artifacts are disabled on this instance (flag={flag!r})")
    require_tools(offered, "artifact_create", "artifact_get", "artifact_read", "artifact_trash", "artifact_purge")
    driver, ws = onboarded
    title = f"{remote_config.prefix}codex artifact {secrets.token_hex(2)}"
    marker = f"CODEX-ARTIFACT-{secrets.token_hex(3).upper()}"
    created_run = driver.turn(
        [
            mcp_probe(
                "agnes_server",
                "artifact_create",
                {"markdown": f"# {title}\n\nMarker {marker}.\n", "title": title},
                pick=("id",),
            )
        ],
        cwd=ws,
    )
    (created,) = probe_results(created_run, 1)
    if created.error and "requires_postgres_backend" in (created.message or ""):
        pytest.skip("artifacts need the Postgres app-state backend")
    assert not created.error and created.picked.get("id"), f"artifact_create must publish: {created.message}"
    artifact_id = str(created.picked["id"])
    seeder.register_cleanup(f"codex artifact ({artifact_id})", remove_artifact(analyst_a_session, artifact_id))
    steps = [
        mcp_probe("agnes_server", "artifact_get", {"artifact_id": artifact_id}, needles=(title,)),
        mcp_probe("agnes_server", "artifact_read", {"artifact_id": artifact_id}, needles=(marker,)),
        mcp_probe("agnes_server", "artifact_trash", {"artifact_id": artifact_id}),
        mcp_probe("agnes_server", "artifact_purge", {"artifact_id": artifact_id, "confirm": True}),
        mcp_probe("agnes_server", "artifact_get", {"artifact_id": artifact_id}),
    ]
    run = driver.turn(steps, cwd=ws)
    read, content, trashed, purged, gone = probe_results(run, len(steps))
    evidence(artifact=artifact_id, thread=run.thread_id)
    assert not read.error and read.has(title), f"artifact_get must return the artifact: {read.message}"
    assert not content.error and content.has(marker), f"artifact_read must return its text: {content.message}"
    assert not trashed.error, f"artifact_trash must succeed: {trashed.message}"
    assert not purged.error, f"artifact_purge must succeed: {purged.message}"
    assert gone.error, "a purged artifact must no longer be readable through MCP"
    after = analyst_a_session.get(f"{ARTIFACTS}/{artifact_id}")
    assert after.status_code == 404, f"a purged artifact must be gone on the server; {brief(after)}"


def _materialized(client, package_id: str) -> bool | None:
    response = client.get("/api/stack/browse", params={"type": PACKAGE_RESOURCE})
    assert response.status_code == 200, f"browse the stack; {brief(response)}"
    row = next((i for i in _body(response).get("items") or [] if i.get("id") == package_id), None)
    return None if row is None else bool(row.get("materialized"))


@pytest.mark.scenario("6.4")
def test_library_and_stack_browse_add_remove(onboarded, seeded_tables, analyst_a, remote_config, offered, evidence):
    require_tools(
        offered,
        "library_list",
        "library_show",
        "library_add",
        "library_remove",
        "stack_browse",
        "stack_subscribe",
        "stack_unsubscribe",
    )
    driver, ws = onboarded
    package_id = seeded_tables.granted_package_id
    reset = analyst_a.delete(f"/api/stack/subscription/{PACKAGE_RESOURCE}/{package_id}")
    assert reset.status_code in CLEANUP_OK_STATUSES, f"start unsubscribed; {brief(reset)}"
    assert _materialized(analyst_a, package_id) is False, "the granted package must start without a local copy"
    item = {"kind": PACKAGE_RESOURCE, "item_id": package_id}
    subscription = {"resource_type": PACKAGE_RESOURCE, "resource_id": package_id}
    try:
        browse_run = driver.turn(
            [
                mcp_probe("agnes_server", "stack_browse", {"resource_type": PACKAGE_RESOURCE}, needles=(package_id,)),
                mcp_probe(
                    "agnes_server",
                    "library_list",
                    {"query": f"{remote_config.prefix}{GRANTED_COLLECTION}"},
                    needles=(package_id,),
                ),
                mcp_probe("agnes_server", "library_show", item, needles=(package_id,)),
                mcp_probe("agnes_server", "library_add", item, pick=("row",)),
                mcp_probe("agnes_server", "stack_subscribe", subscription),
            ],
            cwd=ws,
        )
        browsed, listed, shown, added, subscribed = probe_results(browse_run, 5)
        after_add = _materialized(analyst_a, package_id)
        remove_run = driver.turn(
            [
                mcp_probe("agnes_server", "library_remove", item, pick=("row",)),
                mcp_probe("agnes_server", "stack_unsubscribe", subscription),
            ],
            cwd=ws,
        )
        removed, unsubscribed = probe_results(remove_run, 2)
        after_remove = _materialized(analyst_a, package_id)
    finally:
        analyst_a.delete(f"/api/stack/subscription/{PACKAGE_RESOURCE}/{package_id}")
    evidence(package=package_id, after_add=after_add, after_remove=after_remove)
    assert not browsed.error and browsed.has(package_id), f"stack_browse must list the granted package: {browsed.head}"
    assert not listed.error and listed.has(package_id), f"library_list must list the granted package: {listed.head}"
    assert not shown.error and shown.has(package_id), f"library_show must show the package: {shown.message}"
    assert not added.error, f"library_add must answer for a granted package: {added.message}"
    assert not subscribed.error, f"stack_subscribe must keep the package locally: {subscribed.message}"
    assert after_add is True, "after stack_subscribe the package must be kept locally"
    assert not removed.error or "admin_only" in removed.message, (
        f"library_remove must remove the package, or refuse it as admin-granted: {removed.message}"
    )
    assert not unsubscribed.error, f"stack_unsubscribe must drop the local copy: {unsubscribed.message}"
    assert after_remove is False, "after stack_unsubscribe the package must no longer be kept locally"
