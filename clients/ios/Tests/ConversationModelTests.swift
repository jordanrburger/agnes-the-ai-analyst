import AgnesCore
import XCTest

@testable import AgnesPhone

final class FailingTransport: WebSocketTransport, @unchecked Sendable {
  var closeCode: Int { 0 }
  var httpStatus: Int? { nil }
  func setCloseHandler(_ handler: @escaping @Sendable (Int, String?, Int?) -> Void) {}
  func resume() {}
  func receive() async throws -> URLSessionWebSocketTask.Message { throw URLError(.networkConnectionLost) }
  func send(_ message: URLSessionWebSocketTask.Message) async throws {}
  func cancel() {}
}

final class ScriptedTransport: WebSocketTransport, @unchecked Sendable {
  private let lock = NSLock()
  private var frames: [String]
  let closeCode: Int
  var httpStatus: Int? { nil }

  init(frames: [String], closeCode: Int) {
    self.frames = frames
    self.closeCode = closeCode
  }

  func setCloseHandler(_ handler: @escaping @Sendable (Int, String?, Int?) -> Void) {}
  func resume() {}
  func receive() async throws -> URLSessionWebSocketTask.Message {
    guard let next = nextFrame() else { throw URLError(.networkConnectionLost) }
    return .string(next)
  }
  private func nextFrame() -> String? {
    lock.lock()
    defer { lock.unlock() }
    return frames.isEmpty ? nil : frames.removeFirst()
  }
  func send(_ message: URLSessionWebSocketTask.Message) async throws {}
  func cancel() {}
}

actor FakeServer: ConversationBackend {
  private var waiting: [CheckedContinuation<HistoryPage, Error>] = []
  private var immediate: HistoryPage?
  private(set) var readSeqs: [Int] = []
  private(set) var ticketCount = 0
  private let transport: @Sendable () -> WebSocketTransport

  init(
    immediate: HistoryPage? = nil, transport: @escaping @Sendable () -> WebSocketTransport = { FailingTransport() }
  ) {
    self.immediate = immediate
    self.transport = transport
  }

  func history(sessionID: String, cursor: String?, limit: Int) async throws -> HistoryPage {
    if let immediate { return immediate }
    return try await withCheckedThrowingContinuation { waiting.append($0) }
  }

  func ticket(sessionID: String) async throws -> ChatTicket {
    ticketCount += 1
    return ChatTicket(
      socketURL: URL(string: "wss://agnes.example.com/api/chat/sessions/s1/stream?ticket=t")!, turnInFlight: false)
  }

  func markRead(_ target: AgentThreadTarget, seq: Int) async throws {
    readSeqs.append(seq)
  }

  nonisolated func openSocket(url: URL) -> ChatSocket {
    ChatSocket(transport: transport())
  }

  func waitingCount() -> Int { waiting.count }

  func answer(_ index: Int, with page: HistoryPage) {
    waiting[index].resume(returning: page)
  }
}

@MainActor
final class ConversationModelTests: XCTestCase {
  private func page(_ texts: [String], nextCursor: String? = nil, agentPostSeq: Int? = nil) -> HistoryPage {
    HistoryPage(
      messages: texts.enumerated().map { index, text in
        ChatHistoryMessage(
          id: "m\(index)-\(text)", role: "assistant", content: text, toolCalls: nil, createdAt: nil,
          contentTruncated: false)
      },
      nextCursor: nextCursor, agentPostSeq: agentPostSeq)
  }

  private func model(_ server: FakeServer) -> ConversationModel {
    ConversationModel(
      sessionID: "s1", readTarget: .main(agentSlug: "analyst"), api: server,
      onUnauthorized: {}, onRead: { _, _ in })
  }

  private func frame(_ json: String) -> JSONValue {
    try! JSONDecoder().decode(JSONValue.self, from: Data(json.utf8))
  }

  private func eventually(_ condition: () async -> Bool) async -> Bool {
    for _ in 0..<10_000 {
      if await condition() { return true }
      await Task.yield()
    }
    return await condition()
  }

