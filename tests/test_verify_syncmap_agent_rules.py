from __future__ import annotations

import textwrap

import pytest

from scripts.verify_syncmap import (
    BLOCKING,
    WARN,
    Finding,
    check_async_blocking_on_added_lines,
    check_async_route_blocking_repo,
    check_cloud_provider_dependencies,
    check_code_comments,
    check_like_escape,
    check_markitdown_imports,
    check_new_env_reads,
    check_pinned_copy,
    check_raw_page_headings,
    check_stale_model_ids,
    env_names_read,
    latest_models,
)


def _py(path: str, source: str, added: list[int] | None = None):
    source = textwrap.dedent(source)
    lines = source.splitlines()
    numbers = added if added is not None else list(range(1, len(lines) + 1))
    return {path: [(n, lines[n - 1]) for n in numbers]}, {path: source}


def _lines(path: str, *texts: str):
    return {path: [(n, text) for n, text in enumerate(texts, start=1)]}


def _never_existed(_: str) -> bool:
    return False


def test_python_comment_line_is_reported_with_its_line():
    added, sources = _py("app/api/foo.py", "x = 1\n# explain x\ny = 2\n")
    findings = check_code_comments(added, sources)
    assert len(findings) == 1
    assert findings[0].severity == WARN
    assert findings[0].file == "app/api/foo.py"
    assert findings[0].line == 2


def test_python_trailing_comment_is_reported():
    added, sources = _py("src/foo.py", "x = compute()  # why this\n")
    assert [f.line for f in check_code_comments(added, sources)] == [1]


def test_python_hash_inside_a_string_is_not_a_comment():
    added, sources = _py("src/foo.py", 'url = "https://example.com/#anchor"\nsql = "SELECT 1 -- no"\n')
    assert check_code_comments(added, sources) == []


@pytest.mark.parametrize(
    "line",
    [
        "import foo  # noqa: F401",
        "x = y  # type: ignore[attr-defined]",
        "def f():  # pragma: no cover",
        "run(cmd)  # nosec B603",
        "#!/usr/bin/env python3",
        "# fmt: off",
    ],
)
def test_python_tool_directives_are_not_comments(line: str):
    added, sources = _py("src/foo.py", line + "\n")
    assert check_code_comments(added, sources) == []


def test_python_comment_on_an_untouched_line_is_ignored():
    added, sources = _py("src/foo.py", "# old comment\nx = 1\n", added=[2])
    assert check_code_comments(added, sources) == []


def test_python_docstring_is_left_to_review():
    added, sources = _py("src/foo.py", 'def f():\n    """Runtime text."""\n    return 1\n')
    assert check_code_comments(added, sources) == []


def test_unparseable_python_falls_back_to_whole_line_comments():
    added, sources = _py("src/foo.py", 'x = "unterminated\n# a comment\n')
    assert [f.line for f in check_code_comments(added, sources)] == [2]


