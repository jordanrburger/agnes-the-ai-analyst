import AgnesCore
import XCTest

@testable import AgnesPhone

actor FakeServer: ConversationBackend {
  private var waiting: [CheckedContinuation<HistoryPage, Error>] = []
  private var immediate: HistoryPage?

  init(immediate: HistoryPage? = nil) {
    self.immediate = immediate
  }

  func history(sessionID: String, cursor: String?, limit: Int) async throws -> HistoryPage {
    if let immediate { return immediate }
    return try await withCheckedThrowingContinuation { waiting.append($0) }
  }

  func ticket(sessionID: String) async throws -> ChatTicket {
    throw URLError(.notConnectedToInternet)
  }

  func markRead(_ target: AgentThreadTarget, seq: Int) async throws {}

  func waitingCount() -> Int { waiting.count }

  func answer(_ index: Int, with page: HistoryPage) {
    waiting[index].resume(returning: page)
  }
}

@MainActor
final class ConversationModelTests: XCTestCase {
  private func page(_ texts: [String]) -> HistoryPage {
    HistoryPage(
      messages: texts.enumerated().map { index, text in
        ChatHistoryMessage(
          id: "m\(index)-\(text)", role: "assistant", content: text, toolCalls: nil, createdAt: nil,
          contentTruncated: false)
      },
      nextCursor: nil, agentPostSeq: nil)
  }

  private func model(_ server: FakeServer) -> ConversationModel {
    ConversationModel(
      sessionID: "s1", readTarget: .main(agentSlug: "analyst"), api: server,
      onUnauthorized: {}, onRead: { _, _ in })
  }

  private func frame(_ json: String) -> JSONValue {
    try! JSONDecoder().decode(JSONValue.self, from: Data(json.utf8))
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
}
