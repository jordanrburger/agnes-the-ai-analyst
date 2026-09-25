import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class TerminationCoordinatorTests: XCTestCase {
  private let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """
  private let session = """
    {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
    "state":"active","resumed":false,"messages":[],"history_truncated":false}
    """

  private func sessionLine(id: String, agent: String? = "bot", resumed: Bool) -> String {
    let slug = agent.map { "\"\($0)\"" } ?? "null"
    return """
      {"type":"SESSION","op_id":null,"session_id":"\(id)","agent_id":"a1","agent_slug":\(slug),\
      "state":"active","resumed":\(resumed),"messages":[],"history_truncated":false}
      """
  }

  private func makeConnectedModel(_ runner: FakeChatSessionRunner) async -> ChatModel {
    let model = ChatModel(
      runnerFactory: { runner },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    async let opened: Void = model.openNew(agentSlug: "bot")
    // `waitUntilStarted()`, not a bare `Task.yield()`: `emitLine` before the
    // fake runner's stream continuation exists drops the line silently, and
    // `openNew()` crosses more than one scheduling turn before calling
    // `start(launch:)` on the runner.
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)
    await opened
    return model
  }

  func testTerminationCancelsARunningTurnBeforeExitingAndRepliesExactlyOnce() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)
    chat.setDraft("ping")
    await chat.send()
    let turnOpID = chat.turn.opID!

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(replies, [true])
    XCTAssertEqual(coordinator.replyCount, 1)
    XCTAssertEqual(
      runner.shutdownCalls(), [.graceful(cancelRunningTurn: turnOpID)],
      "client obligation: cancel the in-flight turn, wait for its TURN_END, then exit")
  }

  func testAnIdleSessionIsDetachedWithoutCancellingAnything() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    coordinator.beginTermination { _ in }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)])
  }

  /// Devin review on #2488: between the synchronous latch and the
  /// coordinator's `disconnect`, a Send must already be refused — otherwise
  /// it starts a turn the quit then exits under without cancelling.
  func testASendIssuedAfterTerminationBeginsIsRefusedBeforeDisconnectRuns() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    coordinator.beginTermination { _ in }
    // Still on the MainActor turn that latched: the coordinator's Task has
    // not run, so `disconnect` has not set anything yet.
    chat.setDraft("late")
    XCTAssertFalse(chat.canSend, "Send is refused as soon as termination is latched")
    XCTAssertNotNil(chat.sendBlockedReason)
    await chat.send()

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertFalse(
      runner.sentCommands().contains { if case .send = $0 { return true } else { return false } },
      "no turn may start once the quit has begun")
    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)])
  }

  func testASecondTerminationRequestDoesNotReplyTwice() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies = 0
    coordinator.beginTermination { _ in replies += 1 }
    coordinator.beginTermination { _ in replies += 1 }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
    try? await Task.sleep(nanoseconds: 200_000_000)

    XCTAssertEqual(replies, 1, "reply(toApplicationShouldTerminate:) must be called exactly once")
    XCTAssertEqual(runner.shutdownCalls().count, 1)
  }

  /// Round 1, Important 1: `applicationShouldTerminate` can land while a
  /// transition's `launch()` has not yet assigned `self.controller` (the
  /// window between `openNew`/`select` being called and the child's `HELLO`/
  /// `SESSION` arriving). Termination must wait for that in-flight launch to
  /// finish and then shut down the child it produced, rather than reading
  /// `controller == nil` and replying `true` with the just-spawned child
  /// still running.
  func testTerminationDuringAnInFlightLaunchWaitsForItThenShutsDownTheJustLaunchedChild() async {
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    async let opened: Void = chat.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    // Only now does startup resolve — after termination was already
    // requested. The coordinator's `disconnect` must wait for this to
    // complete rather than seeing a `nil` controller and returning early.
    runner.emitLine(hello)
    runner.emitLine(session)
    await opened

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(replies, [true])
    XCTAssertEqual(coordinator.replyCount, 1)
    XCTAssertEqual(
      runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)],
      "the child launched while termination was already pending must still be shut down")
  }

  /// Fix round 1, Critical 1: a switch REQUESTED after termination has
  /// already begun — not merely one already under way when termination
  /// starts — must never spawn a child. Before the fix, `beginTermination`
  /// only enqueued a `Task { await chat.disconnect(...) }`; it did not touch
  /// any state synchronously. `disconnect()` in turn only waited for a
  /// switch that had already assigned `self.transitionTask`
  /// (`ChatModel.transition(_:)`, which is only reached once `select`'s own
  /// task has been scheduled onto the MainActor). So a switch requested
  /// right after `beginTermination` — before its `Task` had run, or before
  /// `select`'s child task had made its first actor hop — could reach
  /// `transition()` and `launch()` in a window where `disconnect()` had
  /// already completed and reset `isShuttingDown`, and spawn an orphaned
  /// child for the destination conversation after the coordinator had
  /// already replied `true` to `applicationShouldTerminate`.
  ///
  /// `chat.select(conversationID:)` is called here strictly AFTER
  /// `coordinator.beginTermination` returns, so this exercises exactly that
  /// ordering rather than "switch already in flight, termination interrupts
  /// it" (a different, already-covered scenario). The fix
  /// (`ChatModel.isTerminating`, latched synchronously in
  /// `TerminationCoordinator.beginTermination` before its `Task` is even
  /// created) makes the outcome order-independent, so this assertion no
  /// longer depends on scheduling luck.
  func testASwitchRequestedAfterTerminationBeginsNeverSpawnsAnOrphanedChild() async {
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    chat.conversations = [
      ConversationRow(id: "s1", agentID: "a1"),
      ConversationRow(id: "s2", agentID: "a1"),
    ]

    async let opened: Void = chat.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s1", resumed: false))
    await opened

    let startsBeforeSwitch = runner.startCount

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    // Requested strictly AFTER `beginTermination` returns — the case the
    // fix targets, distinct from the "already selecting" test above.
    async let switched: Void = chat.select(conversationID: "s2")

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
    XCTAssertEqual(replies, [true])
    XCTAssertEqual(coordinator.replyCount, 1)

    // Give the switch's own task every remaining scheduling opportunity to
    // spawn a child for "s2" before asserting it never did. If it does,
    // satisfy the switch so the test does not leave a dangling `async let`.
    var attempts = 0
    while runner.startCount == startsBeforeSwitch, attempts < 200 {
      await Task.yield()
      attempts += 1
    }
    XCTAssertEqual(
      runner.startCount, startsBeforeSwitch,
      "a conversation switch requested after termination began must never spawn a new child")
    if runner.startCount > startsBeforeSwitch {
      runner.emitLine(hello)
      runner.emitLine(sessionLine(id: "s2", resumed: true))
    }
    await switched
  }

  /// Round 1, Important 1: termination requested while a conversation switch
  /// is already under way must not let that switch's own `launch()` spawn a
  /// brand new child after shutdown has begun. Before the fix, `disconnect()`
  /// read `self.controller` directly without waiting for the in-flight
  /// `transitionTask`; if it ran while the OLD controller was still
  /// assigned, it shut that one down and replied immediately, leaving the
  /// switch's `launch()` free to go on and start a fresh child for the
  /// destination conversation with nothing left to ever shut it down.
  func testTerminationDuringAConversationSwitchNeverLetsTheSwitchSpawnAnOrphanedChild() async {
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    chat.conversations = [
      ConversationRow(id: "s1", agentID: "a1"),
      ConversationRow(id: "s2", agentID: "a1"),
    ]

    async let opened: Void = chat.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s1", resumed: false))
    await opened

    let startsBeforeSwitch = runner.startCount
    async let switched: Void = chat.select(conversationID: "s2")

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
    XCTAssertEqual(replies, [true])
    XCTAssertEqual(coordinator.replyCount, 1)

    // Give the switch's own task every remaining scheduling opportunity to
    // spawn a child for "s2" before asserting it never did. If it does,
    // satisfy the switch so the test does not leave a dangling `async let`.
    var attempts = 0
    while runner.startCount == startsBeforeSwitch, attempts < 200 {
      await Task.yield()
      attempts += 1
    }
    XCTAssertEqual(
      runner.startCount, startsBeforeSwitch,
      "a conversation switch still in flight when termination begins must not spawn a new child")
    if runner.startCount > startsBeforeSwitch {
      runner.emitLine(hello)
      runner.emitLine(sessionLine(id: "s2", resumed: true))
    }
    await switched
  }

  /// Task 8 Minor 6: `lastOutcome` must carry `.forced` through, unmodified,
  /// when the shutdown gate itself reports it.
  func testLastOutcomeIsForcedWhenTheGateEscalated() async {
    let runner = FakeChatSessionRunner()
    runner.shutdownOutcome = .forced
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    coordinator.beginTermination { _ in }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(coordinator.lastOutcome, .forced)
  }

  /// Task 8 Minor 6: same, for `.remoteExecutionUnknown` — the outcome a
  /// turn left unresolved through the escalation reports.
  func testLastOutcomeIsRemoteExecutionUnknownWhenTheGateReportsIt() async {
    let runner = FakeChatSessionRunner()
    runner.shutdownOutcome = .remoteExecutionUnknown
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    coordinator.beginTermination { _ in }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(coordinator.lastOutcome, .remoteExecutionUnknown)
  }

  /// Final review, finding 5: the coordinator's own deadline must bound the
  /// whole quit even when the shutdown gate itself never returns in time —
  /// replying exactly once, with `.forced` recorded, rather than hanging
  /// past its bound (an 8s literal equal to the spec's per-step sum would
  /// have replied before the gate's own SIGKILL step could ever complete).
  /// A short, explicit `deadline` here stands in for the real
  /// `~14.5s`-plus-margin bound so the test does not have to wait for it.
  func testCoordinatorDeadlineFiresBeforeAWedgedShutdownAndRecordsForced() async {
    let runner = FakeChatSessionRunner()
    runner.shutdownDelay = 5
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()), deadline: 0.2)
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(replies, [true])
    XCTAssertEqual(coordinator.replyCount, 1)
    XCTAssertEqual(coordinator.lastOutcome, .forced)
  }

  func testTerminationWithNoLiveConnectionStillReplies() async {
    let chat = ChatModel(
      runnerFactory: { FakeChatSessionRunner() },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(replies, [true])
  }

  /// Re-review round 2, Important 2: termination requested while a launch is
  /// mid-startup (the child never sends `HELLO`/`SESSION`, and never exits
  /// on its own) must still reply — bounded by `ChatSessionController.
  /// defaultStartupTimeout` (10s) plus the launch's own bounded reap of the
  /// now-abandoned child, both well inside the coordinator's much larger
  /// derived deadline — and the child must actually be reaped, not merely
  /// have `reply(true)` fire while a "the deadline won" `.forced` fallback
  /// papers over a still-live process.
  func testTerminationDuringAStartupThatNeverCompletesRepliesWithinTheBoundAndReapsTheChild() async {
    let runner = FakeChatSessionRunner()
    let chat = ChatModel(
      runnerFactory: { runner },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    async let opened: Void = chat.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    // Deliberately never emit HELLO/SESSION and never finish the runner —
    // `ChatSessionController.start()` can only resolve via its own 10s
    // startup timeout.

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    // Generous relative to the ~10s startup timeout, but far under the
    // coordinator's own ~41s deadline — proves this replied because the
    // startup timeout + reap actually completed, not because the
    // coordinator's own deadline fired first.
    let deadline = Date().addingTimeInterval(20)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 20_000_000)
    }

    XCTAssertEqual(replies, [true])
    XCTAssertEqual(coordinator.replyCount, 1)
    // The launch's own `.failed`-path reap (`ChatModel.launch(_:)`) is what
    // actually shut the abandoned child down — evidence the escalation, not
    // the coordinator's own timeout, resolved this. Both `ChatSessionController`'s
    // own fire-and-forget reap and `launch(_:)`'s explicit await call
    // `shutdown(.forced)` (idempotent for real against `ChatShutdownGate`;
    // `FakeChatSessionRunner` just records both calls verbatim), so this
    // asserts every recorded call was `.forced` rather than an exact count.
    let calls = runner.shutdownCalls()
    XCTAssertFalse(calls.isEmpty, "the abandoned child must have been reaped")
    XCTAssertTrue(calls.allSatisfy { $0 == .forced })

    await opened
  }

  // MARK: Chat discovery listings

  private func waitForReply(_ coordinator: TerminationCoordinator, seconds: TimeInterval = 5) async {
    let deadline = Date().addingTimeInterval(seconds)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
  }

  func testQuitWhileBothDiscoveryListingsAreBlockedCancelsAndAwaitsThemBeforeReplying() async {
    let cli = ChatTestCLI()
    cli.hangListingsUntilCancelled = true
    let chat = ChatModel(
      runnerFactory: { FakeChatSessionRunner() },
      cli: cli,
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    let sessions = Task { await chat.refreshConversations() }
    let agents = Task { await chat.refreshAgents() }
    let deadline = Date().addingTimeInterval(2)
    while cli.listingsInFlight < 2, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
    XCTAssertEqual(cli.listingsInFlight, 2, "precondition: both listings are blocked")

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    coordinator.beginTermination { _ in }
    await waitForReply(coordinator)

    XCTAssertEqual(coordinator.replyCount, 1)
    XCTAssertEqual(
      cli.listingsInFlight, 0, "a discovery child is still running after termination replied")
    XCTAssertEqual(cli.listingsCancelled, 2)
    // A cancelled listing is not an error worth showing on the way out.
    XCTAssertNil(chat.conversationsError)
    XCTAssertNil(chat.agentsError)
    sessions.cancel()
    agents.cancel()
  }

  func testAListingInFlightWhenTerminationBeginsIsNeverRetried() async {
    let cli = ChatTestCLI()
    let chat = ChatModel(
      runnerFactory: { FakeChatSessionRunner() },
      cli: cli,
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    cli.blockNextListChatSessions()
    let refresh = Task { await chat.refreshConversations() }
    await cli.waitUntilListChatSessionsIsBlocked()
    // The epoch moving while the listing is in flight is what arms the retry.
    chat.bumpDirectoryEpochForTesting()

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    coordinator.beginTermination { _ in }
    cli.resumeListChatSessions()
    await refresh.value
    await waitForReply(coordinator)

    XCTAssertEqual(coordinator.replyCount, 1)
    XCTAssertEqual(
      cli.listChatSessionsCallCount, 1, "a retry after termination began spawns a new child")
  }
}