def test_one_finding_per_file_counts_every_comment_line():
    added, sources = _py("tests/test_foo.py", "# a\nx = 1\n# b\ny = 2  # c\n")
    findings = check_code_comments(added, sources)
    assert len(findings) == 1
    assert findings[0].line == 1
    assert "3 added comment lines" in findings[0].message
    assert "1, 3, 4" in findings[0].message


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("web/src/routes/foo.tsx", "  // explain the effect"),
        ("web/src/routes/foo.tsx", "  {/* explain the markup */}"),
        ("app/web/static/js/foo.js", "/* block */"),
        ("app/web/static/css/foo.css", "/* spacing */"),
        ("scripts/ops/foo.sh", "  # restart first"),
        (".github/workflows/ci.yml", "      # why this step"),
        ("migrations/versions/0200_x.sql", "-- backfill"),
        ("infra/modules/customer-instance/main.tf", "# why"),
        ("app/web/templates/foo.html", "  {# jinja note #}"),
        ("app/web/templates/foo.html", "  <!-- html note -->"),
        ("Dockerfile", "# pin the base"),
    ],
)
def test_other_languages_report_whole_line_comments(path: str, text: str):
    assert len(check_code_comments(_lines(path, text), {})) == 1


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("web/src/routes/foo.tsx", 'const url = "https://example.com";'),
        ("web/src/routes/foo.tsx", "  // eslint-disable-next-line react-hooks/exhaustive-deps"),
        ("web/src/routes/foo.tsx", "  // @ts-expect-error upstream typing"),
        ("scripts/ops/foo.sh", "#!/usr/bin/env bash"),
        ("scripts/ops/foo.sh", "# shellcheck disable=SC2086"),
        ("Dockerfile", "# syntax=docker/dockerfile:1"),
        (".github/workflows/ci.yml", "      run: echo '#1'"),
        ("docs/foo.md", "# A heading"),
        ("CLAUDE.md", "# A heading"),
        ("config/.env.template", "# Operator guidance"),
        ("app/web/static/vendor/lib.js", "// vendored"),
        ("app/web/static/js/lib.min.js", "/* minified */"),
        ("web/src/api/schema.d.ts", "  /** generated */"),
    ],
)
def test_directives_prose_vendored_and_generated_files_are_not_flagged(path: str, text: str):
    assert check_code_comments(_lines(path, text), {}) == []


def test_cloud_sdk_import_in_application_code_is_reported():
    findings = check_cloud_provider_dependencies(_lines("app/api/foo.py", "from google.cloud import secretmanager"))
    assert len(findings) == 1
    assert findings[0].severity == WARN
    assert "google.cloud" in findings[0].message


@pytest.mark.parametrize(
    "text",
    [
        "import boto3",
        "from botocore.config import Config",
        "from azure.storage.blob import BlobServiceClient",
        "import googleapiclient.discovery",
        "    from google.auth import default",
        'METADATA = "http://metadata.google.internal/computeMetadata/v1/"',
        'url = "http://169.254.169.254/latest/meta-data/"',
    ],
)
def test_each_cloud_provider_signal_is_reported(text: str):
    assert len(check_cloud_provider_dependencies(_lines("src/foo.py", text))) == 1


@pytest.mark.parametrize(
    "path",
    [
        "connectors/bigquery/extractor.py",
        "tests/test_foo.py",
        "infra/scripts/foo.py",
        "scripts/ops/foo.py",
        "src/object_store.py",
    ],
)
def test_connectors_tests_infra_and_the_object_store_seam_are_exempt(path: str):
    assert check_cloud_provider_dependencies(_lines(path, "from google.cloud import storage", "import boto3")) == []


def test_new_cloud_sdk_dependency_in_pyproject_is_reported():
    findings = check_cloud_provider_dependencies(_lines("pyproject.toml", '    "google-cloud-storage>=2.0",'))
    assert len(findings) == 1
    assert findings[0].file == "pyproject.toml"


def test_unrelated_dependency_in_pyproject_is_not_reported():
    assert check_cloud_provider_dependencies(_lines("pyproject.toml", '    "httpx>=0.27",')) == []


def test_new_environment_read_in_server_code_is_reported():
    findings = check_new_env_reads(
        _lines("app/api/foo.py", '    timeout = int(os.environ.get("AGNES_FOO_TIMEOUT", "5"))'), _never_existed
    )
    assert len(findings) == 1
    assert findings[0].severity == WARN
    assert "AGNES_FOO_TIMEOUT" in findings[0].message


@pytest.mark.parametrize(
    "text",
    [
        'os.getenv("AGNES_FOO")',
        'os.environ["AGNES_FOO"]',
        "os.environ.get('AGNES_FOO') or get_value('foo', 'bar')",
        'os.environ.setdefault("AGNES_FOO", "1")',
    ],
)
def test_every_environment_read_shape_is_reported(text: str):
    assert len(check_new_env_reads(_lines("src/foo.py", text), _never_existed)) == 1


