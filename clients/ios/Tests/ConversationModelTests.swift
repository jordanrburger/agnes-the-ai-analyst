import AgnesCore
import XCTest

@testable import AgnesPhone

final class FailingTransport: WebSocketTransport, @unchecked Sendable {
  var closeCode: Int { 0 }
  var closeReason: String? { nil }
  var httpStatus: Int? { nil }
  func setCloseHandler(_ handler: @escaping @Sendable (Int, String?, Int?) -> Void) {}
  func resume() {}
  func receive() async throws -> URLSessionWebSocketTask.Message { throw URLError(.networkConnectionLost) }
  func send(_ message: URLSessionWebSocketTask.Message) async throws {}
  func cancel() {}
}

final class ScriptedTransport: WebSocketTransport, @unchecked Sendable {
  enum Delivery {
    case receiveError
    case delegateFirst
    case delegateLater
  }

  private let lock = NSLock()
  private var frames: [String]
  private let code: Int
  private let reason: String?
  private let delivery: Delivery
  private var exposed = false
  private var handler: (@Sendable (Int, String?, Int?) -> Void)?
  var httpStatus: Int? { nil }

  init(frames: [String], closeCode: Int, closeReason: String? = nil, delivery: Delivery = .receiveError) {
    self.frames = frames
    code = closeCode
    reason = closeReason
    self.delivery = delivery
  }

  var closeCode: Int { locked { exposed ? code : 0 } }
  var closeReason: String? { locked { exposed ? reason : nil } }

  func setCloseHandler(_ handler: @escaping @Sendable (Int, String?, Int?) -> Void) {
    locked { self.handler = handler }
  }
  func resume() {}
  func receive() async throws -> URLSessionWebSocketTask.Message {
    if let next = nextFrame() { return .string(next) }
    switch delivery {
    case .receiveError:
      locked { exposed = true }
    case .delegateFirst:
      deliverClose()
    case .delegateLater:
      Task {
        try? await Task.sleep(nanoseconds: 50_000_000)
        self.deliverClose()
      }
    }
    throw URLError(.networkConnectionLost)
  }
  func send(_ message: URLSessionWebSocketTask.Message) async throws {}
  func cancel() {}

  private func deliverClose() {
    let handler = locked { () -> (@Sendable (Int, String?, Int?) -> Void)? in
      exposed = true
      return self.handler
    }
    handler?(code, reason, nil)
  }
  private func nextFrame() -> String? {
    locked { frames.isEmpty ? nil : frames.removeFirst() }
  }
  private func locked<T>(_ body: () -> T) -> T {
    lock.lock()
    defer { lock.unlock() }
    return body()
  }
}

actor Pauses {
  private(set) var delays: [TimeInterval] = []
  private var held: [CheckedContinuation<Void, Never>] = []

  nonisolated var pause: @Sendable (TimeInterval) async -> Void { { await self.hold($0) } }

  func wake() {
    let waiting = held
    held = []
    waiting.forEach { $0.resume() }
  }

  private func hold(_ delay: TimeInterval) async {
    delays.append(delay)
    await withCheckedContinuation { held.append($0) }
  }
}

