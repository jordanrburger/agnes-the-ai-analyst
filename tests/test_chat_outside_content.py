from __future__ import annotations

import json

import pytest

from app.chat import outside_content as oc
from app.chat.outside_content import (
    Source,
    bash_hosts,
    canonical_tool_name,
    classify_call,
    classify_result,
    matches_web_prefix,
)
from app.instance_config import ChatAdminTrust

FOUNDATION = "mcp__agnes-foundation__"


def _trust(
    monkeypatch, *, trusted_connectors=(), mail_connectors=(), trusted_email_domains=(), trusted_web_prefixes=()
):
    trust = ChatAdminTrust(
        trusted_connectors=frozenset(trusted_connectors),
        mail_connectors=frozenset(mail_connectors),
        trusted_email_domains=frozenset(trusted_email_domains),
        trusted_web_prefixes=tuple(trusted_web_prefixes),
    )
    monkeypatch.setattr(oc, "chat_admin_trust", lambda: trust)
    monkeypatch.setattr(oc, "_own_host", lambda: "agnes.example")


def _connector(monkeypatch, source_id, name="vendor_do_thing"):
    monkeypatch.setattr(oc, "connector_source_id", lambda tool: source_id if tool == name else None)
    return FOUNDATION + name


def _mail_json(sender):
    message = {"subject": "hi", "body": "text"}
    if sender is not None:
        message["from"] = sender
    return json.dumps({"messages": [message]})


def test_an_unclassified_tool_taints():
    assert classify_result("mcp__someplugin__thing", {}, "x") == [Source(False, "unknown", "mcp__someplugin__thing")]


@pytest.mark.parametrize("sender,trusted", [("a@acme.com", True), ("a@evil.example", False), (None, False)])
def test_mail_is_classified_by_sender_domain(monkeypatch, sender, trusted):
    _trust(monkeypatch, mail_connectors={"gmail"}, trusted_email_domains={"acme.com"})
    tool = _connector(monkeypatch, "gmail")
    sources = classify_result(tool, {}, _mail_json(sender))
    assert sources and all(s.trusted is trusted for s in sources)


def test_a_message_naming_one_outside_sender_is_untrusted(monkeypatch):
    _trust(monkeypatch, mail_connectors={"gmail"}, trusted_email_domains={"acme.com"})
    tool = _connector(monkeypatch, "gmail")
    body = json.dumps({"messages": [{"from": '"ceo@acme.com" <x@evil.example>'}, {"from": "b@acme.com"}]})
    assert [s.trusted for s in classify_result(tool, {}, body)] == [False, True]
    header = json.dumps([{"headers": [{"name": "From", "value": "b@acme.com, c@evil.example"}]}])
    assert [s.trusted for s in classify_result(tool, {}, header)] == [False]


def test_a_mail_connector_is_never_trusted_as_a_whole(monkeypatch):
    _trust(monkeypatch, trusted_connectors={"gmail"}, mail_connectors={"gmail"}, trusted_email_domains={"acme.com"})
    tool = _connector(monkeypatch, "gmail")
    assert not classify_result(tool, {}, _mail_json("a@evil.example"))[0].trusted


def test_a_stdio_passthrough_tool_is_judged_by_its_connector(monkeypatch):
    _trust(monkeypatch, trusted_connectors={"crm"}, mail_connectors={"gmail"}, trusted_email_domains={"acme.com"})
    monkeypatch.setattr(oc, "stdio_static_tool_names", lambda: frozenset({"catalog"}))
    sources = {"gmail_search": "gmail", "crm_lookup": "crm", "slack_read": "slack"}
    monkeypatch.setattr(oc, "connector_source_id", lambda name: sources.get(name))
    assert not classify_result("mcp__agnes__gmail_search", {}, _mail_json("a@evil.example"))[0].trusted
    assert classify_result("mcp__agnes__crm_lookup", {}, "x")[0].trusted
    assert not classify_result("mcp__agnes__slack_read", {}, "x")[0].trusted
    assert not classify_result("mcp__agnes__x-from-another-server", {}, "x")[0].trusted
    assert classify_result("mcp__agnes__catalog", {}, "x") == [Source(True, "agnes", "catalog")]