def test_environment_read_with_a_computed_name_is_reported():
    findings = check_new_env_reads(_lines("services/foo.py", "value = os.environ.get(name)"), _never_existed)
    assert len(findings) == 1
    assert "computed" in findings[0].message


def test_existing_environment_value_keeps_its_source():
    findings = check_new_env_reads(_lines("app/api/foo.py", 'os.environ.get("AGNES_OLD")'), lambda n: n == "AGNES_OLD")
    assert findings == []


@pytest.mark.parametrize("name", ["DATABASE_URL", "AGNES_VAULT_KEY", "DATA_DIR", "AGNES_REDIS_URL"])
def test_tier_zero_values_are_exempt(name: str):
    assert check_new_env_reads(_lines("app/main.py", f'os.environ.get("{name}")'), _never_existed) == []


def test_environment_assignment_is_not_a_read():
    assert check_new_env_reads(_lines("src/foo.py", 'os.environ["AGNES_FOO"] = value'), _never_existed) == []


@pytest.mark.parametrize("path", ["cli/commands/foo.py", "tests/test_foo.py", "scripts/foo.py"])
def test_cli_tests_and_scripts_may_read_the_environment(path: str):
    assert check_new_env_reads(_lines(path, 'os.environ.get("AGNES_FOO")'), _never_existed) == []


def test_new_env_template_entry_is_reported():
    findings = check_new_env_reads(_lines("config/.env.template", "AGNES_FOO_TOKEN=", "# AGNES_BAR="), _never_existed)
    assert [f.line for f in findings] == [1, 2]


def test_existing_env_template_entry_moved_within_the_file_is_not_reported():
    assert check_new_env_reads(_lines("config/.env.template", "JIRA_TOKEN="), lambda n: n == "JIRA_TOKEN") == []


def test_warning_renders_as_a_github_annotation():
    finding = Finding(
        file="app/a.py", line=3, severity=WARN, rule="Rule, with: punctuation", message="line one\nline two", mirror="m"
    )
    assert finding.annotation() == (
        "::warning file=app/a.py,line=3,title=Rule%2C with%3A punctuation::line one%0Aline two%0Amirror: m"
    )


def test_blocking_finding_renders_as_an_error_annotation():
    finding = Finding(file="a.py", line=1, severity=BLOCKING, rule="r", message="100% wrong", mirror="m")
    assert finding.annotation() == "::error file=a.py,line=1,title=r::100%25 wrong%0Amirror: m"


def test_multiline_environment_read_reports_the_added_argument_line():
    added, sources = _py("app/api/foo.py", 'x = os.getenv(\n    "AGNES_NEW_SETTING",\n)\n', added=[2])
    findings = check_new_env_reads(added, _never_existed, sources=sources)
    assert [(f.line, "AGNES_NEW_SETTING" in f.message) for f in findings] == [(2, True)]


def test_multiline_read_of_a_tier_zero_value_is_not_reported_as_computed():
    added, sources = _py("app/main.py", 'url = os.environ.get(\n    "DATABASE_URL",\n    "",\n)\n')
    assert check_new_env_reads(added, _never_existed, sources=sources) == []


@pytest.mark.parametrize(
    "source",
    [
        '# Avoid os.getenv("AGNES_NEW_SETTING"); use get_value instead\nx = 1\n',
        "HELP = \"set os.environ['AGNES_NEW_SETTING'] before start\"\n",
    ],
)
def test_environment_reads_in_comments_and_strings_are_not_reads(source: str):
    added, sources = _py("src/foo.py", source)
    assert check_new_env_reads(added, _never_existed, sources=sources) == []


def test_names_read_counts_actual_reads_not_mentions():
    source = '# AGNES_LATER will be introduced\nLABEL = "AGNES_LATER"\nx = os.getenv("AGNES_REAL")\n'
    assert env_names_read("src/foo.py", source) == {"AGNES_REAL"}


def test_names_read_in_the_env_template_are_its_entries():
    assert env_names_read("config/.env.template", "JIRA_TOKEN=\n# SLACK_TOKEN=\nsee AGNES_X docs\n") == {
        "JIRA_TOKEN",
        "SLACK_TOKEN",
    }


