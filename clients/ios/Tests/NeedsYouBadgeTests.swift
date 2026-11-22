import AgnesCore
import XCTest

@testable import AgnesPhone

final class FakeNeedsYouBackend: NeedsYouBackend, @unchecked Sendable {
  var newCount = 0
  var newCountAfterSeen = 0
  var seenFails = false
  var holdsCount = false
  private(set) var calls: [String] = []
  private var heldCount: CheckedContinuation<Int?, Never>?

  func needsYou(before cursor: String?, limit: Int) async throws -> NeedsYouPage {
    calls.append("list")
    let item = NeedsYouItem(
      id: "n1", kind: "workflow_task", title: "A", body: nil, url: nil, reason: nil, createdAt: nil, waiting: true)
    return NeedsYouPage(items: [item], nextCursor: nil)
  }

  func needsYouNewCount() async throws -> Int? {
    calls.append("count")
    if holdsCount {
      holdsCount = false
      return await withCheckedContinuation { heldCount = $0 }
    }
    return newCount
  }

  func markNeedsYouSeen() async throws {
    calls.append("seen")
    if seenFails { throw APIError.transport("offline") }
    newCount = newCountAfterSeen
  }

  var isHoldingCount: Bool { heldCount != nil }

  func releaseCount(_ value: Int) {
    heldCount?.resume(returning: value)
    heldCount = nil
  }
}

@MainActor
final class NeedsYouBadgeTests: XCTestCase {
  private let session = AuthSession(
    origin: "https://agnes.example.com", token: "secret", tokenID: "tok-1", email: "a@example.com",
    expiresAt: nil)

  private func makeModel(backend: FakeNeedsYouBackend, tray: FakeTray) -> AppModel {
    let push = PushRegistrar(
      system: FakePushSystem(status: .authorized), makeBackend: { _ in FakePushBackend() },
      store: FakePushStore(), environment: "sandbox",
      defaults: UserDefaults(suiteName: "NeedsYouBadgeTests-\(UUID().uuidString)")!)
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray), sessions: FakeSessionStore(session: nil),
      teardown: { _, _ in true }, needsYouBackend: { _ in backend })
    model.adopt(session)
    return model
  }

  func testTheCountIsTheNewItemsNotEverythingStillWaiting() {
    XCTAssertEqual(NeedsYouCount.newItems(.object(["needs_you": .number(192), "needs_you_new": .number(3)])), 3)
    XCTAssertEqual(NeedsYouCount.newItems(.object(["needs_you": .number(192), "needs_you_new": .number(0)])), 0)
    XCTAssertNil(NeedsYouCount.newItems(.object(["needs_you": .number(192)])))
  }

  func testOpeningTheTabMarksItSeenAndClearsTheBadgeWhileTheListStays() async {
    let backend = FakeNeedsYouBackend()
    backend.newCount = 4
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    await model.refreshNeedsYou()

    XCTAssertEqual(backend.calls, ["list", "count", "seen", "count"])
    XCTAssertEqual(tray.badge, 0)
    XCTAssertEqual(model.needsYou.count, 0)
    XCTAssertEqual(model.needsYou.items.map(\.id), ["n1"])
  }

  func testAnotherTabShowsTheNewCountWithoutMarkingItSeen() async {
    let backend = FakeNeedsYouBackend()
    backend.newCount = 4
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)
    model.tab = .agents

    await model.refreshNeedsYou()

    XCTAssertEqual(backend.calls, ["list", "count"])
    XCTAssertEqual(tray.badge, 4)
  }

  func testAFailedSeenKeepsThePreviousBadge() async {
    let backend = FakeNeedsYouBackend()
    backend.newCount = 4
    backend.seenFails = true
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    await model.refreshNeedsYou()

    XCTAssertEqual(backend.calls, ["list", "count", "seen"])
    XCTAssertEqual(tray.badge, 4)
    XCTAssertEqual(model.needsYou.count, 4)
    XCTAssertEqual(model.needsYou.phase, .loaded)
  }

  func testACountThatArrivesAfterAnAccountSwitchIsIgnored() async {
    let backend = FakeNeedsYouBackend()
    backend.newCount = 4
    backend.holdsCount = true
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    let refresh = Task { await model.refreshNeedsYou() }
    while !backend.isHoldingCount { await Task.yield() }
    model.adopt(
      AuthSession(
        origin: "https://agnes.example.com", token: "other", tokenID: "tok-2", email: "b@example.com",
        expiresAt: nil))
    backend.releaseCount(7)
    await refresh.value

    XCTAssertNil(tray.badge)
    XCTAssertEqual(model.needsYou.count, 0)
    XCTAssertFalse(backend.calls.contains("seen"))
  }
}
