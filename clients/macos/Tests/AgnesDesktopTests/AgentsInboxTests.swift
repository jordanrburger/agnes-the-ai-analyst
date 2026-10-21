import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class AgentConversationsTestCLI: AgnesCLIProviding, @unchecked Sendable {
  private let lock = NSLock()
  private var _available = true
  private var _conversationsJSON = #"{"data":[],"source":"server"}"#
  private var _conversationCalls = 0

  var available: Bool {
    get { lock.withLock { _available } }
    set { lock.withLock { _available = newValue } }
  }
  var conversationsJSON: String {
    get { lock.withLock { _conversationsJSON } }
    set { lock.withLock { _conversationsJSON = newValue } }
  }
  var conversationCalls: Int { lock.withLock { _conversationCalls } }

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
  private var _probeFailures = 0
  var probeFailures: Int {
    get { lock.withLock { _probeFailures } }
    set { lock.withLock { _probeFailures = newValue } }
  }
  func commandAvailable(executable: URL, path: [String]) async throws -> Bool {
    let fail = lock.withLock { () -> Bool in
      guard _probeFailures > 0 else { return false }
      _probeFailures -= 1
      return true
    }
    if fail { throw AgnesCLIError.commandFailed(exitCode: 2, standardError: "boom") }
    return available
  }
  private var _notificationPages: [InboxSection: [NotificationItem]] = [:]
  var notificationPages: [InboxSection: [NotificationItem]] {
    get { lock.withLock { _notificationPages } }
    set { lock.withLock { _notificationPages = newValue } }
  }
  func notifications(executable: URL, section: InboxSection, before: String?, limit: Int)
    async throws -> NotificationPage
  { NotificationPage(items: notificationPages[section] ?? [], nextCursor: nil) }
  func agentConversations(executable: URL) async throws -> [AgentConversationRow] {
    let text = lock.withLock { () -> String in
      _conversationCalls += 1
      return _conversationsJSON
    }
    return try AgnesCLIOutputParser.parseAgentConversations(text)
  }
}