@pytest.mark.parametrize(
    ("source", "signal"),
    [
        ("import os, boto3\n", "boto3"),
        ("from google import cloud\n", "google.cloud"),
        ("from azure.storage import blob\n", "azure.storage"),
        ('URL = f"http://metadata.google.internal/{path}"\n', "metadata.google.internal"),
    ],
)
def test_cloud_imports_are_read_from_the_syntax_tree(source: str, signal: str):
    added, sources = _py("src/foo.py", source)
    findings = check_cloud_provider_dependencies(added, sources=sources)
    assert len(findings) == 1
    assert signal in findings[0].message


def test_cloud_names_in_comments_are_not_dependencies():
    added, sources = _py("src/foo.py", "# boto3 is not used here; see metadata.google.internal notes\nx = 1\n")
    assert check_cloud_provider_dependencies(added, sources=sources) == []


def test_new_multiline_cloud_import_reports_its_module_line():
    added, sources = _py("src/foo.py", "from google.cloud import (\n    storage,\n)\n")
    assert [f.line for f in check_cloud_provider_dependencies(added, sources=sources)] == [1]


def test_new_name_from_an_existing_cloud_import_is_not_a_new_dependency():
    added, sources = _py("src/foo.py", "from google.cloud import (\n    storage,\n    pubsub,\n)\n", added=[3])
    assert check_cloud_provider_dependencies(added, sources=sources) == []


def test_new_alias_beside_an_existing_cloud_import_is_not_reported():
    source = "import boto3, \\\n    json\n"
    added = {"src/foo.py": [(2, "    json")]}
    assert check_cloud_provider_dependencies(added, sources={"src/foo.py": source}) == []


def test_changing_only_the_fallback_of_an_existing_read_is_not_reported():
    added, sources = _py("app/api/foo.py", 'x = os.getenv(\n    "AGNES_OLD",\n    "new-default",\n)\n', added=[3])
    assert check_new_env_reads(added, _never_existed, sources=sources) == []


def test_augmented_assignment_reads_the_environment():
    added, sources = _py("src/foo.py", 'import os\nos.environ["AGNES_NEW"] += ":extra"\n', added=[2])
    findings = check_new_env_reads(added, _never_existed, sources=sources)
    assert [(f.line, "AGNES_NEW" in f.message) for f in findings] == [(2, True)]


def test_plain_environment_assignment_is_still_a_write():
    added, sources = _py("src/foo.py", 'import os\nos.environ["AGNES_NEW"] = "1"\n', added=[2])
    assert check_new_env_reads(added, _never_existed, sources=sources) == []


def test_local_getenv_and_environ_helpers_are_not_environment_reads():
    source = 'def getenv(name):\n    return SETTINGS[name]\nenviron = {}\nx = getenv("AGNES_NEW")\ny = environ.get("AGNES_NEW")\n'
    added, sources = _py("app/helpers.py", source, added=[4, 5])
    assert check_new_env_reads(added, _never_existed, sources=sources) == []


def test_names_imported_from_os_are_environment_reads():
    source = 'from os import environ as env, getenv\nx = getenv("AGNES_A")\ny = env.get("AGNES_B")\n'
    added, sources = _py("app/helpers.py", source, added=[2, 3])
    findings = check_new_env_reads(added, _never_existed, sources=sources)
    assert [f.line for f in findings] == [2, 3]


def test_callee_changed_to_an_environment_read_is_reported():
    added, sources = _py("app/api/foo.py", 'x = os.getenv(\n    "AGNES_NEW",\n)\n', added=[1])
    assert [f.line for f in check_new_env_reads(added, _never_existed, sources=sources)] == [1]


def test_environment_name_passed_as_keyword_is_read():
    added, sources = _py("app/api/foo.py", 'x = os.getenv(\n    key="AGNES_NEW",\n)\n', added=[2])
    findings = check_new_env_reads(added, _never_existed, sources=sources)
    assert [(f.line, "AGNES_NEW" in f.message) for f in findings] == [(2, True)]