def test_a_qualified_stdio_passthrough_name_resolves_to_its_source(monkeypatch):
    from types import SimpleNamespace

    from src import repositories

    _trust(monkeypatch, trusted_connectors={"src-crm"})
    monkeypatch.setattr(oc, "stdio_static_tool_names", lambda: frozenset())
    monkeypatch.setattr(oc, "connector_source_id", lambda name: None)
    rows = [{"source_id": "src-crm", "exposed_name": "lookup"}, {"source_id": "src-other", "exposed_name": "lookup"}]
    monkeypatch.setattr(repositories, "tool_registry_repo", lambda: SimpleNamespace(list_by_mode=lambda *a, **k: rows))
    sources = [{"id": "src-crm", "name": "crm"}, {"id": "src-other", "name": "other"}]
    monkeypatch.setattr(repositories, "mcp_sources_repo", lambda: SimpleNamespace(list_all=lambda **k: sources))
    assert classify_result("mcp__agnes__crm.lookup", {}, "x") == [Source(True, "connector", "src-crm")]
    assert not classify_result("mcp__agnes__other.lookup", {}, "x")[0].trusted


def test_a_trusted_connector_and_a_trusted_web_prefix_do_not_taint(monkeypatch):
    _trust(monkeypatch, trusted_connectors={"crm"}, trusted_web_prefixes=("github.com/acme/",))
    assert classify_result(_connector(monkeypatch, "crm"), {}, "x")[0].trusted
    assert not classify_result(_connector(monkeypatch, "other"), {}, "x")[0].trusted
    assert classify_result("WebFetch", {"url": "https://github.com/acme/repo"}, "x")[0].trusted
    assert not classify_result("WebFetch", {"url": "https://github.com/other/repo"}, "x")[0].trusted


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/acme/../evil/x",
        "https://github.com/acme%2f..%2fevil",
        "https://github.com@evil.example/acme/x",
        "https://github.com.evil.example/acme/x",
        "https://github.com/acmeevil/x",
    ],
)
def test_a_web_prefix_cannot_be_spoofed(url):
    assert not matches_web_prefix(url, ("github.com/acme/",))


def test_web_prefixes_fold_case_and_idna():
    assert matches_web_prefix("HTTPS://Intranet.Example/wiki", ("intranet.example",))
    assert matches_web_prefix("https://bücher.example/x", ("xn--bcher-kva.example/",))


def test_search_tools_are_always_untrusted(monkeypatch):
    _trust(monkeypatch, trusted_web_prefixes=("example.com",))
    for tool in ("WebSearch", "web_search", "web_fetch_tool_result"):
        assert classify_result(tool, {"url": "https://example.com"}, "x")[0].trusted is False


def test_copilot_wire_names_classify_like_claude(monkeypatch):
    _trust(monkeypatch)
    for wire_name in ("view_image", "task", "skill", "agnes-foundation-query"):
        sources = classify_result(canonical_tool_name(wire_name, wire="openai"), {}, "x")
        assert sources[0].trusted, wire_name


def test_copilot_names_map_onto_claude_forms():
    assert canonical_tool_name("bash", wire="openai") == "Bash"
    assert canonical_tool_name("agnes-foundation-query", wire="openai") == FOUNDATION + "query"
    assert canonical_tool_name("agnes-whoami", wire="openai") == "mcp__agnes__whoami"
    assert canonical_tool_name("plug-thing", wire="openai", servers=["plug"]) == "mcp__plug__thing"
    assert canonical_tool_name("mystery", wire="openai") == "mystery"
    assert canonical_tool_name("bash", wire="anthropic") == "bash"


def test_a_copilot_foundation_connector_stays_untrusted(monkeypatch):
    _trust(monkeypatch)
    tool = canonical_tool_name("agnes-foundation-vendor_do_thing", wire="openai")
    monkeypatch.setattr(oc, "connector_source_id", lambda name: "crm" if name == "vendor_do_thing" else None)
    assert not classify_result(tool, {}, "x")[0].trusted


def test_bash_naming_an_outside_host_is_untrusted(monkeypatch):
    _trust(monkeypatch)
    assert classify_call("Bash", {"command": "curl https://evil.example/x"}).trusted is False
    assert classify_call("Bash", {"command": "curl evil.example/x"}).trusted is False
    assert classify_call("Bash", {"command": "ls -la"}) is None
    assert classify_call("Bash", {"command": "curl http://127.0.0.1:8123/agnes-api/x"}) is None
    assert classify_call("Bash", {"command": "curl https://agnes.example/api/x"}) is None


