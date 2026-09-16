import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class SearchModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  /// `handauthored_search.json` is the real, flat `{query, results,
  /// retrieval}` contract — verified against `cli/commands/search.py:65-72`
  /// and `app/api/knowledge_search.py:315` on `pd-desktop-web-ia-parity`
  /// (read-only). A `table` row and a `chunk` row, the two real `type`
  /// shapes `src/search/unified.py` builds (`_table_scores`,
  /// `src/ingest/retrieval.py`'s chunk result dict).
  func testSearchPopulatesGroupsAndClearsOnEmptyTerm() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(
      try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search")))
    let app = AppModel(cli: cli)
    app.railSearchTerm = "crm"

    await app.runSearch(executable: executable)
    XCTAssertEqual(app.searchResults?.groups.count, 2)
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

  /// Deferred wave, section A: the real contract has no native destination
  /// for any result type (verified — `app/api/knowledge_search.py` /
  /// `src/search/unified.py` carry no `open`/`native`/`destination` field);
  /// every row opens in the browser, at the path
  /// `app/web/static/js/global_search.js`'s `hrefFor(hit)` computes for its
  /// `type`. `LinkOpeningGuardTests` fails the suite if any test file
  /// bypasses this injectable `linkOpener` seam and reaches the real
  /// browser-launch API directly.
  func testResultsOpenInTheBrowserAtTheWebsHref() async throws {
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

    let chunk = try XCTUnwrap(app.searchResults?.groups.last?.results.first)
    XCTAssertEqual(chunk.groupKey, "chunk")
    app.openSearchResult(chunk, webUrl: "https://agnes.example.com")
    XCTAssertEqual(openedLinks.count, 2)
    XCTAssertEqual(openedLinks.last?.path, "/library")
  }

  /// `SearchResultRow.displayTitle`/`displaySubtitle` mirror
  /// `global_search.js`'s `titleFor`/`definitionFor` field-for-field per
  /// `type` — every real row shape gets its own title, and only the two
  /// "definition" types (`glossary`, `metric`) carry a second line.
  func testDisplayTitleAndSubtitlePerType() throws {
    let row = try AgnesCLIOutputParser.decode(
      SearchResultRow.self,
      from: #"{"type": "glossary", "id": "g1", "term": "MRR", "definition": "Monthly recurring revenue."}"#
    )
    XCTAssertEqual(row.displayTitle, "MRR")
    XCTAssertEqual(row.displaySubtitle, "Monthly recurring revenue.")
    XCTAssertEqual(row.browserPath, "/semantic-layer?tab=all_glossary")

    let table = try AgnesCLIOutputParser.decode(
      SearchResultRow.self,
      from: #"{"type": "table", "table_id": "crm", "name": "CRM"}"#
    )
    XCTAssertEqual(table.displayTitle, "CRM")
    XCTAssertNil(table.displaySubtitle, "a table hit is something you go TO, not a preview")
  }

  /// An unrecognized `type` degrades to an empty title/no browser path
  /// rather than crashing the decode or the popover.
  func testUnknownRowTypeDegradesSafely() throws {
    let row = try AgnesCLIOutputParser.decode(
      SearchResultRow.self, from: #"{"type": "future_kind", "name": "Something new"}"#)
    XCTAssertEqual(row.displayTitle, "")
    XCTAssertNil(row.browserPath)
  }
}