def test_module_changed_into_a_cloud_parent_is_reported():
    added, sources = _py("src/foo.py", "from google import (\n    cloud,\n)\n", added=[1])
    findings = check_cloud_provider_dependencies(added, sources=sources)
    assert [(f.line, "google.cloud" in f.message) for f in findings] == [(1, True)]


def test_os_alias_imported_inside_one_function_does_not_bind_other_scopes():
    source = "def a():\n    import os as client\n    return client\n\ndef b(client):\n    return client.getenv('AGNES_NEW')\n"
    added, sources = _py("app/helpers.py", source, added=[6])
    assert check_new_env_reads(added, _never_existed, sources=sources) == []


_ASYNC_ROUTE = """\
@router.get("/things")
async def list_things(user: dict = Depends(require_admin)):
    return things_repo().list_all()
"""


def test_new_async_route_calling_a_repo_on_the_loop_is_refused():
    added, sources = _py("app/api/things.py", _ASYNC_ROUTE)
    findings = check_async_route_blocking_repo(added, sources)
    assert [(f.severity, f.line) for f in findings] == [(BLOCKING, 2)]


@pytest.mark.parametrize(
    "source",
    [
        _ASYNC_ROUTE.replace("async def", "def"),
        _ASYNC_ROUTE.replace(
            "return things_repo().list_all()", "return await run_in_threadpool(lambda: things_repo().list_all())"
        ),
        _ASYNC_ROUTE.replace(
            "return things_repo().list_all()",
            "def _read():\n        return things_repo().list_all()\n\n    return await asyncio.to_thread(_read)",
        ),
    ],
)
def test_sync_route_or_threadpool_work_is_not_reported(source: str):
    added, sources = _py("app/api/things.py", source)
    assert check_async_route_blocking_repo(added, sources) == []


@pytest.mark.parametrize(
    "body",
    [
        "return await asyncio.to_thread(things_repo().list_all)",
        "def _read():\n        return things_repo().list_all()\n\n    return _read()",
    ],
)
def test_repo_work_evaluated_on_the_loop_before_or_without_a_thread_hop_is_refused(body: str):
    source = _ASYNC_ROUTE.replace("return things_repo().list_all()", body)
    added, sources = _py("app/api/things.py", source)
    assert [f.severity for f in check_async_route_blocking_repo(added, sources)] == [BLOCKING]


def test_existing_async_route_with_an_edited_body_is_not_reported():
    added, sources = _py("app/api/things.py", _ASYNC_ROUTE, added=[3])
    assert check_async_route_blocking_repo(added, sources) == []


_ASYNC_BODY = """\
import asyncio


def _load(thing_id):
    return _read(thing_id)


def _read(thing_id):
    return things_repo().find(thing_id)


async def handle(thing_id):
    {line}
"""


@pytest.mark.parametrize(
    ("line", "flagged"),
    [
        ("return things_repo().get(thing_id)", True),
        ("return _load(thing_id)", True),
        ("time.sleep(1)", True),
        ("subprocess.run(['ls'])", True),
        ("return await asyncio.to_thread(things_repo().get, thing_id)", True),
        ("return await asyncio.to_thread(lambda: things_repo().get(thing_id))", False),
        ("return await asyncio.to_thread(_load, thing_id)", False),
        ("return await client.get(thing_id)", False),
        ("_lock.acquire()", True),
        ("_lock.acquire(blocking=False)", False),
        ("await asyncio.wait_for(_slots.acquire(), timeout=4)", False),
        ("await asyncio.to_thread(record, _lock.acquire())", True),
        ("await asyncio.gather(_a.acquire(), _b.acquire())", False),
    ],
)
def test_added_blocking_call_in_async_def_warns(line: str, flagged: bool):
    source = _ASYNC_BODY.replace("{line}", line)
    added_line = source.splitlines().index(f"    {line}") + 1
    added, sources = _py("src/things.py", source, added=[added_line])
    findings = check_async_blocking_on_added_lines(added, sources)
    assert [(f.severity, f.line) for f in findings] == ([(WARN, added_line)] if flagged else [])


