import AgnesCore
import UserNotifications
import XCTest

@testable import AgnesPhone

@MainActor
final class FakeTray: NotificationTray {
  var cards: [DeliveredCard] = []
  private(set) var removed: [String] = []
  private(set) var badge: Int?

  func delivered() async -> [DeliveredCard] { cards }
  func remove(_ identifiers: [String]) {
    removed += identifiers
    cards.removeAll { identifiers.contains($0.identifier) }
  }
  func setBadge(_ count: Int) { badge = count }

  var pending: [DeliveredCard] = []
  private(set) var schedules: [(identifier: String, content: UNNotificationContent, delay: TimeInterval?)] = []
  var whileScheduling: (() async -> Void)?

  func scheduled() async -> [DeliveredCard] { pending }
  func schedule(_ identifier: String, content: UNNotificationContent, after delay: TimeInterval?) async -> Bool {
    await whileScheduling?()
    if failsTimed, delay != nil { return false }
    schedules.append((identifier, content, delay))
    let card = DeliveredCard(identifier: identifier, userInfo: content.userInfo)
    if delay == nil { cards.append(card) } else { pending.append(card) }
    return true
  }
  var failsTimed = false
  func cancel(_ identifiers: [String]) { pending.removeAll { identifiers.contains($0.identifier) } }
}

@MainActor
final class NotificationReconcilerTests: XCTestCase {
  private let binding = PushBinding(
    id: "dev-1", generation: 1, origin: "https://a.example.com", tokenID: "tok-1", environment: "sandbox")

  private func card(
    _ id: String, session: String, request: String?, kind: String = "approval", registration: String = "dev-1",
    generation: Int = 1
  ) -> DeliveredCard {
    DeliveredCard(
      identifier: id, sessionID: session, requestID: request, kind: kind, registrationID: registration,
      generation: generation)
  }

  private func retract(_ request: String, chat: String, registration: String = "dev-1", generation: Int = 1)
    -> RetractPayload
  {
    RetractPayload(requestID: request, chatID: chat, registrationID: registration, generation: generation)
  }

  func testARetractRemovesOnlyTheNotificationOfThatCard() async {
    let tray = FakeTray()
    tray.cards = [card("n1", session: "s1", request: "r1"), card("n2", session: "s1", request: "r2")]
    await NotificationReconciler(tray: tray).retract(
      retract("r1", chat: "s1"), binding: binding, settled: { _ in false })
    XCTAssertEqual(tray.removed, ["n1"])
  }

  func testARetractClearsOlderCardsOfAConversationWhoseTurnEnded() async {
    let tray = FakeTray()
    tray.cards = [card("n1", session: "s1", request: nil), card("n3", session: "s2", request: nil)]
    await NotificationReconciler(tray: tray).retract(
      retract("r9", chat: "s1"), binding: binding, settled: { $0 == "s1" })
    XCTAssertEqual(tray.removed, ["n1"])
  }

  func testForegroundReconciliationKeepsAnswersAndBusyConversations() async {
    let tray = FakeTray()
    tray.cards = [
      card("a", session: "idle", request: "r1"),
      card("b", session: "idle", request: nil, kind: "answer"),
      card("c", session: "busy", request: "r2", kind: "question"),
    ]
    var asked: [String] = []
    await NotificationReconciler(tray: tray).reconcile(
      binding: binding,
      settled: { session in
        asked.append(session)
        return session == "idle"
      })
    XCTAssertEqual(tray.removed, ["a"])
    XCTAssertEqual(asked, ["idle", "busy"])
  }

  func testForegroundChecksRotateSoEveryConversationIsReached() async {
    let tray = FakeTray()
    tray.cards = (0..<12).map { card("n\($0)", session: "s\($0)", request: nil) }
    let reconciler = NotificationReconciler(tray: tray)
    var asked: [String] = []
    await reconciler.reconcile(
      binding: binding,
      settled: { session in
        asked.append(session)
        return false
      })
    XCTAssertEqual(asked.count, Retraction.maxSessionChecks)
    asked = []
    await reconciler.reconcile(
      binding: binding,
      settled: { session in
        asked.append(session)
        return session == "s11"
      })
    XCTAssertEqual(Array(asked.prefix(2)), ["s10", "s11"])
    XCTAssertEqual(tray.removed, ["n11"])
  }