  func testAMessageSavedButNotDeliveredStaysAndIsNotOfferedForResend() {
    let model = model(FakeServer())
    model.draft = "hello"
    let sent = model.beginSubmission(text: "hello")
    let id = sent["client_msg_id"]?.stringValue ?? ""
    model.handle(
      frame(#"{"type":"error","kind":"delivery_failed","persisted":true,"client_msg_id":"\#(id)","message":"saved"}"#))
    XCTAssertNil(model.pending)
    XCTAssertEqual(model.draft, "")
    XCTAssertEqual(model.items.filter { $0.kind == .user }.map(\.text), ["hello"])
    XCTAssertEqual(model.items.first?.isPersisted, true)
    XCTAssertEqual(model.notice, PhoneText.savedNotDelivered)
    XCTAssertFalse(model.turnRunning)
  }

  func testAMessageThatWasNotSavedReturnsToTheComposer() {
    let model = model(FakeServer())
    let sent = model.beginSubmission(text: "hello")
    let id = sent["client_msg_id"]?.stringValue ?? ""
    model.handle(
      frame(#"{"type":"error","kind":"delivery_failed","persisted":false,"client_msg_id":"\#(id)","message":"no"}"#))
    XCTAssertNil(model.pending)
    XCTAssertEqual(model.draft, "hello")
    XCTAssertTrue(model.items.isEmpty)
    XCTAssertFalse(model.turnRunning)
  }

  func testATurnErrorSurvivesHistoryReconciliation() async {
    let model = model(FakeServer(immediate: page(["earlier answer"])))
    model.handle(frame(#"{"type":"token","text":"Work","seq":1}"#))
    model.handle(frame(#"{"type":"error","kind":"engine_error","message":"The engine failed.","seq":2}"#))
    await model.reconcile()
    XCTAssertEqual(model.items.map(\.text), ["earlier answer"])
    XCTAssertEqual(model.turnNotice, "The engine failed.")
    _ = model.beginSubmission(text: "again")
    XCTAssertNil(model.turnNotice)
  }

  func testAnOlderHistoryResponseArrivingLateIsIgnored() async {
    let server = FakeServer()
    let model = model(server)
    let older = Task { await model.reconcile() }
    while await server.waitingCount() < 1 { await Task.yield() }
    let newer = Task { await model.reconcile() }
    while await server.waitingCount() < 2 { await Task.yield() }
    await server.answer(1, with: page(["newer"]))
    await newer.value
    await server.answer(0, with: page(["older"]))
    await older.value
    XCTAssertEqual(model.items.map(\.text), ["newer"])
  }

  func testALateEarlierPageDoesNotOverwriteRecoveredHistory() async {
    let server = FakeServer()
    let model = model(server)
    let first = Task { await model.reconcile() }
    while await server.waitingCount() < 1 { await Task.yield() }
    await server.answer(0, with: page(["a"], nextCursor: "c1"))
    await first.value
    let earlier = Task { await model.loadEarlier() }
    while await server.waitingCount() < 2 { await Task.yield() }
    let again = Task { await model.reconcile() }
    while await server.waitingCount() < 3 { await Task.yield() }
    await server.answer(2, with: page(["b"]))
    await again.value
    await server.answer(1, with: page(["old"]))
    await earlier.value
    XCTAssertEqual(model.items.map(\.text), ["b"])
  }

  func testASocketWhoseReceiveFailsReconnects() async {
    let model = model(FakeServer(immediate: page(["hello"])))
    model.activate()
    let reconnecting = await eventually { model.connection == .reconnecting }
    model.suspend()
    XCTAssertTrue(reconnecting)
  }

  func testReadIsAcknowledgedOnlyOnceTheNewestMessageIsOnScreen() async {
    let server = FakeServer(immediate: page(["new post"], agentPostSeq: 7))
    let model = model(server)
    await model.reconcile()
    model.setNewestVisible(true)
    for _ in 0..<100 { await Task.yield() }
    let hiddenReads = await server.readSeqs
    XCTAssertEqual(hiddenReads, [])
    model.setVisible(true)
    let acknowledged = await eventually { await server.readSeqs == [7] }
    XCTAssertTrue(acknowledged)
  }

  func testReopenedHistoryKeepsTheTurnOrderAndToolResults() {
    var history = page(["A B"])
    history.parts = [
      history.messages[0].id: [
        .object(["type": .string("text"), "text": .string("A")]),
        .object([
          "type": .string("tool"), "tool": .string("mcp__agnes__query"), "args": .object([:]),
          "state": .string("output-available"), "result": .string("1 row"),
        ]),
        .object(["type": .string("text"), "text": .string("B")]),
      ]
    ]
    let items = ConversationModel.items(from: history)
    XCTAssertEqual(items.map(\.kind), [.agent, .activity, .activity, .agent])
    XCTAssertEqual(items.first?.text, "A")
    XCTAssertEqual(items.last?.text, "B")
    let blocks = ToolSteps.blocks(from: items)
    XCTAssertEqual(blocks.count, 3)
    guard case .steps(_, let steps) = blocks[1] else { return XCTFail("expected a steps block") }
    XCTAssertEqual(steps.map(\.title), ["Query"])
    XCTAssertEqual(steps.first?.result, .string("1 row"))
  }

  private enum Shown: Equatable {
    case answer(String)
    case step
    case notice(ConversationModel.HistoryNotice)
  }

  private func shown(_ items: [TranscriptItem], message id: String) -> [Shown] {
    items.filter { $0.id == id || $0.id.hasPrefix(id + "-") }.compactMap { item in
      if let notice = ConversationModel.HistoryNotice.of(item) { return .notice(notice) }
      switch item.kind {
      case .agent: return .answer(item.text)
      case .activity: return .step
      default: return nil
      }
    }
  }

  func testAnInterruptedTurnKeepsItsNoticeAfterReopening() {
    func row(_ id: String, content: String, reason: String) -> ChatHistoryMessage {
      ChatHistoryMessage(
        id: id, role: "assistant", content: content,
        toolCalls: .array([.object(["interrupted": .bool(true), "reason": .string(reason)])]),
        createdAt: nil, contentTruncated: false)
    }
    let partialText = "Half an answer"
    let streamedText: JSONValue = .object(["type": .string("text"), "text": .string(partialText)])
    let tool: JSONValue = .object(["type": .string("tool"), "tool": .string("Bash"), "args": .object([:])])
    let timedOut = row("t1", content: "Nobody answered in time.", reason: "human_input_timeout")
    let partial = row("t2", content: partialText, reason: "ws_disconnect")
    let early = row("t3", content: "", reason: "idle_ttl")
    let cancelled = ChatHistoryMessage(
      id: "t4", role: "assistant", content: "", toolCalls: .array([.object(["cancelled": .bool(true)])]),
      createdAt: nil, contentTruncated: false)
    let paused = row("t5", content: partialText, reason: "turn_paused")
    let pausedWithoutParts = row("t6", content: "Earlier half", reason: "turn_paused")
    var history = HistoryPage(
      messages: [timedOut, partial, early, cancelled, paused, pausedWithoutParts], nextCursor: nil, agentPostSeq: nil)
    history.parts = ["t1": [streamedText], "t2": [streamedText], "t3": [tool], "t5": [streamedText]]
    let items = ConversationModel.items(from: history)

    XCTAssertEqual(shown(items, message: "t1"), [.answer(partialText), .notice(.stored)])
    XCTAssertEqual(items.filter { $0.text == timedOut.content }.map(\.kind), [.activity])
    XCTAssertEqual(shown(items, message: "t2"), [.answer(partialText), .notice(.interrupted)])
    XCTAssertEqual(shown(items, message: "t3"), [.step, .notice(.interruptedBeforeWriting)])
    XCTAssertEqual(shown(items, message: "t4"), [.notice(.stopped)])
    XCTAssertEqual(shown(items, message: "t5"), [.answer(partialText), .notice(.paused)])
    XCTAssertEqual(shown(items, message: "t6"), [.answer(pausedWithoutParts.content), .notice(.paused)])
  }
  private static let refusalMessage =
    "Plugin access for this conversation has changed. Start a new conversation to continue with current plugin access."

  private func refusingServer(frames: [String], closeCode: Int) -> FakeServer {
    FakeServer(immediate: page(["earlier answer"])) { ScriptedTransport(frames: frames, closeCode: closeCode) }
  }

  private func settle() async {
    for _ in 0..<2_000 { await Task.yield() }
  }

  func testASessionNotFoundCloseMakesTheConversationReadOnlyWithoutReconnecting() async {
    let server = refusingServer(frames: [#"{"type":"admission_ready"}"#], closeCode: ChatSocket.sessionNotFoundCode)
    let model = model(server)
    model.activate()
    let readOnly = await eventually { model.readOnly != nil }
    XCTAssertTrue(readOnly)
    await settle()
    XCTAssertNotEqual(model.connection, .reconnecting)
    XCTAssertNotEqual(model.connection, .offline)
    XCTAssertEqual(model.items.map(\.text), ["earlier answer"])
    model.draft = "hello"
    XCTAssertFalse(model.canSend)
    model.suspend()
    model.activate()
    await settle()
    model.retry()
    await settle()
    let tickets = await server.ticketCount
    XCTAssertEqual(tickets, 1)
    XCTAssertNotNil(model.readOnly)
    model.suspend()
  }

  func testARefusalFrameShowsTheServerMessageAndStopsReconnecting() async {
    let refusal =
      #"{"type":"error","kind":"session_plugins_changed","message":"\#(Self.refusalMessage)","persisted":false}"#
    let server = refusingServer(frames: [#"{"type":"admission_ready"}"#, refusal], closeCode: 4409)
    let model = model(server)
    model.activate()
    let readOnly = await eventually { model.readOnly != nil }
    XCTAssertTrue(readOnly)
    await settle()
    XCTAssertEqual(model.readOnly, Self.refusalMessage)
    model.suspend()
    model.activate()
    await settle()
    model.retry()
    await settle()
    let tickets = await server.ticketCount
    XCTAssertEqual(tickets, 1)
    XCTAssertNotEqual(model.connection, .reconnecting)
    model.suspend()
  }

  func testATransientRefusalStopsAutomaticReconnectsButRetryReconnects() async {
    let transient = #"{"type":"error","kind":"session_runtime_unavailable","message":"Try the conversation again.","persisted":false}"#
    for frames in [[#"{"type":"admission_ready"}"#, transient], [#"{"type":"admission_ready"}"#]] {
      let server = refusingServer(frames: frames, closeCode: ChatSocket.sessionRefusedCode)
      let model = model(server)
      model.activate()
      let stopped = await eventually { model.stopped != nil }
      XCTAssertTrue(stopped, "frames \(frames.count)")
      await settle()
      XCTAssertNil(model.readOnly)
      XCTAssertEqual(model.connection, .closed(model.stopped ?? ""))
      if frames.count == 2 { XCTAssertEqual(model.stopped, "Try the conversation again.") }
      model.suspend()
      model.activate()
      await settle()
      let beforeRetry = await server.ticketCount
      XCTAssertEqual(beforeRetry, 1, "frames \(frames.count)")
      XCTAssertNotEqual(model.connection, .reconnecting)
      model.retry()
      let retried = await eventually { await server.ticketCount == 2 }
      XCTAssertTrue(retried, "frames \(frames.count)")
      model.suspend()
    }
  }

  func testEachRefusalKindIsHandledLikeTheWeb() {
    for kind in ["session_plugins_changed", "session_awaiting_import"] {
      let withMessage = model(FakeServer())
      withMessage.handle(frame(#"{"type":"error","kind":"\#(kind)","message":"Server says \#(kind)","persisted":false}"#))
      XCTAssertEqual(withMessage.readOnly, "Server says \(kind)")
      XCTAssertNil(withMessage.notice)
      let withoutMessage = model(FakeServer())
      withoutMessage.handle(frame(#"{"type":"error","kind":"\#(kind)","persisted":false}"#))
      XCTAssertEqual(withoutMessage.readOnly, ConversationModel.sessionRefusalText(kind: kind, message: nil))
      XCTAssertFalse(withoutMessage.readOnly?.isEmpty ?? true)
    }
    let transient = model(FakeServer())
    transient.handle(frame(#"{"type":"error","kind":"session_runtime_unavailable","persisted":false}"#))
    XCTAssertNil(transient.readOnly)
    XCTAssertEqual(transient.stopped, PhoneText.sessionRuntimeUnavailable)
  }

  func testARefusedDraftFollowsIntoTheNewTopic() {
    let refused = model(FakeServer())
    _ = refused.beginSubmission(text: "hello")
    refused.handle(frame(#"{"type":"error","kind":"session_plugins_changed","persisted":false}"#))
    XCTAssertEqual(refused.draft, "hello")
    let topic = ConversationModel(
      sessionID: "s2", readTarget: .topic(topicID: "s2"), api: FakeServer(), onUnauthorized: {}, onRead: { _, _ in })
    topic.adoptDraft(from: refused)
    XCTAssertEqual(topic.draft, "hello")
    let healthy = model(FakeServer())
    healthy.draft = "unrelated"
    let other = ConversationModel(
      sessionID: "s3", readTarget: .topic(topicID: "s3"), api: FakeServer(), onUnauthorized: {}, onRead: { _, _ in })
    other.adoptDraft(from: healthy)
    XCTAssertEqual(other.draft, "")
  }

  func testARefusalKeepsTheHistoryAlreadyOnScreen() async {
    for kind in ["session_plugins_changed", "session_runtime_unavailable"] {
      let model = model(FakeServer(immediate: page(["earlier answer"])))
      await model.reconcile()
      model.handle(frame(#"{"type":"error","kind":"\#(kind)","persisted":false}"#))
      await settle()
      XCTAssertEqual(model.items.map(\.text), ["earlier answer"], kind)
      XCTAssertTrue(model.loaded, kind)
    }
  }

  func testARefusalArrivingWhileHistoryLoadsStillShowsTheHistory() async {
    for kind in ["session_plugins_changed", "session_runtime_unavailable"] {
      let server = FakeServer()
      let model = model(server)
      model.activate()
      while await server.waitingCount() < 1 { await Task.yield() }
      model.handle(frame(#"{"type":"error","kind":"\#(kind)","persisted":false}"#))
      while await server.waitingCount() < 2 { await Task.yield() }
      await server.answer(0, with: page(["earlier answer"]))
      await server.answer(1, with: page(["earlier answer"]))
      let shown = await eventually { model.items.map(\.text) == ["earlier answer"] }
      XCTAssertTrue(shown, kind)
      XCTAssertTrue(model.loaded, kind)
      XCTAssertTrue(model.readOnly != nil || model.stopped != nil, kind)
      model.suspend()
    }
  }

  func testARefusalMidTurnEndsTheTurnAndKeepsTheMessage() {
    let model = model(FakeServer())
    let sent = model.beginSubmission(text: "hello")
    let id = sent["client_msg_id"]?.stringValue ?? ""
    model.handle(frame(#"{"type":"token","text":"Part","seq":1}"#))
    model.handle(
      frame(#"{"type":"error","kind":"session_plugins_changed","persisted":false,"client_msg_id":"\#(id)","seq":2}"#))
    XCTAssertNotNil(model.readOnly)
    XCTAssertNil(model.pending)
    XCTAssertFalse(model.turnRunning)
    XCTAssertEqual(model.draft, "hello")
    XCTAssertFalse(model.canSend)
  }

  func testAnOrdinaryDropStillReconnects() async {
    let server = refusingServer(frames: [#"{"type":"ready","turn_in_flight":false}"#], closeCode: 1006)
    let model = model(server)
    model.activate()
    let reconnecting = await eventually { model.connection == .reconnecting }
    XCTAssertTrue(reconnecting)
    XCTAssertNil(model.readOnly)
    model.suspend()
  }
}