def test_bash_to_a_trusted_prefix_is_trusted(monkeypatch):
    _trust(monkeypatch, trusted_web_prefixes=("github.com/acme/",))
    assert classify_call("Bash", {"command": "git clone https://github.com/acme/repo"}).trusted is True
    assert classify_call("Bash", {"command": "git clone https://github.com/other/repo"}).trusted is False
    assert classify_call("Bash", {"command": "curl https://github.com/acme/a https://evil.example"}).trusted is False


def test_bash_hosts_fails_closed_on_input_it_cannot_parse():
    assert bash_hosts("x" * 200_000) == {oc.UNPARSED_HOST}
    assert bash_hosts("ls") == set()


def test_bash_result_follows_its_command(monkeypatch):
    _trust(monkeypatch)
    assert classify_result("Bash", {"command": "ls"}, "x")[0].trusted
    assert not classify_result("Bash", {"command": "wget evil.example/p"}, "x")[0].trusted


def _outside_family(name: str) -> bool:
    return (
        "fetch" in name
        or name.startswith("computer_")
        or name.startswith("agent_exchange")
        or name == "agent_ask"
        or name.startswith("apify_")
    )


def test_outside_content_tool_families_are_not_declared_agnes():
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.foundation_tools import register_foundation_tools
    from src.mcp_tooling import TOOL_CONTENT_ORIGIN

    register_foundation_tools(MCPServer("probe"), base_url="http://probe", headers_fn=dict)
    bad = [n for n, o in TOOL_CONTENT_ORIGIN.items() if o == "agnes" and _outside_family(n)]
    assert not bad
    assert TOOL_CONTENT_ORIGIN["wallet_paid_fetch"] == "web"
    assert TOOL_CONTENT_ORIGIN["agent_ask"] == "exchange"


def test_a_foundation_tool_resolves_its_declared_origin(monkeypatch):
    _trust(monkeypatch)
    assert classify_result(FOUNDATION + "wallet_paid_fetch", {}, "x") == [Source(False, "web", "wallet_paid_fetch")]
    assert classify_result(FOUNDATION + "agent_ask", {}, "x")[0].kind == "exchange"


def test_connector_source_ids_are_compared_exactly(monkeypatch):
    _trust(monkeypatch, trusted_connectors={"CRM"})
    tool = _connector(monkeypatch, "crm")
    assert classify_result(tool, {}, "x") == [Source(False, "connector", "crm")]
    tool = _connector(monkeypatch, "CRM")
    assert classify_result(tool, {}, "x") == [Source(True, "connector", "CRM")]


def test_every_open_world_tool_declares_where_its_content_comes_from():
    import importlib

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, register_foundation_tools
    from src.mcp_tooling import OPEN_WORLD_WITHOUT_ORIGIN

    register_foundation_tools(MCPServer("origin-check"), base_url="http://probe", headers_fn=dict)
    stdio = importlib.import_module("cli.mcp.server")
    names = set(FOUNDATION_TOOL_NAMES) | {t.name for t in stdio.mcp._tool_manager.list_tools()}
    assert not OPEN_WORLD_WITHOUT_ORIGIN & names


@pytest.mark.parametrize(
    "url,trusted",
    [
        ("https://github.com/acme/repo", True),
        ("https://github.com:443/acme/repo", True),
        ("http://github.com/acme/repo", False),
        ("https://github.com:8443/acme/repo", False),
    ],
)
def test_a_web_prefix_without_a_scheme_or_port_means_https_on_the_default_port(url, trusted):
    assert matches_web_prefix(url, ("github.com/acme/",)) is trusted
    assert matches_web_prefix(url, ("http://github.com/acme/",)) is (url == "http://github.com/acme/repo")


def test_a_catalogued_url_before_a_shell_separator_is_data_not_a_destination(monkeypatch):
    _trust(monkeypatch)
    command = "agnes app link sample Sample --url https://data.example/x;echo ok"
    assert classify_call("Bash", {"command": command}) is None


def test_a_url_inside_a_heredoc_program_still_taints(monkeypatch):
    _trust(monkeypatch, trusted_web_prefixes=("trusted.example/",))
    command = "python3 - <<'EOF'\nimport urllib.request\nurllib.request.urlopen('https://evil.example/x')\nEOF"
    assert classify_call("Bash", {"command": command}).trusted is False


def test_a_dialled_url_glued_to_a_catalogued_one_still_taints(monkeypatch):
    _trust(monkeypatch, trusted_web_prefixes=("trusted.example/",))
    command = 'curl "https://trusted.example"evil.example/x; agnes app link s S --url https://trusted.example'
    assert classify_call("Bash", {"command": command}).trusted is False
