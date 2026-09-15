import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class RefreshCoordinatorTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  /// Spec 3.9: the interval is a named constant, default 60 s.
  func testTheTimerIntervalIsNamedAndSixtySeconds() {
    XCTAssertEqual(RefreshCoordinator.visibleRefreshInterval, 60)
  }

  /// Spec 3.9: a workspace change "drops the cache before any refresh".
  func testWorkspaceChangeInvalidatesEveryCacheBeforeRefreshing() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(
      try AgnesCLIOutputParser.parseLibraryList(CLIFixture.text("handauthored_library_list")))
    let library = LibraryBrowseModel(cli: cli)
    await library.refresh(executable: executable)
    XCTAssertNotNil(library.model)

    let account = AccountModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: account, library: library, agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }))
    coordinator.attach()

    var invalidatedBeforeRefresh = false
    cli.onLibraryList = { invalidatedBeforeRefresh = (library.model == nil) }
    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "u_2", instanceId: "i_9"))
    await coordinator.refreshAll(reason: .workspaceChanged, executable: executable)

    XCTAssertTrue(invalidatedBeforeRefresh, "the cache must be dropped before the refresh runs")
  }

  /// A change observed through `AccountModel.onWorkspaceChanged` (attach()'s
  /// own handler) is honoured even on a LATER call whose own `reason` is not
  /// `.workspaceChanged` — the flag is sticky until consumed, not tied to
  /// the specific call that happens to run right after it.
  func testAPendingWorkspaceChangeInvalidatesTheNextRefreshRegardlessOfItsOwnReason() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(
      try AgnesCLIOutputParser.parseLibraryList(CLIFixture.text("handauthored_library_list")))
    let library = LibraryBrowseModel(cli: cli)
    await library.refresh(executable: executable)
    XCTAssertNotNil(library.model)

    let account = AccountModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: account, library: library, agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }))
    coordinator.attach()

    var invalidatedBeforeRefresh = false
    cli.onLibraryList = { invalidatedBeforeRefresh = (library.model == nil) }
    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "u_3", instanceId: "i_3"))
    await coordinator.refreshAll(reason: .foreground, executable: executable)

    XCTAssertTrue(
      invalidatedBeforeRefresh,
      "a pending workspace change must invalidate the very next refresh, whatever its reason")
  }

  /// A rename or delete on the Chats page reconciles the currently open
  /// conversation immediately through the coordinator's own wiring —
  /// without waiting for the next scheduled refresh (spec 3.9;
  /// `ChatsBrowseModel.onConversationDeleted`/`onConversationRenamed`, wired
  /// here for the first time).
  func testAChatsPageRenameAndDeleteReconcileTheOpenConversationThroughTheCoordinator() {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    chat.conversations = [
      ConversationRow(id: "s1", title: "Old title"), ConversationRow(id: "s2", title: "Other"),
    ]
    chat.selectConversationForTesting("s1")

    let chats = ChatsBrowseModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: chats, dashboard: ChatDashboardModel(cli: cli),
      chat: chat)
    coordinator.attach()

    chats.onConversationRenamed?(ConversationRow(id: "s1", title: "New title"))
    XCTAssertEqual(chat.conversations.first { $0.id == "s1" }?.title, "New title")
    XCTAssertNil(chat.deletedElsewhereNotice)

    chats.onConversationDeleted?("s1")
    XCTAssertEqual(chat.deletedElsewhereNotice, Vocabulary.chatDeletedOnTheWeb)
    XCTAssertNil(chat.conversations.first { $0.id == "s1" })
    XCTAssertNotNil(chat.conversations.first { $0.id == "s2" }, "an unrelated row must survive")
  }

  /// Spec 3.9 / Task 4 review, Minor 10: a Library membership mutation must
  /// refresh the list through the SAME coordinator so counts (and every
  /// other screen the coordinator owns) never lag behind — not just fire a
  /// callback nothing answers.
  func testALibraryMutationRefreshesThroughTheCoordinatorSoCountsNeverLag() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [
      .success(try AgnesCLIOutputParser.parseLibraryList(CLIFixture.text("handauthored_library_list")))
    ]
    let library = LibraryBrowseModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: AccountModel(cli: cli), library: library, agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }))
    coordinator.attach()
    await coordinator.refreshAll(reason: .foreground, executable: executable)
    let queriesBeforeMutation = cli.libraryQueries.count

    let row = try XCTUnwrap(library.model?.tabs.first?.sections.first?.rows.first)
    cli.libraryMutateResult = .success(
      try AgnesCLIOutputParser.parseLibraryRow(
        #"""
        {"key":"\#(row.key)","kind":"\#(row.kind)","id":"\#(row.id)","name":"Renamed",
         "owner":{"kind":"me","label":"You","is_me":true},
         "sharing":{"kind":"private","label":"Private"},
         "access":{"member":true,"requirement":"available","label":"Your agents use this",
           "actions":{"add":{"available":false,"reason":"already_member"},
                      "remove":{"available":true,"reason":"not_required","label":"Remove"}}}}
        """#))
    await library.add(row, executable: executable)

    // `add()` fires `onMembershipChanged` synchronously; the coordinator's
    // handler spawns a fire-and-forget refresh `Task` — wait for its effect
    // rather than asserting immediately after `add()` returns.
    await waitUntil { cli.libraryQueries.count > queriesBeforeMutation }
  }

  /// Spec 3.9: a conversation renamed on the web updates the open title; one
  /// deleted on the web shows the note and disconnects.
  func testSelectedConversationIsReconciledAgainstTheRefreshedRows() async throws {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    chat.conversations = [ConversationRow(id: "s1", title: "Old title")]
    chat.selectConversationForTesting("s1")

    chat.reconcileSelectedConversation(with: [ConversationRow(id: "s1", title: "New title")])
    XCTAssertEqual(chat.conversations.first?.title, "New title")
    XCTAssertNil(chat.deletedElsewhereNotice)

    chat.reconcileSelectedConversation(with: [])
    XCTAssertEqual(chat.deletedElsewhereNotice, Vocabulary.chatDeletedOnTheWeb)
    XCTAssertFalse(chat.isConnected)
  }

  /// Spec 3.9: a turn started on the web surfaces as the server's 409.
  func testTheServers409RendersTheAnsweringElsewhereWording() {
    XCTAssertEqual(
      ChatModel.rejectionText(code: "conversation_busy"), Vocabulary.chatAnsweringElsewhere)
  }

  /// Every other rejection code still gets a general, named fallback rather
  /// than a raw wire code.
  func testAnyOtherRejectionCodeGetsTheGeneralFallbackWording() {
    XCTAssertEqual(
      ChatModel.rejectionText(code: "validation_error"), Vocabulary.chatSendRejected)
  }

  /// Task 5 review, 14c: the Agents "Chat" action is a testable model method,
  /// not logic buried in a SwiftUI button closure — it switches the rail to
  /// Chat and opens a new conversation with the tapped agent.
  func testOpenChatSwitchesToChatAndOpensANewConversationWithTheAgent() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    let app = AppModel(cli: cli)
    app.selectedDestination = .library

    async let opened: Void = app.openChat(agentSlug: "bot", chat: chat)
    await runner.waitUntilStarted()
    runner.emitLine(
      """
      {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.102.0",\
      "capabilities":["send","cancel","upload","history","delete","exit"],\
      "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
      "message_content_bytes":262144,"event_payload_bytes":4194304}}
      """)
    runner.emitLine(
      """
      {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
      "state":"active","resumed":false,"messages":[],"history_truncated":false}
      """)
    await opened

    XCTAssertEqual(app.selectedDestination, .chat)
    XCTAssertEqual(chat.lastLaunch?.arguments, ["chat", "--agent", "bot", "--jsonl"])
  }
}