actor FakeServer: ConversationBackend {
  private var waiting: [CheckedContinuation<HistoryPage, Error>] = []
  private var immediate: HistoryPage?
  private(set) var readSeqs: [Int] = []
  private(set) var ticketCount = 0
  private(set) var historyCount = 0
  private var failure: APIError?
  func fail(_ error: APIError?) { failure = error }
  private let transport: @Sendable () -> WebSocketTransport

  init(
    immediate: HistoryPage? = nil, transport: @escaping @Sendable () -> WebSocketTransport = { FailingTransport() }
  ) {
    self.immediate = immediate
    self.transport = transport
  }

  func history(sessionID: String, cursor: String?, limit: Int) async throws -> HistoryPage {
    historyCount += 1
    if let failure { throw failure }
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
    for _ in 0..<3_000 {
      if await condition() { return true }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
    return await condition()
  }

  private func drafting(_ session: String, _ drafts: DraftStore) -> ConversationModel {
    ConversationModel(
      sessionID: session, readTarget: .main(agentSlug: "analyst"), api: FakeServer(),
      onUnauthorized: {}, onRead: { _, _ in }, drafts: drafts)
  }

  func testTheChatWaitsForItsOwnProcessAndAReturnOfTheOtherOneOnlyTriesOnce() async {
    let server = FakeServer(immediate: page(["hello"]))
    await server.fail(.server(status: 503, code: ServerSignal.code, message: nil))
    let pauses = Pauses()
    let model = ConversationModel(
      sessionID: "s1", readTarget: .main(agentSlug: "analyst"), api: server,
      onUnauthorized: {}, onRead: { _, _ in }, pause: pauses.pause)
    model.activate()
    var waiting = await eventually { await pauses.delays.count == 1 }
    XCTAssertTrue(waiting)
    XCTAssertEqual(model.patience.outage?.kind, .updating)
    await pauses.wake()
    waiting = await eventually { await pauses.delays.count == 2 }
    XCTAssertTrue(waiting)
    let waited = model.patience.outage?.waited ?? 0
    XCTAssertGreaterThanOrEqual(waited, ServerBackoff.first)
    model.serverReturned()
    waiting = await eventually { await pauses.delays.count == 3 }
    XCTAssertTrue(waiting)
    XCTAssertEqual(model.patience.outage?.waited, waited)
    let asked = await server.historyCount
    XCTAssertEqual(asked, 3)
    await server.fail(nil)
    await pauses.wake()
    let loaded = await eventually { await server.ticketCount > 0 }
    XCTAssertTrue(loaded)
    XCTAssertNotNil(model.patience.outage)
    model.suspend()
  }

  func testAnUnsentDraftWaitsInItsConversationUntilItIsSent() {
    let drafts = DraftStore()
    drafting("a", drafts).draft = "for a"
    let other = drafting("b", drafts)
    XCTAssertEqual(other.draft, "")
    other.draft = "for b"
    let back = drafting("a", drafts)
    XCTAssertEqual(back.draft, "for a")
    XCTAssertEqual(drafting("a", DraftStore()).draft, "")

    let sent = back.beginSubmission(text: "for a")
    let unconfirmed = drafting("a", drafts)
    XCTAssertEqual(unconfirmed.draft, "for a")
    XCTAssertEqual(unconfirmed.notice, PhoneText.messageNotConfirmed)

    let again = unconfirmed.beginSubmission(text: "for a")
    back.handle(frame(#"{"type":"user_message_ack","client_msg_id":"\#(sent["client_msg_id"]!.stringValue!)"}"#))
    unconfirmed.handle(
      frame(#"{"type":"user_message_ack","client_msg_id":"\#(again["client_msg_id"]!.stringValue!)"}"#))
    XCTAssertEqual(drafting("a", drafts).draft, "")
    XCTAssertEqual(drafting("b", drafts).draft, "for b")
  }

  func testMovingADraftToATopicKeepsWhatWasTypedMeanwhile() {
    let drafts = DraftStore()
    let source = drafting("a", drafts)
    source.draft = "carried"
    source.draft = "carried and more"
    drafts.clear("a", ifStill: "carried")
    XCTAssertEqual(drafting("a", drafts).draft, "carried and more")
    drafts.clear("a", ifStill: "carried and more")
    XCTAssertEqual(drafting("a", drafts).draft, "")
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

  func testOnlyARefusedConversationOffersItsDraftToCarry() {
    let refused = model(FakeServer())
    _ = refused.beginSubmission(text: "hello")
    refused.handle(frame(#"{"type":"error","kind":"session_plugins_changed","persisted":false}"#))
    XCTAssertEqual(refused.draft, "hello")
    XCTAssertEqual(refused.refusedDraft, "hello")
    XCTAssertEqual(ConversationModel.draftToCarry(from: refused, to: .newTopic), "hello")
    XCTAssertNil(ConversationModel.draftToCarry(from: refused, to: .existing))
    let topic = ConversationModel(
      sessionID: "s2", readTarget: .topic(topicID: "s2"), api: FakeServer(), onUnauthorized: {}, onRead: { _, _ in })
    topic.adoptDraft(refused.refusedDraft)
    XCTAssertEqual(topic.draft, "hello")
    let healthy = model(FakeServer())
    healthy.draft = "unrelated"
    XCTAssertNil(healthy.refusedDraft)
    XCTAssertNil(ConversationModel.draftToCarry(from: healthy, to: .newTopic))
    let typed = ConversationModel(
      sessionID: "s3", readTarget: .topic(topicID: "s3"), api: FakeServer(), onUnauthorized: {}, onRead: { _, _ in })
    typed.draft = "mine"
    typed.adoptDraft("hello")
    XCTAssertEqual(typed.draft, "mine")
  }

  func testASavedButUndeliveredMessageKeepsItsWarningOnRefusal() {
    let model = model(FakeServer())
    let sent = model.beginSubmission(text: "hello")
    let id = sent["client_msg_id"]?.stringValue ?? ""
    model.handle(
      frame(
        #"{"type":"error","kind":"session_plugins_changed","persisted":true,"client_msg_id":"\#(id)","message_id":"m9"}"#
      ))
    XCTAssertNotNil(model.readOnly)
    XCTAssertNil(model.pending)
    XCTAssertEqual(model.draft, "")
    XCTAssertEqual(model.items.filter { $0.kind == .user }.map(\.text), ["hello"])
    XCTAssertEqual(model.items.first?.isPersisted, true)
    XCTAssertEqual(model.notice, PhoneText.savedNotDelivered)
  }

  func testTheSocketReportsTheCloseReasonWhicheverEventArrivesFirst() async {
    for delivery in [ScriptedTransport.Delivery.receiveError, .delegateFirst, .delegateLater] {
      let socket = ChatSocket(
        transport: ScriptedTransport(
          frames: [], closeCode: 4409, closeReason: "session_plugins_changed", delivery: delivery))
      socket.start()
      var closed: (Int, String?)?
      for await event in socket.events {
        if case .closed(let code, let reason, _) = event { closed = (code, reason) }
      }
      XCTAssertEqual(closed?.0, 4409, "\(delivery)")
      XCTAssertEqual(closed?.1, "session_plugins_changed", "\(delivery)")
    }
  }

  func testACloseOnlyRefusalUsesItsReason() async {
    let cases: [(String, Bool)] = [
      ("session_plugins_changed", true), ("session_awaiting_import", true), ("session_runtime_unavailable", false),
      ("computer_start_failed", false), ("agent_deleted", true),
    ]
    for (kind, permanent) in cases {
      for delivery in [ScriptedTransport.Delivery.receiveError, .delegateFirst, .delegateLater] {
        let server = FakeServer(immediate: page(["earlier answer"])) {
          ScriptedTransport(
            frames: [#"{"type":"admission_ready"}"#], closeCode: 4409, closeReason: kind, delivery: delivery)
        }
        let model = model(server)
        model.activate()
        let halted = await eventually { model.readOnly != nil || model.stopped != nil }
        XCTAssertTrue(halted, "\(kind) \(delivery)")
        XCTAssertEqual(model.readOnly != nil, permanent, "\(kind) \(delivery)")
        XCTAssertEqual(model.stopped != nil, !permanent, "\(kind) \(delivery)")
        XCTAssertEqual(
          model.readOnly ?? model.stopped, ConversationModel.sessionRefusalText(kind: kind, message: nil),
          "\(kind) \(delivery)")
        XCTAssertEqual(model.items.map(\.text), ["earlier answer"], "\(kind) \(delivery)")
        model.suspend()
      }
    }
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

  func testAQueuedAskMessageIsSentAloneAndLaterTypingStaysInTheDraft() async {
    let server = refusingServer(frames: [#"{"type":"ready","turn_in_flight":false}"#], closeCode: 1006)
    let model = model(server)
    let asked = "first question"
    let typed = "typed after Send"
    model.sendWhenReady(asked)
    XCTAssertEqual(model.queuedMessage, asked)
    XCTAssertEqual(model.draft, "")
    model.draft = typed

    model.activate()
    let sent = await eventually { model.queuedMessage == nil }
    XCTAssertTrue(sent)
    XCTAssertEqual(model.items.last(where: { $0.kind == .user })?.text, asked)
    XCTAssertEqual(model.draft, typed)
    model.suspend()
  }

  func testAQueuedAskMessageLeftUnsentBecomesTheDraft() {
    let model = model(FakeServer())
    let asked = "first question"
    model.sendWhenReady(asked)
    model.activate()
    model.suspend()
    XCTAssertNil(model.queuedMessage)
    XCTAssertTrue(model.draft.hasSuffix(asked))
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

  func testACriticalApproveWithoutConfirmationSendsNothing() async {
    for (outcome, notice) in [
      (DeviceCheck.refused, PhoneText.approveNotConfirmed), (DeviceCheck.noPasscode, PhoneText.approveNeedsPasscode),
    ] {
      var asked = 0
      let model = ConversationModel(
        sessionID: "s1", readTarget: .main(agentSlug: "analyst"), api: FakeServer(), onUnauthorized: {},
        onRead: { _, _ in },
        approvalGate: ApprovalGate(check: { _ in
          asked += 1
          return outcome
        }))
      model.handle(frame(#"{"type":"approval_request","request_id":"r1","tool":"Bash","command":"ls","seq":1}"#))
      model.answerApproval(requestID: "r1", decision: .allow)
      let settled = await eventually { model.items.card(requestID: "r1")?.notice != nil }
      XCTAssertTrue(settled)
      XCTAssertEqual(asked, 1)
      XCTAssertEqual(model.items.card(requestID: "r1")?.phase, .awaiting)
      XCTAssertEqual(model.items.card(requestID: "r1")?.notice, notice)
    }
  }

  func testACardAnsweredElsewhereDuringTheCheckIsNotSent() async {
    final class Holder { var model: ConversationModel? }
    let holder = Holder()
    let model = ConversationModel(
      sessionID: "s1", readTarget: .main(agentSlug: "analyst"), api: FakeServer(), onUnauthorized: {},
      onRead: { _, _ in },
      approvalGate: ApprovalGate(check: { [frame] _ in
        holder.model?.handle(frame(#"{"type":"approval_resolved","request_id":"r1","decision":"deny","seq":2}"#))
        return .allowed
      }))
    holder.model = model
    model.handle(frame(#"{"type":"approval_request","request_id":"r1","tool":"Bash","command":"ls","seq":1}"#))
    model.answerApproval(requestID: "r1", decision: .allow)
    let settled = await eventually {
      if case .resolved = model.items.card(requestID: "r1")?.phase { return true }
      return false
    }
    XCTAssertTrue(settled)
    for _ in 0..<20 { await Task.yield() }
    XCTAssertNil(model.items.card(requestID: "r1")?.notice)
  }

  func testOwnerCheckFalseIsOneTapWhileTrueOrMissingAsksAndTheNotificationFlagDoesNotDecide() async {
    var asked: [String] = []
    var settled: [String] = []
    let model = ConversationModel(
      sessionID: "s1", readTarget: .main(agentSlug: "analyst"), api: FakeServer(), onUnauthorized: {},
      onRead: { _, _ in },
      approvalGate: ApprovalGate(
        check: { requestID in
          asked.append(requestID)
          return .refused
        }, settled: { settled.append($0) }))
    model.handle(
      frame(#"{"type":"approval_request","request_id":"r1","tool":"Bash","command":"pwd","owner_check":false,"seq":1}"#))
    model.handle(
      frame(#"{"type":"approval_request","request_id":"r2","tool":"Bash","command":"ls","owner_check":true,"seq":2}"#))
    model.handle(frame(#"{"type":"approval_request","request_id":"r3","tool":"Bash","command":"ls","seq":3}"#))
    model.handle(
      frame(#"{"type":"approval_request","request_id":"r4","tool":"Bash","command":"ls","decidable":true,"seq":4}"#))
    guard case .approval(let safe)? = model.items.card(requestID: "r1")?.kind,
      case .approval(let missing)? = model.items.card(requestID: "r3")?.kind
    else { return XCTFail("expected approval cards") }
    XCTAssertFalse(safe.ownerCheck)
    XCTAssertTrue(missing.ownerCheck)

    model.answerApproval(requestID: "r1", decision: .allow)
    for _ in 0..<20 { await Task.yield() }
    XCTAssertEqual(asked, [])
    XCTAssertEqual(model.items.card(requestID: "r1")?.notice, Vocabulary.chatCardNotSent)

    for id in ["r2", "r3", "r4"] { model.answerApproval(requestID: id, decision: .allow) }
    let checked = await eventually { asked.count == 3 }
    XCTAssertTrue(checked)
    XCTAssertEqual(Set(asked), ["r2", "r3", "r4"])

    model.handle(frame(#"{"type":"approval_resolved","request_id":"r2","decision":"deny","seq":5}"#))
    XCTAssertEqual(settled, ["r2"])
  }
}
