"""agnes library — the façade over the same server model (spec §5.1)."""

import json

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

_SAMPLE_BODY = {
    "generated_for": {"account_id": "u1", "instance_id": "i1", "credential": "stack_pat"},
    "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0, "browse_path": "/semantic-layer"},
    "counts": {"knowledge": 1, "capabilities": 0, "in_stack": 1},
    "tabs": [
        {
            "key": "knowledge",
            "label": "Knowledge",
            "sections": [
                {
                    "key": "data_package",
                    "label": "Data packages",
                    "lede": "",
                    "total": 1,
                    "rows": [
                        {
                            "key": "data_package:crm",
                            "kind": "data_package",
                            "id": "crm",
                            "name": "CRM",
                            "description": "",
                            "backing": {"service": "stack", "type": "data_package"},
                            "owner": {"kind": "workspace", "label": "Your workspace", "name": None, "is_me": False},
                            "sharing": {"kind": "everyone", "label": "Everyone"},
                            "access": {
                                "member": True,
                                "requirement": "required",
                                "label": "Your agents use this",
                                "actions": {
                                    "add": {"available": False, "reason": "already_member", "label": None},
                                    "remove": {
                                        "available": False,
                                        "reason": "required_by_admin",
                                        "label": "Required by your admin",
                                    },
                                },
                            },
                            "detail_path": "/library/crm",
                        }
                    ],
                }
            ],
        }
    ],
    "next_cursor": None,
    "load_errors": [],
}


def test_list_passes_every_filter_through(monkeypatch):
    seen = {}

    def _fake(path, **params):
        seen.update({"path": path, **params})
        return {
            "tabs": [],
            "counts": {},
            "definitions": {},
            "next_cursor": None,
            "load_errors": [],
            "generated_for": {"account_id": "", "instance_id": "", "credential": "session"},
        }

    monkeypatch.setattr("cli.commands.library.api_get_json", _fake)
    runner.invoke(
        app,
        [
            "library",
            "list",
            "--tab",
            "capabilities",
            "--section",
            "plugin",
            "--query",
            "sales",
            "--filter",
            "not_added",
            "--sort",
            "name_asc",
            "--in-stack",
            "--limit",
            "5",
            "--json",
        ],
    )
    assert seen["path"] == "/api/library"
    assert seen["tab"] == "capabilities" and seen["section"] == "plugin"
    assert seen["query"] == "sales" and seen["filter"] == ["not_added"]
    assert seen["sort"] == "name_asc" and seen["in_stack"] is True and seen["limit"] == 5


def test_limit_omitted_by_default_is_never_sent(monkeypatch):
    """task-2-review Finding 2: the CLI must not mirror the server's own
    default page size as a client-side literal — raising
    `LIBRARY_DEFAULT_PAGE_SIZE` server-side must reach every caller that
    omits `--limit`, which only happens if the CLI never sends one."""
    seen = {}

    def _fake(path, **params):
        seen.update(params)
        return {
            "tabs": [],
            "counts": {},
            "definitions": {},
            "next_cursor": None,
            "load_errors": [],
            "generated_for": {"account_id": "", "instance_id": "", "credential": "session"},
        }

    monkeypatch.setattr("cli.commands.library.api_get_json", _fake)
    runner.invoke(app, ["library", "list", "--json"])
    assert "limit" not in seen


def test_human_output_names_the_sections_and_counts(monkeypatch):
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **params: _SAMPLE_BODY)
    result = runner.invoke(app, ["library", "list"])
    assert result.exit_code == 0
    assert "Data packages" in result.stdout
    assert "CRM" in result.stdout
    assert "Your agents use this" in result.stdout
    # Owner and Sharing (task-2-review Finding 10): both computed server-side
    # and present in --json; the default human view used to drop them.
    assert "Your workspace" in result.stdout
    assert "Everyone" in result.stdout


def test_typed_error_under_json_is_error_message_shape(monkeypatch):
    """The real wire shape: FastAPI's HTTPException(detail={...}) always
    lands as {"detail": {...}} on the response body — `V2ClientError.body`
    is that raw parsed JSON (see `cli/v2_client.py::_parse_error_body`).
    task-3-review I-1: a test that fabricates a top-level {"error",
    "message"} body (never sent by the server) proves nothing about the
    CLI's actual unwrap behavior."""
    from cli.v2_client import V2ClientError

    def _boom(path, **params):
        raise V2ClientError(
            status_code=400, body={"detail": {"error": "invalid_query", "message": "unsupported_tab:bogus"}}
        )

    monkeypatch.setattr("cli.commands.library.api_get_json", _boom)
    result = runner.invoke(app, ["library", "list", "--tab", "bogus", "--json"])
    assert result.exit_code == 1
    body = json.loads(result.stdout)
    assert body == {"error": "invalid_query", "message": "unsupported_tab:bogus"}