def test_blocking_call_on_an_unchanged_line_of_an_edited_async_def_is_not_reported():
    source = _ASYNC_BODY.replace("{line}", "row = things_repo().get(thing_id)\n    return row")
    added, sources = _py("src/things.py", source, added=[14])
    assert check_async_blocking_on_added_lines(added, sources) == []


def test_new_async_route_refused_by_the_blocking_guard_is_not_warned_twice():
    added, sources = _py("app/api/things.py", _ASYNC_ROUTE)
    assert check_async_blocking_on_added_lines(added, sources) == []


def test_a_new_route_outside_app_still_warns_and_async_with_does_not():
    source = _ASYNC_ROUTE + (
        "    async with pool.acquire() as session:\n        return session\n"
        "    async with _client() as client:\n        return client\n"
        "\n\ndef _client():\n    return Client(open('ca.pem'))\n"
    )
    added, sources = _py("services/things.py", source)
    assert [f.line for f in check_async_blocking_on_added_lines(added, sources)] == [3, 6]


@pytest.mark.parametrize("added_line", [13, 14])
def test_a_multiline_blocking_call_warns_on_whichever_line_was_added(added_line: int):
    source = _ASYNC_BODY.replace("{line}", "return (path\n        .read_bytes())")
    added, sources = _py("src/things.py", source, added=[added_line])
    assert [f.line for f in check_async_blocking_on_added_lines(added, sources)] == [added_line]


def test_each_blocking_call_of_an_added_chain_warns_on_its_own_line():
    source = _ASYNC_BODY.replace("{line}", "return (cursor\n        .execute(query)\n        .fetchall())")
    added, sources = _py("src/things.py", source, added=[13, 14, 15])
    findings = check_async_blocking_on_added_lines(added, sources)
    assert sorted((f.line, f.message.split("`")[3]) for f in findings) == [(14, ".execute"), (15, ".fetchall")]


@pytest.mark.parametrize(
    "text",
    [
        "import markitdown",
        "from markitdown import MarkItDown",
        "import magika.content_types",
        'mod = importlib.import_module("markitdown")',
        '__import__("magika")',
        'pytest.importorskip("markitdown")',
        'importlib.import_module(name="magika")',
        'pytest.importorskip(modname="markitdown")',
    ],
)
def test_direct_markitdown_import_outside_the_helper_is_refused(text: str):
    added, sources = _py("src/ingest/foo.py", f"import importlib\n\n\ndef f():\n    {text}\n")
    assert [f.severity for f in check_markitdown_imports(added, sources)] == [BLOCKING]


def test_the_import_helper_and_untouched_imports_are_not_reported():
    added, sources = _py("src/ingest/markitdown_import.py", 'importlib.import_module("markitdown")')
    assert check_markitdown_imports(added, sources) == []
    added, sources = _py("src/ingest/foo.py", "import markitdown\nx = 1\n", added=[2])
    assert check_markitdown_imports(added, sources) == []


def test_raw_page_heading_in_a_feature_is_reported_and_shared_patterns_are_not():
    added = _lines(
        "web/src/features/inbox/Pane.tsx",
        '<RecordTitle variant="bar">{title}</RecordTitle>',
        '<h2 className="x">{title}</h2>',
        "const Title = page ? 'h1' : 'h2'",
    )
    findings = check_raw_page_headings(added)
    assert [(f.file, f.line, f.severity) for f in findings] == [("web/src/features/inbox/Pane.tsx", 2, WARN)]
    assert "2, 3" in findings[0].message
    multiline = check_raw_page_headings(
        _lines("web/src/features/x/X.tsx", "<div>", "        <h1", '          className="x"')
    )
    assert [(f.line) for f in multiline] == [2]
    assert check_raw_page_headings(_lines("web/src/features/x/X.tsx", "<h10>", "<header>")) == []
    assert check_raw_page_headings(_lines("web/src/patterns/RecordTitle.tsx", "<h1>{t}</h1>")) == []


