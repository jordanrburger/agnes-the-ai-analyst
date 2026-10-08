import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class SearchModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  /// `handauthored_search.json` is the real, flat `{query, results,
  /// retrieval}` contract — verified against `cli/commands/search.py:65-72`
  /// and `app/api/knowledge_search.py:315` on `pd-desktop-web-ia-parity`
  /// (read-only). A `table` row, a `chunk` row and a `plugin` row — the
  /// three real `type` shapes exercised here, each carrying the server's
  /// own `open` field (`app/api/knowledge_search.py::
  /// _open_route`) rather than a client-derived path.
  func testSearchPopulatesGroupsAndClearsOnEmptyTerm() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(
      try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search")))
    let app = AppModel(cli: cli)
    app.railSearchTerm = "crm"

    await app.runSearch(executable: executable)
    XCTAssertEqual(app.searchResults?.groups.count, 3)
    XCTAssertNil(app.searchError)

    app.railSearchTerm = "  "
    await app.runSearch(executable: executable)
    XCTAssertNil(app.searchResults)
  }

  /// A failed search reports the error and clears any previous results.
  func testSearchFailureReportsErrorAndClearsResults() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .failure(AgnesCLIError.commandFailed(exitCode: 1, standardError: "boom"))
    let app = AppModel(cli: cli)
    app.railSearchTerm = "crm"

    await app.runSearch(executable: executable)

    XCTAssertNil(app.searchResults)
    XCTAssertNotNil(app.searchError)
  }

  /// The server computes `open` (`_open_route`) — a `table`/`chunk` hit
  /// gets `{"path": ...}` (no native destination exists for either kind,
  /// `_NATIVE_SEARCH_KINDS` is `plugin`-only today), and the `plugin` hit
  /// gets the one real native case, `{"native": {"destination": "library",
  /// "key": "plugin:<id>"}}` — which must select the Library destination
  /// and stage `pendingLibraryRowKey`, never open a browser link.
  func testResultsOpenAccordingToTheServersOpenField() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(
      try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search")))
    var openedLinks: [(webUrl: String?, path: String)] = []
    let app = AppModel(cli: cli, linkOpener: { openedLinks.append(($0, $1)) })
    app.railSearchTerm = "crm"
    await app.runSearch(executable: executable)

    let table = try XCTUnwrap(app.searchResults?.groups.first?.results.first)
    XCTAssertEqual(table.groupKey, "table")
    app.openSearchResult(table, webUrl: "https://agnes.example.com")
    XCTAssertEqual(openedLinks.count, 1)
    XCTAssertEqual(openedLinks.first?.webUrl, "https://agnes.example.com")
    XCTAssertEqual(openedLinks.first?.path, "/catalog/t/crm")

    let chunk = try XCTUnwrap(app.searchResults?.groups.first { $0.key == "chunk" }?.results.first)
    app.openSearchResult(chunk, webUrl: "https://agnes.example.com")
    XCTAssertEqual(openedLinks.count, 2)
    XCTAssertEqual(openedLinks.last?.path, "/library")

    let plugin = try XCTUnwrap(app.searchResults?.groups.first { $0.key == "plugin" }?.results.first)
    app.openSearchResult(plugin, webUrl: "https://agnes.example.com")
    XCTAssertEqual(openedLinks.count, 2, "a native result must not also open a link")
    XCTAssertEqual(app.selectedDestination, .library)
    XCTAssertEqual(app.pendingLibraryRowKey, "plugin:mkt_1/crm-helper")
  }

  /// A native hit stages a browser fallback alongside its Library key —
  /// `LibraryView` opens it only if the row turns out to be absent from the
  /// loaded page. The plugin hit's own `marketplace_id`/`slug` land on the
  /// exact curated marketplace page the server's `_result_web_path` would
  /// compute for the same hit (`app/api/knowledge_search.py`, verified
  /// read-only), never a guessed route. Taking the reveal consumes the key
  /// and its fallback together; staging alone opens nothing.
  func testNativeHitStagesAMarketplaceFallbackAndOpensItOnlyWhenAskedTo() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(
      try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search")))
    var openedLinks: [(webUrl: String?, path: String)] = []
    let app = AppModel(cli: cli, linkOpener: { openedLinks.append(($0, $1)) })
    app.railSearchTerm = "crm"
    await app.runSearch(executable: executable)

    let plugin = try XCTUnwrap(app.searchResults?.groups.first { $0.key == "plugin" }?.results.first)
    app.openSearchResult(plugin, webUrl: "https://agnes.example.com")
    XCTAssertEqual(app.pendingLibraryRowFallbackPath, "/marketplace/curated/mkt_1/crm-helper")
    XCTAssertEqual(app.pendingLibraryRowFallbackWebURL, "https://agnes.example.com")
    XCTAssertTrue(openedLinks.isEmpty, "staging the fallback must not open it")

    // A found reveal simply drops what it took.
    _ = try XCTUnwrap(app.takePendingLibraryReveal())
    XCTAssertNil(app.pendingLibraryRowKey)
    XCTAssertNil(app.pendingLibraryRowFallbackPath)
    XCTAssertNil(app.takePendingLibraryReveal(), "consumed exactly once")
    XCTAssertTrue(openedLinks.isEmpty)

    // Re-stage and simulate a reveal that came back empty-handed.
    app.openSearchResult(plugin, webUrl: "https://agnes.example.com")
    let reveal = try XCTUnwrap(app.takePendingLibraryReveal())
    app.openLibraryFallback(for: reveal)
    XCTAssertEqual(openedLinks.count, 1)
    XCTAssertEqual(openedLinks.first?.webUrl, "https://agnes.example.com")
    XCTAssertEqual(openedLinks.first?.path, "/marketplace/curated/mkt_1/crm-helper")
  }

  /// Two hits opened in quick succession: the first reveal, still running
  /// when the second hit is staged, falls back to its OWN destination, and
  /// the second hit's pending reveal is left intact for its own consumer.
  func testOverlappingRevealsEachKeepTheirOwnFallback() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(
      try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search")))
    var openedLinks: [String] = []
    let app = AppModel(cli: cli, linkOpener: { openedLinks.append($1) })
    app.railSearchTerm = "crm"
    await app.runSearch(executable: executable)
    let first = try XCTUnwrap(app.searchResults?.groups.first { $0.key == "plugin" }?.results.first)
    let second = try AgnesCLIOutputParser.decode(
      SearchResultRow.self,
      from: #"{"type": "plugin", "id": "orphan", "open": {"native": {"destination": "library", "key": "plugin:orphan"}}}"#)

    app.openSearchResult(first, webUrl: "https://agnes.example.com")
    let firstReveal = try XCTUnwrap(app.takePendingLibraryReveal())
    app.openSearchResult(second, webUrl: "https://agnes.example.com")
    app.openLibraryFallback(for: firstReveal)

    XCTAssertEqual(openedLinks, ["/marketplace/curated/mkt_1/crm-helper"])
    let secondReveal = try XCTUnwrap(app.takePendingLibraryReveal())
    XCTAssertEqual(secondReveal.key, "plugin:orphan")
    XCTAssertEqual(secondReveal.fallbackPath, "/library?section=plugin")
  }

  /// A reveal still running when the workspace changes must not open its
  /// browser fallback afterwards: that destination belongs to the previous
  /// workspace's instance.
  func testARevealFallbackIsDroppedAfterAWorkspaceChange() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(
      try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search")))
    var openedLinks: [String] = []
    let app = AppModel(cli: cli, linkOpener: { openedLinks.append($1) })
    app.railSearchTerm = "crm"
    await app.runSearch(executable: executable)
    let plugin = try XCTUnwrap(app.searchResults?.groups.first { $0.key == "plugin" }?.results.first)
    app.openSearchResult(plugin, webUrl: "https://a.example.com")
    let reveal = try XCTUnwrap(app.takePendingLibraryReveal())

    app.invalidateWorkspace()
    app.openLibraryFallback(for: reveal)

    XCTAssertTrue(openedLinks.isEmpty, "workspace A's destination must not open in workspace B")
  }

  /// A native kind with no marketplace identity (hypothetical future kind,
  /// or a plugin hit somehow missing both `slug` and `name`) falls back to
  /// the generic section-scoped Library deep link rather than a broken
  /// marketplace URL.
  func testNativeHitWithNoMarketplaceIdentityFallsBackToTheLibrarySection() throws {
    let cli = ChatTestCLI()
    let app = AppModel(cli: cli, linkOpener: { _, _ in })
    let row = try AgnesCLIOutputParser.decode(
      SearchResultRow.self,
      from: #"""
        {"type": "plugin", "id": "orphan",
         "open": {"native": {"destination": "library", "key": "plugin:orphan"}}}
        """#
    )
    app.openSearchResult(row, webUrl: "https://agnes.example.com")
    XCTAssertEqual(app.pendingLibraryRowFallbackPath, "/library?section=plugin")
  }

  /// `SearchResultRow.displayTitle`/`displaySubtitle` mirror
  /// `global_search.js`'s `titleFor`/`definitionFor` field-for-field per
  /// `type` — every real row shape gets its own title, and only the two
  /// "definition" types (`glossary`, `metric`) carry a second line.
  /// `resolvedAction` decodes the server's own `open` field rather than
  /// deriving a path client-side.
  func testDisplayTitleAndSubtitlePerType() throws {
    let row = try AgnesCLIOutputParser.decode(
      SearchResultRow.self,
      from: #"""
        {"type": "glossary", "id": "g1", "term": "MRR", "definition": "Monthly recurring revenue.",
         "open": {"path": "/semantic-layer?tab=all_glossary"}}
        """#
    )
    XCTAssertEqual(row.displayTitle, "MRR")
    XCTAssertEqual(row.displaySubtitle, "Monthly recurring revenue.")
    XCTAssertEqual(row.resolvedAction, .browser(path: "/semantic-layer?tab=all_glossary"))

    let table = try AgnesCLIOutputParser.decode(
      SearchResultRow.self,
      from: #"{"type": "table", "table_id": "crm", "name": "CRM"}"#
    )
    XCTAssertEqual(table.displayTitle, "CRM")
    XCTAssertNil(table.displaySubtitle, "a table hit is something you go TO, not a preview")
  }

  /// A row with no `open` field at all (a fixture/build predating server
  /// Task 10, or an unrecognized `type` the server itself has nothing to
  /// say about) resolves to no action, never a guessed path.
  func testMissingOpenFieldResolvesToNoAction() throws {
    let row = try AgnesCLIOutputParser.decode(
      SearchResultRow.self, from: #"{"type": "future_kind", "name": "Something new"}"#)
    XCTAssertEqual(row.displayTitle, "")
    XCTAssertEqual(row.resolvedAction, .none)
  }

  /// A native `destination` this build does not recognize falls back to
  /// the `path` when the server also sent one, and resolves to no action
  /// at all only when it sent neither.
  func testUnknownNativeDestinationFallsBackToThePathElseResolvesToNoAction() {
    let unknownWithPath = SearchOpen(
      native: SearchNativeTarget(destination: "agents", key: "a1"), path: "/agents/a1")
    XCTAssertEqual(unknownWithPath.resolvedAction, .browser(path: "/agents/a1"))

    let unknownWithoutPath = SearchOpen(
      native: SearchNativeTarget(destination: "agents", key: "a1"), path: nil)
    XCTAssertEqual(unknownWithoutPath.resolvedAction, .none)

    let library = SearchOpen(native: SearchNativeTarget(destination: "library", key: "l1"), path: nil)
    XCTAssertEqual(library.resolvedAction, .nativeLibrary(key: "l1"))
  }
}
