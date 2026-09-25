import Foundation
import XCTest

@testable import AgnesDesktop

/// A workspace change (sign-out, a different account, a different instance)
/// must leave nothing of the previous workspace on screen, and no work
/// started under it may land afterwards. External review findings S1-S3/C3.
@MainActor
final class WorkspaceIsolationTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")
  private let workspaceB = WorkspaceKey(accountId: "b", instanceId: "b")

  private func makeWorld(cli: ChatTestCLI) -> (AppModel, AccountModel, RefreshCoordinator) {
    let app = AppModel(cli: cli, defaults: InMemoryAppDefaults())
    let account = AccountModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }), app: app)
    coordinator.attach()
    return (app, account, coordinator)
  }

  private func searchFixture() throws -> SearchResponse {
    try AgnesCLIOutputParser.parseSearch(CLIFixture.text("handauthored_search"))
  }

  // MARK: - S1: rail search

  func testACompletedSearchAndItsPendingNavigationAreClearedOnAWorkspaceChange() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(try searchFixture())
    let (app, account, coordinator) = makeWorld(cli: cli)
    defer { withExtendedLifetime(coordinator) {} }
    app.railSearchTerm = "crm"
    await app.runSearch(executable: executable)
    XCTAssertNotNil(app.searchResults)
    app.pendingLibraryRowKey = "plugin:m/p"
    app.pendingLibraryRowFallbackPath = "/marketplace/curated/m/p"
    app.pendingLibraryRowFallbackWebURL = "https://a.example.com"

    account.onWorkspaceChangedForTesting(workspaceB)

    XCTAssertNil(app.searchResults, "workspace A's hits must not survive the switch")
    XCTAssertNil(app.searchError)
    XCTAssertEqual(app.railSearchTerm, "")
    XCTAssertNil(app.pendingLibraryRowKey)
    XCTAssertNil(app.pendingLibraryRowFallbackPath)
    XCTAssertNil(app.pendingLibraryRowFallbackWebURL)
  }

  func testASearchInFlightAcrossSignOutNeverLandsAndDoesNotBlockTheNextOne() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(try searchFixture())
    let (app, account, coordinator) = makeWorld(cli: cli)
    defer { withExtendedLifetime(coordinator) {} }
    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "a", instanceId: "a"))
    cli.blockNext("search")
    app.railSearchTerm = "crm"
    async let oldSearch: Void = app.runSearch(executable: executable)
    await cli.waitUntilBlocked("search")

    account.onWorkspaceChangedForTesting(nil)
    XCTAssertFalse(app.isSearching, "the old workspace's search must not hold the spinner")

    // A search in the new workspace runs at once and keeps its own answer.
    app.railSearchTerm = "orders"
    await app.runSearch(executable: executable)
    XCTAssertNotNil(app.searchResults)

    // The old call now completes — with an error, so a landing is visible.
    cli.searchResult = .failure(AgnesCLIError.invalidJSON("old workspace"))
    cli.resume("search")
    await oldSearch
    XCTAssertNotNil(app.searchResults, "the old search's completion must be dropped")
    XCTAssertNil(app.searchError)
    XCTAssertFalse(app.isSearching)
  }
}
