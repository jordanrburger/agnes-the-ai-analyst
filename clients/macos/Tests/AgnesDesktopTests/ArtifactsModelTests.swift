import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class ArtifactsTestCLI: AgnesCLIProviding, @unchecked Sendable {
  private let lock = NSLock()
  private var _helpText = "Usage: agnes artifact list [OPTIONS] [QUERY]\n  --envelope\n"
  private var _total = 30
  private var _queries: [ArtifactQuery] = []
  private var _heldSearch: String?
  private var _held: CheckedContinuation<Void, Never>?
  private var _shift: (fromOffset: Int, by: Int)?
  private var _heldTextID: String?
  private var _heldText: CheckedContinuation<Void, Never>?
  private var _failure: [String: AgnesCLIError] = [:]
  private var _commentsOpen = true
  private var _mayComment = true
  private var _posts = 0
  private var _commentCalls = 0
  private var _holdCommentCall: Int?
  private var _heldComments: CheckedContinuation<Void, Never>?
  private var _commentThreadIDs: [String] = []
  private var _watchIDs: [String] = []
  private var _failingUnwatch: String?
  private var _watchMutations = 0
  private var _headVersion = 1
  private var _readerURL: String? = "https://reader.example.com/p/s_1"
  private var _rowURL: String? = "https://reader.example.com/p/s_0"
  private var _oddRowURL: String?
  private var _holdVersions = false
  private var _heldVersions: CheckedContinuation<Void, Never>?

  var oddRowURL: String? {
    get { lock.withLock { _oddRowURL } }
    set { lock.withLock { _oddRowURL = newValue } }
  }
  var isHoldingVersions: Bool { lock.withLock { _heldVersions != nil } }
  func holdVersions() { lock.withLock { _holdVersions = true } }
  func releaseVersions() {
    let held = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { _heldVersions = nil }
      return _heldVersions
    }
    held?.resume()
  }

  var watchIDs: [String] {
    get { lock.withLock { _watchIDs } }
    set { lock.withLock { _watchIDs = newValue } }
  }
  var failingUnwatch: String? {
    get { lock.withLock { _failingUnwatch } }
    set { lock.withLock { _failingUnwatch = newValue } }
  }
  var watchMutations: Int { lock.withLock { _watchMutations } }
  var headVersion: Int {
    get { lock.withLock { _headVersion } }
    set { lock.withLock { _headVersion = newValue } }
  }
  var readerURL: String? {
    get { lock.withLock { _readerURL } }
    set { lock.withLock { _readerURL = newValue } }
  }
  var rowURL: String? {
    get { lock.withLock { _rowURL } }
    set { lock.withLock { _rowURL = newValue } }
  }

  func artifactWatchIDs(executable: URL, id: String) async throws -> [String] { watchIDs }
  func artifactDefaultWatchChannel(executable: URL) async throws -> String? { "awc_1" }
  func watchArtifact(executable: URL, id: String, channelID: String) async throws {
    lock.withLock {
      _watchMutations += 1
      _watchIDs.append("w_new")
    }
  }
  func unwatchArtifact(executable: URL, id: String, watchID: String) async throws {
    let failing = lock.withLock { () -> Bool in
      _watchMutations += 1
      guard _failingUnwatch != watchID else { return true }
      _watchIDs.removeAll { $0 == watchID }
      return false
    }
    if failing { throw AgnesCLIError.commandFailed(exitCode: 1, standardError: "boom") }
  }
  func artifactVersions(executable: URL, id: String) async throws -> [ArtifactVersionRow] {
    let (hold, head) = lock.withLock { () -> (Bool, Int) in
      defer { _holdVersions = false }
      return (_holdVersions, _headVersion)
    }
    if hold {
      await withCheckedContinuation { continuation in
        lock.withLock { _heldVersions = continuation }
      }
    }
    if let error = failure("versions") { throw error }
    return [ArtifactVersionRow(number: head)]
  }

  var commentThreadIDs: [String] {
    get { lock.withLock { _commentThreadIDs } }
    set { lock.withLock { _commentThreadIDs = newValue } }
  }
  var isHoldingComments: Bool { lock.withLock { _heldComments != nil } }
  func holdCommentCall(_ number: Int) { lock.withLock { _holdCommentCall = number } }
  func releaseComments() {
    let held = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { _heldComments = nil }
      return _heldComments
    }
    held?.resume()
  }

  func fail(_ command: String, with error: AgnesCLIError?) {
    lock.withLock { _failure[command] = error }
  }
  private func failure(_ command: String) -> AgnesCLIError? { lock.withLock { _failure[command] } }
  var commentsOpen: Bool {
    get { lock.withLock { _commentsOpen } }
    set { lock.withLock { _commentsOpen = newValue } }
  }
  var mayComment: Bool {
    get { lock.withLock { _mayComment } }
    set { lock.withLock { _mayComment = newValue } }
  }
  var posts: Int { lock.withLock { _posts } }

  func artifactShow(executable: URL, id: String) async throws -> ArtifactDetail {
    if let error = failure("show") { throw error }
    return ArtifactDetail(
      id: id, title: id, url: readerURL, headVersion: headVersion, commentsOpen: commentsOpen)
  }

  func artifactComments(executable: URL, id: String) async throws -> ArtifactComments {
    let (shouldHold, ids) = lock.withLock { () -> (Bool, [String]) in
      _commentCalls += 1
      return (_holdCommentCall == _commentCalls, _commentThreadIDs)
    }
    if shouldHold {
      await withCheckedContinuation { continuation in
        lock.withLock { _heldComments = continuation }
      }
    }
    if let error = failure("comments") { throw error }
    let threads = ids.compactMap { threadID in
      ArtifactCommentThread.decode(.object(["id": .string(threadID), "body": .string(threadID)]))
    }
    return ArtifactComments(threads: threads, mayComment: mayComment)
  }

  func postArtifactComment(executable: URL, id: String, body: String, thread: String?)
    async throws
  {
    if let error = failure("comment") { throw error }
    lock.withLock { _posts += 1 }
  }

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
  var isHoldingText: Bool { lock.withLock { _heldText != nil } }

  func shift(fromOffset: Int, by: Int) { lock.withLock { _shift = (fromOffset, by) } }
  func holdText(id: String) { lock.withLock { _heldTextID = id } }

  func releaseText() {
    let held = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { _heldText = nil }
      return _heldText
    }
    held?.resume()
  }

  func artifactText(executable: URL, id: String) async throws -> ArtifactText {
    let shouldHold = lock.withLock { () -> Bool in
      defer { if _heldTextID == id { _heldTextID = nil } }
      return _heldTextID == id
    }
    if shouldHold {
      await withCheckedContinuation { continuation in
        lock.withLock { _heldText = continuation }
      }
    }
    if let error = failure("read") { throw error }
    return ArtifactText(content: "text of \(id) v\(headVersion)", version: headVersion, truncated: false)
  }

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
    if let error = failure("list") {
      lock.withLock { _queries.append(query) }
      throw error
    }
    let (shouldHold, total, shift, url, oddURL, head) = lock.withLock {
      () -> (Bool, Int, Int, String?, String?, Int) in
      _queries.append(query)
      let shift = _shift.map { query.offset >= $0.fromOffset ? $0.by : 0 } ?? 0
      return (
        _heldSearch != nil && _heldSearch == query.search, _total, shift, _rowURL, _oddRowURL,
        _headVersion
      )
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
      ArtifactRow(
        id: "a\(index - shift)", title: "\(query.search) \(index - shift)",
        url: index % 2 == 1 ? (oddURL ?? url) : url,
        headVersion: head)
    }
    return ArtifactPage(rows: rows, total: total, offset: query.offset)
  }
}

