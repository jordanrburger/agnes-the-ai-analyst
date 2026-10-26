import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

@MainActor
final class ChatModelDirectoryTests: XCTestCase {
  private var runner: FakeChatSessionRunner!
  private var cli: ChatTestCLI!
  private var model: ChatModel!

  private let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """

  override func setUp() async throws {
    runner = FakeChatSessionRunner()
    cli = ChatTestCLI()
    let runnerBox = runner!
    model = ChatModel(
      runnerFactory: { runnerBox },
      cli: cli,
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
  }

  private func connect(_ line: String) async {
    async let opened: Void = model.openNew(agentSlug: "bot")
    // `waitUntilStarted()`, not a bare `Task.yield()`: `emitLine` before the
    // fake runner's stream continuation exists silently drops the record
    // rather than buffering it (see `FakeChatSessionRunner`'s own doc
    // comment) — a real XCTest run under a real scheduler does not reliably
    // give `openNew()` enough turns for `Task.yield()` alone to be safe.
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(line)
    await opened
  }

  private func waitForRecords(
    _ count: Int, file: StaticString = #filePath, line: UInt = #line
  ) async {
    let deadline = Date().addingTimeInterval(2)
    while model.appliedRecordCount < count, Date() < deadline {
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
    // Without this, a test whose assertion happens to also hold for the
    // pre-record state passes vacuously when the record never arrives at
    // all.
    XCTAssertGreaterThanOrEqual(
      model.appliedRecordCount, count, "records never arrived", file: file, line: line)
    // As in `ChatModelTests`: a delta applied within the same throttle window
    // as a prior flush is published by a scheduled flush, not a synchronous
    // one — await it so `currentState` is settled for the caller's assertions.
    await model.awaitPendingFlushForTesting()
  }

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

  private func fatalLine() -> String {
    #"{"type":"FATAL","op_id":null,"code":"version_floor","message":"upgrade required","status":426,"body":null,"session_id":null}"#
  }

  private var emptySession: String {
    """
    {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
    "state":"active","resumed":false,"messages":[],"history_truncated":false}
    """
  }

  // MARK: discovery

  func testConversationRowsComeFromTheSessionsListing() async {
    cli.sessions = [
      ConversationRow(
        id: "s1", title: "Revenue", agentID: "a1", surface: "web",
        lastMessageAt: "2026-09-15T08:00:00+00:00", messageCount: 4, pinned: true),
      ConversationRow(id: "s2", title: "No agent", agentID: nil, messageCount: 1),
    ]

    await model.refreshConversations()

    XCTAssertEqual(model.conversations.map(\.id), ["s1", "s2"])
    XCTAssertTrue(model.conversations[0].isResumable)
    XCTAssertFalse(model.conversations[1].isResumable, "agent_id null is not resumable here")
  }

  /// A `CLI_EXIT` landing while termination has already begun must not
  /// spawn `agnes chat sessions` — that child could outlive
  /// `TerminationCoordinator`'s `reply(true)`.
  func testACLIExitDuringTerminationSpawnsNoListingRefresh() async {
    await connect(emptySession)
    let callsBefore = cli.listChatSessionsCallCount

    model.beginTerminating()
    runner.emitLine(
      #"{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"s1"}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    // Give any (wrongly) scheduled refresh Task every remaining scheduling
    // opportunity to run before asserting it never did.
    for _ in 0..<50 { await Task.yield() }

    XCTAssertEqual(
      cli.listChatSessionsCallCount, callsBefore,
      "a CLI_EXIT during termination must never spawn a listing refresh")
  }

  /// Same guard, exercised directly against the entry points themselves
  /// rather than through `reconcileDisconnection`'s `Task {}`.
  func testRefreshConversationsAndRefreshAgentsAreNoOpsAfterTerminationBegins() async {
    cli.sessions = [ConversationRow(id: "s1", agentID: "a1")]
    cli.agents = [AgentRow(id: "a1", slug: "bot", name: "Analyst bot")]

    model.beginTerminating()
    await model.refreshConversations()
    await model.refreshAgents()

    XCTAssertEqual(cli.listChatSessionsCallCount, 0)
    XCTAssertTrue(model.conversations.isEmpty)
    XCTAssertTrue(model.agents.isEmpty)
  }

  func testAgentRowsComeFromTheAgentListingAndResolveTheResumedAgentByID() async {
    cli.agents = [AgentRow(id: "a1", slug: "bot", name: "Analyst bot")]
    await model.refreshAgents()
    await connect(
      """
      {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":null,\
      "state":"active","resumed":true,"messages":[],"history_truncated":false}
      """)

    XCTAssertEqual(model.agentForCurrentConversation?.slug, "bot")
  }

  func testAFailedListingSurfacesAsAnErrorAndKeepsThePreviousRows() async {
    cli.sessions = [ConversationRow(id: "s1", agentID: "a1")]
    await model.refreshConversations()
    cli.sessionsError = AgnesCLIError.commandFailed(exitCode: 1, standardError: "offline")

    await model.refreshConversations()

    XCTAssertEqual(model.conversations.map(\.id), ["s1"])
    XCTAssertNotNil(model.conversationsError)
  }

  func testAnAdoptedConversationRowSurvivesAListingThatHasNotCaughtUpYet() async {
    await connect(emptySession)
    cli.sessions = [ConversationRow(id: "other", agentID: "a2")]

    await model.refreshConversations()

    XCTAssertTrue(
      model.conversations.contains { $0.id == "s1" },
      "the locally adopted row is not dropped by a listing that has not caught up")
    XCTAssertEqual(model.conversations.first?.id, "other", "server rows keep the server's order")
  }

  /// A row an earlier listing returned is server
  /// state, so a later listing that omits it (archived, deleted) removes it.
  func testAConversationTheServerNoLongerListsIsDropped() async {
    cli.sessions = [ConversationRow(id: "s1", agentID: "a1"), ConversationRow(id: "s2", agentID: "a1")]
    await model.refreshConversations()
    cli.sessions = [ConversationRow(id: "s1", agentID: "a1")]

    await model.refreshConversations()

    XCTAssertEqual(model.conversations.map(\.id), ["s1"])
  }

  func testAnAgentTheServerNoLongerListsIsDropped() async {
    cli.agents = [AgentRow(id: "a1", slug: "bot", name: "Bot"), AgentRow(id: "a2", slug: "old", name: "Old")]
    await model.refreshAgents()
    cli.agents = [AgentRow(id: "a1", slug: "bot", name: "Bot")]

    await model.refreshAgents()

    XCTAssertEqual(model.agents.map(\.id), ["a1"])
  }

  /// A locally adopted row is kept only until a listing confirms it; from
  /// then on it is an ordinary server row and a later omission removes it.
  func testAnAdoptedRowOnceListedIsDroppedWhenALaterListingOmitsIt() async {
    await connect(emptySession)
    cli.sessions = [ConversationRow(id: "s1", agentID: "a1")]
    await model.refreshConversations()
    cli.sessions = [ConversationRow(id: "other", agentID: "a2")]

    await model.refreshConversations()

    XCTAssertEqual(model.conversations.map(\.id), ["other"])
  }

  func testAListingCrossedByATransitionIsReissuedOnceWithFreshResults() async {
    cli.sessions = [ConversationRow(id: "before", agentID: "a1")]
    cli.blockNextListChatSessions()

    async let refreshed: Void = model.refreshConversations()
    await cli.waitUntilListChatSessionsIsBlocked()
    // A real transition while the first attempt is still suspended — this is
    // what "crossed by a transition" means, not a simulated counter bump.
    await connect(emptySession)
    cli.sessions = [ConversationRow(id: "after", agentID: "a1")]
    cli.resumeListChatSessions()
    await refreshed

    XCTAssertEqual(
      cli.listChatSessionsCallCount, 2, "a crossed listing is re-issued exactly once")
    XCTAssertTrue(model.conversations.contains { $0.id == "after" })
    XCTAssertFalse(
      model.conversations.contains { $0.id == "before" },
      "the stale result from the crossed attempt is not the one applied")
  }

  // MARK: history

  func testResumedHistoryBecomesTranscriptItemsKeyedByServerID() async throws {
    let records = try ChatFixture.records("handauthored_history_content_truncated")
    guard case .session(let info) = records[1] else { return XCTFail("record 1 is not SESSION") }

    await connect(String(decoding: try ChatFixture.lines("handauthored_history_content_truncated")[1], as: UTF8.self))

    let items = model.currentState.items
    XCTAssertEqual(items.map(\.id), info.messages.map(\.id))
    XCTAssertEqual(items.map(\.kind), [.user, .agent, .agent, .note])
    XCTAssertTrue(items.allSatisfy(\.isPersisted))
    XCTAssertEqual(items[2].contentTruncated, true)
    XCTAssertEqual(items[3].role, "system", "an unexpected role is kept, not dropped")
    XCTAssertEqual(
      items[1].text, "Here is the summary", "the persisted trailer is lifted on resume too")
    XCTAssertEqual(items[1].actions, ["Show the top rows", "Chart it by month"])
    // A non-standard role must carry its raw payload, or "rendered as
    // inspectable entries" (the spec's own wording) is not actually true —
    // there would be nothing to inspect.
    XCTAssertNotNil(items[3].raw, "a non-standard history role must be inspectable")
  }

  /// Same requirement as above, isolated to the pure mapping function rather
  /// than a full fixture round-trip.
  func testHistoryItemCarriesRawForNonStandardRolesSoTheyAreInspectable() {
    let message = ChatHistoryMessage(
      id: "m9", role: "tool", content: "tool output", toolCalls: nil,
      createdAt: "2026-01-01T00:00:00Z", contentTruncated: false)

    let item = TranscriptItem(historyMessage: message)

    XCTAssertEqual(item.kind, .note)
    XCTAssertEqual(item.raw, .object([
      "id": .string("m9"),
      "role": .string("tool"),
      "content": .string("tool output"),
      "tool_calls": .null,
      "created_at": .string("2026-01-01T00:00:00Z"),
    ]))
  }

  /// Standard roles must not gain a raw payload they never had before —
  /// this is additive only for the roles that had nothing to inspect.
  func testHistoryItemDoesNotAddARawPayloadForStandardRoles() {
    let user = TranscriptItem(
      historyMessage: ChatHistoryMessage(
        id: "u1", role: "user", content: "hi", toolCalls: nil, createdAt: nil,
        contentTruncated: false))
    XCTAssertNil(user.raw)
  }

  func testTheConversationLevelCapMarkerIsDistinctFromThePerMessageOne() async throws {
    await connect(String(decoding: try ChatFixture.lines("handauthored_history_truncated")[1], as: UTF8.self))

    XCTAssertTrue(model.currentState.historyTruncated)
    XCTAssertFalse(model.currentState.items.contains(where: \.contentTruncated))
  }

  func testReconciliationKeepsUnconfirmedLocalItemsAfterThePersistedOnes() async {
    await connect(emptySession)
    model.setDraft("local one")
    await model.send()
    let opID = model.turn.opID!
    runner.emit(.processExited(1))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 1)

    model.applyHistoryForTesting(
      [
        ChatHistoryMessage(
          id: "m1", role: "user", content: "persisted", toolCalls: nil,
          createdAt: nil, contentTruncated: false)
      ],
      historyTruncated: false,
      key: "s1")

    let items = model.currentState.items
    XCTAssertEqual(items.first?.id, "m1")
    XCTAssertTrue(items.last!.isUnconfirmed)
    XCTAssertEqual(items.last?.id, opID, "never deduplicated by text")
  }

  // MARK: reconciliation

  func testACleanTurnEndMarksBothItemsPersistedSoAFollowingHistoryRefreshNeverDuplicates() async {
    await connect(emptySession)
    model.setDraft("question")
    await model.send()
    let opID = model.turn.opID!
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:1","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"answer"}}"#
    )
    await waitForRecords(model.appliedRecordCount + 1)
    runner.emitLine(turnEndLine(opID: opID))
    await waitForRecords(model.appliedRecordCount + 1)

    let agentItemID = model.currentState.items.first { $0.kind == .agent }!.id

    // The server's own counterparts for the exact same turn, as a resume or
    // a later `refreshHistory()` would deliver them.
    model.applyHistoryForTesting(
      [
        ChatHistoryMessage(
          id: opID, role: "user", content: "question", toolCalls: nil, createdAt: nil,
          contentTruncated: false),
        ChatHistoryMessage(
          id: agentItemID, role: "assistant", content: "answer", toolCalls: nil, createdAt: nil,
          contentTruncated: false),
      ],
      historyTruncated: false,
      key: "s1")

    let items = model.currentState.items
    XCTAssertEqual(items.filter { $0.role == "user" }.count, 1, "the user turn is not duplicated")
    XCTAssertEqual(items.filter { $0.kind == .agent }.count, 1, "the answer is not duplicated")
  }

  func testAMidTurnHistoryRefreshDoesNotLeaveTheAnswerUnconfirmedAfterACleanFinish() async {
    await connect(emptySession)
    model.setDraft("question")
    await model.send()
    let opID = model.turn.opID!
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:1","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"partial"}}"#
    )
    await waitForRecords(model.appliedRecordCount + 1)

    // A history refresh mid-turn: the server has not seen this turn yet, so
    // the reconciliation correctly flags the still-open answer unconfirmed.
    model.applyHistoryForTesting([], historyTruncated: false, key: "s1")
    let agentItemID = model.currentState.items.first { $0.kind == .agent }!.id
    XCTAssertTrue(model.currentState.items.first { $0.id == agentItemID }!.isUnconfirmed)

    runner.emitLine(turnEndLine(opID: opID))
    await waitForRecords(model.appliedRecordCount + 1)

    let agentItem = model.currentState.items.first { $0.id == agentItemID }!
    XCTAssertFalse(
      agentItem.isUnconfirmed, "a clean finish clears the mid-refresh unconfirmed flag")
    XCTAssertTrue(agentItem.isPersisted)
  }

  func testAStaleHistoryResultFromAnOlderGenerationIsRejected() async {
    await connect(emptySession)
    let stale = model.connectionGeneration - 1
    model.applyForTesting(
      generation: stale,
      record: .opResult(
        opID: "h1", op: "history",
        result: .object(["messages": .array([]), "history_truncated": .bool(true)])))

    XCTAssertFalse(model.currentState.historyTruncated)
  }

  func testAHistoryResultWithAnArchivedStateMarksTheConversationReadOnly() async {
    await connect(emptySession)
    XCTAssertFalse(model.currentState.isReadOnly)
    await model.refreshHistory()
    let opID = model.pending.history!

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID)","op":"history","ok":true,"result":{"state":"archived","agent_id":"a1","messages":[],"history_truncated":false}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertTrue(model.currentState.isReadOnly)
  }

  func testAHistoryResultWithANullStateNeverClearsAnExistingReadOnlyFlag() async {
    await connect(emptySession)
    model.applyHistoryForTesting([], historyTruncated: false, key: "s1")
    // Establish a read-only flag out of band, the way an earlier archived
    // history result or a resume of an archived session would.
    model.mutate("s1") { $0.isReadOnly = true }
    await model.refreshHistory()
    let opID = model.pending.history!

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID)","op":"history","ok":true,"result":{"state":null,"agent_id":"a1","messages":[],"history_truncated":false}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertTrue(
      model.currentState.isReadOnly,
      "decodeSession's \"active\" default for a null state must never clear a real flag")
  }

  func testAHistoryResultWithNoMessagesFieldLeavesTheTranscriptAlone() async {
    await connect(
      String(decoding: try! ChatFixture.lines("handauthored_history_truncated")[1], as: UTF8.self))
    let itemsBefore = model.currentState.items
    await model.refreshHistory()
    let opID = model.pending.history!

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID)","op":"history","ok":true,"result":{"state":"active","agent_id":"a1"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    // The malformed result appends one explanatory activity note; every
    // pre-existing item survives untouched ahead of it.
    XCTAssertEqual(
      Array(model.currentState.items.prefix(itemsBefore.count)).map(\.id), itemsBefore.map(\.id))
    XCTAssertTrue(model.currentState.historyTruncated, "the earlier cap marker is not wiped either")
  }

  func testRefreshHistoryNeverClearsTheUncertaintyMarker() async {
    await connect(emptySession)
    model.setUncertainForTesting()

    await model.refreshHistory()
    let opID = model.pending.history
    XCTAssertNotNil(opID)
    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID!)","op":"history","ok":true,"result":{"state":"active","agent_id":"a1","messages":[],"history_truncated":false}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertNil(model.pending.history)
    XCTAssertTrue(
      model.currentState.executionMayContinue,
      "a snapshot of persisted messages proves nothing about execution")
  }

  // MARK: command gate

  func testUploadIsRefusedAfterFatal() async {
    await connect(emptySession)
    runner.emitLine(fatalLine())
    await waitForRecords(model.appliedRecordCount + 1)

    await model.upload(url: URL(fileURLWithPath: "/tmp/a.csv"), kind: .data, asTable: nil)

    XCTAssertNil(model.pending.upload)
    XCTAssertTrue(
      runner.sentCommands().filter { if case .upload = $0 { return true } else { return false } }
        .isEmpty,
      "a fatal session must never admit an upload")
  }

  func testRefreshHistoryIsRefusedAfterFatal() async {
    await connect(emptySession)
    runner.emitLine(fatalLine())
    await waitForRecords(model.appliedRecordCount + 1)

    await model.refreshHistory()

    XCTAssertNil(model.pending.history)
    XCTAssertTrue(
      runner.sentCommands().filter { if case .history = $0 { return true } else { return false } }
        .isEmpty,
      "a fatal session must never admit a history refresh")
  }

  func testUploadIsRefusedDuringStartupBeforeTheSessionIsReady() async {
    async let opened: Void = model.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    // `self.controller` already exists at this point, but no HELLO/SESSION
    // has been sent yet, so `isConnected` is still false.
    XCTAssertFalse(model.isConnected)

    await model.upload(url: URL(fileURLWithPath: "/tmp/a.csv"), kind: .data, asTable: nil)

    XCTAssertNil(model.pending.upload)
    XCTAssertTrue(
      runner.sentCommands().filter { if case .upload = $0 { return true } else { return false } }
        .isEmpty,
      "a command issued mid-startup, before HELLO/SESSION, must never be admitted")

    runner.emitLine(hello)
    runner.emitLine(emptySession)
    await opened
  }

  func testRefreshHistoryIsRefusedDuringStartupBeforeTheSessionIsReady() async {
    async let opened: Void = model.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    XCTAssertFalse(model.isConnected)

    await model.refreshHistory()

    XCTAssertNil(model.pending.history)
    XCTAssertTrue(
      runner.sentCommands().filter { if case .history = $0 { return true } else { return false } }
        .isEmpty)

    runner.emitLine(hello)
    runner.emitLine(emptySession)
    await opened
  }

  // MARK: uploads

  func testUploadReservesItsSlotBeforeSuspendingAndBlocksASecondUpload() async {
    await connect(emptySession)
    let file = URL(fileURLWithPath: "/tmp/report.csv")

    async let a: Void = model.upload(url: file, kind: .data, asTable: "report")
    async let b: Void = model.upload(url: file, kind: .data, asTable: "report")
    _ = await (a, b)

    XCTAssertEqual(
      runner.sentCommands().filter { if case .upload = $0 { return true } else { return false } }
        .count, 1)
    XCTAssertNotNil(model.pending.upload)
    model.setDraft("ping")
    XCTAssertFalse(model.canSend, "an upload in flight blocks Send")
  }

  func testAnUploadResultBecomesAnHonestChipAndAComposerReference() async {
    await connect(emptySession)
    await model.upload(url: URL(fileURLWithPath: "/tmp/report.csv"), kind: .data, asTable: "report")
    let opID = model.pending.upload!

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID)","op":"upload","ok":true,"result":{"filename":"report.csv","workspace_path":"uploads/report.csv","size_bytes":10,"kind":"data","table_name":"report","hint":"registered"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertNil(model.pending.upload)
    let attachment = model.currentState.attachments.first
    XCTAssertEqual(attachment?.summary, "uploads/report.csv — registered as report")
    XCTAssertTrue(model.currentState.draft.contains("Attached: uploads/report.csv"))
  }

  func testAnUnregisteredDataUploadSaysSoRatherThanClaimingATable() async {
    await connect(emptySession)
    await model.upload(url: URL(fileURLWithPath: "/tmp/notes.csv"), kind: .data, asTable: nil)
    let opID = model.pending.upload!

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID)","op":"upload","ok":true,"result":{"filename":"notes.csv","workspace_path":"uploads/notes.csv","size_bytes":10,"kind":"data","table_name":null,"hint":"column names could not be inferred"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(
      model.currentState.attachments.first?.summary,
      "uploads/notes.csv — not registered: column names could not be inferred")
  }

  func testAFailedUploadClearsTheSlotAndIsNeverRetriedAutomatically() async {
    await connect(emptySession)
    await model.upload(url: URL(fileURLWithPath: "/tmp/big.csv"), kind: .data, asTable: nil)
    let opID = model.pending.upload!

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(opID)","op":"upload","code":"transport_error","message":"deadline","reason":"deadline"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertNil(model.pending.upload)
    XCTAssertTrue(model.currentState.attachments.isEmpty)
    XCTAssertEqual(
      runner.sentCommands().filter { if case .upload = $0 { return true } else { return false } }
        .count, 1,
      "side_effects possible means no automatic retry")
  }

  func testUploadKindIsInferredFromTheExtensionAndIsOverridable() {
    XCTAssertEqual(ChatUploadKind.inferred(for: URL(fileURLWithPath: "/tmp/a.csv")), .data)
    XCTAssertEqual(ChatUploadKind.inferred(for: URL(fileURLWithPath: "/tmp/a.png")), .image)
    XCTAssertEqual(ChatUploadKind.inferred(for: URL(fileURLWithPath: "/tmp/a.pdf")), .document)
  }

  func testRemoveAttachmentRemovesExactlyThatChipAndLeavesTheDraftAlone() async {
    await connect(emptySession)
    await model.upload(url: URL(fileURLWithPath: "/tmp/a.csv"), kind: .data, asTable: "a")
    let opID1 = model.pending.upload!
    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID1)","op":"upload","ok":true,"result":{"filename":"a.csv","workspace_path":"uploads/a.csv","size_bytes":1,"kind":"data","table_name":"a","hint":"registered"}}"#
    )
    await waitForRecords(model.appliedRecordCount + 1)

    await model.upload(url: URL(fileURLWithPath: "/tmp/b.csv"), kind: .data, asTable: "b")
    let opID2 = model.pending.upload!
    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID2)","op":"upload","ok":true,"result":{"filename":"b.csv","workspace_path":"uploads/b.csv","size_bytes":1,"kind":"data","table_name":"b","hint":"registered"}}"#
    )
    await waitForRecords(model.appliedRecordCount + 1)
    let draftBefore = model.currentState.draft

    model.removeAttachment(id: opID1)

    XCTAssertEqual(model.currentState.attachments.map(\.id), [opID2])
    XCTAssertEqual(model.currentState.draft, draftBefore, "removing a chip does not touch the draft")
  }

  // MARK: dropped-pending surfacing

  func testATeardownAbandonsAPendingHistoryRequestWithAVisibleNote() async {
    await connect(emptySession)
    await model.refreshHistory()
    XCTAssertNotNil(model.pending.history)

    _ = await model.disconnect(cancelRunningTurn: false)

    XCTAssertNil(model.pending.history)
    XCTAssertTrue(
      model.state(for: "s1").items.contains { $0.text.contains("History") && $0.text.contains("abandoned") })
  }

  func testATeardownAbandonsAPendingUploadRequestWithAVisibleNote() async {
    await connect(emptySession)
    await model.upload(url: URL(fileURLWithPath: "/tmp/x.csv"), kind: .data, asTable: nil)
    XCTAssertNotNil(model.pending.upload)

    _ = await model.disconnect(cancelRunningTurn: false)

    XCTAssertNil(model.pending.upload)
    XCTAssertTrue(
      model.state(for: "s1").items.contains { $0.text.contains("Upload") && $0.text.contains("abandoned") })
  }

  func testATeardownAbandonsAPendingCancelRequestWithAVisibleNote() async {
    await connect(emptySession)
    model.setDraft("ping")
    await model.send()
    await model.stop()
    XCTAssertNotNil(model.pending.cancel)

    _ = await model.disconnect(cancelRunningTurn: false)

    XCTAssertNil(model.pending.cancel)
    XCTAssertTrue(
      model.state(for: "s1").items.contains { $0.text.contains("Cancel") && $0.text.contains("abandoned") })
  }

  func testUncertainBannerTextIsTheSpecWording() {
    XCTAssertEqual(
      model.uncertainBannerText,
      "The previous request may still be running on the server. Cancel it (best effort), "
        + "start a new conversation, or check on the web and continue.")
  }

  // MARK: uncertainty actions

  func testCancelUncertainTurnSendsACancelAndKeepsTheBanner() async {
    await connect(emptySession)
    model.setDraft("ping")
    await model.send()
    let turnOpID = model.turn.opID!
    runner.emitLine(
      """
      {"type":"TURN_END","op_id":"\(turnOpID)","outcome":"transport_error",\
      "request_state":"admitted","remote_state":"unknown","stream_complete":true,\
      "dropped_records":0,"error":null}
      """)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertTrue(model.currentState.executionMayContinue)

    await model.cancelUncertainTurn()
    let cancelOpID = model.pending.cancel!.opID
    XCTAssertEqual(runner.sentCommands().last, .cancel(opID: cancelOpID, targetOpID: turnOpID))

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(cancelOpID)","op":"cancel","ok":true,"result":{"request_sent":true,"applied":null}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertTrue(
      model.currentState.executionMayContinue,
      "a best-effort cancel with applied:null never clears the marker")
    XCTAssertTrue(
      model.currentState.items.contains { $0.text.contains("unknown") },
      "the ack is reported honestly")
  }

  /// The CLI child keeps its own `uncertain_op_id` after an uncertain
  /// `TURN_END` and refuses every later `send` with `session_uncertain`;
  /// only a fresh child starts without it. So "Continue anyway" must resume
  /// the same session on a new child before Send comes back.
  func testContinueAnywayRestartsTheChildOnTheSameSessionBeforeReEnablingSend() async {
    await connect(emptySession)
    model.setUncertainForTesting()
    model.setDraft("keep me")
    let startsBefore = runner.startCount

    async let continued: Void = model.continueAnyway()
    await runner.waitUntilStartCount(atLeast: startsBefore + 1)
    XCTAssertFalse(model.canSend, "Send must stay off until the fresh child is ready")
    runner.emitLine(hello)
    runner.emitLine(
      """
      {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":null,\
      "state":"active","resumed":true,"messages":[],"history_truncated":false}
      """)
    await continued

    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)])
    XCTAssertEqual(model.lastLaunch?.arguments, ["chat", "--session", "s1", "--jsonl"])
    XCTAssertEqual(model.selectedConversationID, "s1")
    XCTAssertFalse(model.currentState.executionMayContinue)
    XCTAssertNil(model.currentState.uncertainOpID)
    XCTAssertEqual(model.currentState.draft, "keep me", "the user's draft survives the restart")
    XCTAssertTrue(
      model.currentState.items.contains { $0.text.contains("checked on the web") },
      "\(model.currentState.items.map(\.text))")
    XCTAssertTrue(model.canSend, model.sendBlockedReason ?? "")
  }

  func testContinueAnywayKeepsTheBannerWhenTheFreshChildCannotStart() async {
    await connect(emptySession)
    model.setUncertainForTesting()
    let startsBefore = runner.startCount

    async let continued: Void = model.continueAnyway()
    await runner.waitUntilStartCount(atLeast: startsBefore + 1)
    runner.emit(.processExited(1))
    runner.finish()
    await continued

    XCTAssertFalse(model.isConnected)
    XCTAssertTrue(
      model.currentState.executionMayContinue,
      "a restart that failed must not silently clear the uncertainty")
    XCTAssertFalse(model.canSend)
  }

  func testStartFreshOpensANewConversationWithTheSameAgentResolvedByID() async {
    cli.agents = [AgentRow(id: "a1", slug: "bot", name: "Analyst bot")]
    await model.refreshAgents()
    await connect(emptySession)
    model.setUncertainForTesting()

    let startsBeforeFresh = runner.startCount
    async let fresh: Void = model.startFresh()
    await runner.waitUntilStartCount(atLeast: startsBeforeFresh + 1)
    runner.emitLine(hello)
    runner.emitLine(
      """
      {"type":"SESSION","op_id":null,"session_id":"s9","agent_id":"a1","agent_slug":"bot",\
      "state":"active","resumed":false,"messages":[],"history_truncated":false}
      """)
    await fresh

    XCTAssertEqual(model.lastLaunch?.arguments, ["chat", "--agent", "bot", "--jsonl"])
    XCTAssertEqual(model.selectedConversationID, "s9")
    XCTAssertFalse(model.currentState.executionMayContinue)
  }

  func testStartFreshWithAnUnknownAgentAsksInsteadOfGuessing() async {
    await connect(emptySession)
    model.agents = []

    await model.startFresh()

    XCTAssertTrue(model.isAgentPickerPresented)
    XCTAssertEqual(runner.startCount, 1, "no second launch was attempted")
  }

  // MARK: - Reconciliation listing covers every page

  /// The server answers 50 sessions by default; the listing that proves a
  /// deletion must page through all of them, or an older open conversation
  /// is taken for deleted.
  func testTheReconciliationListingPagesThroughEverySession() async {
    let cli = ChatTestCLI()
    let first = (1...200).map { ConversationRow(id: "s\($0)") }
    cli.setSessionPages(
      [
        "": .success(ConversationPage(rows: first, nextCursor: "p2")),
        "p2": .success(ConversationPage(rows: [ConversationRow(id: "s275")], nextCursor: nil)),
      ], forScope: .all)
    let chat = ChatModel(cli: cli, executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    let rows = await chat.fetchAllConversationsForReconciliation(
      executable: URL(fileURLWithPath: "/tmp/agnes"))

    XCTAssertEqual(rows?.count, 201)
    XCTAssertEqual(rows?.last?.id, "s275")
    XCTAssertEqual(cli.listChatSessionsCalls.map(\.cursor), [nil, "p2"])
    XCTAssertTrue(cli.listChatSessionsCalls.allSatisfy { $0.scope == .all && $0.limit != nil })
  }

  /// A later page that fails leaves the listing incomplete, so nothing may
  /// be judged deleted from it.
  func testAFailedLaterPageYieldsNoReconciliationListing() async {
    let cli = ChatTestCLI()
    cli.setSessionPages(
      [
        "": .success(ConversationPage(rows: [ConversationRow(id: "s1")], nextCursor: "p2")),
        "p2": .failure(AgnesCLIError.invalidJSON("boom")),
      ], forScope: .all)
    let chat = ChatModel(cli: cli, executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    let rows = await chat.fetchAllConversationsForReconciliation(
      executable: URL(fileURLWithPath: "/tmp/agnes"))
    XCTAssertNil(rows)
  }

  // MARK: - A listing overtaken twice publishes nothing

  /// A listing is retried when the directory moved while it ran; if it moved
  /// again during the retry, that answer is stale too and must be dropped,
  /// never published into the directory.
  func testAConversationListingOvertakenOnItsRetryPublishesNothing() async {
    let cli = ChatTestCLI()
    cli.sessions = [ConversationRow(id: "stale")]
    let chat = ChatModel(cli: cli, executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    cli.blockNext("listChatSessions", count: 2)
    async let listed: Void = chat.refreshConversations()
    await cli.waitUntilBlocked("listChatSessions")
    chat.bumpDirectoryEpochForTesting()
    cli.resume("listChatSessions")
    await cli.waitUntilBlocked("listChatSessions")
    chat.bumpDirectoryEpochForTesting()
    cli.resume("listChatSessions")
    await listed

    XCTAssertTrue(chat.conversations.isEmpty, "\(chat.conversations.map(\.id))")
    XCTAssertFalse(chat.lastRefreshSucceeded)
    XCTAssertNil(chat.conversationsError)
  }

  func testAnAgentListingOvertakenOnItsRetryPublishesNothing() async {
    let cli = ChatTestCLI()
    cli.agents = [AgentRow(id: "a1", slug: "stale", name: "Stale")]
    let chat = ChatModel(cli: cli, executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    cli.blockNext("listAgents", count: 2)
    async let listed: Void = chat.refreshAgents()
    await cli.waitUntilBlocked("listAgents")
    chat.bumpDirectoryEpochForTesting()
    cli.resume("listAgents")
    await cli.waitUntilBlocked("listAgents")
    chat.bumpDirectoryEpochForTesting()
    cli.resume("listAgents")
    await listed

    XCTAssertTrue(chat.agents.isEmpty)
    XCTAssertNil(chat.agentsError)
  }
}