_LATEST = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")


@pytest.mark.parametrize(
    ("path", "text", "flagged"),
    [
        ("src/foo.py", 'MODEL = "claude-sonnet-4-6"', True),
        ("app/api/foo.py", 'MODEL = "claude-opus-5"', True),
        ("cli/commands/foo.py", 'help="e.g. claude-3-5-haiku"', True),
        ("src/foo.py", 'MODEL = "claude-haiku-5-5"', False),
        ("src/foo.py", 'MODEL = "claude-haiku-5-5-20260101"', False),
        ("src/llm_pricing.py", 'MODEL = "claude-opus-4-6"', False),
        ("tests/test_foo.py", 'MODEL = "claude-opus-4-6"', False),
    ],
)
def test_stale_claude_model_id_is_blocking_only_in_shipped_code(path, text, flagged):
    findings = check_stale_model_ids(_lines(path, text), _LATEST)
    assert [f.severity for f in findings] == ([BLOCKING] if flagged else [])


def test_latest_models_are_read_from_the_factory_without_importing_it():
    source = 'CURRENT_CLAUDE_MODELS: tuple[str, ...] = (\n    "claude-opus-5-5",\n    "claude-haiku-5-5",\n)\n'
    assert latest_models(source) == ("claude-opus-5-5", "claude-haiku-5-5")


def _like_findings(source: str, added: list[int] | None = None):
    lines = source.splitlines()
    numbers = added if added is not None else list(range(1, len(lines) + 1))
    path = "src/repositories/foo_pg.py"
    return check_like_escape({path: [(n, lines[n - 1]) for n in numbers]}, {path: source})


@pytest.mark.parametrize(
    ("source", "flagged"),
    [
        ("q = \"action LIKE :prefix || '%'\"\n", True),
        ('q = " AND title ilike %(query)s"\n', True),
        ('q = "name ILIKE :like"\n', True),
        ("q = \"name LIKE 'end' || :suffix\"\n", True),
        ('q = "select id from t where name like ?"\n', True),
        ('q = f"text ILIKE :{key}"\n', True),
        ("q = \"title ILIKE :q OR owner ILIKE :q ESCAPE '!'\"\n", True),
        ('q = "title ILIKE :escape"\n', True),
        ("q = \"WHERE name LIKE :q\"  # ESCAPE '!'\n", True),
        ('x = or_(a.ilike(p), b.ilike(q, escape="!"))\n', True),
        ('x = column.ilike("%" + query + "%")\n', True),
        ("x = column.ilike(\n    pattern\n)\n", True),
        ('parts = ["name LIKE :p", "ESCAPE \'!\'"]\n', True),
        ('q = ("name LIKE " ":p")\n', True),
        ('where.append("name ilike ?")\n', True),
        ("q = \"WHERE name LIKE :q -- ESCAPE '!'\"\n", True),
        ("x = column.ilike(other=pattern)\n", True),
        ("q = \"name LIKE :q ESCAPE ''\"\n", True),
        ('x = column.ilike(pattern, escape="")\n', True),
        ('q = "SELECT name LIKE \\"order\\" || :q FROM t"\n', True),
        ('q = "select name like coalesce(null, ?) from t"\n', True),
        ('q = "-- header\\nSELECT * FROM t WHERE name LIKE :q"\n', True),
        ('q = ("SELECT name ILI" "KE :q")\n', True),
        ("q = \"SELECT name LIKE 'fixed%' FROM t JOIN u ON u.id = :id\"\n", False),
        ("x = column.like(pattern, escape=None)\n", True),
        ('x = column.like(pattern, "!")\n', False),
        ('x = column.like(b"fixed%")\n', False),
        ("q = \"SELECT name LIKE 'fixed%', :label FROM t\"\n", False),
        ('q = "-- old: name LIKE :q\\nSELECT 1"\n', False),
        ("q = \"title ILIKE :q ESCAPE '\\\\'\"\n", False),
        ('q = ("path LIKE :pattern "\n     "ESCAPE \'\\\\\'")\n', False),
        ("q = \"WHERE name LIKE 'fixed%' OFFSET :offset\"\n", False),
        ("q = \"source LIKE 'sync:%' AND owner = :owner\"\n", False),
        ("q = \"path LIKE 'what?%'\"\n", False),
        ('q = "path ILIKE  ANY(:likes)"\n', False),
        ('q = "starts_with(action, :prefix)"\n', False),
        ('x = column.like("O\'Reilly%")\n', False),
        ('x = column.ilike(pattern, escape="\\\\")\n', False),
        ('"""Best effort, like :func:`_cap` or :py:func:`run`."""\n', False),
        ('raise ValueError("A range must be text like A1:C10, or look like?")\n', False),
    ],
)
def test_bound_like_pattern_without_escape_warns_in_shipped_code(source, flagged):
    assert [f.severity for f in _like_findings(source)] == ([WARN] if flagged else [])