@MainActor
final class ArtifactsModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  func testReadAsTextDropsHTMLCommentsAuthorsLeaveInTheSource() {
    let source = """
      Intro.

      <!-- cs:changes -->
      ## State
      Hello <!-- note -->world and <!-- first --> kept <!-- second -->
      Use `a  b` <!-- note --> now
      <!-- spans
      two lines -->
      ````md
      ```
      <!-- inside a longer fence -->
      ````
      ```html
      <!-- literal example -->
      ```
      End.<!-- after -->
      """
    let text = ArtifactText.decode(.object(["content": .string(source)]))

    XCTAssertEqual(
      text.content,
      """
      Intro.

      ## State
      Hello world and kept\u{20}
      Use `a  b` now
      ````md
      ```
      <!-- inside a longer fence -->
      ````
      ```html
      <!-- literal example -->
      ```
      End.
      """)
  }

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

    cli.hold(search: "new")
    let olderPage = Task { await model.loadMore(executable: executable) }
    await waitUntil({ cli.isHolding }, "the load more never reached the CLI")
    model.searchTerm = "newer"
    model.searchTermChanged(executable: executable)
    XCTAssertFalse(model.hasMore, "Load more waits for the new term's first page")
    cli.release()
    await olderPage.value
    XCTAssertEqual(model.rows.count, ArtifactsModel.pageSize, "the old term's page never lands")
    let calls = cli.queries.count
    await model.loadMore(executable: executable)
    XCTAssertEqual(cli.queries.count, calls, "the new term is never paged from the old offset")
    model.cancelLoads()
  }

  func testARefreshKeepsThePagesLoadMoreAlreadyBrought() async throws {
    let cli = ArtifactsTestCLI()
    cli.total = 60
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.ensureLoaded(executable: executable)
    await model.loadMore(executable: executable)
    XCTAssertEqual(model.rows.count, 48)

    await model.refreshSharingInFlight(executable: executable)

    XCTAssertEqual(model.rows.count, 48, "a background refresh must not drop loaded pages")
    XCTAssertEqual(cli.queries.last.map { [$0.offset, $0.limit] }, [0, 48])
    XCTAssertEqual(model.nextOffset, 48)
    XCTAssertTrue(model.hasMore)
  }

  func testLoadMoreAdvancesByServerRowsEvenWhenAnInsertionRepeatsThem() async throws {
    let cli = ArtifactsTestCLI()
    cli.total = 48
    cli.shift(fromOffset: ArtifactsModel.pageSize, by: ArtifactsModel.pageSize)
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.ensureLoaded(executable: executable)

    await model.loadMore(executable: executable)

    XCTAssertEqual(model.rows.count, ArtifactsModel.pageSize, "repeated rows are not shown twice")
    XCTAssertEqual(model.nextOffset, 48)
    XCTAssertFalse(model.hasMore, "a page of repeats must not keep Load more alive")
    await model.loadMore(executable: executable)
    XCTAssertEqual(cli.queries.map(\.offset), [0, ArtifactsModel.pageSize])
  }

  func testASlowTextReadForOneArtifactDoesNotBlockTheNext() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    let first = ArtifactRow(id: "a_1", title: "First")
    let second = ArtifactRow(id: "a_2", title: "Second")
    cli.holdText(id: "a_1")
    await model.present(first, executable: executable)
    let slow = Task { await model.loadText(executable: executable) }
    await waitUntil({ cli.isHoldingText }, "the first read never reached the CLI")
    XCTAssertTrue(model.isLoadingText)

    await model.present(second, executable: executable)
    XCTAssertFalse(model.isLoadingText)
    await model.loadText(executable: executable)
    XCTAssertEqual(model.text?.content, "text of a_2 v1")

    cli.releaseText()
    await slow.value
    XCTAssertEqual(model.text?.content, "text of a_2 v1", "the first artifact's late text never lands")
    XCTAssertFalse(model.isLoadingText)
    XCTAssertFalse(model.isTextStale)

    await model.refresh(executable: executable)
    await model.present(model.rows[0], executable: executable)
    await model.loadText(executable: executable)
    XCTAssertFalse(model.isTextStale)
    cli.headVersion = 2
    await model.refresh(executable: executable)
    XCTAssertTrue(model.isTextStale, "a newer head reported by the list makes the text stale")
    await model.reloadNewerVersion(executable: executable)
    XCTAssertEqual(model.text?.version, 2)
    XCTAssertFalse(model.isTextStale)
  }

  func testDetailSectionsLoadAndFailIndependentlyAndCommentingFollowsMayComment() async throws {
    let cli = ArtifactsTestCLI()
    cli.commentsOpen = false
    cli.fail("show", with: .commandFailed(exitCode: 1, standardError: "show failed"))
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.present(ArtifactRow(id: "a_1", title: "Plan"), executable: executable)
    XCTAssertNotNil(model.detailError)
    XCTAssertTrue(model.versionsLoaded, "versions still show when the metadata failed")
    XCTAssertNotNil(model.comments)
    XCTAssertTrue(model.canComment, "may_comment from the server decides, not comments_open")

    cli.fail("show", with: nil)
    await model.reloadDetail(executable: executable)
    XCTAssertNil(model.detailError)
    XCTAssertEqual(model.detail?.commentsOpen, false)

    cli.fail("versions", with: .commandFailed(exitCode: 1, standardError: "versions failed"))
    await model.reloadVersions(executable: executable)
    XCTAssertNotNil(model.versionsError)
    XCTAssertNotNil(model.detail, "a failing section never blanks the others")

    cli.mayComment = false
    await model.reloadComments(executable: executable)
    XCTAssertFalse(model.canComment)
  }

  func testWatchFollowsTheServerAndReconcilesAPartialUnwatch() async throws {
    let cli = ArtifactsTestCLI()
    cli.watchIDs = ["w_1"]
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.present(ArtifactRow(id: "a_1", title: "Plan", isWatched: false), executable: executable)

    await model.toggleWatch(executable: executable)
    XCTAssertEqual(cli.watchMutations, 0, "already watched on the server, nothing is added")
    XCTAssertEqual(model.presentedRow?.isWatched, true)

    cli.watchIDs = ["w_1", "w_2"]
    cli.failingUnwatch = "w_2"
    await model.toggleWatch(executable: executable)
    XCTAssertNotNil(model.watchError)
    XCTAssertEqual(cli.watchIDs, ["w_2"])
    XCTAssertEqual(model.presentedRow?.isWatched, true, "one watch is left, so it is still watched")
  }

  func testLinksOpenOnlyOnTheWorkspacesReaderOrigin() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.ensureLoaded(executable: executable)
    await model.present(model.rows[0], executable: executable)
    XCTAssertEqual(model.linkReaderURL, "https://reader.example.com/p/s_1")

    cli.readerURL = "https://reader.example.com:8443/p/s_2"
    await model.reloadDetail(executable: executable)
    XCTAssertNil(model.linkReaderURL, "a reader origin other than the workspace's is never trusted")

    cli.rowURL = "https://reader2.example.com/p/s_0"
    cli.readerURL = "https://reader2.example.com/p/s_3"
    await model.refresh(executable: executable)
    await model.reloadDetail(executable: executable)
    XCTAssertEqual(
      model.linkReaderURL, "https://reader2.example.com/p/s_3",
      "a server list that agrees on a new reader origin moves the trust there")

    cli.rowURL = "https://reader3.example.com/p/s_0"
    cli.oddRowURL = "https://elsewhere.example.org/p/s_0"
    cli.readerURL = "https://reader3.example.com/p/s_4"
    await model.refresh(executable: executable)
    await model.reloadDetail(executable: executable)
    XCTAssertNil(model.linkReaderURL, "mixed reader origins keep the previous trust")
  }

  func testEachDetailSectionShowsAsSoonAsItsOwnCallReturns() async throws {
    let cli = ArtifactsTestCLI()
    cli.holdVersions()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    let opening = Task {
      await model.present(ArtifactRow(id: "a_1", title: "Plan"), executable: executable)
    }
    await waitUntil(
      { model.detail != nil && model.comments != nil && cli.isHoldingVersions },
      "metadata and comments waited for the versions call")
    XCTAssertFalse(model.versionsLoaded)
    cli.releaseVersions()
    await opening.value
    XCTAssertTrue(model.versionsLoaded)
  }

  func testTheMostRecentlyFetchedHeadWinsEvenWhenItMovesBack() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.ensureLoaded(executable: executable)
    await model.present(model.rows[0], executable: executable)
    await model.loadText(executable: executable)
    XCTAssertFalse(model.isTextStale)

    cli.headVersion = 5
    cli.hold(search: "")
    let slowList = Task { await model.refresh(executable: executable) }
    await waitUntil({ cli.isHolding }, "the list refresh never reached the CLI")
    cli.headVersion = 2
    await model.reloadDetail(executable: executable)
    cli.release()
    await slowList.value
    XCTAssertEqual(model.currentHeadVersion, 2, "an older list answer never outranks a newer detail")
    XCTAssertTrue(model.isTextStale)
    await model.reloadNewerVersion(executable: executable)
    XCTAssertFalse(model.isTextStale)

    cli.headVersion = 1
    await model.refresh(executable: executable)
    XCTAssertEqual(model.currentHeadVersion, 1, "a pinned head may move back")
    XCTAssertTrue(model.isTextStale)
    await model.loadText(executable: executable)
    XCTAssertFalse(model.isTextStale, "the warning clears once the text matches the head")
  }

  func testAPostedCommentCountsAsPostedEvenWhenTheReloadFails() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.present(ArtifactRow(id: "a_1", title: "Plan"), executable: executable)
    cli.fail("comments", with: .commandFailed(exitCode: 1, standardError: "timeout"))

    let posted = await model.postComment("Looks good", thread: nil, executable: executable)

    XCTAssertTrue(posted, "the draft is cleared, so a retry cannot post it twice")
    XCTAssertEqual(cli.posts, 1)
    XCTAssertNil(model.commentError)
    XCTAssertTrue(model.commentsReloadFailed)
    cli.fail("comments", with: nil)
    await model.reloadComments(executable: executable)
    XCTAssertFalse(model.commentsReloadFailed)
    XCTAssertEqual(cli.posts, 1)
  }

  func testDetailActionsHandAnExpiredSignInToTheAccount() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    var forwarded: [String] = []
    model.onAuthenticationFailure = { error in
      if case AgnesCLIError.typed(let code, _) = error { forwarded.append(code) }
    }
    await model.present(ArtifactRow(id: "a_1", title: "Plan"), executable: executable)
    let expired = AgnesCLIError.typed(code: AgnesCLIError.credentialExpiredCode, message: "expired")
    cli.fail("read", with: expired)
    cli.fail("comment", with: expired)

    await model.loadText(executable: executable)
    _ = await model.postComment("Hi", thread: nil, executable: executable)
    await model.toggleWatch(executable: executable)

    XCTAssertEqual(forwarded.count, 2)
    cli.fail("comment", with: nil)
    cli.fail("comments", with: expired)
    _ = await model.postComment("Hi", thread: nil, executable: executable)
    XCTAssertEqual(forwarded.count, 3)
  }

  func testAFailedLoadOfANewSelectionDropsTheOldSelectionsCards() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.ensureLoaded(executable: executable)
    cli.fail("list", with: .commandFailed(exitCode: 1, standardError: "boom"))

    await model.refresh(executable: executable)
    XCTAssertEqual(model.rows.count, ArtifactsModel.pageSize, "the same query keeps its cards")
    XCTAssertTrue(model.hasLoaded)

    await model.setView(.mine, executable: executable)
    XCTAssertTrue(model.rows.isEmpty, "All I can see cards never show under My work")
    XCTAssertFalse(model.hasLoaded)
    guard case .failed = model.listState else { return XCTFail("\(model.listState)") }

    cli.fail("list", with: nil)
    cli.total = 0
    await model.refresh(executable: executable)
    XCTAssertEqual(model.listState, .empty)
    cli.fail("list", with: .commandFailed(exitCode: 1, standardError: "boom"))
    await model.refresh(executable: executable)
    guard case .failed = model.listState else {
      return XCTFail("a failed refresh of an empty list shows the error, not \(model.listState)")
    }
    XCTAssertFalse(model.isEmptyCollection)
  }

  func testASlowerEarlierCommentReloadNeverOverwritesANewerOne() async throws {
    let cli = ArtifactsTestCLI()
    let model = ArtifactsModel(cli: cli, probe: CLIFeatureProbe())
    await model.present(ArtifactRow(id: "a_1", title: "Plan"), executable: executable)
    cli.commentThreadIDs = ["old"]
    cli.fail("comments", with: .commandFailed(exitCode: 1, standardError: "slow"))
    cli.holdCommentCall(2)
    let slow = Task { await model.reloadComments(executable: executable) }
    await waitUntil({ cli.isHoldingComments }, "the first reload never reached the CLI")
    XCTAssertTrue(model.isReloadingComments)

    cli.fail("comments", with: nil)
    cli.commentThreadIDs = ["old", "new"]
    let newer = Task { await model.reloadComments(executable: executable) }
    await waitUntil({ !model.isReloadingComments }, "the newer reload never finished")
    await newer.value
    cli.fail("comments", with: .commandFailed(exitCode: 1, standardError: "slow"))
    cli.releaseComments()
    await slow.value

    XCTAssertEqual(model.comments?.threads.map(\.id), ["old", "new"])
    XCTAssertFalse(model.commentsReloadFailed, "a stale failure never brings the banner back")
    XCTAssertNil(model.commentsError)
    XCTAssertFalse(model.isReloadingComments)
  }
}
