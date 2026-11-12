import XCTest

@testable import AgnesDesktop

final class AccountParserTests: XCTestCase {
  func testParsesWhoami() throws {
    let me = try AgnesCLIOutputParser.parseWhoami(CLIFixture.text("handauthored_whoami"))
    XCTAssertEqual(me.accountId, "u_1")
    XCTAssertEqual(me.firstName, "Ada")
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
    XCTAssertFalse(me.isCachedTokenFallback)
  }

  func testCapabilitiesAreOnOffOrUnknownWhenAnOlderServerOmitsTheKey() throws {
    let me = try AgnesCLIOutputParser.parseWhoami(
      CLIFixture.text("handauthored_whoami").replacingOccurrences(
        of: "\"data_apps\": true}",
        with: "\"data_apps\": true, \"can_artifacts\": false, \"can_wallet\": \"yes\"}"))
    XCTAssertEqual(me.features.state(.canAgentProfiles), .on)
    XCTAssertEqual(me.features.state(.canNews), .off)
    XCTAssertEqual(me.features.state(.canArtifacts), .off)
    XCTAssertEqual(me.features.state(.canNotifications), .unknown)
    XCTAssertEqual(me.features.state(.canWallet), .unknown)
    XCTAssertFalse(me.features.isOn(.canNotifications))
  }

  func testBrandShortComesFromTheWireAndFallsBackToTheFullName() throws {
    let withShort = try AgnesCLIOutputParser.parseWhoami(
      CLIFixture.text("handauthored_whoami").replacingOccurrences(
        of: "\"brand\": {\"name\": \"Agnes\"}",
        with: "\"brand\": {\"name\": \"Acme Data Analyst\", \"short\": \"Acme\"}"))
    XCTAssertEqual(withShort.brand.name, "Acme Data Analyst")
    XCTAssertEqual(withShort.brand.short, "Acme")
    let withoutShort = try AgnesCLIOutputParser.parseWhoami(CLIFixture.text("handauthored_whoami"))
    XCTAssertEqual(withoutShort.brand.short, "Agnes")
  }

  /// `cli/commands/auth.py::whoami`'s offline fallback — the stored JWT
  /// decoded locally when the server is totally unreachable — prints
  /// `{"email","server","token","external_identity",
  /// "source":"cached_token"}`, none of the online shape's required keys.
  /// `AccountIdentity` must decode this without throwing, and flag it via
  /// `isCachedTokenFallback` rather than presenting empty placeholders as a
  /// real signed-in identity.
  func testParsesTheOfflineCachedTokenWhoamiShapeWithoutThrowing() throws {
    let me = try AgnesCLIOutputParser.parseWhoami(
      CLIFixture.text("handauthored_whoami_cached_token"))
    XCTAssertTrue(me.isCachedTokenFallback)
    XCTAssertEqual(me.email, "user@example.com")
    XCTAssertEqual(me.accountId, "", "the offline shape carries no account id")
    XCTAssertEqual(me.instance, AccountInstance.empty)
    XCTAssertEqual(me.brand, AccountBrand.empty)
    XCTAssertEqual(me.features, AccountFeatures.empty)
  }

