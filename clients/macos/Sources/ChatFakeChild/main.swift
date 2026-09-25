import Foundation

// A deliberately dumb child process used only by ChatSessionRunnerTests.
// Each mode exercises one property of the runner's byte pumps or shutdown
// escalation. It writes raw bytes to fd 1 / fd 2 and never buffers.

private func write(_ data: Data, to handle: FileHandle) {
  try? handle.write(contentsOf: data)
}

/// Prints one line of JSON to stdout for the one-shot `--json` command
/// fixtures below.
private func printLine(_ json: String) {
  write(Data((json + "\n").utf8), to: FileHandle.standardOutput)
}

/// Deferred wave, section A, D2: `chat sessions pin|unpin|rename|archive|
/// unarchive --json` return the MINIMAL real shape — `{"id", "pinned"}`
/// (`app/api/chat.py:415`), `{"id", "title"}` (`:473`), `{"id", "archived"}`
/// (`:654`), verified read-only — never a full conversation row.
/// `AgnesCLIOutputParser.parseConversationRow` reads every field optionally
/// via `JSONValue`, so this stays a decode-compatible superset shrunk to
/// what the server actually sends; a caller must not assume `title`/
/// `messageCount`/etc. survive a pin/rename/archive response.
private func minimalConversationRowJSON(
  id: String, title: String? = nil, pinned: Bool? = nil, archived: Bool? = nil
) -> String {
  var fields = ["\"id\": \"\(id)\""]
  if let pinned { fields.append("\"pinned\": \(pinned)") }
  if let title { fields.append("\"title\": \"\(title)\"") }
  if let archived { fields.append("\"archived\": \(archived)") }
  return "{\(fields.joined(separator: ", "))}"
}

private let out = FileHandle.standardOutput
private let err = FileHandle.standardError
private let allArguments = Array(CommandLine.arguments.dropFirst())
private let mode = allArguments.first ?? ""

