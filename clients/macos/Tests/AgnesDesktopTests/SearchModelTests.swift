import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class SearchModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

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

  /// Spec 5.9: a result opens natively when it can, in the browser otherwise.
  ///
  /// The browser path is asserted against a recording fake, never the real
  /// `WebLinkOpener` opener — this test previously called all the way
  /// through to the real browser-launch API and actually opened a tab
  /// during the run. `AppModel`'s injectable `linkOpener` (default:
  /// `WebLinkOpener.open`) is the seam; `LinkOpeningGuardTests` fails the
  /// suite if any test file references that API directly again.
  func testNativeResultSelectsTheLibraryDestinationAndBrowserResultDoesNot() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(
      try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search")))
    var openedLinks: [(webUrl: String?, path: String)] = []
    let app = AppModel(cli: cli, linkOpener: { openedLinks.append(($0, $1)) })
    app.railSearchTerm = "crm"
    await app.runSearch(executable: executable)

    let native = try XCTUnwrap(app.searchResults?.groups.first?.results.first)
    app.openSearchResult(native, webUrl: "https://agnes.example.com")
    XCTAssertEqual(app.selectedDestination, .library)
    XCTAssertEqual(app.pendingLibraryRowKey, "data_package:crm")
    XCTAssertTrue(openedLinks.isEmpty, "a native result must not also open a link")

    app.selectedDestination = .chat
    let browser = try XCTUnwrap(app.searchResults?.groups.last?.results.first)
    app.openSearchResult(browser, webUrl: "https://agnes.example.com")
    XCTAssertEqual(app.selectedDestination, .chat, "a browser result must not change the screen")
    XCTAssertEqual(openedLinks.count, 1)
    XCTAssertEqual(openedLinks.first?.webUrl, "https://agnes.example.com")
    XCTAssertEqual(openedLinks.first?.path, "/library/board/f/9")
  }

  /// Review round 1, Minor 5: a native `destination` this build does not
  /// recognize falls back to the `path` when the server also sent one, and
  /// resolves to no action at all only when it sent neither — never a dead
  /// click that is also drawn without the browser-jump glyph.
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