@MainActor
final class AgentsInboxTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")
  private var runner: FakeChatSessionRunner!
  private var model: ChatModel!

  override func setUp() async throws {
    let freshRunner = FakeChatSessionRunner()
    runner = freshRunner
    model = ChatModel(
      runnerFactory: { freshRunner }, cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
  }

  private func connect(hello: String, session: String) async {
    async let opened: Void = model.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)
    await opened
  }

  private func waitForRecords(_ count: Int, file: StaticString = #filePath, line: UInt = #line) async {
    let deadline = Date().addingTimeInterval(2)
    while model.appliedRecordCount < count {
      if Date() > deadline {
        return XCTFail("timed out waiting for \(count) records", file: file, line: line)
      }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
  }

  private func fixtureLines(_ name: String) throws -> [String] {
    try ChatFixture.lines(name).map { String(decoding: $0, as: UTF8.self) }
  }

  private func card(_ requestID: String) -> InteractiveCard? {
    model.currentState.items.first { $0.id == TranscriptItem.cardItemID(requestID) }?.card
  }

  private func lastCommand() -> ChatCommand? { runner.sentCommands().last }

  private func sendTurn() async throws -> String {
    model.setDraft("run it")
    await model.send()
    guard case .send(let opID, _, let interactive) = try XCTUnwrap(lastCommand()) else {
      XCTFail("expected a send")
      return ""
    }
    XCTAssertTrue(interactive, "a client that renders cards says so on every send")
    return opID
  }

  func testApprovalCardLifecycleReplaysTheGoldenTranscript() async throws {
    let lines = try fixtureLines("approval_allow")
    await connect(hello: lines[0], session: lines[1])
    let turn = try await sendTurn()
    let wire = lines.map { $0.replacingOccurrences(of: #""op_id":"t1""#, with: #""op_id":"\#(turn)""#) }

    runner.emitLine(wire[2])
    runner.emitLine(wire[3])
    runner.emitLine(wire[3])
    await waitForRecords(5)
    XCTAssertEqual(card("appr-1")?.phase, .awaiting)
    XCTAssertEqual(
      model.currentState.items.filter { $0.kind == .card }.count, 1, "a replayed request is not drawn twice")

    await model.approve(requestID: "appr-1", decision: .allow)
    guard case .approve(let approveOp, "appr-1", "allow") = try XCTUnwrap(lastCommand()) else {
      return XCTFail("expected an approve op, got \(String(describing: lastCommand()))")
    }
    XCTAssertEqual(card("appr-1")?.phase, .sending(opID: approveOp))
    let sentBefore = runner.sentCommands().count
    await model.approve(requestID: "appr-1", decision: .deny)
    XCTAssertEqual(runner.sentCommands().count, sentBefore, "a card in flight takes no second answer")

    runner.emitLine(wire[4].replacingOccurrences(of: #""op_id":"a1""#, with: #""op_id":"\#(approveOp)""#))
    await waitForRecords(6)
    XCTAssertEqual(card("appr-1")?.phase, .delivered)

    for line in wire[5...8] { runner.emitLine(line) }
    await waitForRecords(10)
    XCTAssertEqual(card("appr-1")?.phase, .resolved(decision: "allow", answers: [:]))
    XCTAssertEqual(model.turn, .idle)
  }

  func testQuestionCardIsDismissedThroughTheAnswerOp() async throws {
    let lines = try fixtureLines("question_dismissed")
    await connect(hello: lines[0], session: lines[1])
    let turn = try await sendTurn()
    let wire = lines.map { $0.replacingOccurrences(of: #""op_id":"t1""#, with: #""op_id":"\#(turn)""#) }
    runner.emitLine(wire[2])
    runner.emitLine(wire[3])
    await waitForRecords(4)
    guard case .question(let prompts) = try XCTUnwrap(card("ques-1")).kind else {
      return XCTFail("expected a question card")
    }
    XCTAssertEqual(prompts.first?.options.map(\.label), ["staging", "prod"])
    XCTAssertNil(InteractiveCardDecoder.answers(for: prompts, drafts: [:]), "nothing chosen, nothing to submit")
    XCTAssertEqual(
      InteractiveCardDecoder.answers(for: prompts, drafts: [0: QuestionAnswerDraft(other: " eu-west ")]),
      ["Which environment?": "eu-west"])

    await model.dismiss(requestID: "ques-1")
    let dismissal = try XCTUnwrap(lastCommand())
    let line = String(decoding: try dismissal.jsonLine(), as: UTF8.self)
    XCTAssertTrue(line.contains(#""dismissed":true"#), line)
    XCTAssertFalse(line.contains("answers"), line)

    let resolvedFirst = wire[5]
    runner.emitLine(resolvedFirst)
    runner.emitLine(wire[4].replacingOccurrences(of: #""op_id":"q1""#, with: #""op_id":"\#(dismissal.opID)""#))
    await waitForRecords(6)
    XCTAssertEqual(
      card("ques-1")?.phase, .resolved(decision: "dismissed", answers: [:]),
      "the resolution event is authoritative whichever order it arrives in")
  }

  func testAnUnansweredCardIsRetiredWhenTheTurnEnds() async throws {
    let lines = try fixtureLines("approval_allow")
    await connect(hello: lines[0], session: lines[1])
    let turn = try await sendTurn()
    let wire = lines.map { $0.replacingOccurrences(of: #""op_id":"t1""#, with: #""op_id":"\#(turn)""#) }
    runner.emitLine(wire[2])
    runner.emitLine(wire[3])
    runner.emitLine(wire[7])
    runner.emitLine(wire[8])
    await waitForRecords(6)
    XCTAssertEqual(card("appr-1")?.phase, .retired)
    let sentBefore = runner.sentCommands().count
    await model.approve(requestID: "appr-1", decision: .allow)
    XCTAssertEqual(runner.sentCommands().count, sentBefore, "a retired card cannot be answered")
  }

  func testReadAckNeverExceedsTheDisplayedSnapshot() async throws {
    let hello = try fixtureLines("approval_allow")[0]
    let session = #"{"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot","state":"active","resumed":true,"messages":[{"id":"m1","role":"assistant","content":"hi"}],"history_truncated":false,"agent_post_seq":5}"#
    var acks: [(String, Int)] = []
    model.onReadAckCandidate = { acks.append(($0, $1)) }
    await connect(hello: hello, session: session)

    model.setTranscriptBottomVisible(true)
    XCTAssertTrue(acks.isEmpty, "a window that is not key has not shown anything")
    model.setWindowKey(true)
    XCTAssertEqual(acks.map { $0.1 }, [5])

    await model.reconcileWatermark(sessionID: "s1", railSeq: 9)
    guard case .historyPage(let opID, nil, .some(ChatModel.historyPageLimit)) = try XCTUnwrap(lastCommand()) else {
      return XCTFail("expected a history page for the newer watermark")
    }
    model.setTranscriptBottomVisible(false)
    model.setTranscriptBottomVisible(true)
    XCTAssertEqual(acks.map { $0.1 }, [5], "the rail's newer counter is never acknowledged on its own")

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID)","op":"history","ok":true,"result":{"state":"active","agent_id":"a1","messages":[{"id":"m1","role":"assistant","content":"hi"},{"id":"m2","role":"assistant","content":"news"}],"history_truncated":false,"agent_post_seq":9,"has_more":false,"before":null}}"#
    )
    await waitForRecords(3)
    XCTAssertEqual(model.currentState.items.map(\.id), ["m1", "m2"])
    XCTAssertEqual(acks.map { $0.1 }, [5], "the new post is not acknowledged before the view shows it")
    model.reportTranscriptBottomVisible(generation: model.snapshotGeneration - 1)
    XCTAssertEqual(acks.map { $0.1 }, [5], "a visibility report for an older snapshot does not count")
    model.reportTranscriptBottomVisible(generation: model.snapshotGeneration)
    XCTAssertEqual(acks.map { $0.1 }, [5, 9])

    XCTAssertNil(
      ReadAckPolicy.seqToAcknowledge(
        snapshotSeq: nil, newestVisible: true, windowKey: true, alreadyAcknowledged: nil),
      "no watermark in the snapshot, no acknowledgement")
  }

  func testTextAroundACardAppearsOnceWhenTheFinalAnswerRepeatsIt() async throws {
    let lines = try fixtureLines("approval_allow")
    await connect(hello: lines[0], session: lines[1])
    let turn = try await sendTurn()
    let request = lines[3].replacingOccurrences(of: #""op_id":"t1""#, with: #""op_id":"\#(turn)""#)
    func event(_ body: String) -> String {
      #"{"type":"EVENT","op_id":"\#(turn)","sse_id":null,"event":\#(body)}"#
    }
    runner.emitLine(event(#"{"type":"RUN_STARTED"}"#))
    runner.emitLine(event(#"{"type":"TEXT_MESSAGE_CONTENT","delta":"Let me check the folder."}"#))
    runner.emitLine(request)
    runner.emitLine(event(#"{"type":"APPROVAL_RESOLVED","request_id":"appr-1","decision":"allow"}"#))
    runner.emitLine(event(#"{"type":"TEXT_MESSAGE_CONTENT","delta":" It holds two files."}"#))
    runner.emitLine(
      event(#"{"type":"TEXT_MESSAGE_END","content":"Let me check the folder. It holds two files."}"#))
    runner.emitLine(event(#"{"type":"RUN_FINISHED"}"#))
    runner.emitLine(lines[8].replacingOccurrences(of: #""op_id":"t1""#, with: #""op_id":"\#(turn)""#))
    await waitForRecords(10)

    let shown = model.currentState.items.filter { $0.kind != .activity }
    XCTAssertEqual(shown.map(\.kind), [.user, .agent, .card, .agent])
    XCTAssertEqual(
      shown.filter { $0.kind == .agent }.map(\.text),
      ["Let me check the folder.", "It holds two files."])
  }

  func testAgentThreadsStayOutOfTheChatsList() async throws {
    let hello = try fixtureLines("approval_allow")[0]
    async let opened: Void = model.openAgentConversation(agentSlug: "bot", sessionID: nil)
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(
      #"{"type":"SESSION","op_id":null,"session_id":"main_9","agent_id":"a1","agent_slug":"bot","state":"active","resumed":false,"messages":[],"history_truncated":false}"#
    )
    await opened
    runner.emitLine(#"{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"main_9"}"#)
    await waitForRecords(3)
    XCTAssertFalse(model.conversations.contains { $0.id == "main_9" }, "a main conversation is not a chat")
  }

  func testAgentThreadsResumeWithoutNewAndAreNeverReportedDeleted() async throws {
    let cli = ChatTestCLI()
    cli.chatHelp = "  --new   opens a fresh session instead."
    let freshRunner = FakeChatSessionRunner()
    runner = freshRunner
    model = ChatModel(
      runnerFactory: { freshRunner }, cli: cli,
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    let hello = try fixtureLines("approval_allow")[0]

    async let opened: Void = model.openAgentConversation(agentSlug: "bot", sessionID: nil)
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(
      #"{"type":"SESSION","op_id":null,"session_id":"main_1","agent_id":"a1","agent_slug":"bot","state":"active","resumed":true,"messages":[],"history_truncated":false}"#
    )
    await opened
    XCTAssertEqual(model.lastLaunch?.arguments, ["chat", "--agent", "bot", "--jsonl"])

    model.reconcileSelectedConversation(with: [], listedAt: model.selectionTicket)
    XCTAssertNil(model.deletedElsewhereNotice, "chat sessions never lists an agent's main conversation")

    async let topic: Void = model.openAgentConversation(agentSlug: "bot", sessionID: "topic_1")
    await runner.waitUntilStartCount(atLeast: 2)
    runner.emitLine(hello)
    runner.emitLine(
      #"{"type":"SESSION","op_id":null,"session_id":"topic_1","agent_id":"a1","agent_slug":null,"state":"active","resumed":true,"messages":[],"history_truncated":false}"#
    )
    await topic
    XCTAssertEqual(model.lastLaunch?.arguments, ["chat", "--session", "topic_1", "--jsonl"])
    model.reconcileSelectedConversation(with: [], listedAt: model.selectionTicket)
    XCTAssertNil(model.deletedElsewhereNotice, "nor a topic")
  }

  func testAFailedWatermarkFetchIsTriedAgain() async throws {
    let hello = try fixtureLines("approval_allow")[0]
    let session = #"{"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot","state":"active","resumed":true,"messages":[],"history_truncated":false,"agent_post_seq":2}"#
    await connect(hello: hello, session: session)

    await model.reconcileWatermark(sessionID: "s1", railSeq: 4)
    guard case .historyPage(let first, _, _) = try XCTUnwrap(lastCommand()) else {
      return XCTFail("expected a history page")
    }
    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(first)","op":"history","code":"transport_error","message":"down"}"#)
    await waitForRecords(3)

    await model.reconcileWatermark(sessionID: "s1", railSeq: 4)
    guard case .historyPage(let second, _, _) = try XCTUnwrap(lastCommand()), second != first else {
      return XCTFail("a failed fetch must not mark the post as reconciled")
    }
    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(second)","op":"history","ok":true,"result":{"state":"active"}}"#)
    await waitForRecords(4)
    await model.reconcileWatermark(sessionID: "s1", railSeq: 4)
    guard case .historyPage(let third, _, _) = try XCTUnwrap(lastCommand()), third != second else {
      return XCTFail("a result without messages is not a snapshot")
    }
  }

  func testAnInconclusiveProbeIsAskedAgain() async {
    let cli = AgentConversationsTestCLI()
    cli.probeFailures = 1
    let probe = CLIFeatureProbe()
    let first = await probe.availability(.inbox, executable: executable, cli: cli)
    XCTAssertEqual(first, .unknown)
    let second = await probe.availability(.inbox, executable: executable, cli: cli)
    XCTAssertEqual(second, .available, "a failed probe is not cached as unsupported")
  }

  func testInboxSelectionStaysWithinTheOpenTab() async throws {
    let cli = AgentConversationsTestCLI()
    cli.notificationPages = [
      .needsYou: [NotificationItem(id: "n1", kind: "k", title: "Review", needsYou: true)],
      .updates: [NotificationItem(id: "u1", kind: "k", title: "Shared")],
    ]
    let inbox = InboxModel(cli: cli, probe: CLIFeatureProbe())
    await inbox.load(.needsYou, executable: executable)
    await inbox.load(.updates, executable: executable)
    await inbox.open(try XCTUnwrap(inbox.rows(.needsYou).first), executable: executable)
    XCTAssertEqual(inbox.selectedItem?.id, "n1")

    inbox.section = .updates
    XCTAssertNil(inbox.selectedItem, "an item of the other tab is never shown as selected")
    XCTAssertNil(inbox.selectedID)
  }

  func testUnreadAggregatesTopicsButReadingMainLeavesTopicsUnread() throws {
    let rows = try AgnesCLIOutputParser.parseAgentConversations(
      #"""
      {"data":[
        {"session_id":"m1","agent_id":"a1","agent_slug":"sales","agent_name":"Sales","is_default":false,
         "is_personal_agent":false,"agent_post_seq":4,"read_seq":4,"unread":true,"main_unread":false,
         "topics":[{"session_id":"t1","title":"Q3","agent_post_seq":2,"read_seq":1,"unread":true}]},
        {"session_id":"m2","agent_id":"a2","agent_slug":"me","agent_name":"Mine","is_default":false,
         "is_personal_agent":true,"agent_post_seq":3,"read_seq":1,"unread":true,"main_unread":true,"topics":[]}
      ],"source":"server"}
      """#)
    XCTAssertEqual(rows.map(\.agentSlug), ["me", "sales"], "the personal agent leads")
    let sales = try XCTUnwrap(rows.last)
    XCTAssertFalse(sales.isMainUnread)
    XCTAssertTrue(sales.hasUnread, "an unread topic marks its agent")

    let mine = try XCTUnwrap(rows.first).markingRead(sessionID: "m2", upTo: 2)
    XCTAssertTrue(mine.hasUnread, "acknowledging less than the newest post leaves it unread")
    let salesMainRead = sales.markingRead(sessionID: "m1", upTo: 4)
    XCTAssertTrue(salesMainRead.topics[0].isUnread, "reading the main conversation never clears a topic")
    XCTAssertFalse(sales.markingRead(sessionID: "t1", upTo: 2).hasUnread)
    XCTAssertEqual(
      AgentConversationRow(agentID: "a3", sessionID: nil, agentSlug: "x", unreadFlag: true).hasUnread, true,
      "without counters the server's aggregate decides")
  }

  func testAgentConversationsWaitForACLIThatHasTheCommand() async throws {
    let cli = AgentConversationsTestCLI()
    cli.available = false
    let conversations = AgentConversationsModel(cli: cli, probe: CLIFeatureProbe())
    await conversations.refresh(executable: executable, respectingBackoff: false)
    XCTAssertEqual(conversations.availability, .needsUpdate)
    XCTAssertEqual(cli.conversationCalls, 0, "an older CLI is never sent a command it does not know")
    XCTAssertFalse(conversations.isVisible, "the section is left out, not replaced by an update notice")

    let identity = try AgnesCLIOutputParser.parseWhoami(
      CLIFixture.text("handauthored_whoami")
        .replacingOccurrences(of: #""can_chat": true"#, with: #""can_chat": true, "can_notifications": true"#))
    let inbox = try XCTUnwrap(
      RailLayout.primary(for: identity, inboxAvailability: .needsUpdate)
        .first { $0.id == RailLayout.inboxItemID })
    XCTAssertEqual(inbox.target, .browser(path: Vocabulary.Path.inbox))
    XCTAssertEqual(
      RailLayout.primary(for: identity, inboxAvailability: .available)
        .first { $0.id == RailLayout.inboxItemID }?.target,
      .native(.inbox))

    cli.available = true
    cli.conversationsJSON = #"{"data":[{"session_id":"m1","agent_id":"a1","agent_slug":"sales","agent_post_seq":1,"read_seq":0,"topics":[]}],"source":"server"}"#
    let fresh = AgentConversationsModel(cli: cli, probe: CLIFeatureProbe())
    await fresh.refresh(executable: executable, respectingBackoff: false)
    XCTAssertEqual(fresh.rows.map(\.sessionID), ["m1"])
    XCTAssertEqual(fresh.target(forSession: "m1"), .main(agentSlug: "sales"))
    XCTAssertEqual(fresh.agentPostSeq(forSession: "m1"), 1)
  }

  func testInboxRoutesOnlyRelativePathsAndNativeChatTargets() {
    func route(_ url: String?, type: String? = nil, id: String? = nil) -> InboxRoute {
      InboxRoute.resolve(NotificationItem(id: "n", kind: "k", title: "t", url: url, targetType: type, targetID: id))
    }
    XCTAssertEqual(route("/chat?session=s%201"), .chatSession("s 1"))
    XCTAssertEqual(route("/chat?agent=a1"), .agentConversation(agentID: "a1"))
    XCTAssertEqual(route(nil, type: "chat_session", id: "s2"), .chatSession("s2"))
    XCTAssertEqual(route("/artifacts/x?tab=comments"), .browser(path: "/artifacts/x?tab=comments"))
    XCTAssertEqual(route("https://evil.example/x"), .none)
    XCTAssertEqual(route("//evil.example/x"), .none)
    XCTAssertEqual(route(nil), .none)
  }
}
