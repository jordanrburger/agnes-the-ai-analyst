import Foundation
import XCTest

@testable import AgnesDesktop

/// A `RefreshScheduling` double that suspends on every `sleep(_:)` call
/// until the test explicitly `tick()`s it — the same
/// suspend-until-released shape `ChatTestCLI`'s `blockNextLibraryList` /
/// `resumeLibraryList` already use, applied to the timer's clock instead of
/// a CLI call (Fix round 1, Important 2: no test may depend on the real
/// wall clock).
final class TestRefreshScheduler: RefreshScheduling, @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: CheckedContinuation<Void, Never>?
  private var _sleepCallCount = 0
  private var _lastRequestedSeconds: TimeInterval?

  var sleepCallCount: Int { lock.withLock { _sleepCallCount } }
  var lastRequestedSeconds: TimeInterval? { lock.withLock { _lastRequestedSeconds } }

  func sleep(_ seconds: TimeInterval) async {
    lock.withLock {
      _sleepCallCount += 1
      _lastRequestedSeconds = seconds
    }
    // `withTaskCancellationHandler`: the real `Task.sleep` responds to
    // cancellation immediately, which is exactly what `stopTimer()`
    // (cancelling the loop's `Task` while it is suspended here) relies on
    // — without this, cancelling a suspended `sleep()` would leak the
    // continuation forever instead of letting the loop observe
    // `Task.isCancelled` and unwind.
    await withTaskCancellationHandler {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        lock.withLock { self.continuation = continuation }
      }
    } onCancel: {
      let continuation = lock.withLock { () -> CheckedContinuation<Void, Never>? in
        defer { self.continuation = nil }
        return self.continuation
      }
      continuation?.resume()
    }
  }

  /// Releases exactly one pending `sleep(_:)` call, if one is currently
  /// suspended; a no-op otherwise (e.g. the timer already stopped).
  func tick() {
    let continuation = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { self.continuation = nil }
      return self.continuation
    }
    continuation?.resume()
  }

  func waitUntilSleeping(maxAttempts: Int = 10_000) async {
    var attempts = 0
    while lock.withLock({ continuation == nil }), attempts < maxAttempts {
      await Task.yield()
      attempts += 1
    }
  }
}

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

    // Fix round 1, Important 6 (ruling): a delete FROM THE CHATS PAGE is
    // the desktop's own action — reconciled silently, never the "deleted
    // on the web" wording, which is reserved for a refresh that finds the
    // row gone server-side.
    chats.onConversationDeleted?("s1")
    XCTAssertNil(chat.deletedElsewhereNotice, "the desktop's own delete must not read as a web event")
    XCTAssertNil(chat.conversations.first { $0.id == "s1" })
    XCTAssertNotNil(chat.conversations.first { $0.id == "s2" }, "an unrelated row must survive")
    XCTAssertFalse(chat.isConnected, "the open conversation still disconnects")
  }

  /// Fix round 1, Minor 8: a rename arriving for a row `chat.conversations`
  /// does not know about (e.g. one only ever seen through the Chats page's
  /// archived filter) must not be inserted, newly, at the head of the
  /// rail's active list.
  func testAChatsPageRenameForAnUnknownRowIsNotInsertedIntoTheRail() {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    chat.conversations = [ConversationRow(id: "s2", title: "Other")]
    let chats = ChatsBrowseModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: chats, dashboard: ChatDashboardModel(cli: cli),
      chat: chat)
    coordinator.attach()

    chats.onConversationRenamed?(ConversationRow(id: "unknown-archived", title: "Renamed"))

    XCTAssertEqual(chat.conversations.map(\.id), ["s2"])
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

  // MARK: - Critical 1: reconciliation against a fresh `--all` fetch

  private func coordinator(cli: ChatTestCLI, chat: ChatModel) -> RefreshCoordinator {
    RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: ChatsBrowseModel(cli: cli),
      dashboard: ChatDashboardModel(cli: cli), chat: chat)
  }

  /// Fix round 1, Critical 1: a rename on the web is picked up by a real
  /// sweep — not by handing `reconcileSelectedConversation` a hand-built
  /// array — because the coordinator fetches a fresh `--all` listing and
  /// reconciles against THAT.
  func testASweepPicksUpARenameFromAFreshAllListing() async {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    chat.conversations = [ConversationRow(id: "s1", title: "Old title")]
    chat.selectConversationForTesting("s1")
    cli.setSessions([ConversationRow(id: "s1", title: "Old title")], forScope: .active)
    cli.setSessions([ConversationRow(id: "s1", title: "Renamed on the web")], forScope: .all)

    await coordinator(cli: cli, chat: chat).refreshAll(reason: .foreground, executable: executable)

    XCTAssertEqual(chat.conversations.first { $0.id == "s1" }?.title, "Renamed on the web")
    XCTAssertNil(chat.deletedElsewhereNotice)
  }

  /// Fix round 1, Critical 1: an id absent from `--active` but PRESENT (with
  /// `archived: true`) in `--all` is an archive, never the "deleted on the
  /// web" wording — the whole point of fetching `--all` instead of trusting
  /// `--active`'s own absence.
  func testASweepDistinguishesAnArchivedConversationFromADeletedOne() async {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    chat.conversations = [ConversationRow(id: "s1", title: "Old title")]
    chat.selectConversationForTesting("s1")
    cli.setSessions([], forScope: .active)
    cli.setSessions([ConversationRow(id: "s1", title: "Old title", archived: true)], forScope: .all)

    await coordinator(cli: cli, chat: chat).refreshAll(reason: .foreground, executable: executable)

    XCTAssertNil(chat.deletedElsewhereNotice, "an archived row must never read as deleted")
    XCTAssertTrue(chat.state(for: "s1").isReadOnly, "an archived conversation cannot be resumed")
  }

  /// Fix round 1, Critical 1: an id absent from BOTH `--active` and `--all`
  /// is a genuine delete — the note and a graceful disconnect.
  func testASweepShowsTheDeletedNoticeOnlyWhenAllScopesAgreeTheRowIsGone() async {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    chat.conversations = [ConversationRow(id: "s1", title: "Old title")]
    chat.selectConversationForTesting("s1")
    cli.setSessions([], forScope: .active)
    cli.setSessions([], forScope: .all)

    await coordinator(cli: cli, chat: chat).refreshAll(reason: .foreground, executable: executable)

    XCTAssertEqual(chat.deletedElsewhereNotice, Vocabulary.chatDeletedOnTheWeb)
    XCTAssertFalse(chat.isConnected)
  }

  // MARK: - Critical 2: a workspace change drops the chat directory

  /// Fix round 1, Critical 2: the drop happens SYNCHRONOUSLY inside the
  /// `onWorkspaceChanged` handler `attach()` installs — visible before any
  /// `await`, not merely before the NEXT `refreshAll` gets around to it.
  func testWorkspaceChangeDropsTheChatDirectorySynchronouslyInTheHandler() {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    chat.conversations = [ConversationRow(id: "wsA-1")]
    chat.agents = [AgentRow(id: "a1", slug: "bot", name: "Bot")]
    let account = AccountModel(cli: cli)
    let realCoordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli), chat: chat)
    realCoordinator.attach()

    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "b", instanceId: "b"))

    XCTAssertTrue(chat.conversations.isEmpty, "conversations must already be gone")
    XCTAssertTrue(chat.agents.isEmpty, "agents must already be gone")
  }

  /// Fix round 1, Critical 2 (the required end-to-end case): a workspace A
  /// row must never survive into workspace B's list, even after a full
  /// sweep.
  func testWorkspaceChangeNeverLetsWorkspaceARowsSurviveIntoWorkspaceB() async {
    let cli = ChatTestCLI()
    cli.sessions = [ConversationRow(id: "wsA-1")]
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    await chat.refreshConversations()
    XCTAssertEqual(chat.conversations.map(\.id), ["wsA-1"])

    let account = AccountModel(cli: cli)
    let realCoordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli), chat: chat)
    realCoordinator.attach()

    cli.sessions = [ConversationRow(id: "wsB-1")]
    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "b", instanceId: "b"))
    XCTAssertTrue(chat.conversations.isEmpty, "workspace A's rows must be gone before any refresh runs")

    await realCoordinator.refreshAll(reason: .foreground, executable: executable)
    XCTAssertEqual(
      chat.conversations.map(\.id), ["wsB-1"], "only workspace B's rows may remain")
  }

  // MARK: - Important 4: the 409 also refreshes

  /// Fix round 1, Important 4: "…with a refresh" — a `conversation_busy`
  /// CLI_ERROR on a send must also re-fetch the conversation listing, not
  /// only render the wording.
  func testTheServers409AlsoRefreshesTheConversationListing() async throws {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    async let opened: Void = chat.openNew(agentSlug: "bot")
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

    let callsBeforeRejection = cli.listChatSessionsCallCount
    chat.setDraft("hello")
    await chat.send()
    let opID = try XCTUnwrap(chat.turn.opID)
    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(opID)","op":"send","code":"conversation_busy","message":"answering elsewhere"}"#
    )

    await waitUntil { cli.listChatSessionsCallCount > callsBeforeRejection }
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

  // MARK: - Important 2: the injected scheduler

  /// One tick of the injected scheduler fires exactly one
  /// `refreshAll(reason: .timer)`, and the interval it requests is the
  /// named constant.
  func testOneTimerTickFiresExactlyOneTimerRefresh() async {
    let cli = ChatTestCLI()
    let scheduler = TestRefreshScheduler()
    let coordinator = RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: ChatsBrowseModel(cli: cli),
      dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }),
      scheduler: scheduler)
    var sweepReasons: [RefreshCoordinator.Reason] = []
    coordinator.onSweepForTesting = { sweepReasons.append($0) }

    coordinator.startTimer(executableProvider: { self.executable })
    await scheduler.waitUntilSleeping()
    XCTAssertEqual(scheduler.lastRequestedSeconds, RefreshCoordinator.visibleRefreshInterval)
    XCTAssertEqual(sweepReasons, [], "no sweep before the first tick")

    scheduler.tick()
    await waitUntil { sweepReasons == [.timer] }
    await scheduler.waitUntilSleeping()
    XCTAssertEqual(sweepReasons, [.timer], "exactly one sweep per tick")

    coordinator.stopTimer()
  }

  /// `stopTimer()` ends the loop: a tick delivered afterward fires no
  /// further sweep.
  func testStopTimerEndsTheLoop() async {
    let cli = ChatTestCLI()
    let scheduler = TestRefreshScheduler()
    let coordinator = RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: ChatsBrowseModel(cli: cli),
      dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }),
      scheduler: scheduler)
    var sweepReasons: [RefreshCoordinator.Reason] = []
    coordinator.onSweepForTesting = { sweepReasons.append($0) }

    coordinator.startTimer(executableProvider: { self.executable })
    await scheduler.waitUntilSleeping()
    coordinator.stopTimer()
    scheduler.tick()

    // Bounded negative wait: there is no event to poll for, so this proves
    // "nothing happened within a generous margin", not "nothing will ever
    // happen" — the same convention `ChatModelTests.waitLongerThanTheWatchdog`
    // already uses for a negative assertion.
    try? await Task.sleep(nanoseconds: 50_000_000)
    XCTAssertEqual(sweepReasons, [], "a tick after stopTimer() must not fire a sweep")
  }

  /// Calling `startTimer` twice never leaves two loops running — the second
  /// call's own `stopTimer()` cancels the first before starting a new one.
  func testStartTimerTwiceLeavesExactlyOneLoopRunning() async {
    let cli = ChatTestCLI()
    let scheduler = TestRefreshScheduler()
    let coordinator = RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: ChatsBrowseModel(cli: cli),
      dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }),
      scheduler: scheduler)

    coordinator.startTimer(executableProvider: { self.executable })
    await scheduler.waitUntilSleeping()
    coordinator.startTimer(executableProvider: { self.executable })
    await scheduler.waitUntilSleeping()

    XCTAssertEqual(
      scheduler.sleepCallCount, 2,
      "the first loop's own sleep call plus the second loop's, and no more — a leaked first "
        + "loop would have kept sleeping too and this count would race upward")
    coordinator.stopTimer()
  }

  // MARK: - Important 3: coalescing

  /// Three overlapping `refreshAll` calls collapse to two sweeps: the one
  /// already running, plus one more for whichever reason was still pending
  /// when it finished — never three.
  func testOverlappingRefreshAllCallsCoalesceToAtMostTwoSweeps() async {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    let coordinator = coordinator(cli: cli, chat: chat)
    var sweepReasons: [RefreshCoordinator.Reason] = []
    coordinator.onSweepForTesting = { sweepReasons.append($0) }
    cli.blockNextListChatSessions()

    async let first: Void = coordinator.refreshAll(reason: .foreground, executable: executable)
    await cli.waitUntilListChatSessionsIsBlocked()
    async let second: Void = coordinator.refreshAll(reason: .timer, executable: executable)
    async let third: Void = coordinator.refreshAll(reason: .foreground, executable: executable)
    // `second`/`third` must have recorded SOME pending request before the
    // first sweep is allowed to finish, or this proves nothing about
    // coalescing. Which of the two lands last (and therefore which reason
    // survives) is scheduling-order-dependent and deliberately not pinned
    // here — mirrors `ChatModelTests`' own rapid-switching test.
    await waitUntil { coordinator.pendingSweepReasonForTesting != nil }
    // A few extra scheduler turns so BOTH `second` and `third` — not just
    // whichever won the race to set `pendingSweep` first — have had a
    // chance to run their own synchronous prefix before the first sweep is
    // released; otherwise a late-registering call could land its own
    // request only after the first sweep already finished, producing a
    // third sweep rather than coalescing into the second.
    for _ in 0..<20 { await Task.yield() }
    cli.resumeListChatSessions()
    _ = await (first, second, third)

    XCTAssertLessThanOrEqual(sweepReasons.count, 2, "\(sweepReasons)")
    XCTAssertEqual(sweepReasons.first, .foreground)
  }

  // MARK: - Important 5: suggestion chip while a transition is in flight

  /// Task 7 ruling, carried as REQUIRED into Task 8: a suggestion chip is
  /// disabled, with a reason, for the whole window a transition is in
  /// flight — not just before a default agent is known.
  func testSuggestionChipIsBlockedWhileATransitionIsInFlight() async {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(
      try! AgnesCLIOutputParser.parseAgentCards(
        #"""
        {"data": [{"id":"a1","slug":"bot","name":"Bot","ownership":{"kind":"default"},
          "counts":{"knowledge":0,"tools":0,"surfaces":0}}]}
        """#))
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await chat.refreshAgentCards()
    XCTAssertNil(chat.suggestionChipBlockedReason, "a default agent is known and nothing is in flight")

    async let opened: Void = chat.openNew(agentSlug: "bot")
    await waitUntil { chat.isTransitioning }
    XCTAssertEqual(chat.suggestionChipBlockedReason, ChatGateReason.startingConversation)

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

    XCTAssertNil(chat.suggestionChipBlockedReason, "once settled, the chip is available again")
  }
}
