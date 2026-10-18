import Foundation
import XCTest

@testable import AgnesDesktop

/// A `RefreshScheduling` double that suspends on every `sleep(_:)` call
/// until the test explicitly `tick()`s it — the same suspend-until-released
/// shape `ChatTestCLI`'s `blockNextLibraryList` / `resumeLibraryList`
/// already use, applied to the timer's clock instead of a CLI call (no test
/// may depend on the real wall clock).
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

  /// This test previously described a "sticky `pendingInvalidation`
  /// flag, consumed by whatever `refreshAll` call happens to run next" —
  /// that mechanism was removed: the drop now happens
  /// synchronously, entirely inside `AccountModel.onWorkspaceChanged`'s own
  /// handler, with no flag and no dependency on any later call at all.
  /// Asserted directly here: the cache is already gone the instant
  /// `onWorkspaceChangedForTesting` returns — no `refreshAll` call runs in
  /// between.
  func testWorkspaceChangeInvalidatesTheLibraryDirectlyInTheHandlerWithNoRefreshInBetween()
    async throws
  {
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

    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "u_3", instanceId: "i_3"))

    XCTAssertNil(
      library.model,
      "the handler itself must drop the cache synchronously; no refreshAll call has happened yet")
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

    // A delete FROM THE CHATS PAGE is the desktop's own action —
    // reconciled silently, never the "deleted on the web" wording, which
    // is reserved for a refresh that finds the row gone server-side.
    chats.onConversationDeleted?("s1")
    XCTAssertNil(chat.deletedElsewhereNotice, "the desktop's own delete must not read as a web event")
    XCTAssertNil(chat.conversations.first { $0.id == "s1" })
    XCTAssertNotNil(chat.conversations.first { $0.id == "s2" }, "an unrelated row must survive")
    XCTAssertFalse(chat.isConnected, "the open conversation still disconnects")
  }

  /// Pin and archive from the Chats page now propagate to the rail exactly
  /// as rename/delete already do — previously they fired nothing at all, so
  /// the rail's Pinned/Recent sections went stale for up to 60 s.
  func testAChatsPagePinAndArchiveReconcileTheRailThroughTheCoordinator() {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    chat.conversations = [
      ConversationRow(id: "s1", title: "Weekly sync", pinned: false, archived: false)
    ]
    let chats = ChatsBrowseModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: chats, dashboard: ChatDashboardModel(cli: cli),
      chat: chat)
    coordinator.attach()

    // The real route's own minimal shape: only {"id","pinned"} — never
    // the whole row.
    chats.onConversationPinnedOrArchived?(ConversationRow(id: "s1", pinned: true))
    let afterPin = chat.conversations.first { $0.id == "s1" }
    XCTAssertEqual(afterPin?.pinned, true)
    XCTAssertEqual(
      afterPin?.title, "Weekly sync",
      "a minimal {id,pinned} answer must not blank fields it did not carry")

    chats.onConversationPinnedOrArchived?(ConversationRow(id: "s1", archived: true))
    let afterArchive = chat.conversations.first { $0.id == "s1" }
    XCTAssertEqual(afterArchive?.archived, true)
    XCTAssertEqual(
      afterArchive?.pinned, true,
      "a minimal {id,archived} answer must not blank a field it did not carry")
  }

  /// A rename arriving for a row `chat.conversations` does not know about
  /// (e.g. one only ever seen through the Chats page's archived filter)
  /// must not be inserted, newly, at the head of the rail's active list.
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

  /// Spec 3.9: a Library membership mutation must
  /// refresh the list through the SAME coordinator so counts (and every
  /// other screen the coordinator owns) never lag behind — not just fire a
  /// callback nothing answers.
  func testALibraryMutationRefreshesThroughTheCoordinatorSoCountsNeverLag() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [
      .success(try AgnesCLIOutputParser.parseLibraryList(CLIFixture.text("handauthored_library_list")))
    ]
    let library = LibraryBrowseModel(cli: cli)
    let dashboard = ChatDashboardModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: AccountModel(cli: cli), library: library, agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: dashboard,
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }))
    coordinator.attach()
    await coordinator.refreshAll(reason: .foreground, executable: executable)
    let queriesBeforeMutation = cli.libraryQueries.count
    // The `onMembershipChanged` -> suggestions-refresh wiring, asserted by a
    // test instead of only by reading `RefreshCoordinator.runSweep`'s
    // `.mutation` branch — a membership change can affect which suggestions
    // the server offers (spec 5.4), so the dashboard must actually re-fetch,
    // not merely be eligible to.
    cli.suggestionsResult = .success(
      try AgnesCLIOutputParser.parseChatSuggestions(
        CLIFixture.text("handauthored_chat_suggestions")))
    // The negative half of the mutation-only narrowing — a `.mutation` sweep must
    // touch ONLY Library and the dashboard, never re-list sessions/agents/chats.
    // `listChatSessionsCallCount` covers both
    // `chat.refreshConversations()`/`fetchAllConversationsForReconciliation` and
    // `ChatsBrowseModel.refresh` (both go through the same CLI call).
    let sessionListCallsBeforeMutation = cli.listChatSessionsCallCount
    let agentListCallsBeforeMutation = cli.listAgentsCallCount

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

    XCTAssertEqual(
      cli.listChatSessionsCallCount, sessionListCallsBeforeMutation,
      "a mutation sweep must never re-list sessions/chats")
    XCTAssertEqual(
      cli.listAgentsCallCount, agentListCallsBeforeMutation,
      "a mutation sweep must never re-list agents")
    await waitUntil { dashboard.loadState == .loaded }
    XCTAssertFalse(
      dashboard.suggestions.isEmpty,
      "a membership mutation must also refresh the dashboard's suggestions")
  }

  /// Spec 3.9: a conversation renamed on the web updates the open title; one
  /// deleted on the web shows the note and disconnects.
  func testSelectedConversationIsReconciledAgainstTheRefreshedRows() async throws {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connectChat(chat, runner: runner)
    chat.conversations = [ConversationRow(id: "s1", title: "Old title")]

    chat.reconcileSelectedConversation(with: [ConversationRow(id: "s1", title: "New title")])
    XCTAssertEqual(chat.conversations.first?.title, "New title")
    XCTAssertNil(chat.deletedElsewhereNotice)
    XCTAssertTrue(chat.isConnected, "a rename must not touch the live connection")

    // Connected via `connectChat` above (not merely
    // `selectConversationForTesting`), so the assertion below actually
    // proves a disconnect happened rather than restating a starting
    // condition that was already true.
    chat.reconcileSelectedConversation(with: [])
    XCTAssertEqual(chat.deletedElsewhereNotice, Vocabulary.chatDeletedOnTheWeb)
    await waitUntil { !chat.isConnected }
  }

  func testAListingStartedBeforeTheConversationOpenedNeverReportsItDeleted() async throws {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    let ticketBeforeOpening = chat.selectionTicket
    await connectChat(chat, runner: runner)

    chat.reconcileSelectedConversation(with: [], listedAt: ticketBeforeOpening)
    chat.reconcileSelectedConversation(with: [], listedAt: nil)

    XCTAssertNil(chat.deletedElsewhereNotice)
    XCTAssertTrue(chat.isConnected)
  }

  // MARK: - Reconciliation against a fresh `--all` fetch

  private func coordinator(cli: ChatTestCLI, chat: ChatModel) -> RefreshCoordinator {
    RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: ChatsBrowseModel(cli: cli),
      dashboard: ChatDashboardModel(cli: cli), chat: chat)
  }

  /// Connects `chat` to a real (faked) live session — a disconnect-proving
  /// assertion (`XCTAssertFalse(chat.isConnected)`) means nothing against
  /// a model that was never connected in the first place, which is exactly
  /// what the deleted-case tests below used to do.
  private func connectChat(
    _ chat: ChatModel, runner: FakeChatSessionRunner, sessionID: String = "s1"
  ) async {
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
      {"type":"SESSION","op_id":null,"session_id":"\(sessionID)","agent_id":"a1",\
      "agent_slug":"bot","state":"active","resumed":false,"messages":[],\
      "history_truncated":false}
      """)
    await opened
  }

  /// A rename on the web is picked up by a real sweep — not by handing
  /// `reconcileSelectedConversation` a hand-built array — because the
  /// coordinator fetches a fresh `--all` listing and reconciles against
  /// THAT.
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

  /// An id absent from `--active` but PRESENT (with `archived: true`) in
  /// `--all` is an archive, never the "deleted on the web" wording — the
  /// whole point of fetching `--all` instead of trusting `--active`'s own
  /// absence.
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

  /// An id absent from BOTH `--active` and `--all` is a genuine delete —
  /// the note and a graceful disconnect.
  ///
  /// Connects `chat` via a real (faked) session first — the original test
  /// asserted `XCTAssertFalse(chat.isConnected)` on a model that was
  /// never connected at all, which proved nothing about the disconnect
  /// this sweep is supposed to perform.
  func testASweepShowsTheDeletedNoticeOnlyWhenAllScopesAgreeTheRowIsGone() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connectChat(chat, runner: runner)
    XCTAssertTrue(
      chat.isConnected,
      "must actually be connected for the disconnect assertion below to prove anything")
    cli.setSessions([], forScope: .active)
    cli.setSessions([], forScope: .all)

    await coordinator(cli: cli, chat: chat).refreshAll(reason: .foreground, executable: executable)

    XCTAssertEqual(chat.deletedElsewhereNotice, Vocabulary.chatDeletedOnTheWeb)
    await waitUntil { !chat.isConnected }
  }

  // MARK: - A workspace change drops the chat directory

  /// The drop happens SYNCHRONOUSLY inside the `onWorkspaceChanged`
  /// handler `attach()` installs — visible before any `await`, not merely
  /// before the NEXT `refreshAll` gets around to it.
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

  /// The required end-to-end case: a workspace A row must
  /// never survive into workspace B's list, even after a full sweep.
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

  /// `invalidateWorkspace()` must bump `directoryEpoch`, not just empty
  /// the arrays. Without the bump, a workspace-A `refreshConversations()`
  /// call already in flight when the switch lands would still be merged
  /// (`mergedByID`) into the just-emptied rail once it completes,
  /// repopulating it with A's rows. Simulated by blocking the CLI call
  /// mid-flight, switching workspaces while it is suspended, then
  /// releasing it — `refreshConversations()`'s own epoch check must see
  /// the fence has moved and retry once, landing against B's data (current
  /// at the time of the RETRIED call), never A's (current only at the time
  /// the blocked call started).
  func testARefreshOfWorkspaceALandingAfterTheSwitchToWorkspaceBNeverRepopulatesItsRows() async {
    let cli = ChatTestCLI()
    cli.sessions = [ConversationRow(id: "wsA-1")]
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    let account = AccountModel(cli: cli)
    let realCoordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli), chat: chat)
    realCoordinator.attach()

    cli.blockNextListChatSessions()
    async let inFlightRefresh: Void = chat.refreshConversations()
    await cli.waitUntilListChatSessionsIsBlocked()

    cli.sessions = [ConversationRow(id: "wsB-1")]
    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "b", instanceId: "b"))
    XCTAssertTrue(chat.conversations.isEmpty, "the switch must have already emptied the rail")

    cli.resumeListChatSessions()
    await inFlightRefresh

    XCTAssertEqual(
      chat.conversations.map(\.id), ["wsB-1"],
      "the in-flight workspace-A listing must never repopulate the rail with A's rows")
  }

  // MARK: - A workspace switch disconnects the live session

  /// A workspace switch must disconnect the LIVE session, not merely drop
  /// the cached lists — otherwise the very same sweep that invalidated the
  /// caches goes on to reconcile the still-selected conversation against
  /// workspace B's `--all` listing, finds it absent (it belongs to
  /// workspace A), and mislabels a perfectly live conversation "deleted on
  /// the web". `selectedConversationID` must already be nil by the time
  /// `onWorkspaceChangedForTesting` returns (synchronous, before any
  /// refresh), and the controller must actually shut down (proved via
  /// `runner.shutdownCalls()`, not merely `isConnected`).
  func testWorkspaceChangeDisconnectsTheLiveSessionRatherThanMislabelingItDeleted() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connectChat(chat, runner: runner, sessionID: "wsA-1")
    XCTAssertTrue(chat.isConnected)

    let account = AccountModel(cli: cli)
    let realCoordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli), chat: chat)
    realCoordinator.attach()

    cli.setSessions([ConversationRow(id: "wsB-1")], forScope: .active)
    cli.setSessions([ConversationRow(id: "wsB-1")], forScope: .all)
    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "b", instanceId: "b"))
    XCTAssertNil(
      chat.selectedConversationID,
      "the previous workspace's selection must already be cleared, synchronously")

    await realCoordinator.refreshAll(reason: .foreground, executable: executable)

    await waitUntil { !chat.isConnected }
    XCTAssertNil(
      chat.deletedElsewhereNotice,
      "the conversation was never deleted -- it simply belonged to the previous workspace")
    XCTAssertEqual(
      runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)],
      "the controller must actually be torn down, not just cosmetically disconnected")
  }

  /// A workspace switch landing WHILE another transition is already in
  /// flight must still end up disconnected from whatever that transition
  /// ultimately connects — `invalidateWorkspace()` no longer snapshots
  /// `controller != nil` before deciding whether to tear anything down (a
  /// snapshot that can read `nil` for a sliver of time mid-`transition()`,
  /// between `detach()` clearing it and `launch()` reassigning it); it
  /// always fires the teardown, and `disconnect(cancelRunningTurn:key:)`
  /// awaits `transitionTask` before its own controller check, so it
  /// resolves against whatever the transition settles on regardless of
  /// timing.
  func testWorkspaceChangeDuringAnInFlightTransitionStillDisconnectsTheEventualSession() async {
    let cli = ChatTestCLI()
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner }, cli: cli, executableLocator: { .success(self.executable) })
    await connectChat(chat, runner: runner, sessionID: "wsA-1")
    XCTAssertTrue(chat.isConnected)

    let account = AccountModel(cli: cli)
    let realCoordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli), chat: chat)
    realCoordinator.attach()

    // Selecting a different conversation starts a transition: `detach()`
    // tears down "wsA-1" first, then `launch()` connects "wsA-2" — the
    // same runner instance handles both (`start()` hands back a fresh
    // stream each call), so `waitUntilStartCount(atLeast: 2)` below waits
    // for the SECOND connection specifically.
    async let switched: Void = chat.select(conversationID: "wsA-2")
    await waitUntil { chat.isTransitioning }

    // The workspace switch lands while the transition above is still
    // running (`transitionTask` non-nil throughout detach()+launch()).
    cli.setSessions([ConversationRow(id: "wsB-1")], forScope: .active)
    cli.setSessions([ConversationRow(id: "wsB-1")], forScope: .all)
    account.onWorkspaceChangedForTesting(WorkspaceKey(accountId: "b", instanceId: "b"))

    // Let the in-flight transition settle: "wsA-2" connects, wrongly, under
    // workspace B.
    await runner.waitUntilStartCount(atLeast: 2)
    runner.emitLine(
      """
      {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.102.0",\
      "capabilities":["send","cancel","upload","history","delete","exit"],\
      "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
      "message_content_bytes":262144,"event_payload_bytes":4194304}}
      """)
    runner.emitLine(
      """
      {"type":"SESSION","op_id":null,"session_id":"wsA-2","agent_id":"a1",\
      "agent_slug":"bot","state":"active","resumed":false,"messages":[],\
      "history_truncated":false}
      """)
    await switched

    await waitUntil { !chat.isConnected }
    XCTAssertNil(
      chat.deletedElsewhereNotice,
      "wsA-2 was never deleted -- it belonged to the previous workspace's in-flight transition")
  }

  // MARK: - Sign-out stops the refresh timer

  /// The timer must stop the instant the user signs out — tied to
  /// `AccountModel.state`, not to any view's own appear/disappear (which
  /// never fires for the signed-out state on this app's single window).
  /// Simulated via `account.handle(_:)`, the same typed
  /// authentication-failure path every browse model's CLI error routes
  /// through in production.
  func testSignOutStopsTheRefreshTimer() async {
    let cli = ChatTestCLI()
    let scheduler = TestRefreshScheduler()
    let account = AccountModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }),
      scheduler: scheduler)
    coordinator.attach()
    var sweepReasons: [RefreshCoordinator.Reason] = []
    coordinator.onSweepForTesting = { sweepReasons.append($0) }

    coordinator.startTimer(executableProvider: { self.executable })
    await scheduler.waitUntilSleeping()
    scheduler.tick()
    await waitUntil { sweepReasons == [.timer] }
    await scheduler.waitUntilSleeping()

    account.handle(AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    scheduler.tick()

    // Bounded negative wait, same convention as `testStopTimerEndsTheLoop`:
    // proves "nothing happened within a generous margin" — there is no
    // event to poll for, since the whole point is that nothing fires.
    try? await Task.sleep(nanoseconds: 50_000_000)
    XCTAssertEqual(
      sweepReasons, [.timer], "signing out must stop the loop, not merely no-op its sweeps")
    // The assertion above alone cannot tell `stopTimer` apart from
    // `runSweep`'s own signed-out guard swallowing every sweep — a build
    // that deleted the `onSignedOut -> stopTimer` wiring but kept the guard
    // would still pass it, since the loop would keep ticking and every
    // sweep would just record nothing. A live loop would have called
    // `sleep` a third time (after this tick's guarded, no-op sweep) to wait
    // for the next one; `stopTimer` ending the loop instead means the count
    // stops at the two calls already made — the same discriminating check
    // `testStopTimerEndsTheLoop` uses.
    XCTAssertEqual(
      scheduler.sleepCallCount, 2, "sign-out must end the loop, not merely no-op its sweeps")
  }

  /// `startTimer` itself must refuse to start a loop while already signed
  /// out — the guard `ContentView`'s unconditional launch `.task` (which
  /// calls `startTimer` regardless of sign-in state) relies on.
  func testStartTimerRefusesToStartWhileSignedOut() async {
    let cli = ChatTestCLI()
    let scheduler = TestRefreshScheduler()
    let account = AccountModel(cli: cli)
    account.handle(AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    let coordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }),
      scheduler: scheduler)

    coordinator.startTimer(executableProvider: { self.executable })

    try? await Task.sleep(nanoseconds: 50_000_000)
    XCTAssertEqual(scheduler.sleepCallCount, 0, "no loop must ever have started")
  }

  private func signedInIdentity(accountId: String = "u_1", instanceId: String = "i_1") throws
    -> AccountIdentity
  {
    var text = try CLIFixture.text("handauthored_whoami")
    text = text.replacingOccurrences(of: "\"u_1\"", with: "\"\(accountId)\"")
    text = text.replacingOccurrences(of: "\"i_1\"", with: "\"\(instanceId)\"")
    return try AgnesCLIOutputParser.parseWhoami(text)
  }

  /// Nothing previously restarted the timer after an in-app sign-in that
  /// never cost the window focus (no `didBecomeActiveNotification`
  /// follows it) — a token expiring mid-session, then the user signing
  /// back in from `SignedOutView` without ever switching apps, silently
  /// left the 60 s cadence off for the rest of the session.
  /// `account.onSignedIn` (wired in `attach()`) now restarts it
  /// directly, reusing the `executableProvider` from the earlier
  /// (guarded, no-op) `startTimer` call.
  func testSignInAfterExpiryResumesTheRefreshTimerWithNoFocusChange() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    cli.versionResult = "agnes, version 0.102.0"
    let scheduler = TestRefreshScheduler()
    let account = AccountModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }),
      scheduler: scheduler)
    coordinator.attach()

    // The app launches already signed out (an expired token): `whoami`
    // fails authentication, and `ContentView`'s launch `.task` calls
    // `startTimer` unconditionally — its own signed-out guard turns this
    // into a no-op, so no loop runs yet.
    await account.refresh(executable: executable)
    coordinator.startTimer(executableProvider: { self.executable })
    XCTAssertEqual(scheduler.sleepCallCount, 0, "signed out at launch: no loop yet")

    // The user signs back in from `SignedOutView` — without the app ever
    // losing or regaining focus (no `didBecomeActiveNotification` fires
    // anywhere in this scenario).
    cli.whoamiResult = .success(try signedInIdentity())
    await account.refresh(executable: executable)

    await scheduler.waitUntilSleeping()
    XCTAssertEqual(
      scheduler.sleepCallCount, 1,
      "signing back in must resume the 60s cadence on its own, with no focus change")
  }

  /// An in-app sign-in loads the rail's conversations at once, not on the
  /// timer's next tick a minute later.
  func testSignInRunsASweepImmediately() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    cli.versionResult = "agnes, version 0.102.0"
    cli.sessions = [ConversationRow(id: "s1")]
    let scheduler = TestRefreshScheduler()
    let account = AccountModel(cli: cli)
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    let coordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: chat, scheduler: scheduler)
    coordinator.attach()
    var sweeps: [RefreshCoordinator.Reason] = []
    coordinator.onSweepForTesting = { sweeps.append($0) }
    await account.refresh(executable: executable)
    coordinator.startTimer(executableProvider: { self.executable })

    cli.whoamiResult = .success(try signedInIdentity())
    await account.refresh(executable: executable)

    await waitUntil({ chat.conversations.map(\.id) == ["s1"] }, "the rail must load right after sign-in")
    XCTAssertEqual(sweeps.first, .foreground)
    XCTAssertEqual(scheduler.sleepCallCount, 1, "no timer tick was needed")
  }

  /// `onSignedIn` calling `startTimer` used to rely entirely on the call
  /// site never firing while the app is backgrounded — but sign-in can
  /// complete from a background state (e.g. a magic-link callback finishing
  /// while another app is frontmost). `startTimer` now guards on
  /// `isVisible` explicitly, so `onSignedIn`'s restart is a no-op until the
  /// app is actually visible again.
  func testSignInWhileNotVisibleDoesNotStartTheTimer() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    cli.versionResult = "agnes, version 0.102.0"
    let scheduler = TestRefreshScheduler()
    let account = AccountModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }),
      scheduler: scheduler)
    coordinator.attach()

    await account.refresh(executable: executable)
    coordinator.startTimer(executableProvider: { self.executable })
    coordinator.setVisible(false)

    cli.whoamiResult = .success(try signedInIdentity())
    await account.refresh(executable: executable)

    XCTAssertEqual(
      scheduler.sleepCallCount, 0,
      "onSignedIn must not start a loop while the app is not visible")

    // Becoming visible again and starting the timer (what
    // `ContentView`'s become-active handler does) resumes it normally.
    coordinator.setVisible(true)
    coordinator.startTimer(executableProvider: { self.executable })
    await scheduler.waitUntilSleeping()
    XCTAssertEqual(scheduler.sleepCallCount, 1)
  }

  /// `setVisible(false)` stops an already-running timer immediately, the
  /// same way `onSignedOut` does — this is what lets `ContentView` route
  /// its resign-active/miniaturize handlers through one method instead of
  /// each calling `stopTimer()` directly.
  func testSetVisibleFalseStopsARunningTimer() async {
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
    coordinator.setVisible(false)
    scheduler.tick()

    // Bounded negative wait, same convention as `testStopTimerEndsTheLoop`.
    try? await Task.sleep(nanoseconds: 50_000_000)
    XCTAssertEqual(sweepReasons, [], "a tick after setVisible(false) must not fire a sweep")
  }

  /// The negative half: a refresh that was ALREADY signed in must
  /// never restart the timer — `onSignedIn` only fires on a transition
  /// INTO `.signedIn`, not on every successful sweep (which re-asserts
  /// `.signedIn(me)` every time `account.refresh` succeeds).
  func testARefreshThatWasAlreadySignedInDoesNotRestartTheTimer() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try signedInIdentity())
    cli.versionResult = "agnes, version 0.102.0"
    let scheduler = TestRefreshScheduler()
    let account = AccountModel(cli: cli)
    let coordinator = RefreshCoordinator(
      account: account, library: LibraryBrowseModel(cli: cli), agents: AgentsBrowseModel(cli: cli),
      chats: ChatsBrowseModel(cli: cli), dashboard: ChatDashboardModel(cli: cli),
      chat: ChatModel(cli: cli, executableLocator: { .success(self.executable) }),
      scheduler: scheduler)
    coordinator.attach()

    await account.refresh(executable: executable)
    coordinator.startTimer(executableProvider: { self.executable })
    await scheduler.waitUntilSleeping()
    XCTAssertEqual(scheduler.sleepCallCount, 1)

    // A second, still-signed-in refresh (e.g. the timer's own sweep) must
    // not call `startTimer` again — restarting would cancel and
    // immediately re-create the loop, which would still be observable as
    // a fresh `sleep` call before the original one's tick ever fires.
    await account.refresh(executable: executable)

    try? await Task.sleep(nanoseconds: 50_000_000)
    XCTAssertEqual(
      scheduler.sleepCallCount, 1, "an already-signed-in refresh must not restart the timer")
  }

  // MARK: - The 409 also refreshes

  /// `turn_in_flight` (not the invented `conversation_busy` this test used to
  /// hand-feed) is the CLI's own LOCAL refusal (`chat_jsonl.py:591`'s
  /// `CLI_ERROR`, verified read-only against `pd-desktop-web-ia-parity`) — a
  /// rejected send never even reaches the server. "…with a refresh" (spec
  /// 3.9) must still fire.
  func testTheCLIsOwnLocalTurnInFlightRefusalAlsoRefreshesTheConversationListing() async throws {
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
      #"{"type":"CLI_ERROR","op_id":"\#(opID)","op":"send","code":"turn_in_flight","message":"answering elsewhere"}"#
    )

    await waitUntil { cli.listChatSessionsCallCount > callsBeforeRejection }
    XCTAssertTrue(
      chat.currentState.items.contains { $0.tags.contains(Vocabulary.chatAnsweringElsewhere) })
  }

  /// The SERVER's own 409 (a turn started on the web) never arrives as a
  /// `CLI_ERROR` — `chat_jsonl.py:330-333` classifies it as `outcome:
  /// "http_error"` on `TURN_END`, with the code buried at
  /// `error.body.detail.code`. This drives the real protocol event shape
  /// from `Fixtures/rejected_409.jsonl` (the fixture `ChatRecordsTests`
  /// already pins byte-for-byte), substituting only the op id so it
  /// correlates with the turn this model is tracking — proving the wording
  /// AND the refresh fire on the path the real server 409 actually takes,
  /// not the invented `CLI_ERROR` shape the old test asserted over.
  func testTheServersRealTurnEndHttpErrorAlsoRefreshesTheConversationListing() async throws {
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
    // `Fixtures/rejected_409.jsonl`'s real TURN_END, op id substituted:
    // {"type":"TURN_END","op_id":"t1","outcome":"http_error",
    //  "request_state":"rejected","remote_state":"not_started",
    //  "stream_complete":true,"dropped_records":0,
    //  "error":{"status":409,"body":{"detail":{"code":"turn_in_flight"}}}}
    runner.emitLine(
      #"{"type":"TURN_END","op_id":"\#(opID)","outcome":"http_error","request_state":"rejected","remote_state":"not_started","stream_complete":true,"dropped_records":0,"error":{"status":409,"body":{"detail":{"code":"turn_in_flight"}}}}"#
    )

    await waitUntil { cli.listChatSessionsCallCount > callsBeforeRejection }
    XCTAssertTrue(
      chat.currentState.items.contains { $0.tags.contains(Vocabulary.chatAnsweringElsewhere) })
    XCTAssertFalse(
      chat.currentState.items.contains { $0.tags.contains("http_error") },
      "the raw protocol string must never reach the transcript (spec §1/§3.2)")
    // The server's 409 rejects the send just as surely as the CLI's own
    // local `turn_in_flight` refusal does (`failSend`) — the composer must
    // get its text back exactly the same way, not lose it silently.
    XCTAssertEqual(
      chat.currentState.draft, "hello",
      "nothing is lost to a refusal — the server-409 path must restore the draft too")
  }

  /// Spec 3.9: a turn started on the web surfaces as the server's 409.
  func testTheServers409RendersTheAnsweringElsewhereWording() {
    XCTAssertEqual(
      ChatModel.rejectionText(code: "turn_in_flight"), Vocabulary.chatAnsweringElsewhere)
  }

  /// Every other rejection code still gets a general, named fallback rather
  /// than a raw wire code.
  func testAnyOtherRejectionCodeGetsTheGeneralFallbackWording() {
    XCTAssertEqual(
      ChatModel.rejectionText(code: "validation_error"), Vocabulary.chatSendRejected)
  }

  /// The Agents "Chat" action is a testable model method, not logic buried in
  /// a SwiftUI button closure — it switches the rail to Chat and opens a new
  /// conversation with the tapped agent.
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

  // MARK: - The injected scheduler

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

  // MARK: - Coalescing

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

  /// A Library mutation arriving while a full sweep is already queued
  /// behind a running one must not narrow that queued sweep to the
  /// mutation's Library-only refresh: the broader pending reason wins.
  func testAPendingFullSweepAbsorbsALaterMutation() async {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    let coordinator = coordinator(cli: cli, chat: chat)
    var sweepReasons: [RefreshCoordinator.Reason] = []
    coordinator.onSweepForTesting = { sweepReasons.append($0) }
    cli.blockNextListChatSessions()

    async let running: Void = coordinator.refreshAll(reason: .timer, executable: executable)
    await cli.waitUntilListChatSessionsIsBlocked()
    async let queuedFull: Void = coordinator.refreshAll(reason: .foreground, executable: executable)
    await waitUntil { coordinator.pendingSweepReasonForTesting == .foreground }
    async let mutation: Void = coordinator.refreshAll(reason: .mutation, executable: executable)
    for _ in 0..<20 { await Task.yield() }
    XCTAssertEqual(coordinator.pendingSweepReasonForTesting, .foreground)

    cli.resumeListChatSessions()
    _ = await (running, queuedFull, mutation)
    XCTAssertEqual(sweepReasons, [.timer, .foreground])
  }

  /// The reverse keeps working: a full request arriving after a pending
  /// mutation widens it.
  func testALaterFullRequestWidensAPendingMutation() async {
    let cli = ChatTestCLI()
    let chat = ChatModel(cli: cli, executableLocator: { .success(self.executable) })
    let coordinator = coordinator(cli: cli, chat: chat)
    var sweepReasons: [RefreshCoordinator.Reason] = []
    coordinator.onSweepForTesting = { sweepReasons.append($0) }
    cli.blockNextListChatSessions()

    async let running: Void = coordinator.refreshAll(reason: .timer, executable: executable)
    await cli.waitUntilListChatSessionsIsBlocked()
    async let mutation: Void = coordinator.refreshAll(reason: .mutation, executable: executable)
    await waitUntil { coordinator.pendingSweepReasonForTesting == .mutation }
    async let full: Void = coordinator.refreshAll(reason: .foreground, executable: executable)
    for _ in 0..<20 { await Task.yield() }

    cli.resumeListChatSessions()
    _ = await (running, mutation, full)
    XCTAssertEqual(sweepReasons, [.timer, .foreground])
  }

  // MARK: - Suggestion chip while a transition is in flight

  /// A suggestion chip is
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