@pytest.mark.parametrize(
    ("source", "added", "reported"),
    [
        ('sql = (\n    "SELECT id FROM t WHERE path LIKE :pattern "\n    "ESCAPE \'\\\\\'"\n)\n', [2], []),
        ('sql = (\n    "SELECT id FROM t WHERE path LIKE :pattern "\n    "ORDER BY id"\n)\n', [2], [2]),
        ('q = (\n    "WHERE email ILIKE :like"\n    " ORDER BY email"\n)\n', [3], []),
        ('q = (\n    "WHERE name LIKE :p || "\n    "\'%\'"\n)\n', [3], [3]),
        ('q = """\n    SELECT id\n    FROM t\n    WHERE name ILIKE :q\n"""\n', [4], [4]),
        ('q = """-- header\\n\nWHERE name LIKE :q\n"""\n', [2], [2]),
    ],
)
def test_a_like_finding_lands_on_the_added_line_of_its_own_predicate(source, added, reported):
    assert [f.line for f in _like_findings(source, added=added)] == reported


@pytest.mark.parametrize("path", ["tests/test_foo.py", "connectors/jira/tests/test_foo.py"])
def test_tests_are_outside_the_like_check(path):
    assert check_like_escape({path: [(1, 'q = " AND title ILIKE :search"')]}, {}) == []


def test_added_assertion_on_prose_warns_once_per_assertion():
    added, sources = _py(
        "tests/test_foo.py",
        """\
        def test_foo():
            assert result == (
                "Your report was shared with the team."
            )
            assert status == "shared"
        """,
    )
    findings = check_pinned_copy(added, sources)
    assert [(f.file, f.line, f.severity) for f in findings] == [("tests/test_foo.py", 3, WARN)]


@pytest.mark.parametrize(
    ("path", "text", "flagged"),
    [
        ("web/src/a.test.tsx", "expect(screen.getByText('Away until Monday')).toBeVisible()", True),
        ("web/src/a.test.tsx", "screen.getByRole('button', { name: 'Request access now' })", True),
        ("clients/ios/Tests/A.swift", 'XCTAssertEqual(label, "Could not send comment")', True),
        ("web/src/a.test.tsx", "expect(label).toBe('Away until')", False),
        ("web/src/a.test.tsx", "expect(label).toBe('Away until:')", True),
        ("tests/test_foo.py", 'assert sql == "SELECT id FROM t WHERE x"', False),
        ("tests/test_foo.py", 'rows = make("one two three four")', False),
        ("web/src/a.tsx", "expect(label).toBe('Away until next week')", False),
    ],
)
def test_pinned_copy_needs_prose_in_an_assertion_of_a_test_file(path: str, text: str, flagged: bool):
    assert bool(check_pinned_copy(_lines(path, text), {})) is flagged
