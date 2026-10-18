import Foundation
import XCTest

@testable import AgnesDesktop

final class ArtifactsTestCLI: AgnesCLIProviding, @unchecked Sendable {
  private let lock = NSLock()
  private var _helpText = "Usage: agnes artifact list [OPTIONS] [QUERY]\n  --envelope\n"
  private var _total = 30
  private var _queries: [ArtifactQuery] = []
  private var _heldSearch: String?
  private var _held: CheckedContinuation<Void, Never>?

  var helpText: String {
    get { lock.withLock { _helpText } }
    set { lock.withLock { _helpText = newValue } }
  }
  var total: Int {
    get { lock.withLock { _total } }
    set { lock.withLock { _total = newValue } }
  }
  var queries: [ArtifactQuery] { lock.withLock { _queries } }
  var isHolding: Bool { lock.withLock { _held != nil } }

  func hold(search: String) { lock.withLock { _heldSearch = search } }

  func release() {
    let held = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { _held = nil }
      return _held
    }
    held?.resume()
  }

  func version(executable: URL) async throws -> String { "agnes, version 1.6.0" }
  func agentUsage(executable: URL, agentSlug: String) async throws -> AgentUsage {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func runAgent(executable: URL, requestID: UUID, agentSlug: String, prompt: String) async throws
    -> AgentRunResult
  {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func cancel(requestID: UUID) {}
  func cancelAll() {}
  func listChatSessions(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> [ConversationRow] { [] }
  func listChatSessionsPage(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> ConversationPage { ConversationPage(rows: [], nextCursor: nil) }
  func listAgents(executable: URL) async throws -> [AgentRow] { [] }
  func commandHelpText(executable: URL, path: [String]) async throws -> String { helpText }

  func artifactList(executable: URL, query: ArtifactQuery) async throws -> ArtifactPage {
    let (shouldHold, total) = lock.withLock { () -> (Bool, Int) in
      _queries.append(query)
      return (_heldSearch != nil && _heldSearch == query.search, _total)
    }
    if shouldHold {
      await withCheckedContinuation { continuation in
        lock.withLock {
          _heldSearch = nil
          _held = continuation
        }
      }
    }
    let end = min(total, query.offset + query.limit)
    let rows = (query.offset..<max(query.offset, end)).map { index in
      ArtifactRow(id: "a\(index)", title: "\(query.search) \(index)")
    }
    return ArtifactPage(rows: rows, total: total, offset: query.offset)
  }
}

@MainActor
final class ArtifactsModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  func testFirstPageCountsTheViewAndLoadMorePagesByOffsetUntilTheTotal() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())

    await model.ensureLoaded(executable: executable)
    XCTAssertEqual(model.availability, .available)
    XCTAssertEqual(model.rows.count, ArtifactsModel.pageSize)
    XCTAssertEqual(model.viewCounts[.all], 30)
    XCTAssertTrue(model.hasMore)

    await model.loadMore(executable: executable)
    XCTAssertEqual(model.rows.map(\.id), (0..<30).map { "a\($0)" })
    XCTAssertFalse(model.hasMore)
    await model.loadMore(executable: executable)
    XCTAssertEqual(cli.queries.map(\.offset), [0, ArtifactsModel.pageSize])

    let arguments = cli.queries[1].cliArguments
    XCTAssertEqual(Array(arguments.prefix(4)), ["artifact", "list", "--view", "all"])
    XCTAssertTrue(arguments.contains("--envelope"))
    XCTAssertTrue(arguments.contains("--exclude-trashed"))

    await model.setView(.watching, executable: executable)
    XCTAssertEqual(
      Array(cli.queries[2].cliArguments.prefix(5)),
      ["artifact", "list", "--view", "all", "--watching"])
  }

  func testACLIWithoutTheEnvelopeIsNeverAskedAndKeepsArtifactsInTheBrowser() async throws {
    let cli = ArtifactsTestCLI()
    cli.helpText = "Usage: agnes artifact list [OPTIONS] [QUERY]\n  --json\n"
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())

    await model.ensureLoaded(executable: executable)
    XCTAssertEqual(model.availability, .needsUpdate)
    XCTAssertTrue(cli.queries.isEmpty, "an older CLI is never sent a flag it does not know")

    let on = try AgnesCLIOutputParser.parseWhoami(#"{"features":{"can_artifacts":true}}"#)
    let off = try AgnesCLIOutputParser.parseWhoami(#"{"features":{"can_artifacts":false}}"#)
    let unknown = try AgnesCLIOutputParser.parseWhoami(#"{"features":{}}"#)
    func target(_ identity: AccountIdentity, _ cli: CLIFeatureAvailability) -> RailTarget? {
      RailLayout.primary(for: identity, artifacts: cli)
        .first { $0.id == RailLayout.artifactsItemID }?.target
    }
    XCTAssertEqual(target(on, .available), .native(.artifacts))
    XCTAssertEqual(target(on, .needsUpdate), .browser(path: Vocabulary.Path.artifacts))
    XCTAssertEqual(target(unknown, .available), .browser(path: Vocabulary.Path.artifacts))
    XCTAssertNil(target(off, .available))
  }

  func testTheLatestQueryWinsOverASlowerEarlierOne() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    cli.hold(search: "old")
    model.searchTerm = "old"
    let first = Task { await model.refresh(executable: executable) }
    await waitUntil({ cli.isHolding }, "the first query never reached the CLI")

    model.searchTerm = "new"
    await model.refresh(executable: executable)
    cli.release()
    await first.value

    XCTAssertEqual(model.rows.first?.title, "new 0")
    XCTAssertNil(model.viewCounts[.all], "a searched total is not the view's count")
    XCTAssertFalse(model.isLoading)
  }
}