  func testOnlyARetractPayloadWithItsBindingIsRecognised() {
    XCTAssertEqual(
      RetractPayload(userInfo: [
        "agnes_kind": "retract", "request_id": "r1", "chat_id": "s1", "registration_id": "dev-1",
        "registration_generation": NSNumber(value: 3),
      ]),
      retract("r1", chat: "s1", generation: 3))
    XCTAssertNil(RetractPayload(userInfo: ["agnes_kind": "retract", "request_id": "r1", "chat_id": "s1"]))
    XCTAssertNil(RetractPayload(userInfo: ["agnes_kind": "retract", "request_id": "r1"]))
    XCTAssertNil(RetractPayload(userInfo: ["kind": "approval", "request_id": "r1", "chat_id": "s1"]))
    let delivered = DeliveredCard(
      identifier: "n1",
      userInfo: ["session_id": "s1", "registration_id": "dev-1", "registration_generation": NSNumber(value: 3)])
    XCTAssertEqual(delivered.registrationID, "dev-1")
    XCTAssertEqual(delivered.generation, 3)
  }
}

final class NeedsYouActionTests: XCTestCase {
  private let api = AgnesAPI(origin: URL(string: "https://agnes.example.com")!, token: nil)

  private func item(
    kind: String, url: String?, targetType: String? = nil, targetID: String? = nil
  ) -> NeedsYouItem {
    NeedsYouItem(
      id: "n1", kind: kind, title: "t", body: nil, url: url, reason: nil, createdAt: nil, waiting: true,
      targetType: targetType, targetID: targetID)
  }

  func testAChatCardOpensItsConversationInTheApp() {
    XCTAssertEqual(
      NeedsYouAction.of(
        item(
          kind: "chat_approval", url: "/chat?session=s-1", targetType: "chat_card",
          targetID: "s-1:approval:appr-3-abc"),
        api: api),
      .conversation("s-1", requestID: "appr-3-abc"))
    XCTAssertEqual(
      NeedsYouAction.of(
        item(
          kind: "chat_question", url: "/chat?session=s_2", targetType: "chat_card",
          targetID: "s_2:chat_question:ques-1-def"),
        api: api),
      .conversation("s_2", requestID: "ques-1-def"))
  }

  func testAMalformedChatCardOpensItsWebLink() {
    let web = NeedsYouAction.web(URL(string: "https://agnes.example.com/chat?session=s1")!)
    let malformed: [(String?, String?)] = [
      ("chat_card", nil),
      ("chat_card", "s1:approval"),
      ("chat_card", "s1:approval:r1:extra"),
      ("chat_card", ":approval:r1"),
      ("chat_card", "s1:approval:"),
      ("chat_card", "s1:question:r1"),
      ("chat_card", "s/1:approval:r1"),
      ("chat_card", "s 1:approval:r1"),
      ("agent_question", "s1:approval:r1"),
      (nil, "s1:approval:r1"),
    ]
    for (targetType, targetID) in malformed {
      XCTAssertEqual(
        NeedsYouAction.of(
          item(kind: "chat_approval", url: "/chat?session=s1", targetType: targetType, targetID: targetID),
          api: api),
        web, "\(targetType ?? "nil") \(targetID ?? "nil")")
    }
  }

  func testOnlyChatCardKindsOpenAConversation() {
    XCTAssertEqual(
      NeedsYouAction.of(
        item(
          kind: "agent_question", url: "/chat?session=s1", targetType: "chat_card",
          targetID: "s1:agent_question:r1"),
        api: api),
      .web(URL(string: "https://agnes.example.com/chat?session=s1")!))
    XCTAssertEqual(
      NeedsYouAction.of(
        item(kind: "workflow_approval", url: "/workflows/approvals/x", targetType: "chat_card", targetID: "s1:approval:r1"),
        api: api),
      .web(URL(string: "https://agnes.example.com/workflows/approvals/x")!))
  }

