import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

@MainActor
final class ChatModelTests: XCTestCase {
  private var runner: FakeChatSessionRunner!
  private var model: ChatModel!

  private let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """

  override func setUp() async throws {
    let freshRunner = FakeChatSessionRunner()
    runner = freshRunner
    model = ChatModel(
      runnerFactory: { freshRunner },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) }
    )
    model.malformedWatchdogSeconds = 0.05
  }

  // MARK: helpers

  private func sessionLine(
    id: String = "s1", agent: String? = "bot", state: String = "active", resumed: Bool = false
  ) -> String {
    let slug = agent.map { "\"\($0)\"" } ?? "null"
    return """
      {"type":"SESSION","op_id":null,"session_id":"\(id)","agent_id":"a1","agent_slug":\(slug),\
      "state":"\(state)","resumed":\(resumed),"messages":[],"history_truncated":false}
      """
  }

  private func connect(_ sessionLine: String? = nil) async {
    async let opened: Void = model.openNew(agentSlug: "bot")
    // `waitUntilStarted()`, not a bare `Task.yield()`: `emitLine` before the
    // fake runner's stream continuation exists silently drops the record
    // rather than buffering it (see `FakeChatSessionRunner`'s own doc
    // comment) — a real XCTest run under a real scheduler does not reliably
    // give `openNew()` enough turns for `Task.yield()` alone to be safe.
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(sessionLine ?? self.sessionLine())
    await opened
  }

  /// Waits until the model has applied at least `count` records.
  private func waitForRecords(_ count: Int, file: StaticString = #filePath, line: UInt = #line) async {
    let deadline = Date().addingTimeInterval(2)
    while model.appliedRecordCount < count {
      if Date() > deadline {
        return XCTFail(
          "timed out waiting for \(count) records, saw \(model.appliedRecordCount)",
          file: file, line: line)
      }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
    // A delta that arrived within the same throttle window as a prior flush
    // is applied to published state by a scheduled (not synchronous) flush —
    // await it so callers can read `currentState` right after this call
    // without racing the 30 Hz publish throttle.
    await model.awaitPendingFlushForTesting()
  }

  /// Like `waitForRecords`, but deliberately does NOT await a pending
  /// throttled flush — used by the teardown tests, which exist
  /// specifically to prove that tearing down the connection (not the 30 Hz
  /// timer) is what settles a delta still sitting in the buffer.
  private func waitUntilAppliedRecordCountOnly(
    _ count: Int, file: StaticString = #filePath, line: UInt = #line
  ) async {
    let deadline = Date().addingTimeInterval(2)
    while model.appliedRecordCount < count {
      if Date() > deadline {
        return XCTFail(
          "timed out waiting for \(count) records, saw \(model.appliedRecordCount)",
          file: file, line: line)
      }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
  }

  /// Polls for the watchdog firing instead of a fixed sleep, for the
  /// positive assertion ("it did fire").
  private func waitUntilTurnIsIdle(
    timeout: TimeInterval = 2, file: StaticString = #filePath, line: UInt = #line
  ) async {
    let deadline = Date().addingTimeInterval(timeout)
    while model.turn != .idle {
      if Date() > deadline {
        return XCTFail("the turn never went idle", file: file, line: line)
      }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
  }

  /// For the negative assertion ("nothing fired") a bounded wait is
  /// legitimate — there is no event to poll for — but the margin is named
  /// rather than a bare literal: several multiples of the watchdog's own
  /// timeout, so a hypothetical late fire well past the announced timeout
  /// would still be caught.
  private static let watchdogGraceMultiplier: TimeInterval = 6

  private func waitLongerThanTheWatchdog() async {
    let margin = model.malformedWatchdogSeconds * Self.watchdogGraceMultiplier
    try? await Task.sleep(nanoseconds: UInt64(margin * 1_000_000_000))
  }

  private func startTurn(opID: String = "t1") async throws {
    model.setDraft("ping")
    await model.send()
    XCTAssertTrue(model.turn.isActive, "send must reserve the turn before suspending")
    let reservedOpID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(reservedOpID)","sse_id":"s1:1","event":{"type":"RUN_STARTED"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
  }

  private var agentText: String {
    model.currentState.items.last(where: { $0.kind == .agent })?.text ?? ""
  }

  // MARK: connection

  func testNewChatAsksForAFreshSessionWhenTheCLIOffersIt() async {
    let cli = ChatTestCLI()
    cli.chatHelp = "  --new   opens a fresh session instead."
    let freshRunner = FakeChatSessionRunner()
    runner = freshRunner
    model = ChatModel(
      runnerFactory: { freshRunner }, cli: cli,
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    await connect()

    XCTAssertEqual(model.lastLaunch?.arguments, ["chat", "--agent", "bot", "--jsonl", "--new"])
  }

  func testAResumedAgentConversationIsNeverReportedDeletedOnTheWeb() async {
    await connect(sessionLine(id: "main_1", resumed: true))

    model.reconcileSelectedConversation(with: [])

    XCTAssertNil(model.deletedElsewhereNotice)
    XCTAssertTrue(model.isConnected)
  }

  func testOpenNewLaunchesWithTheAgentFlagNeverAPositionalSlug() async {
    await connect()
    XCTAssertEqual(
      model.lastLaunch?.arguments, ["chat", "--agent", "bot", "--jsonl"],
      "a slug equal to a subcommand name would be dispatched as the subcommand")
    XCTAssertEqual(model.lastLaunch?.environment["AGNES_NO_UPDATE_CHECK"], "1")
    XCTAssertTrue(model.isConnected)
    XCTAssertNil(model.connectionError)
  }

  func testResumeLaunchesWithTheLeadingSessionOption() async {
    model.conversations = [ConversationRow(id: "s5", agentID: "a1")]
    async let selected: Void = model.select(conversationID: "s5")
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s5", agent: nil, resumed: true))
    await selected

    XCTAssertEqual(model.lastLaunch?.arguments, ["chat", "--session", "s5", "--jsonl"])
  }

  func testANonEmptyInvalidExecutableOverrideIsAnErrorNotASilentFallthrough() async {
    let failing = ChatModel(
      runnerFactory: { FakeChatSessionRunner() },
      cli: ChatTestCLI(),
      executableLocator: { .failure("The Agnes CLI path in Settings is not an executable file.") }
    )
    await failing.openNew(agentSlug: "bot")

    XCTAssertFalse(failing.isConnected)
    XCTAssertEqual(
      failing.connectionError, "The Agnes CLI path in Settings is not an executable file.")
  }

  func testCanSendIsFalseWhileArchivedAndWhileTheRowHasNoAgent() async {
    await connect(sessionLine(state: "archived"))
    model.setDraft("ping")
    XCTAssertFalse(model.canSend)
    XCTAssertTrue(model.currentState.isReadOnly)
  }

  func testSelectingAConversationWithNoAgentIsReadOnlyAndNeverConnects() async {
    model.conversations = [ConversationRow(id: "w1", agentID: nil)]
    await model.select(conversationID: "w1")

    XCTAssertTrue(model.state(for: "w1").isReadOnly)
    XCTAssertEqual(
      model.connectionError,
      "This conversation has no agent and cannot be resumed from the desktop yet.")
    XCTAssertFalse(model.isConnected)
    model.setDraft("ping")
    XCTAssertFalse(model.canSend)
  }

  // MARK: text accumulation

  func testDeltasAccumulateAndTextEndReplacesRatherThanAppends() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"po"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"ng"}}"#)
    await waitForRecords(model.appliedRecordCount + 2)
    XCTAssertEqual(agentText, "pong")

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:4","event":{"type":"TEXT_MESSAGE_END","content":"pong"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(agentText, "pong", "textEnd replaces; it must not double-append")
    let closedAgentItem = try XCTUnwrap(model.currentState.items.last(where: { $0.kind == .agent }))
    XCTAssertFalse(closedAgentItem.isOpen)

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:5","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"more"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(
      model.currentState.items.filter(\.isAgentBubble).count, 2,
      "a delta after a closed item opens a new one")
  }

  func testTheWorkingRowAppearsOnSendAndGivesWayToTheFirstText() async throws {
    await connect()
    XCTAssertFalse(model.awaitsTurnOutput)
    model.setDraft("ping")
    await model.send()
    XCTAssertTrue(model.awaitsTurnOutput)
    XCTAssertNotNil(model.turnStartedAt)
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:1","event":{"type":"RUN_STARTED"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertTrue(model.awaitsTurnOutput)

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"po"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertFalse(model.awaitsTurnOutput)
    XCTAssertEqual(agentText, "po")

    runner.emitLine(turnEndLine(opID: opID))
    await waitUntilTurnIsIdle()
    XCTAssertNil(model.turnStartedAt)
    XCTAssertFalse(model.awaitsTurnOutput)
  }

  func testAnEmptyTextEndKeepsTheAccumulatedDeltas() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"kept"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TEXT_MESSAGE_END","content":""}}"#)
    await waitForRecords(model.appliedRecordCount + 2)
    XCTAssertEqual(agentText, "kept")
  }

  func testToolCallsBecomeOrderedActivityRowsWithoutPairingByID() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TOOL_CALL_START","name":"agnes_query"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TOOL_CALL_END","result":{"rows":3}}}"#)
    await waitForRecords(model.appliedRecordCount + 2)

    let activity = model.currentState.items.filter { $0.kind == .activity }
    XCTAssertEqual(activity.map(\.text), ["agnes_query", "Tool result"])
    XCTAssertNotNil(activity.last?.raw)
  }

  /// `appendActivity` must retain the payload exactly as decoded, never a
  /// pretty-printed `String` computed on arrival. Comparing against the
  /// `JSONValue` built straight from the wire text (not against any formatted
  /// string) is what would catch a regression back to `raw:
  /// raw?.prettyPrinted` — that eager call is on the main actor, synchronous,
  /// and for `HELLO.limits.event_payload_bytes`-sized payloads (up to 4 MiB)
  /// is exactly the cost this fix removes.
  func testToolCallResultIsStoredAsTheRawDecodedValueNeverPrePrettyPrinted() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TOOL_CALL_END","result":{"rows":3}}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    let activity = model.currentState.items.filter { $0.kind == .activity }
    XCTAssertEqual(activity.last?.raw, .object(["rows": .number(3)]))
  }

  func testUnknownAndTruncatedEventsBecomeGenericActivityRowsWithRawJSON() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":null,"event":{"type":"APPROVAL_REQUEST","id":"r1"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":null,"event":{"type":"TOOL_CALL_END","truncated":true,"bytes":5242880}}"#)
    await waitForRecords(model.appliedRecordCount + 2)

    let activity = model.currentState.items.filter { $0.kind == .activity }
    XCTAssertEqual(activity.count, 2)
    XCTAssertTrue(activity[0].text.contains("APPROVAL_REQUEST"))
    XCTAssertTrue(activity[1].text.contains("5242880") || activity[1].text.contains("truncated"))
    XCTAssertNotNil(activity[0].raw)
  }

  func testAnUnknownTopLevelRecordIsKeptAsAnInspectableRow() async throws {
    await connect()
    runner.emitLine(#"{"type":"NOTICE","op_id":null,"text":"server maintenance"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    let row = try XCTUnwrap(model.currentState.items.last)
    XCTAssertEqual(row.kind, .activity)
    XCTAssertTrue(row.text.contains("NOTICE"))
    XCTAssertNotNil(row.raw)
  }

  func testTheTrailerBecomesSuggestionChipsWhenTheTurnEnds() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)
    let answer = "Revenue grew 12%.\\n\\n```next_actions\\n- Show top accounts\\n- Chart by month\\n```"
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_END","content":"\#(answer)"}}"#)
    runner.emitLine(turnEndLine(opID: opID))
    await waitForRecords(model.appliedRecordCount + 2)

    let item = try XCTUnwrap(model.currentState.items.last(where: \.isAgentBubble))
    XCTAssertEqual(item.text, "Revenue grew 12%.")
    XCTAssertEqual(item.actions, ["Show top accounts", "Chart by month"])
  }

  // MARK: the TURN_END table

  private func turnEndLine(
    opID: String,
    outcome: String = "finished",
    requestState: String = "admitted",
    remoteState: String = "stopped",
    streamComplete: Bool = true,
    dropped: Int = 0
  ) -> String {
    """
    {"type":"TURN_END","op_id":"\(opID)","outcome":"\(outcome)",\
    "request_state":"\(requestState)","remote_state":"\(remoteState)",\
    "stream_complete":\(streamComplete),"dropped_records":\(dropped),"error":null}
    """
  }

  func testEveryTurnEndRowSetsTheUncertaintyMarkerExactlyWhenTheProtocolSaysItShould() async throws {
    // (outcome, request_state, remote_state, expect executionMayContinue)
    let rows: [(String, String, String, Bool)] = [
      ("finished", "admitted", "stopped", false),
      ("run_error", "admitted", "unknown", true),
      ("http_error", "rejected", "not_started", false),
      // The one cell that discriminates the rule from a version that dropped
      // the `requestState` clause entirely: `rejected` must win over
      // `unknown` even when `remoteState` alone would say "uncertain".
      ("http_error", "rejected", "unknown", false),
      ("http_error", "unknown", "unknown", true),
      ("transport_error", "unknown", "unknown", true),
      ("transport_error", "admitted", "unknown", true),
      ("truncated", "admitted", "unknown", true),
      ("cancelled_locally", "admitted", "unknown", true),
      ("cancelled_locally", "unknown", "unknown", true),
    ]

    for (outcome, requestState, remoteState, expected) in rows {
      let freshRunner = FakeChatSessionRunner()
      runner = freshRunner
      model = ChatModel(
        runnerFactory: { freshRunner },
        cli: ChatTestCLI(),
        executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
      await connect()
      try await startTurn()
      let opID = try XCTUnwrap(model.turn.opID)

      runner.emitLine(
        turnEndLine(
          opID: opID, outcome: outcome, requestState: requestState, remoteState: remoteState))
      await waitForRecords(model.appliedRecordCount + 1)

      XCTAssertEqual(model.turn, .idle, "\(outcome)/\(requestState)/\(remoteState)")
      XCTAssertEqual(
        model.currentState.executionMayContinue, expected,
        "\(outcome)/\(requestState)/\(remoteState) uncertainty")
      XCTAssertEqual(
        model.canSend, false,
        "the draft was consumed, so canSend is false on empty text regardless")
    }
  }

  func testAnIncompleteStreamTagsTheAnswerEvenWhenTheOutcomeIsFinished() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_END","content":"partial"}}"#)
    runner.emitLine(turnEndLine(opID: opID, streamComplete: false, dropped: 2))
    await waitForRecords(model.appliedRecordCount + 2)

    let item = try XCTUnwrap(model.currentState.items.last(where: \.isAgentBubble))
    XCTAssertTrue(item.tags.contains("possibly incomplete"), "\(item.tags)")
    XCTAssertTrue(item.tags.contains { $0.contains("2") }, "\(item.tags)")
  }

  func testANonFinishedOutcomeTagsTheAnswerWithThatOutcome() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      turnEndLine(opID: opID, outcome: "truncated", remoteState: "unknown"))
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertTrue(model.currentState.items.contains { $0.tags.contains("truncated") })
  }

  // MARK: cancel

  func testStopSendsACancelForTheRunningTurnAndKeepsSendDisabledUntilItsResult() async throws {
    await connect()
    try await startTurn()
    let turnOpID = try XCTUnwrap(model.turn.opID)

    await model.stop()
    let cancelOpID = try XCTUnwrap(model.pending.cancel).opID
    XCTAssertEqual(model.pending.cancel?.target, turnOpID)
    XCTAssertEqual(
      runner.sentCommands().last, .cancel(opID: cancelOpID, targetOpID: turnOpID))

    // cancel_turn_end_first: TURN_END lands before the ack.
    runner.emitLine(turnEndLine(opID: turnOpID, outcome: "run_error", remoteState: "unknown"))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(model.turn, .idle)
    model.setDraft("next")
    XCTAssertFalse(model.canSend, "an unresolved cancel keeps Send disabled")

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(cancelOpID)","op":"cancel","ok":true,"result":{"request_sent":true,"applied":null}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertNil(model.pending.cancel)
    XCTAssertFalse(model.canSend, "the turn went uncertain, so Send stays disabled")
    XCTAssertTrue(model.currentState.executionMayContinue)
  }

  func testCancelAckBeforeTurnEndIsAlsoHandled() async throws {
    await connect()
    try await startTurn()
    let turnOpID = try XCTUnwrap(model.turn.opID)
    await model.stop()
    let cancelOpID = try XCTUnwrap(model.pending.cancel).opID

    // cancel_ack_first: the ack lands while the turn is still streaming.
    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(cancelOpID)","op":"cancel","ok":true,"result":{"request_sent":true,"applied":null}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertNil(model.pending.cancel)
    XCTAssertEqual(model.turn.opID, turnOpID, "the turn is still running")

    runner.emitLine(turnEndLine(opID: turnOpID))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(model.turn, .idle)
    XCTAssertFalse(model.currentState.executionMayContinue, "RUN_FINISHED proves it stopped")
  }

  func testAStaleTargetCancelErrorClearsThePendingCancelWithoutTouchingTheTurn() async throws {
    await connect()
    try await startTurn()
    await model.stop()
    let cancelOpID = try XCTUnwrap(model.pending.cancel).opID

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(cancelOpID)","op":"cancel","code":"stale_target","message":"target_op_id does not refer to a cancellable turn"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertNil(model.pending.cancel)
    XCTAssertTrue(model.turn.isActive)
  }

  func testAnAbsentAppliedKeyIsReportedTheSameAsAnExplicitNull() async throws {
    await connect()
    try await startTurn()
    await model.stop()
    let cancelOpID = try XCTUnwrap(model.pending.cancel).opID

    // No "applied" key at all — distinct from `"applied":null`, but the
    // wording should be identical: both mean the server did not say.
    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(cancelOpID)","op":"cancel","ok":true,"result":{"request_sent":true}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertTrue(
      model.currentState.items.contains { $0.text.contains("whether it applied is unknown") },
      "\(model.currentState.items.map(\.text))")
  }

  func testRunErrorCancelledIsNotTreatedAsProofThatTheRunStopped() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:9","event":{"type":"RUN_ERROR","message":"cancelled","code":"cancelled"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertFalse(
      model.currentState.executionMayContinue,
      "only TURN_END.remote_state decides; the event alone changes nothing")

    runner.emitLine(turnEndLine(opID: opID, outcome: "run_error", remoteState: "unknown"))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertTrue(model.currentState.executionMayContinue)
  }

  // MARK: rejection

  func testACorrelatedRejectionMarksTheUserItemAndRestoresTheDraft() async throws {
    await connect()
    model.setDraft("ping")
    await model.send()
    let opID = try XCTUnwrap(model.turn.opID)
    XCTAssertEqual(model.currentState.draft, "")

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(opID)","op":"send","code":"session_uncertain","message":"the previous request may still be running","uncertain_op_id":"t0"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(model.turn, .idle)
    XCTAssertEqual(model.currentState.draft, "ping", "a rejected send returns its text to the composer")
    let userItem = try XCTUnwrap(model.currentState.items.last(where: { $0.kind == .user }))
    // `session_uncertain` means the previous request MAY STILL BE RUNNING
    // — the opposite of "could not accept that message" — so it gets no
    // inline tag at all; `executionMayContinue`'s own uncertainty banner
    // is the truthful indicator for this case.
    XCTAssertFalse(
      userItem.tags.contains(Vocabulary.chatSendRejected),
      "session_uncertain must not read as a flat rejection: \(userItem.tags)")
    XCTAssertTrue(model.currentState.executionMayContinue)
  }

  func testAnUncorrelatedValidationErrorDoesNotDisturbTheTurnState() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":null,"op":null,"code":"bad_request","message":"stdin line is not a JSON object","reason":"not_json_object"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(model.turn.opID, opID)
    XCTAssertTrue(model.currentState.items.contains { $0.text.contains("not_json_object") })
  }

  func testABadRequestCorrelatedToASendIsAlsoShownInline() async throws {
    await connect()
    model.setDraft(String(repeating: "x", count: 64))
    await model.send()
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(opID)","op":"send","code":"bad_request","message":"stdin line is longer than 1048576 bytes","reason":"line_too_long"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(model.turn, .idle)
    // Task 8 (spec 3.9): same fallback wording as any other non-`
    // conversation_busy` rejection — the raw `bad_request` code still
    // reaches the activity feed via `appendActivity`, just not this tag.
    XCTAssertTrue(
      model.currentState.items.contains { $0.tags.contains(Vocabulary.chatSendRejected) })
    XCTAssertEqual(model.currentState.draft.count, 64)
    // Pins that the raw wire code still survives SOMEWHERE (the
    // activity feed) now that the inline tag no longer carries it — the
    // diagnostic path, not merely the user-facing one.
    XCTAssertTrue(
      model.currentState.items.contains { $0.text.contains("bad_request") },
      "the raw code must still reach the activity feed")
  }

  // MARK: FATAL, CLI_EXIT, death

  func testFatalDisablesCommandsButConsumptionContinues() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emitLine(
      #"{"type":"FATAL","op_id":null,"code":"version_floor","message":"the server enforced a hard version floor for this CLI version"}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertNotNil(model.currentState.lastFatal)
    model.setDraft("blocked")
    XCTAssertFalse(model.canSend)

    // The fatal golden has a TURN_END after the FATAL — it must still be applied.
    runner.emitLine(
      turnEndLine(opID: opID, outcome: "cancelled_locally", requestState: "unknown", remoteState: "unknown"))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(model.turn, .idle)
    XCTAssertTrue(model.currentState.executionMayContinue)
  }

  func testCLIExitReconcilesAnUnresolvedSendAsCancelledLocallyAndUncertain() async throws {
    await connect()
    try await startTurn()

    runner.emitLine(
      #"{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"s1"}"#)
    runner.emit(.processExited(0))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 2)

    XCTAssertEqual(model.turn, .idle)
    XCTAssertFalse(model.isConnected)
    XCTAssertTrue(model.currentState.executionMayContinue)
    XCTAssertTrue(
      model.currentState.items.contains { $0.tags.contains("cancelled_locally") },
      "\(model.currentState.items.map(\.tags))")
    XCTAssertNotNil(model.currentState.lastDisconnection)
    // Evidence is retained across the process boundary.
    XCTAssertFalse(model.currentState.items.isEmpty)
  }

  func testDeathWithoutCLIExitTagsTheInFlightItemAsInterrupted() async throws {
    await connect()
    try await startTurn()

    runner.emit(.processExited(9))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(model.turn, .idle)
    XCTAssertTrue(model.currentState.executionMayContinue)
    XCTAssertTrue(
      model.currentState.items.contains { $0.tags.contains("interrupted (no CLI_EXIT)") },
      "\(model.currentState.items.map(\.tags))")
  }

  func testAnIdleDeathShowsDisconnectedAndNeverAnUncertainTurn() async {
    await connect()

    runner.emit(.processExited(0))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertFalse(model.currentState.executionMayContinue)
    XCTAssertNotNil(model.currentState.lastDisconnection)
  }

  func testATransportFailureIsNamedInTheDisconnectionAndNotOverwrittenByTheExit() async throws {
    await connect()
    try await startTurn()

    let failure = ChatTransportError.frameTooLarge(bytes: 200_000_000, limit: 134_217_728)
    runner.emit(.transportFailed(failure))
    runner.emit(.processExited(SIGTERM))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 2)

    XCTAssertEqual(model.turn, .idle)
    XCTAssertFalse(model.isConnected)
    XCTAssertTrue(model.currentState.executionMayContinue)
    let notice = try XCTUnwrap(model.currentState.lastDisconnection)
    XCTAssertTrue(notice.contains(failure.message), notice)
  }

  func testStderrTailAndRetainedBytesSurviveTheControllerBeingDropped() async {
    await connect()
    runner.stderrText = "boom: something broke"
    runner.retainedBytes = 4096

    runner.emit(.processExited(9))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 1)

    // The capture runs in a `Task` spawned after `apply()` returns (`apply`
    // itself is synchronous) — poll rather than assume it has landed yet.
    let deadline = Date().addingTimeInterval(2)
    while model.currentState.stderrTail.isEmpty {
      if Date() > deadline {
        return XCTFail("stderrTail was never captured after the controller was dropped")
      }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
    XCTAssertEqual(model.currentState.stderrTail, "boom: something broke")
    XCTAssertEqual(model.currentState.retainedBytes, 4096)
  }

  // MARK: malformed-record watchdog

  func testAMalformedRecordDoesNotChangeTurnStateButArmsTheWatchdog() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emit(.malformedLine("{\"type\":\"EVEN"))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(model.turn.opID, opID, "a malformed line alone does not end the turn")

    await waitUntilTurnIsIdle()
    XCTAssertEqual(model.turn, .idle)
    XCTAssertTrue(model.currentState.executionMayContinue)
    XCTAssertTrue(
      model.currentState.items.contains { $0.tags.contains("interrupted (malformed record)") },
      "\(model.currentState.items.map(\.tags))")
    XCTAssertTrue(model.canOfferRestart)
  }

  func testTheWatchdogIsDisarmedByARealTurnEnd() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emit(.malformedLine("junk"))
    runner.emitLine(turnEndLine(opID: opID))
    await waitForRecords(model.appliedRecordCount + 2)
    await waitLongerThanTheWatchdog()

    XCTAssertFalse(model.currentState.executionMayContinue)
    XCTAssertFalse(
      model.currentState.items.contains { $0.tags.contains("interrupted (malformed record)") })
  }

  func testFatalDisarmsTheMalformedWatchdog() async throws {
    await connect()
    try await startTurn()

    runner.emit(.malformedLine("junk"))
    runner.emitLine(#"{"type":"FATAL","op_id":null,"code":"version_floor","message":"nope"}"#)
    await waitForRecords(model.appliedRecordCount + 2)
    await waitLongerThanTheWatchdog()

    XCTAssertFalse(
      model.currentState.items.contains { $0.tags.contains("interrupted (malformed record)") },
      "\(model.currentState.items.map(\.tags))")
  }

  // MARK: switching

  func testRapidSwitchingCoalescesToTheLastRequestAndDiscardsStaleRecords() async {
    model.conversations = [
      ConversationRow(id: "A", agentID: "a1"),
      ConversationRow(id: "B", agentID: "a1"),
      ConversationRow(id: "C", agentID: "a1"),
    ]

    async let first: Void = model.select(conversationID: "A")
    async let second: Void = model.select(conversationID: "B")
    async let third: Void = model.select(conversationID: "C")

    // The first request in a rapid burst is already committed to a real
    // launch before "B"/"C" can update the pending request — an inherent
    // race, since `transition()` cannot cancel network I/O already in
    // flight. Exactly how many real connection attempts a given burst costs
    // before settling on the final coalesced target is an implementation
    // detail this test does not pin down — answer every attempt, in order,
    // always as "C", until the coordinator stops asking for more.
    for attempt in 1...3 {
      await runner.waitUntilStartCount(atLeast: attempt)
      guard runner.startCount >= attempt else { break }
      runner.emitLine(hello)
      runner.emitLine(sessionLine(id: "C", agent: nil, resumed: true))
    }
    _ = await (first, second, third)

    XCTAssertEqual(model.selectedConversationID, "C")

    // A record stamped with an older generation must be ignored.
    let staleGeneration = model.connectionGeneration - 1
    model.applyForTesting(
      generation: staleGeneration,
      record: .cliExit(reason: "exit", exitCode: 0, sessionID: "A"))
    XCTAssertTrue(model.isConnected, "a stale CLI_EXIT must not tear down the live connection")
  }

  /// `transition(_:)` now sets `isTransitioning` itself, synchronously,
  /// before it ever creates the coordinator `Task` — rather than from
  /// inside that `Task`'s own body, an independently scheduled unit of
  /// work. This is a characterization test of the observable contract (the
  /// flag rises once a transition is requested and falls once it settles);
  /// the exact "before the scheduler gives the coordinator Task its first
  /// turn" guarantee the fix provides is a property of where the
  /// assignment sits in `transition(_:)`'s own source, verified by reading
  /// that method, not by a scheduler-order assertion here (no fixed number
  /// of yields reliably distinguishes the two orderings under this
  /// runtime).
  func testIsTransitioningRisesForTheWholeTransitionAndFallsOnceItSettles() async {
    model.conversations = [ConversationRow(id: "A", agentID: "a1")]
    XCTAssertFalse(model.isTransitioning)

    async let opened: Void = model.select(conversationID: "A")
    // A single `Task.yield()` was not reliably enough turns for the
    // coordinator's own `Task` to have been scheduled at all yet on every
    // run of this suite — poll instead, bounded, exactly like every other
    // "wait for a state change" helper in this file.
    await waitUntil({ self.model.isTransitioning }, "isTransitioning never latched")

    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "A", agent: nil, resumed: true))
    await opened
    XCTAssertFalse(model.isTransitioning)
  }

  func testDetachingFromAConversationWithARunningTurnMarksItUncertain() async throws {
    model.conversations = [ConversationRow(id: "s1", agentID: "a1"), ConversationRow(id: "s2", agentID: "a1")]
    await connect()
    try await startTurn()

    let startsBeforeSwitch = runner.startCount
    async let switched: Void = model.select(conversationID: "s2")
    await runner.waitUntilStartCount(atLeast: startsBeforeSwitch + 1)
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s2", agent: nil, resumed: true))
    await switched

    XCTAssertTrue(model.state(for: "s1").executionMayContinue)
    XCTAssertFalse(model.state(for: "s2").executionMayContinue)
    XCTAssertEqual(
      runner.shutdownCalls().first, .graceful(cancelRunningTurn: nil),
      "detaching keeps the session and does not cancel the run")
  }

  /// "New chat" must land on the empty chat state — no conversation
  /// selected, no new CLI child spawned — after gracefully
  /// disconnecting whatever was live, exactly like a normal
  /// `select`/`openNew` transition would.
  func testBeginNewConversationClearsSelectionAndDisconnectsGracefully() async {
    await connect()
    XCTAssertNotNil(model.selectedConversationID)
    XCTAssertTrue(model.isConnected)
    let startsBeforeNewChat = runner.startCount

    await model.beginNewConversation()

    XCTAssertNil(model.selectedConversationID)
    XCTAssertFalse(model.isConnected)
    XCTAssertFalse(model.isTransitioning)
    XCTAssertEqual(
      runner.startCount, startsBeforeNewChat, "beginNewConversation must not spawn a new child")
    XCTAssertEqual(
      runner.shutdownCalls().last, .graceful(cancelRunningTurn: nil),
      "the previous conversation is disconnected gracefully, exactly like detach() elsewhere")
  }

  /// A send still suspended in the OLD conversation's
  /// writer when the user switches away must not, on failing later, reset
  /// the turn the NEW conversation has since started — that reopened the
  /// gate for a second concurrent send.
  func testADelayedSendFailureFromAPreviousConversationLeavesTheCurrentTurnAlone() async throws {
    model.conversations = [ConversationRow(id: "s1", agentID: "a1"), ConversationRow(id: "s2", agentID: "a1")]
    await connect()
    runner.holdNextSend()
    model.setDraft("from s1")
    let oldSend = Task { await model.send() }
    await runner.waitUntilSendIsHeld()
    let oldOpID = try XCTUnwrap(model.turn.opID)

    let startsBeforeSwitch = runner.startCount
    async let switched: Void = model.select(conversationID: "s2")
    await runner.waitUntilStartCount(atLeast: startsBeforeSwitch + 1)
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s2", agent: nil, resumed: true))
    await switched

    model.setDraft("from s2")
    await model.send()
    let currentOpID = try XCTUnwrap(model.turn.opID)
    XCTAssertNotEqual(currentOpID, oldOpID)

    runner.failHeldSend(ChatCommandError.closed)
    await oldSend.value

    XCTAssertEqual(model.turn.opID, currentOpID, "the current conversation's turn is not the failing send's to end")
    XCTAssertFalse(model.canSend, "a second send must stay refused while the current turn runs")
    let oldItem = try XCTUnwrap(model.state(for: "s1").items.first { $0.id == oldOpID })
    XCTAssertTrue(oldItem.tags.contains { $0.hasPrefix("not sent") }, "the failure still lands on its own item")
    XCTAssertEqual(model.state(for: "s1").draft, "from s1", "the unsent text returns to its own composer")
  }

  /// A fatal is a property of the
  /// connection that raised it; a fresh child that reaches SESSION on the
  /// same conversation must not inherit it and keep Send refused forever.
  func testAConversationRecoveredOnAFreshChildAfterAFatalCanSendAgain() async {
    await connect()
    runner.emitLine(#"{"type":"FATAL","op_id":null,"code":"version_floor","message":"nope"}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertNotNil(model.state(for: "s1").lastFatal)

    let startsBefore = runner.startCount
    async let restarted: Void = model.restartOnFreshChild(conversationID: "s1")
    await runner.waitUntilStartCount(atLeast: startsBefore + 1)
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s1", agent: nil, resumed: true))
    await restarted

    model.setDraft("again")
    XCTAssertNil(model.currentState.lastFatal)
    XCTAssertTrue(model.canSend, "the recovered conversation accepts a send")
  }

  func testASecondSelectDuringAnInFlightTransitionReturnsOnlyAfterItsOwnTargetIsSelected() async {
    model.conversations = [
      ConversationRow(id: "A", agentID: "a1"),
      ConversationRow(id: "B", agentID: "a1"),
    ]
    async let first: Void = model.select(conversationID: "A")
    async let second: Void = model.select(conversationID: "B")

    // Feeding the runner's responses runs concurrently with the `await
    // second` below — under the bug, `second` returns almost immediately
    // (recording intent needed no `await` of its own), well before any of
    // this has even started; under the fix, `second` shares `first`'s
    // `Task` and cannot return before this loop has satisfied it.
    async let feeding: Void = { @MainActor in
      for attempt in 1...3 {
        await runner.waitUntilStartCount(atLeast: attempt)
        guard runner.startCount >= attempt else { break }
        runner.emitLine(hello)
        runner.emitLine(sessionLine(id: "B", agent: nil, resumed: true))
      }
    }()

    // The coalesced caller's `await` must span the whole transition, not
    // just the moment its request was recorded — otherwise a caller doing
    // `await model.select(id); render(model.currentState)` reads the
    // previous conversation intermittently, depending on scheduling.
    await second
    let observedAtSecondReturn = model.selectedConversationID
    await first
    await feeding

    XCTAssertEqual(
      observedAtSecondReturn, "B",
      "a coalesced caller's await must not return before its own target is live")
  }

  // MARK: disconnect

  func testDisconnectClearsLiveTurnStateNotJustTheController() async throws {
    await connect()
    try await startTurn()

    _ = await model.disconnect(cancelRunningTurn: false)

    XCTAssertEqual(model.turn, .idle, "a dead connection must not still report a running turn")
    XCTAssertNil(model.pending.cancel)
    XCTAssertFalse(model.isConnected)
  }

  /// Changing the CLI path in Settings while a conversation is connected
  /// must disconnect it gracefully (never kill a running turn) and leave a
  /// reconnect notice behind — the same `lastDisconnection` banner an
  /// unexpected drop already shows, complete with its "Reconnect" button —
  /// rather than silently leaving the live child running against the path
  /// Settings no longer shows as selected.
  func testHandleExecutablePathChangedDisconnectsGracefullyAndLeavesAReconnectNotice() async throws {
    await connect()

    await model.handleExecutablePathChanged()

    XCTAssertFalse(model.isConnected)
    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)])
    let notice = try XCTUnwrap(model.currentState.lastDisconnection)
    XCTAssertTrue(
      notice.localizedCaseInsensitiveContains("reconnect"),
      "the notice must point the user at reconnecting, not just report the disconnect")
  }

  /// A turn already in flight must not be cancelled by a Settings-triggered
  /// disconnect — only termination cancels a running turn.
  func testHandleExecutablePathChangedNeverCancelsARunningTurn() async throws {
    await connect()
    try await startTurn()
    let turnOpID = try XCTUnwrap(model.turn.opID)

    await model.handleExecutablePathChanged()

    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)])
    _ = turnOpID
  }

  /// A path change while a launch is
  /// still waiting for SESSION must not let that child, started from the
  /// old executable, come up connected afterwards.
  func testHandleExecutablePathChangedDuringAStartingLaunchTearsThatChildDown() async throws {
    async let opened: Void = model.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    runner.emitLine(hello)

    let changed = Task { await model.handleExecutablePathChanged() }
    for _ in 0..<50 { await Task.yield() }
    runner.emitLine(sessionLine())
    await opened
    await changed.value

    XCTAssertFalse(model.isConnected, "the child launched from the old path must not stay connected")
    XCTAssertNil(model.controller)
    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)], "that child is reaped")
    let notice = try XCTUnwrap(model.currentState.lastDisconnection)
    XCTAssertTrue(notice.localizedCaseInsensitiveContains("reconnect"))
  }

  func testHandleExecutablePathChangedIsANoOpWhenNotConnected() async {
    await model.handleExecutablePathChanged()

    XCTAssertEqual(runner.shutdownCalls(), [])
    XCTAssertNil(model.currentState.lastDisconnection)
  }

  // MARK: canSend

  func testCanSendRequiresEveryGateAtOnce() async throws {
    await connect()
    XCTAssertFalse(model.canSend, "an empty draft")
    model.setDraft("ping")
    XCTAssertTrue(model.canSend)

    await model.send()
    XCTAssertFalse(model.canSend, "a turn is in flight")

    let opID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(turnEndLine(opID: opID))
    await waitForRecords(model.appliedRecordCount + 1)
    model.setDraft("again")
    XCTAssertTrue(model.canSend)

    model.setUncertainForTesting()
    XCTAssertFalse(model.canSend, "uncertainty blocks sending until it is resolved")
  }

  func testSendIsReservedBeforeTheFirstSuspensionSoTwoRapidSendsCannotBothPass() async {
    await connect()
    model.setDraft("ping")

    async let a: Void = model.send()
    async let b: Void = model.send()
    _ = await (a, b)

    XCTAssertEqual(
      runner.sentCommands().filter { if case .send = $0 { return true } else { return false } }.count,
      1)
  }

  // MARK: delta coalescing and teardown

  func testSeveralDeltasWithinOneThrottleWindowPublishAsOneRevisionBump() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"a"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    let afterFirst = try XCTUnwrap(model.currentState.items.last(where: \.isAgentBubble))

    // Two more deltas, no `await` between them: both land inside the same
    // throttle window as each other and must coalesce into a single
    // scheduled flush rather than one publish per delta.
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"b"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:4","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"c"}}"#)
    await waitForRecords(model.appliedRecordCount + 2)

    let settled = try XCTUnwrap(model.currentState.items.last(where: \.isAgentBubble))
    XCTAssertEqual(settled.text, "abc", "deltas must apply in arrival order")
    XCTAssertEqual(
      settled.revision, afterFirst.revision + 1,
      "two deltas inside one throttle window must publish once, not twice")
  }

  func testDisconnectFlushesAPendingDeltaBeforeClearingLiveState() async throws {
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"par"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"tial"}}"#)
    // Deliberately does not await the throttle's own scheduled flush — this
    // is exactly the race `clearLiveState` must close: the second delta
    // sits only in the buffer when the connection tears down.
    await waitUntilAppliedRecordCountOnly(model.appliedRecordCount + 2)

    _ = await model.disconnect(cancelRunningTurn: false)

    XCTAssertEqual(
      agentText, "partial",
      "a delta still buffered when the connection tears down must not be dropped")
  }

  func testANewConversationsFirstDeltaSurvivesASwitchMidThrottleWindow() async throws {
    model.conversations = [
      ConversationRow(id: "s1", agentID: "a1"), ConversationRow(id: "s2", agentID: "a1"),
    ]
    await connect()
    try await startTurn()
    let opID = try XCTUnwrap(model.turn.opID)

    // The first delta on a fresh model always publishes synchronously (the
    // throttle's very first `shouldPublish()` call is unconditionally
    // true) — a second delta right behind it is what actually lands only in
    // the buffer, scheduled for a flush 33 ms later.
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"kept"}}"#)
    await waitUntilAppliedRecordCountOnly(model.appliedRecordCount + 1)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"stale"}}"#)
    await waitUntilAppliedRecordCountOnly(model.appliedRecordCount + 1)

    let startsBeforeSwitch = runner.startCount
    async let switched: Void = model.select(conversationID: "s2")
    await runner.waitUntilStartCount(atLeast: startsBeforeSwitch + 1)
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s2", agent: nil, resumed: true))
    await switched

    XCTAssertEqual(
      model.state(for: "s1").items.last(where: \.isAgentBubble)?.text, "keptstale",
      "the outgoing conversation's buffered delta must be settled, not dropped")

    try await startTurn(opID: "t2")
    let newOpID = try XCTUnwrap(model.turn.opID)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(newOpID)","sse_id":"s2:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"fresh"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(
      agentText, "fresh",
      "the new conversation's first delta must not be lost to a stale flush from the old one")
  }

  // MARK: canSendSuggestions

  func testCanSendSuggestionsMirrorsCanSendMinusTheDraftCheck() async throws {
    await connect()
    // No draft at all — `canSend` is false only because of the empty draft;
    // `canSendSuggestions` must not inherit that gate.
    XCTAssertFalse(model.canSend)
    XCTAssertTrue(model.canSendSuggestions)

    try await startTurn()
    XCTAssertFalse(model.canSend, "a turn is in flight")
    XCTAssertFalse(model.canSendSuggestions, "every other canSend gate still applies")
  }
}

extension TranscriptItem {
  var isAgentBubble: Bool { kind == .agent }
}