  /// `parseAgentCards` tolerates both the real bare array and a `{"data":
  /// [...]}` envelope for `agent list --json` — `parseAgents` used to
  /// hard-require the bare array for the exact same command. Both now share
  /// the tolerance.
  func testParseAgentsToleratesBothTheBareArrayAndTheDataEnvelope() throws {
    let bare = try AgnesCLIOutputParser.parseAgents(
      #"[{"id": "a_1", "slug": "revenue", "name": "Revenue"}]"#)
    XCTAssertEqual(bare.map(\.id), ["a_1"])

    let enveloped = try AgnesCLIOutputParser.parseAgents(
      #"{"data": [{"id": "a_1", "slug": "revenue", "name": "Revenue"}]}"#)
    XCTAssertEqual(enveloped.map(\.id), ["a_1"])
  }

  func testParsesAuthStatus() throws {
    let status = try AgnesCLIOutputParser.parseAuthStatus(CLIFixture.text("handauthored_auth_status"))
    XCTAssertTrue(status.signedIn)
    XCTAssertEqual(status.accountId, "u_1")
    XCTAssertNil(status.expiresAt)
  }

  func testAuthStatusServerDistinguishesOldCLINoInstanceAndConfigured() throws {
    let old = try AgnesCLIOutputParser.parseAuthStatus(#"{"signed_in": false}"#)
    XCTAssertEqual(old.server, .unreported)
    let none = try AgnesCLIOutputParser.parseAuthStatus(
      #"{"signed_in": false, "server": null, "profile": "default"}"#)
    XCTAssertEqual(none.server, .notConfigured)
    XCTAssertEqual(none.profile, "default")
    let configured = try AgnesCLIOutputParser.parseAuthStatus(
      #"{"signed_in": true, "server": "https://agnes.example.com"}"#)
    XCTAssertEqual(configured.server, .configured("https://agnes.example.com"))
  }

  func testParsesAgentCardsIncludingManagementAndNullSlug() throws {
    let cards = try AgnesCLIOutputParser.parseAgentCards(
      CLIFixture.text("handauthored_agent_list_cards"))
    XCTAssertEqual(cards.count, 3)

    let ready = try XCTUnwrap(cards.first)
    XCTAssertEqual(ready.status, .ready)
    XCTAssertEqual(ready.counts.tools, 7)
    XCTAssertEqual(ready.ownership.kind, "mine")
    XCTAssertNil(ready.ownership.ownerName)
    XCTAssertFalse(ready.management.edit.available)
    XCTAssertEqual(ready.management.edit.location, "browser")
    XCTAssertEqual(ready.management.edit.path, "/agents/a_1")

    let draft = try XCTUnwrap(cards[1])
    XCTAssertEqual(draft.status, .draft)
    XCTAssertNil(draft.slug)
    XCTAssertNil(draft.name)

    // Restores coverage of `shared`/`owner_name` through the parser itself
    // (not only through inline JSON in a model test), and of a `management`
    // object with no browser path at all — a shared card the caller cannot
    // manage.
    let shared = try XCTUnwrap(cards.last)
    XCTAssertEqual(shared.ownership.kind, "shared")
    XCTAssertEqual(shared.ownership.ownerName, "Priya")
    XCTAssertFalse(shared.management.edit.opensInBrowser)
  }

  func testParsesSuggestionsSearchAndFiles() throws {
    let suggestions = try AgnesCLIOutputParser.parseChatSuggestions(
      CLIFixture.text("handauthored_chat_suggestions"))
    let first = try XCTUnwrap(suggestions.first)
    XCTAssertEqual(first.label, "Who has access to which data?")
    XCTAssertEqual(first.action.kind, "prompt")
    XCTAssertEqual(first.action.text, "Show me who can reach the CRM package.")
    // `description`, decoded and folded into the chip's accessible name
    // verbatim `chat_dashboard.js`'s own aria-label.
    XCTAssertEqual(first.description, "3 people have access to the CRM package.")
    XCTAssertEqual(
      first.accessibilityValue,
      "Who has access to which data? — 3 people have access to the CRM package.")

    let search = try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search"))
    XCTAssertEqual(search.groups.map(\.label), ["Tables", "Plugins", "Documents"])
    let table = try XCTUnwrap(search.groups.first?.results.first)
    XCTAssertEqual(table.tableId, "crm")
    // The server's own `open` field, not a client-derived path.
    XCTAssertEqual(table.resolvedAction, .browser(path: "/catalog/t/crm"))
    XCTAssertEqual(
      search.groups.first { $0.key == "chunk" }?.results.first?.resolvedAction,
      .browser(path: "/library"))
    XCTAssertEqual(
      search.groups.first { $0.key == "plugin" }?.results.first?.resolvedAction,
      .nativeLibrary(key: "plugin:mkt_1/crm-helper"))

    let files = try AgnesCLIOutputParser.parseConversationFiles(
      CLIFixture.text("handauthored_session_files"))
    XCTAssertEqual(files.map(\.path), ["workspace/orders.csv", "workspace/revenue.png"])
    XCTAssertEqual(files.first?.sizeBytes, 20480)
  }

  /// A status this build does not recognise must be kept as its label,
  /// never silently coerced into `.draft`.
  func testUnknownAgentStatusIsKeptAsLabelNotCoercedToDraft() throws {
    let json = """
      {"data": [
        {"id": "a_9", "slug": "x", "name": "X", "status": "paused",
         "counts": {"knowledge": 0, "tools": 0, "surfaces": 0},
         "ownership": {"kind": "mine"},
         "management": {"edit": {"available": false}, "delete": {"available": false}}}
      ]}
      """
    let cards = try AgnesCLIOutputParser.parseAgentCards(json)
    let card = try XCTUnwrap(cards.first)
    XCTAssertNil(card.status, "an unrecognised status must not resolve to a known case")
    XCTAssertEqual(card.statusLabel, "paused")
  }

  /// Same rule for the conversation-file group.
  func testUnknownConversationFileGroupIsKeptAsLabelNotCoercedToUploaded() throws {
    let json = #"{"files": [{"path": "workspace/x.bin", "name": "x.bin", "group": "quarantined"}]}"#
    let files = try AgnesCLIOutputParser.parseConversationFiles(json)
    let file = try XCTUnwrap(files.first)
    XCTAssertNil(file.group, "an unrecognised group must not resolve to a known case")
    XCTAssertEqual(file.groupLabel, "quarantined")
  }
}