// MARK: - One-shot `--json` command fixtures (Task 12 fix round 1, C1)
//
// The coordinator's ruling: no test may spawn a real `agnes` binary. These
// cases let `ChatFakeChildOneShotCommandTests` (ChatIntegrationTests.swift)
// drive the REAL `AgnesCLIClient` over the REAL `SystemAgnesCLIProcessRunner`
// — a genuine subprocess, real argument arrays, real stdout capture, real
// JSON decode — against this binary standing in for `agnes` itself. Each
// case recognizes the exact argument array `AgnesCLIProviding`'s command
// builders send (see `Services/AgnesCLIProviding.swift`) and prints one JSON
// body, then exits 0.
//
// Provenance (C2): every shape below that a companion CLI/server file could
// confirm was checked, read-only, against `pd-desktop-web-ia-parity`
// (`cli/commands/{library,chat,auth,search,agent}.py`) — the branch that
// implements this desktop build's CLI dependency (spec 8,
// `CLIRequirements.step1Release` 0.102.0). Each fixture below names its
// source file; a fixture with no confirmed real source says so.
if !allArguments.isEmpty {
  switch allArguments {
  case ["whoami", "--json"]:
    // Verified against `cli/commands/auth.py:428-484` (`_whoami`, registered
    // top-level via `cli/main.py:314`): prints `GET /api/me`'s body plus
    // `"source": "server"`. This body matches
    // `Tests/AgnesDesktopTests/Fixtures/handauthored_whoami.json` field for
    // field.
    printLine(#"""
      {"account_id": "u_1", "name": "Ada Lovelace", "first_name": "Ada", "email": "user@example.com",
       "is_admin": true, "admin_elevated": false, "credential": "stack_pat",
       "features": {"can_chat": true, "can_agent_profiles": true, "can_news": false, "password_auth": false, "data_apps": true},
       "brand": {"name": "Agnes"},
       "instance": {"id": "i_1", "web_url": "https://agnes.example.com"},
       "journey": {"started": true, "completed_steps": 5, "total_steps": 6},
       "source": "server"}
      """#)
    exit(0)

  case ["auth", "status", "--json"]:
    // Verified against `cli/commands/auth.py:606-644` (`_auth_status_payload`
    // / `auth_status`): the exact five-field shape, field names verbatim.
    printLine(#"{"signed_in": true, "credential": "stack_pat", "account_id": "u_1", "instance_id": "i_1", "expires_at": null}"#)
    exit(0)

  case let args where args.first == "library" && args.count >= 2 && args[1] == "list":
    // Verified against `cli/commands/library.py:102-167` (`library_list`):
    // `typer.echo(json_lib.dumps(body))` where `body = api_get_json("/api/library", ...)`
    // — the server body verbatim, matching
    // `Fixtures/handauthored_library_list.json`.
    printLine(#"""
      {
        "generated_for": {"account_id": "u_1", "instance_id": "i_1", "credential": "stack_pat"},
        "definitions": {"semantic_models": 3, "metrics": 78, "glossary_terms": 18, "browse_path": "/semantic-layer?tab=all_metrics"},
        "counts": {"knowledge": 13, "capabilities": 17, "in_stack": 5},
        "tabs": [
          {"key": "knowledge", "label": "Knowledge", "sections": [
            {"key": "data_package", "label": "Data packages", "lede": "Governed data you can query.", "total": 5,
             "rows": [
               {"key": "data_package:crm", "kind": "data_package", "id": "crm",
                "name": "CRM - Customers, Contracts & Sales",
                "owner": {"kind": "workspace", "label": "Your workspace", "is_me": false},
                "sharing": {"kind": "shared_with_me", "label": "Shared with you"},
                "access": {"member": true, "requirement": "required", "label": "Your agents use this",
                  "actions": {"add": {"available": false, "reason": "already_member"},
                              "remove": {"available": false, "reason": "required_by_admin", "label": "Required by your admin"}}}}
             ]}
          ]},
          {"key": "capabilities", "label": "Capabilities", "sections": []}
        ],
        "next_cursor": null
      }
      """#)
    exit(0)

  case let args where args.first == "library" && args.count >= 4 && args[1] == "show":
    // Deferred wave, section A: `cli/commands/library.py:170-201`
    // (`library_show`) prints the NESTED `{"row": ..., "detail": ...,
    // "access": ...}` shape (verified read-only against
    // `pd-desktop-web-ia-parity`'s `app/api/library.py:360-383`, whose
    // `get_library_item` returns exactly this). `LibraryDetail.init(from:)`
    // (`Models/LibraryModels.swift`) now decodes that nested shape — this
    // fixture is the real one, not a decoder-shaped stand-in.
    printLine(#"""
      {"row": {"kind": "data_package", "id": "crm", "name": "CRM - Customers, Contracts & Sales",
        "description": "Accounts, contacts and closed revenue."},
       "detail": {"tables": ["accounts", "contacts", "opportunities"]},
       "access": {"member": true, "requirement": "required", "label": "Your agents use this",
         "actions": {"add": {"available": false, "reason": "already_member"},
                     "remove": {"available": false, "reason": "required_by_admin", "label": "Required by your admin"}}}}
      """#)
    exit(0)

  case let args where args.first == "library" && args.count >= 4 && (args[1] == "add" || args[1] == "remove"):
    // Deferred wave, section A: `cli/commands/library.py:203-238`
    // (`_membership`) prints `{"row": {...}}` (verified read-only). This is
    // the real shape now — `AgnesCLIOutputParser.parseLibraryRow` unwraps
    // `row`.
    let member = args[1] == "add"
    printLine(#"""
      {"row": {"key": "data_package:web", "kind": "data_package", "id": "web", "name": "Web sessions",
        "owner": {"kind": "me", "label": "You", "is_me": true},
        "sharing": {"kind": "private", "label": "Private"},
        "access": {"member": \#(member), "requirement": "available",
          "actions": {"add": {"available": \#(!member), "reason": "not_member"},
                      "remove": {"available": \#(member), "reason": "not_member"}}}}}
      """#)
    exit(0)

  case ["agent", "list", "--json"]:
    // Verified against `cli/commands/agent.py:188-199` (`list_agents`):
    // `rows = resp.json().get("data", [])`, then `json.dumps(rows)` — a BARE
    // array (the CLI already unwraps `data`), matching both
    // `AgnesCLIOutputParser.parseAgents`'s `value.arrayValue` expectation
    // AND (deferred wave, section A) `parseAgentCards`'s
    // `AgentCardEnvelope`, which now decodes a bare array too — the
    // `agentCards()` gap this fixture used to leave open is closed.
    printLine(#"""
      [{"id": "a_1", "slug": "revenue", "name": "Revenue analyst"},
       {"id": "a_3", "slug": "insights", "name": "Insights"}]
      """#)
    exit(0)

  case let args where args.first == "search":
    // Deferred wave, section A: the real `/api/knowledge/search` —
    // `cli/commands/search.py:65-72` (`typer.echo(json_lib.dumps(body))`
    // where `body = api_get_json("/api/knowledge/search", q=query, k=k)`)
    // and `app/api/knowledge_search.py:315` — returns a FLAT
    // `{"query": ..., "results": [...], "retrieval": ...}`. `SearchResponse`
    // (`Models/SearchModels.swift`) now decodes that flat shape directly and
    // groups locally for the popover; this fixture carries a `table` row,
    // a `chunk` row and a `plugin` row, real `results[]` shapes
    // `src/search/unified.py`'s `_table_scores`/`_plugin_scores` and
    // `src/ingest/retrieval.py`'s chunk result dict build.
    //
    // Final review, I6: server Task 10 landed a per-result `open` field
    // (`app/api/knowledge_search.py::_open_route`, verified read-only) —
    // exactly one of `native`/`path`. `table`/`chunk` never get a native
    // destination (`_NATIVE_SEARCH_KINDS` is `plugin`-only today), so their
    // `open` is `{"path": ...}` (`_result_web_path`'s own branches); the
    // `plugin` row's `open` is the one native case,
    // `{"native": {"destination": "library", "key": "plugin:<marketplace_id>/<name>"}}`
    // — the same `"<kind>:<id>"` shape a Library row's own `key` carries.
    printLine(#"""
      {"query": "crm", "retrieval": "hybrid", "results": [
        {"type": "table", "table_id": "crm", "name": "CRM", "description": "Customer accounts.",
         "score": 0.91, "pivot_hint": "structured data — query with SQL via `agnes query`, table id: crm",
         "open": {"path": "/catalog/t/crm"}},
        {"type": "chunk", "file_id": "f9", "filename": "Q3 board deck.pdf", "ordinal": 0,
         "text": "quarterly board deck content", "score": 0.5, "matched_on": "body",
         "open": {"path": "/library"}},
        {"type": "plugin", "id": "mkt_1/crm-helper", "marketplace_id": "mkt_1", "slug": "crm-helper",
         "name": "crm-helper", "display_name": "CRM Helper", "description": "Adds CRM shortcuts.",
         "score": 0.4,
         "open": {"native": {"destination": "library", "key": "plugin:mkt_1/crm-helper"}}}
      ]}
      """#)
    exit(0)

  case ["chat", "suggestions", "--json"]:
    // Verified against `cli/commands/chat.py:162-183` (`chat_suggestions`):
    // server body verbatim, matching `Fixtures/handauthored_chat_suggestions.json`.
    // Final review, M2: `description` is a real field
    // (`app/chat/suggestions.py::build_suggestions`), previously omitted here
    // as "additive" — included now that the desktop decodes it.
    printLine(#"""
      {"items": [
        {"id": "who-has-access:data_package:crm", "label": "Who has access to which data?", "icon": "users",
         "description": "3 people have access to the CRM package.",
         "action": {"kind": "prompt", "text": "Show me who can reach the CRM package."},
         "sources": [{"kind": "data_package", "id": "crm"}]}
      ]}
      """#)
    exit(0)

  case let args where args.first == "chat" && args.count >= 2 && args[1] == "sessions"
    && args.count >= 3 && args[2] == "pin":
    printLine(minimalConversationRowJSON(id: args[3], pinned: true))
    exit(0)

  case let args where args.first == "chat" && args.count >= 2 && args[1] == "sessions"
    && args.count >= 3 && args[2] == "unpin":
    printLine(minimalConversationRowJSON(id: args[3], pinned: false))
    exit(0)

  case let args where args.first == "chat" && args.count >= 2 && args[1] == "sessions"
    && args.count >= 3 && args[2] == "rename":
    // `chat sessions rename --json -- <id> <title>`: the id and title are the
    // two positionals after `--`.
    let positionals = Array(args.drop(while: { $0 != "--" }).dropFirst())
    printLine(
      minimalConversationRowJSON(
        id: positionals.first ?? "", title: positionals.count > 1 ? positionals[1] : nil))
    exit(0)

  case let args where args.first == "chat" && args.count >= 2 && args[1] == "sessions"
    && args.count >= 3 && args[2] == "archive":
    printLine(minimalConversationRowJSON(id: args[3], archived: true))
    exit(0)

  case let args where args.first == "chat" && args.count >= 2 && args[1] == "sessions"
    && args.count >= 3 && args[2] == "unarchive":
    printLine(minimalConversationRowJSON(id: args[3], archived: false))
    exit(0)

  case let args where args.first == "chat" && args.count >= 2 && args[1] == "sessions"
    && args.count >= 3 && args[2] == "delete":
    printLine(#"{"id": "\#(args[3])", "deleted": true, "permanent": false}"#)
    exit(0)

  case let args where args.first == "chat" && args.count >= 2 && args[1] == "sessions"
    && args.count >= 3 && args[2] == "files":
    // Deferred wave, section A, D1: `app/api/chat_session_files.py:345-357`'s
    // `SessionFileEntry`/`SessionFilesResponse` (verified read-only) is
    // `{"files": [{path, name, size_bytes, modified_at}], "truncated",
    // "source", "supported"}` — never `{"items": [...]}`, and no file
    // carries a `group`. `ConversationFile.init(from:)`
    // (`Models/ConversationCommandModels.swift`) now decodes exactly this.
    printLine(#"""
      {"files": [
        {"path": "workspace/orders.csv", "name": "orders.csv", "size_bytes": 20480, "modified_at": "2026-09-14T10:00:00Z"},
        {"path": "workspace/revenue.png", "name": "revenue.png", "size_bytes": 88100, "modified_at": "2026-09-14T10:04:00Z"}
      ], "truncated": false, "source": "host", "supported": true}
      """#)
    exit(0)

  case let args where args.first == "chat" && args.count >= 2 && args[1] == "sessions":
    // The bare list form (`chat sessions [--limit N] --json`, no verb),
    // verified against `cli/commands/chat.py:918-951` (`chat_sessions`):
    // server body verbatim — either a bare array or the paged
    // `{"sessions": [...], "next_cursor": ...}` shape, both of which
    // `AgnesCLIOutputParser.parseChatSessions` accepts.
    printLine(#"""
      [{"id": "s1", "title": "Weekly sync", "agent_id": "a_1", "surface": "web",
        "last_message_at": "2026-09-14T09:00:00Z", "message_count": 4, "pinned": false, "archived": false},
       {"id": "s2", "title": "Onboarding", "agent_id": "a_3", "surface": "cli",
        "last_message_at": "2026-09-13T09:00:00Z", "message_count": 2, "pinned": true, "archived": false}]
      """#)
    exit(0)

  case let args where args.first == "chat" && args.count >= 3 && args[1] == "transcript" && args.last == "--json":
    // Verified against `cli/commands/chat.py:1345-...` (`chat_transcript`
    // with `--json`): server body verbatim, matching
    // `ChatTranscriptEnvelope`'s `{"messages": [...]}`.
    printLine(#"""
      {"messages": [
        {"id": "m1", "role": "user", "content": "Who has access to the CRM package?", "created_at": "2026-09-14T09:00:00Z"},
        {"id": "m2", "role": "assistant", "content": "Three people currently have access.", "created_at": "2026-09-14T09:00:05Z"}
      ]}
      """#)
    exit(0)

  default:
    break
  }
}

switch mode {
case "split-unicode":
  // One record whose multi-byte character straddles two writes, then a second
  // record, then a clean exit.
  let line = Data(#"{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"č"}"#.utf8)
  let cut = line.firstIndex(of: 0xC4)! + 1
  write(line.subdata(in: 0..<cut), to: out)
  Thread.sleep(forTimeInterval: 0.05)
  write(line.subdata(in: cut..<line.count), to: out)
  write(Data("\n".utf8), to: out)

case "big-line":
  // A single record far larger than any pipe buffer.
  let bytes = Int(CommandLine.arguments.dropFirst(2).first ?? "") ?? (4 * 1_024 * 1_024)
  let payload = String(repeating: "x", count: bytes)
  write(Data(#"{"type":"NOTICE","op_id":null,"payload":"#.utf8), to: out)
  write(Data("\"\(payload)\"}\n".utf8), to: out)
  // `hang` keeps the process alive afterwards, so a test can prove the runner
  // shut it down rather than the child leaving on its own.
  if CommandLine.arguments.dropFirst(3).first == "hang" {
    while true { Thread.sleep(forTimeInterval: 0.25) }
  }

case "endless-line":
  // Bytes forever and never a newline: an unterminated line with no end.
  let chunk = Data(String(repeating: "x", count: 4_096).utf8)
  write(Data(#"{"type":"NOTICE","op_id":null,"payload":""#.utf8), to: out)
  while true { write(chunk, to: out) }

case "flood-records":
  // Small, valid, numbered records as fast as the pipe takes them, forever.
  var seq = 0
  let pad = String(repeating: "p", count: 200)
  while true {
    write(Data("{\"type\":\"NOTICE\",\"op_id\":null,\"seq\":\(seq),\"pad\":\"\(pad)\"}\n".utf8), to: out)
    seq += 1
  }

case "partial-eof":
  // A complete record, then an unterminated fragment, then exit. The runner
  // must deliver the first and discard the second.
  write(Data("{\"type\":\"HELLO\",\"op_id\":null,\"protocol\":1,\"cli_version\":\"x\",\"capabilities\":[\"send\",\"cancel\",\"exit\"],\"limits\":{}}\n".utf8), to: out)
  write(Data("{\"type\":\"EVEN".utf8), to: out)
  exit(7)

case "ignore-sigterm":
  // Survives `exit`, EOF and SIGTERM; only SIGKILL stops it.
  signal(SIGTERM, SIG_IGN)
  signal(SIGINT, SIG_IGN)
  write(Data("{\"type\":\"HELLO\",\"op_id\":null,\"protocol\":1,\"cli_version\":\"x\",\"capabilities\":[\"send\",\"cancel\",\"exit\"],\"limits\":{}}\n".utf8), to: out)
  while true { Thread.sleep(forTimeInterval: 0.25) }

case "descendant-holds-pipe":
  // This process exits normally, but a descendant it spawns inherits fd 1/2
  // and keeps them open — the runner's read end must never see EOF from
  // this alone. Exercises the spec's "a descendant holding the pipe" case
  // (final review, finding 2): `.processExited` must still arrive, bounded
  // by the runner's own post-exit drain timer, not by this descendant ever
  // closing anything. `fork()` is unavailable when Foundation is linked (the
  // runtime is not fork-safe past that point) — spawning `/bin/sleep`
  // through `Process`, with `standardOutput`/`standardError` left unset so
  // it inherits this process's own (the runner's pipes), is the supported
  // equivalent.
  write(Data("{\"type\":\"HELLO\",\"op_id\":null,\"protocol\":1,\"cli_version\":\"x\",\"capabilities\":[\"send\",\"cancel\",\"exit\"],\"limits\":{}}\n".utf8), to: out)
  write(Data("{\"type\":\"CLI_EXIT\",\"op_id\":null,\"reason\":\"exit\",\"exit_code\":0,\"session_id\":\"s1\"}\n".utf8), to: out)
  let holder = Process()
  holder.executableURL = URL(fileURLWithPath: "/bin/sleep")
  // A safety net so a test failure never leaks a permanently-sleeping
  // process — it self-terminates well past any bound the test asserts on.
  holder.arguments = ["10"]
  try? holder.run()
  // This process exits normally right here; `holder` survives it, reparented
  // to launchd, still holding the pipe's write end open.

case "flood-stderr":
  // Far more than the 64 KiB ring; the runner must keep draining.
  let chunk = Data(String(repeating: "E", count: 4_096).utf8)
  for _ in 0..<256 { write(chunk, to: err) }
  write(Data("{\"type\":\"CLI_EXIT\",\"op_id\":null,\"reason\":\"exit\",\"exit_code\":0,\"session_id\":\"s1\"}\n".utf8), to: out)

default:
  FileHandle.standardError.write(Data("unknown mode: \(mode)\n".utf8))
  exit(64)
}
