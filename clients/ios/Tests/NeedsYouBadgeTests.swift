import AgnesCore
import XCTest

@testable import AgnesPhone

actor FakeNeedsYouBackend: NeedsYouBackend {
  private var newCount: Int
  private let seenFails: Bool
  private let listFails: Bool
  private let holdsCount: Bool
  private(set) var calls: [String] = []
  private var heldCount: CheckedContinuation<Int?, Never>?

  init(newCount: Int, seenFails: Bool = false, listFails: Bool = false, holdsCount: Bool = false) {
    self.newCount = newCount
    self.seenFails = seenFails
    self.listFails = listFails
    self.holdsCount = holdsCount
  }

  func needsYou(before cursor: String?, limit: Int) async throws -> NeedsYouPage {
    calls.append("list")
    if listFails { throw APIError.transport("offline") }
    let item = NeedsYouItem(
      id: "n1", kind: "workflow_task", title: "A", body: nil, url: nil, reason: nil, createdAt: nil, waiting: true)
    return NeedsYouPage(items: [item], nextCursor: nil)
  }

  func needsYouNewCount() async throws -> Int? {
    calls.append("count")
    if holdsCount && heldCount == nil {
      return await withCheckedContinuation { heldCount = $0 }
    }
    return newCount
  }

  func markNeedsYouSeen() async throws {
    calls.append("seen")
    if seenFails { throw APIError.transport("offline") }
    newCount = 0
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

  private func makeModel(
    backend: FakeNeedsYouBackend, tray: FakeTray, push status: PushAuthorization = .authorized
  ) -> AppModel {
    let push = PushRegistrar(
      system: FakePushSystem(status: status), makeBackend: { _ in FakePushBackend() },
      store: FakePushStore(), environment: "sandbox",
      defaults: UserDefaults(suiteName: "NeedsYouBadgeTests-\(UUID().uuidString)")!)
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray), sessions: FakeSessionStore(session: nil),
      teardown: { _, _ in true }, needsYouBackend: { _ in backend })
    model.adopt(session)
    model.sceneActive = true
    model.setNeedsYouListShowing(true)
    return model
  }

  private func eventually(_ condition: () async -> Bool) async -> Bool {
    let deadline = Date().addingTimeInterval(5)
    while Date() < deadline {
      if await condition() { return true }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
    return await condition()
  }

  func testTheCountIsTheNewItemsNotEverythingStillWaiting() {
    XCTAssertEqual(NeedsYouCount.newItems(.object(["needs_you": .number(192), "needs_you_new": .number(3)])), 3)
    XCTAssertEqual(NeedsYouCount.newItems(.object(["needs_you": .number(192), "needs_you_new": .number(0)])), 0)
    XCTAssertNil(NeedsYouCount.newItems(.object(["needs_you": .number(192)])))
  }

  func testOpeningTheTabMarksItSeenAfterTheListLoadsAndTheBadgeClearsWhileTheListStays() async {
    let backend = FakeNeedsYouBackend(newCount: 4)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    await model.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count", "seen", "count"])
    XCTAssertEqual(tray.badge, 0)
    XCTAssertEqual(model.needsYou.count, 0)
    XCTAssertEqual(model.needsYou.items.map(\.id), ["n1"])
  }

  func testNothingNewMeansNoSeen() async {
    let backend = FakeNeedsYouBackend(newCount: 0)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    await model.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count"])
    XCTAssertEqual(tray.badge, 0)
  }

  func testAListThatFailedToLoadIsNotMarkedSeen() async {
    let backend = FakeNeedsYouBackend(newCount: 4, listFails: true)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    await model.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list"])
    XCTAssertNil(tray.badge)
    XCTAssertNotEqual(model.needsYou.phase, .loaded)
  }

  func testRefreshesThatOverlapOnForegroundLoadOnce() async {
    let backend = FakeNeedsYouBackend(newCount: 4, holdsCount: true)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    let first = Task { await model.refreshNeedsYou() }
    let held = await eventually { await backend.isHoldingCount }
    XCTAssertTrue(held)
    let second = Task { await model.refreshNeedsYou() }
    try? await Task.sleep(nanoseconds: 50_000_000)
    await backend.releaseCount(4)
    await first.value
    await second.value

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count", "seen", "count"])
    XCTAssertEqual(tray.badge, 0)
  }

  func testAnotherTabShowsTheNewCountWithoutMarkingItSeen() async {
    let backend = FakeNeedsYouBackend(newCount: 4)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)
    model.tab = .agents

    await model.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count"])
    XCTAssertEqual(tray.badge, 4)
  }

  func testAnArtifactOpenedOverTheListOnlyUpdatesTheBadge() async {
    let backend = FakeNeedsYouBackend(newCount: 4)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)
    model.setNeedsYouListShowing(false)

    await model.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(model.tab, .needsYou)
    XCTAssertEqual(calls, ["list", "count"])
    XCTAssertEqual(tray.badge, 4)
  }

  func testAnInactiveSceneDoesNotMarkItSeen() async {
    let backend = FakeNeedsYouBackend(newCount: 4)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)
    model.sceneActive = false

    await model.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count"])
    XCTAssertEqual(tray.badge, 4)
  }

  func testTheNotificationSheetOverTheListDoesNotMarkItSeen() async {
    let backend = FakeNeedsYouBackend(newCount: 4)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray, push: .notDetermined)
    await model.push.refresh()
    XCTAssertTrue(model.push.explainerVisible)

    await model.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count"])
    XCTAssertEqual(tray.badge, 4)
    XCTAssertFalse(model.needsYouOnScreen)
  }

  func testAFailedSeenKeepsTheBadge() async {
    let backend = FakeNeedsYouBackend(newCount: 4, seenFails: true)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    await model.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count", "seen"])
    XCTAssertEqual(tray.badge, 4)
    XCTAssertEqual(model.needsYou.count, 4)
    XCTAssertEqual(model.needsYou.phase, .loaded)
  }

  func testACountThatArrivesAfterAnAccountSwitchIsIgnored() async {
    let backend = FakeNeedsYouBackend(newCount: 4, holdsCount: true)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    let refresh = Task { await model.refreshNeedsYou() }
    let held = await eventually { await backend.isHoldingCount }
    XCTAssertTrue(held)
    model.adopt(
      AuthSession(
        origin: "https://agnes.example.com", token: "other", tokenID: "tok-2", email: "b@example.com",
        expiresAt: nil))
    await backend.releaseCount(7)
    await refresh.value

    XCTAssertNil(tray.badge)
    XCTAssertEqual(model.needsYou.count, 0)
  }
}
