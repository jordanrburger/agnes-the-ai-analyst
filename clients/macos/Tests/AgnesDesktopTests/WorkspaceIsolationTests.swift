import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

/// A workspace change (sign-out, a different account, a different instance)
/// must leave nothing of the previous workspace on screen, and no work
/// started under it may land afterwards.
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

  // MARK: - Rail search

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

  /// A term submitted while an earlier search is still running supersedes
  /// it: the later term's results are shown, and the earlier completion is
  /// dropped whenever it lands.
  func testTheLatestSubmittedSearchWinsOverAnEarlierSlowerOne() async throws {
    let cli = ChatTestCLI()
    cli.searchResult = .success(try searchFixture())
    let (app, _, coordinator) = makeWorld(cli: cli)
    defer { withExtendedLifetime(coordinator) {} }
    cli.blockNext("search")
    app.railSearchTerm = "finance"
    async let first: Void = app.runSearch(executable: executable)
    await cli.waitUntilBlocked("search")

    app.railSearchTerm = "marketing"
    await app.runSearch(executable: executable)
    XCTAssertNotNil(app.searchResults, "the later term must not be dropped")
    XCTAssertFalse(app.isSearching)

    cli.searchResult = .failure(AgnesCLIError.invalidJSON("finance"))
    cli.resume("search")
    await first
    XCTAssertNotNil(app.searchResults)
    XCTAssertNil(app.searchError, "the superseded search's answer must be dropped")
    XCTAssertFalse(app.isSearching)
  }

  // MARK: - Late records from the previous workspace's chat child

  private static let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.102.0",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """

  private static func session(_ id: String) -> String {
    """
    {"type":"SESSION","op_id":null,"session_id":"\(id)","agent_id":"a1",\
    "agent_slug":"bot","state":"active","resumed":false,"messages":[],\
    "history_truncated":false}
    """
  }

  private func connect(_ chat: ChatModel, runner: FakeChatSessionRunner, sessionID: String) async {
    async let opened: Void = chat.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    runner.emitLine(Self.hello)
    runner.emitLine(Self.session(sessionID))
    await opened
  }

  /// Records the old child had already written when the workspace changed
  /// — a second SESSION, an answer, and CLI_EXIT naming another session —
  /// are still queued behind the switch. None may write into the new
  /// workspace's (emptied) chat state.
  func testLateSessionMessageAndExitRecordsNeverRepopulateTheNewWorkspace() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    runner.stderrText = "old workspace stderr"
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connect(chat, runner: runner, sessionID: "wsA-1")
    XCTAssertTrue(chat.isConnected)

    // Queued, not yet applied: nothing below suspends before the switch.
    runner.emitLine(Self.session("wsA-9"))
    runner.emitLine(
      #"{"type":"EVENT","op_id":"t1","sse_id":"s1:4","event":{"type":"TEXT_MESSAGE_END","content":"late answer"}}"#
    )
    runner.emitLine(
      #"{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"wsA-7"}"#)
    chat.invalidateWorkspace()

    XCTAssertFalse(chat.isConnected, "the old child is no longer this workspace's connection")
    await runner.waitUntilShutdownCalled()
    for _ in 0..<50 { await Task.yield() }
    try? await Task.sleep(nanoseconds: 50_000_000)

    XCTAssertNil(chat.selectedConversationID)
    XCTAssertNil(chat.sessionInfo)
    XCTAssertTrue(chat.conversations.isEmpty, "\(chat.conversations.map(\.id))")
    XCTAssertTrue(chat.states.isEmpty, "\(Array(chat.states.keys))")
    XCTAssertFalse(chat.isConnected)
  }

  /// A workspace change while a chat child is still being spawned — before
  /// the runner has handed back its connection — must still terminate that
  /// child once it exists, and nothing it later says may be published.
  func testAWorkspaceChangeDuringStartupTerminatesTheStartingChild() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    runner.holdNextStart()
    async let opened: Void = chat.openNew(agentSlug: "bot")
    await runner.waitUntilStartIsHeld()

    chat.invalidateWorkspace()
    runner.releaseStart()
    // The child comes up and completes its handshake after the switch.
    await runner.waitUntilStarted()
    runner.emitLine(Self.hello)
    runner.emitLine(Self.session("wsA-late"))
    await waitUntil(
      { !runner.shutdownCalls().isEmpty }, timeout: 1,
      "the starting child must be terminated at once, not left running")
    await opened

    XCTAssertFalse(chat.isConnected)
    XCTAssertNil(chat.selectedConversationID)
    XCTAssertTrue(chat.states.isEmpty, "\(Array(chat.states.keys))")
  }

  /// A conversation switch already detaching the old child when the
  /// workspace changes is cancelled: it named the previous workspace's
  /// conversation, so no child may be launched for it.
  func testAPendingTransitionIsCancelledByAWorkspaceChange() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connect(chat, runner: runner, sessionID: "wsA-1")
    runner.shutdownDelay = 0.2

    async let switched: Void = chat.select(conversationID: "wsA-2")
    await runner.waitUntilShutdownCalled()
    chat.invalidateWorkspace()
    await switched

    XCTAssertEqual(runner.startCount, 1, "no child may be launched for the old workspace")
    XCTAssertNil(chat.selectedConversationID)
    XCTAssertTrue(chat.states.isEmpty, "\(Array(chat.states.keys))")
  }

  // MARK: - The composer's agent roster

  private func cards(_ slug: String) throws -> [AgentCard] {
    try AgnesCLIOutputParser.parseAgentCards(
      """
      {"data": [{"id": "\(slug)-id", "slug": "\(slug)", "name": "\(slug)", "status": "ready",
        "counts": {"knowledge": 0, "tools": 0, "surfaces": 0},
        "ownership": {"kind": "default"},
        "management": {"edit": {"available": false}, "delete": {"available": false}}}]}
      """)
  }

  func testAWorkspaceChangeReloadsTheAgentRosterThroughTheCoordinator() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(try cards("a-default"))
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    let account = AccountModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli), chat: chat)
    coordinator.attach()
    await chat.refreshAgentCards()
    XCTAssertEqual(chat.defaultAgentSlug, "a-default")

    cli.agentCardsResult = .success(try cards("b-default"))
    account.onWorkspaceChangedForTesting(workspaceB)
    XCTAssertTrue(chat.agentCards.isEmpty)
    await coordinator.refreshAll(reason: .workspaceChanged, executable: executable)

    XCTAssertEqual(chat.defaultAgentSlug, "b-default", "the roster must be reloaded, not left empty")
  }

  func testAnAgentRosterFetchStartedBeforeAWorkspaceChangeNeverLands() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(try cards("a-default"))
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    cli.blockNextAgentCards()
    async let fetched: Void = chat.refreshAgentCards()
    await cli.waitUntilAgentCardsIsBlocked()
    chat.invalidateWorkspace()
    cli.resumeAgentCards()
    await fetched
    XCTAssertTrue(chat.agentCards.isEmpty, "workspace A's roster must not land in B")
  }

  // MARK: - The Files drawer follows its conversation

  private func files(_ name: String) throws -> [ConversationFile] {
    try AgnesCLIOutputParser.parseConversationFiles(
      #"{"files": [{"path": "workspace/\#(name)", "name": "\#(name)", "size_bytes": 1}], "truncated": false}"#)
  }

  /// A listing for conversation A that is still running when the user
  /// switches to B, and lands after B's own listing, must not replace B's
  /// files; a download then targets B.
  func testAFileListingForThePreviousConversationNeverLandsInTheNextOne() async throws {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    cli.setFiles(try files("a.csv"), forConversation: "A")
    cli.setFiles(try files("b.csv"), forConversation: "B")
    await connect(chat, runner: runner, sessionID: "A")

    cli.blockNext("conversationFilesPage")
    async let listingA: Void = chat.refreshFiles(executable: executable)
    await cli.waitUntilBlocked("conversationFilesPage")

    async let switched: Void = chat.select(conversationID: "B")
    await runner.waitUntilStartCount(atLeast: 2)
    await runner.waitUntilStarted()
    runner.emitLine(Self.hello)
    runner.emitLine(Self.session("B"))
    await switched
    XCTAssertEqual(chat.sessionInfo?.sessionID, "B")

    await chat.refreshFiles(executable: executable)
    XCTAssertEqual(chat.sessionFiles.map(\.name), ["b.csv"])

    cli.resume("conversationFilesPage")
    await listingA
    XCTAssertEqual(chat.sessionFiles.map(\.name), ["b.csv"], "A's late listing must be dropped")

    let file = try XCTUnwrap(chat.sessionFiles.first)
    await chat.download(
      file: file, to: URL(fileURLWithPath: "/tmp/b.csv"), executable: executable)
    XCTAssertEqual(cli.downloadCalls.map(\.conversationID), ["B"])
  }

  /// A file row listed for A must never be downloaded as a file of B.
  func testADownloadOfAFileListedForAnotherConversationIsRefused() async throws {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    cli.setFiles(try files("a.csv"), forConversation: "A")
    await connect(chat, runner: runner, sessionID: "A")
    await chat.refreshFiles(executable: executable)
    let fileOfA = try XCTUnwrap(chat.sessionFiles.first)

    async let switched: Void = chat.select(conversationID: "B")
    await runner.waitUntilStartCount(atLeast: 2)
    await runner.waitUntilStarted()
    runner.emitLine(Self.hello)
    runner.emitLine(Self.session("B"))
    await switched

    await chat.download(
      file: fileOfA, to: URL(fileURLWithPath: "/tmp/a.csv"), executable: executable)
    XCTAssertTrue(cli.downloadCalls.isEmpty, "\(cli.downloadCalls.map(\.conversationID))")
  }

  // MARK: - Archive state of the open conversation

  /// Archiving the open conversation elsewhere makes it read-only;
  /// unarchiving it again must make it sendable again, without reconnecting.
  func testUnarchivingTheOpenConversationLiftsReadOnly() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connect(chat, runner: runner, sessionID: "s1")

    chat.reconcileSelectedConversation(with: [ConversationRow(id: "s1", agentID: "a1", archived: true)])
    XCTAssertTrue(chat.currentState.isReadOnly)

    chat.reconcileSelectedConversation(with: [ConversationRow(id: "s1", agentID: "a1", archived: false)])
    XCTAssertFalse(chat.currentState.isReadOnly, "an unarchived conversation must be sendable again")
    chat.setDraft("hello")
    XCTAssertTrue(chat.canSend, chat.sendBlockedReason ?? "")
  }

  // MARK: - A deleted conversation's teardown targets only that conversation

  /// The refresh that finds the open conversation deleted lands while the
  /// user is already switching to another one; its delayed teardown must
  /// not disconnect the conversation the user switched to.
  func testADeletionDetectedDuringASwitchLeavesTheNewConversationConnected() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connect(chat, runner: runner, sessionID: "A")
    runner.shutdownDelay = 0.1

    async let switched: Void = chat.select(conversationID: "B")
    await runner.waitUntilShutdownCalled()
    chat.reconcileSelectedConversation(with: [])
    let deadline = Date().addingTimeInterval(2)
    while runner.startCount < 2, Date() < deadline {
      try? await Task.sleep(nanoseconds: 5_000_000)
    }
    guard runner.startCount >= 2 else {
      await switched
      return XCTFail("the switch to B must still launch B")
    }
    await runner.waitUntilStarted()
    runner.emitLine(Self.hello)
    runner.emitLine(Self.session("B"))
    await switched
    try? await Task.sleep(nanoseconds: 300_000_000)

    XCTAssertEqual(chat.selectedConversationID, "B")
    XCTAssertTrue(chat.isConnected, "B must stay connected")
    XCTAssertEqual(runner.shutdownCalls().count, 1, "only A was shut down")
  }

  /// Same for a delete the user made on the Chats page.
  func testALocalDeleteDuringASwitchLeavesTheNewConversationConnected() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connect(chat, runner: runner, sessionID: "A")
    runner.shutdownDelay = 0.1

    async let switched: Void = chat.select(conversationID: "B")
    await runner.waitUntilShutdownCalled()
    chat.reconcileLocallyDeletedConversation("A")
    let deadline = Date().addingTimeInterval(2)
    while runner.startCount < 2, Date() < deadline {
      try? await Task.sleep(nanoseconds: 5_000_000)
    }
    guard runner.startCount >= 2 else {
      await switched
      return XCTFail("the switch to B must still launch B")
    }
    await runner.waitUntilStarted()
    runner.emitLine(Self.hello)
    runner.emitLine(Self.session("B"))
    await switched
    try? await Task.sleep(nanoseconds: 300_000_000)

    XCTAssertEqual(chat.selectedConversationID, "B")
    XCTAssertTrue(chat.isConnected, "B must stay connected")
  }

  // MARK: - Copy transcript

  /// A transcript still being fetched when the workspace changes must not
  /// reach the clipboard afterwards — neither its text nor its error — and
  /// must not block copying in the new workspace.
  func testATranscriptFetchedAcrossAWorkspaceChangeIsNotReturned() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connect(chat, runner: runner, sessionID: "wsA-1")
    cli.transcriptMarkdownResult = .success("# workspace A transcript")
    cli.blockNext("chatTranscriptMarkdown")
    async let copied: String? = chat.copyTranscript(executable: executable)
    await cli.waitUntilBlocked("chatTranscriptMarkdown")

    chat.invalidateWorkspace()
    XCTAssertFalse(chat.isCopyingTranscript)
    cli.resume("chatTranscriptMarkdown")
    let markdown = await copied

    XCTAssertNil(markdown, "workspace A's transcript must not reach the clipboard")
    XCTAssertNil(chat.filesError)
  }

  /// A transcript fetched for a conversation the user has since left is
  /// dropped the same way.
  func testATranscriptForAConversationNoLongerOpenIsNotReturned() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connect(chat, runner: runner, sessionID: "A")
    cli.transcriptMarkdownResult = .success("# A")
    cli.blockNext("chatTranscriptMarkdown")
    async let copied: String? = chat.copyTranscript(executable: executable)
    await cli.waitUntilBlocked("chatTranscriptMarkdown")

    async let switched: Void = chat.select(conversationID: "B")
    await runner.waitUntilStartCount(atLeast: 2)
    await runner.waitUntilStarted()
    runner.emitLine(Self.hello)
    runner.emitLine(Self.session("B"))
    await switched
    cli.resume("chatTranscriptMarkdown")

    let markdown = await copied
    XCTAssertNil(markdown)
  }
}