  func testAChatCardRowKeepsItsTarget() {
    let row = NeedsYouItem.decode(
      .object([
        "id": .string("n1"), "kind": .string("chat_question"), "title": .string("Analyst needs your answer"),
        "target_type": .string("chat_card"), "target_id": .string("s1:question:q1"),
        "url": .string("/chat?session=s1"), "needs_you": .bool(true),
      ]))
    XCTAssertEqual(row?.chatSessionID, "s1")
    XCTAssertEqual(row?.title, "Analyst needs your answer")
  }

  func testWorkTheAppCannotDoNativelyOpensOnTheWeb() {
    XCTAssertEqual(
      NeedsYouAction.of(item(kind: "agent_question", url: "/chat?session=abc"), api: api),
      .web(URL(string: "https://agnes.example.com/chat?session=abc")!))
    XCTAssertEqual(
      NeedsYouAction.of(item(kind: "artifact_access_request", url: "/artifacts/a1#access-requests"), api: api),
      .web(URL(string: "https://agnes.example.com/artifacts/a1#access-requests")!))
    XCTAssertEqual(
      NeedsYouAction.of(item(kind: "artifact_access_request", url: "/artifacts/a1"), api: api),
      .web(URL(string: "https://agnes.example.com/artifacts/a1")!))
    XCTAssertEqual(
      NeedsYouAction.of(item(kind: "artifact_ownership_offer", url: "/artifacts/a1"), api: api),
      .web(URL(string: "https://agnes.example.com/artifacts/a1")!))
    XCTAssertEqual(
      NeedsYouAction.of(item(kind: "artifact_review", url: "/artifacts/a1#access-requests"), api: api),
      .web(URL(string: "https://agnes.example.com/artifacts/a1#access-requests")!))
  }

  func testAnArtifactLinkOpensInTheReaderAndAWorkflowApprovalInSafari() {
    guard case .artifact = NeedsYouAction.of(item(kind: "artifact_mention", url: "/artifacts/a1#q3"), api: api)
    else { return XCTFail("expected the artifact reader") }
    XCTAssertEqual(
      NeedsYouAction.of(item(kind: "workflow_approval", url: "/workflows/approvals/x"), api: api),
      .web(URL(string: "https://agnes.example.com/workflows/approvals/x")!))
  }

  func testAQuestionOnAnotherHostIsNotOpenedNatively() {
    XCTAssertEqual(
      NeedsYouAction.of(item(kind: "agent_question", url: "https://evil.example.net/chat?session=abc"), api: api),
      .web(URL(string: "https://evil.example.net/chat?session=abc")!))
  }

  func testANeedsYouPageKeepsItsCursorAndANextPageNeverRepeatsARow() {
    let page = NeedsYouPage.decode(
      .object([
        "items": .array([
          .object(["id": .string("n1"), "kind": .string("workflow_task"), "title": .string("A")]),
          .object([
            "id": .string("n2"), "kind": .string("workflow_task"), "title": .string("B"),
            "resolved_at": .string("2026-11-21T10:00:00Z"),
          ]),
        ]),
        "next_cursor": .string("c2"),
      ]))
    XCTAssertEqual(page.items.map(\.id), ["n1"])
    XCTAssertEqual(page.nextCursor, "c2")
    XCTAssertNil(NeedsYouPage.decode(.object(["items": .array([]), "next_cursor": .null])).nextCursor)
    let later = NeedsYouItem(
      id: "n3", kind: "workflow_task", title: "C", body: nil, url: nil, reason: nil, createdAt: nil, waiting: true,
      targetType: nil, targetID: nil)
    XCTAssertEqual(NeedsYouPage.appending([page.items[0], later], to: page.items).map(\.id), ["n1", "n3"])
  }

  func testAResolvedRowIsNotWaiting() {
    let row = NeedsYouItem.decode(
      .object([
        "id": .string("n1"), "kind": .string("agent_question"), "title": .string("Q"),
        "needs_you": .bool(true), "resolved_at": .string("2026-11-21T10:00:00Z"),
      ]))
    XCTAssertEqual(row?.waiting, false)
  }
}
