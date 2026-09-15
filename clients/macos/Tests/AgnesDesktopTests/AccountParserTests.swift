import XCTest

@testable import AgnesDesktop

final class AccountParserTests: XCTestCase {
  func testParsesWhoami() throws {
    let me = try AgnesCLIOutputParser.parseWhoami(CLIFixture.text("handauthored_whoami"))
    XCTAssertEqual(me.accountId, "u_1")
    XCTAssertEqual(me.firstName, "Petr")
    XCTAssertTrue(me.features.canAgentProfiles)
    XCTAssertFalse(me.features.canNews)
    XCTAssertFalse(me.features.passwordAuth)
    XCTAssertEqual(me.brand.name, "Agnes")
    XCTAssertEqual(me.instance.webUrl, "https://agnes.example.com")
    XCTAssertEqual(me.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"))
    let journey = try XCTUnwrap(me.journey)
    XCTAssertEqual(journey.completedSteps, 5)
    XCTAssertEqual(journey.totalSteps, 6)
    XCTAssertFalse(journey.isComplete)
  }

  func testParsesAuthStatus() throws {
    let status = try AgnesCLIOutputParser.parseAuthStatus(CLIFixture.text("handauthored_auth_status"))
    XCTAssertTrue(status.signedIn)
    XCTAssertEqual(status.accountId, "u_1")
    XCTAssertNil(status.expiresAt)
  }

  func testParsesAgentCardsIncludingManagementAndNullSlug() throws {
    let cards = try AgnesCLIOutputParser.parseAgentCards(
      CLIFixture.text("handauthored_agent_list_cards"))
    XCTAssertEqual(cards.count, 2)

    let ready = try XCTUnwrap(cards.first)
    XCTAssertEqual(ready.status, .ready)
    XCTAssertEqual(ready.counts.tools, 7)
    XCTAssertEqual(ready.ownership.kind, "shared")
    XCTAssertEqual(ready.ownership.ownerName, "Monika")
    XCTAssertFalse(ready.management.edit.available)
    XCTAssertEqual(ready.management.edit.location, "browser")
    XCTAssertEqual(ready.management.edit.path, "/agents/a_1")

    let draft = try XCTUnwrap(cards.last)
    XCTAssertEqual(draft.status, .draft)
    XCTAssertNil(draft.slug)
    XCTAssertNil(draft.name)
  }

  func testParsesSuggestionsSearchAndFiles() throws {
    let suggestions = try AgnesCLIOutputParser.parseChatSuggestions(
      CLIFixture.text("handauthored_chat_suggestions"))
    let first = try XCTUnwrap(suggestions.first)
    XCTAssertEqual(first.label, "Who has access to which data?")
    XCTAssertEqual(first.action.kind, "prompt")
    XCTAssertEqual(first.action.text, "Show me who can reach the CRM package.")

    let search = try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search"))
    XCTAssertEqual(search.groups.map(\.label), ["Data", "Documents"])
    let native = try XCTUnwrap(search.groups.first?.results.first?.open.native)
    XCTAssertEqual(native.destination, "library")
    XCTAssertEqual(native.key, "data_package:crm")
    XCTAssertEqual(search.groups.last?.results.first?.open.path, "/library/board/f/9")

    let files = try AgnesCLIOutputParser.parseConversationFiles(
      CLIFixture.text("handauthored_session_files"))
    XCTAssertEqual(files.map(\.group), [.uploaded, .generated])
    XCTAssertEqual(files.first?.sizeBytes, 20480)
  }
}