def test_typed_error_without_json_prints_human_message_to_stderr(monkeypatch):
    """task-2-review Finding 14: the human (non-`--json`) error branch had
    no coverage at all — it must print plain text (not the `--json`
    `{"error", "message"}` shape) and still exit non-zero. Real wire shape
    per task-3-review I-1 (see the `--json` sibling test above)."""
    from cli.v2_client import V2ClientError

    def _boom(path, **params):
        raise V2ClientError(
            status_code=400, body={"detail": {"error": "invalid_query", "message": "unsupported_tab:bogus"}}
        )

    monkeypatch.setattr("cli.commands.library.api_get_json", _boom)
    result = runner.invoke(app, ["library", "list", "--tab", "bogus"])
    assert result.exit_code == 1
    assert "bogus" in result.output
    # The human branch must print the clean message, not a Python dict repr
    # of the raw body (task-3-review I-1's "prints a Python dict repr, not
    # the one-line hint").
    assert "{'detail'" not in result.output and '{"detail"' not in result.output
    try:
        json.loads(result.stdout)
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError("expected the human error branch to print plain text, not JSON")


def test_the_continuation_command_repeats_every_option_that_shaped_the_page(monkeypatch):
    """Devin #2529 round 3: a cursor is an offset INTO one exact ordered
    result set, so a continuation printed with `--cursor` alone applied
    page two's offset to the unfiltered Library — duplicated, skipped or
    unrelated rows. The printed command must rebuild the same set."""
    body = dict(_SAMPLE_BODY, next_cursor="o:10")
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **params: body)
    result = runner.invoke(
        app,
        [
            "library",
            "list",
            "quarterly sales",
            "--tab",
            "capabilities",
            "--section",
            "plugin",
            "--filter",
            "kind=plugin",
            "--filter",
            "not_added",
            "--sort",
            "name_asc",
            "--in-stack",
            "--limit",
            "10",
        ],
    )
    assert result.exit_code == 0
    line = next(ln for ln in result.output.splitlines() if ln.startswith("More rows:"))
    for fragment in (
        "'quarterly sales'",
        "--tab capabilities",
        "--section plugin",
        "--filter kind=plugin",
        "--filter not_added",
        "--sort name_asc",
        "--in-stack",
        "--limit 10",
        "--cursor o:10",
    ):
        assert fragment in line, f"{fragment!r} missing from the continuation: {line}"


def test_a_filtered_continuation_fetches_the_next_page_of_the_same_set(monkeypatch):
    """Running the printed command must hit the server with the SAME
    filters plus the cursor — the property the finding is about, checked
    end to end rather than only on the printed text."""
    import shlex

    seen: list[dict] = []

    def _fake(path, **params):
        seen.append(params)
        return dict(_SAMPLE_BODY, next_cursor="o:10" if len(seen) == 1 else None)

    monkeypatch.setattr("cli.commands.library.api_get_json", _fake)
    first = runner.invoke(app, ["library", "list", "sales", "--filter", "kind=plugin", "--limit", "10"])
    line = next(ln for ln in first.output.splitlines() if ln.startswith("More rows:"))
    argv = shlex.split(line.split("More rows:", 1)[1].strip())
    assert argv[:2] == ["agnes", "library"]
    assert runner.invoke(app, argv[1:]).exit_code == 0
    assert seen[1]["query"] == seen[0]["query"] == "sales"
    assert seen[1]["filter"] == seen[0]["filter"] == ["kind=plugin"]
    assert seen[1]["limit"] == seen[0]["limit"] == 10
    assert seen[1]["cursor"] == "o:10"


def test_remove_unsupported_action_under_json(monkeypatch):
    from cli.v2_client import V2ClientError

    def _raise(path):
        raise V2ClientError(
            status_code=409,
            body={
                "detail": {
                    "error": "unsupported_action",
                    "reason": "required_by_admin",
                    "message": "This row does not offer that action.",
                }
            },
        )

    monkeypatch.setattr("cli.commands.library.api_delete", _raise)
    result = runner.invoke(app, ["library", "remove", "memory_domain", "onboarding", "--json"])
    assert result.exit_code == 1
    body = json.loads(result.stdout)
    # task-4-review I-1: the refusal `reason` is the payload a client acts
    # on (ask an admin vs. stop asking) — it must survive the CLI's JSON
    # envelope, additive over the two required keys.
    assert body == {
        "error": "unsupported_action",
        "message": "This row does not offer that action.",
        "reason": "required_by_admin",
    }


def test_remove_unsupported_action_prints_the_reason_not_the_code(monkeypatch):
    """task-4-review I-1: the human-readable line names WHY the row refused
    the action (`required_by_admin`) rather than the generic top-level code
    (`unsupported_action`), which is the same for every refusal reason."""
    from cli.v2_client import V2ClientError

    def _raise(path):
        raise V2ClientError(
            status_code=409,
            body={
                "detail": {
                    "error": "unsupported_action",
                    "reason": "required_by_admin",
                    "message": "This row does not offer that action.",
                }
            },
        )

    monkeypatch.setattr("cli.commands.library.api_delete", _raise)
    result = runner.invoke(app, ["library", "remove", "memory_domain", "onboarding"])
    assert result.exit_code == 1
    combined = result.stdout + result.stderr
    assert "required_by_admin" in combined
    assert "unsupported_action" not in combined
