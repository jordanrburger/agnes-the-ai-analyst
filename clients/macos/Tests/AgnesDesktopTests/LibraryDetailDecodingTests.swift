import XCTest

@testable import AgnesDesktop

/// `agnes library show --json` echoes `GET /api/library/{kind}/{id}`
/// verbatim: `{row, detail, access}` where `detail` is the kind's own detail
/// builder output (`app/api/library.py::_DETAIL_BUILDERS`). Those builders
/// return OBJECT lists — a plugin's `skills`/`agents` are
/// `InnerItemSummary`, `commands` are `CommandEntry`, MCP servers arrive as
/// `mcps` of `McpEntry`, and a data package's `tables` are
/// `{"id", "name", "sync_state", …}` rows — never plain strings.
final class LibraryDetailDecodingTests: XCTestCase {
  func testAPluginDetailFromTheRealServerKeepsItsInnerItems() throws {
    let body = #"""
      {"row": {"kind": "plugin", "id": "m/p", "key": "plugin:m/p", "name": "Plug",
               "description": "d", "detail_path": "/marketplace/m/p"},
       "detail": {"version": "1.2.0",
                  "skills": [{"name": "summarize", "description": "x"}],
                  "agents": [{"name": "reviewer"}],
                  "commands": [{"name": "run", "description": null}],
                  "mcps": [{"name": "github", "type": "http"}]},
       "access": {"member": false, "requirement": "available", "label": null,
                  "actions": {"add": {"available": true, "reason": null, "label": null},
                              "remove": {"available": false, "reason": "not_member", "label": null}}}}
      """#
    let detail = try AgnesCLIOutputParser.parseLibraryDetail(body)
    XCTAssertEqual(detail.version, "1.2.0")
    XCTAssertEqual(detail.skills, ["summarize"])
    XCTAssertEqual(detail.agents, ["reviewer"])
    XCTAssertEqual(detail.commands, ["run"])
    XCTAssertEqual(detail.mcpServers, ["github"])
  }

  func testADataPackageDetailFromTheRealServerKeepsItsTables() throws {
    let body = #"""
      {"row": {"kind": "data_package", "id": "dp_1", "name": "CRM"},
       "detail": {"id": "dp_1", "slug": "crm", "name": "CRM",
                  "tables": [{"id": "t_1", "name": "orders", "sync_state": "ok",
                              "last_synced_at": null}],
                  "related_tools": []},
       "access": {"member": true, "requirement": "none", "label": null,
                  "actions": {"add": {"available": false, "reason": "already_member", "label": null},
                              "remove": {"available": true, "reason": null, "label": null}}}}
      """#
    let detail = try AgnesCLIOutputParser.parseLibraryDetail(body)
    XCTAssertEqual(detail.tables, ["orders"])
  }

  /// The hand-authored string-list shape older fixtures use keeps decoding.
  func testPlainStringListsStillDecode() throws {
    let body = #"""
      {"row": {"kind": "plugin", "id": "p", "name": "P"},
       "detail": {"skills": ["a"], "mcp_servers": ["s"], "tables": ["t"]}}
      """#
    let detail = try AgnesCLIOutputParser.parseLibraryDetail(body)
    XCTAssertEqual(detail.skills, ["a"])
    XCTAssertEqual(detail.mcpServers, ["s"])
    XCTAssertEqual(detail.tables, ["t"])
  }

  /// `agnes library upload --json` prints the `{row, detail, access}`
  /// envelope `library show` prints (it reads the new row back through
  /// `GET /api/library/files/{id}` — `cli/commands/library.py`'s
  /// `library_upload`). The upload result is its `row`.
  func testALibraryUploadEnvelopeDecodesToItsRow() throws {
    let body = #"""
      {"row": {"kind": "files", "id": "col_1", "key": "files:col_1", "name": "notes",
               "description": null,
               "owner": {"kind": "me", "label": "You", "name": null, "is_me": true},
               "sharing": {"kind": "private", "label": "Private"},
               "access": {"member": true, "requirement": "none", "label": null,
                          "actions": {"add": {"available": false, "reason": "already_member", "label": null},
                                      "remove": {"available": true, "reason": null, "label": null}}},
               "detail_path": null},
       "detail": {"id": "col_1", "name": "notes",
                  "files": [{"filename": "notes.md", "processing_status": "ready", "processing_detail": null}]},
       "access": {"member": true, "requirement": "none", "label": null,
                  "actions": {"add": {"available": false, "reason": "already_member", "label": null},
                              "remove": {"available": true, "reason": null, "label": null}}}}
      """#
    let row = try AgnesCLIOutputParser.parseLibraryRow(body)
    XCTAssertEqual(row.id, "col_1")
    XCTAssertEqual(row.key, "files:col_1")
    XCTAssertEqual(row.name, "notes")
    XCTAssertTrue(row.access.member)
  }

  /// A curated plugin's `use_cases` are `UseCase` objects
  /// (`{"title", "description", "prompt"}`, `app/api/marketplace.py`), and
  /// its `tagline` a plain string; each use case is listed by its title.
  func testAPluginDetailKeepsItsUseCasesAndTagline() throws {
    let body = #"""
      {"row": {"kind": "plugin", "id": "m/p", "name": "Plug"},
       "detail": {"tagline": "Answers revenue questions",
                  "use_cases": [{"title": "Weekly revenue", "description": "d", "prompt": "p"},
                                {"title": "Churn check", "description": "d", "prompt": "p"}]}}
      """#
    let detail = try AgnesCLIOutputParser.parseLibraryDetail(body)
    XCTAssertEqual(detail.tagline, "Answers revenue questions")
    XCTAssertEqual(detail.useCases, ["Weekly revenue", "Churn check"])
  }
}
