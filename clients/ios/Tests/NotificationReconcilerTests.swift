import AgnesCore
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
}

@MainActor
final class NotificationReconcilerTests: XCTestCase {
  private func card(_ id: String, session: String, request: String?, kind: String = "approval") -> DeliveredCard {
    DeliveredCard(identifier: id, sessionID: session, requestID: request, kind: kind)
  }

  func testARetractRemovesOnlyTheNotificationOfThatCard() async {
    let tray = FakeTray()
    tray.cards = [card("n1", session: "s1", request: "r1"), card("n2", session: "s1", request: "r2")]
    await NotificationReconciler(tray: tray).retract(
      RetractPayload(requestID: "r1", chatID: "s1"), settled: { _ in false })
    XCTAssertEqual(tray.removed, ["n1"])
  }

  func testARetractClearsOlderCardsOfAConversationWhoseTurnEnded() async {
    let tray = FakeTray()
    tray.cards = [card("n1", session: "s1", request: nil), card("n3", session: "s2", request: nil)]
    await NotificationReconciler(tray: tray).retract(
      RetractPayload(requestID: "r9", chatID: "s1"), settled: { $0 == "s1" })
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
    await NotificationReconciler(tray: tray).reconcile(settled: { session in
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
    await reconciler.reconcile(settled: { session in
      asked.append(session)
      return false
    })
    XCTAssertEqual(asked.count, Retraction.maxSessionChecks)
    asked = []
    await reconciler.reconcile(settled: { session in
      asked.append(session)
      return session == "s11"
    })
    XCTAssertEqual(Array(asked.prefix(2)), ["s10", "s11"])
    XCTAssertEqual(tray.removed, ["n11"])
  }

  func testOnlyARetractPayloadIsRecognised() {
    XCTAssertEqual(
      RetractPayload(userInfo: ["agnes_kind": "retract", "request_id": "r1", "chat_id": "s1"]),
      RetractPayload(requestID: "r1", chatID: "s1"))
    XCTAssertNil(RetractPayload(userInfo: ["agnes_kind": "retract", "request_id": "r1"]))
    XCTAssertNil(RetractPayload(userInfo: ["kind": "approval", "request_id": "r1", "chat_id": "s1"]))
  }
}

final class NeedsYouActionTests: XCTestCase {
  private let api = AgnesAPI(origin: URL(string: "https://agnes.example.com")!, token: nil)

  private func item(kind: String, url: String?) -> NeedsYouItem {
    NeedsYouItem(
      id: "n1", kind: kind, title: "t", body: nil, url: url, reason: nil, createdAt: nil, waiting: true)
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
      id: "n3", kind: "workflow_task", title: "C", body: nil, url: nil, reason: nil, createdAt: nil, waiting: true)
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
