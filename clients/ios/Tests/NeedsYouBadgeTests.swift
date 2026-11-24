import AgnesCore
import XCTest

@testable import AgnesPhone

actor FakeNeedsYouBackend: NeedsYouBackend {
  private var newCount: Int
  private let seenFails: Bool
  private let listFails: Bool
  private var holdsCount: Bool
  private var firstPage = ["n1"]
  private(set) var calls: [String] = []
  private var heldCount: CheckedContinuation<Int?, Never>?
  private var holdsList: Bool
  private var heldList: CheckedContinuation<Void, Never>?

  init(newCount: Int, seenFails: Bool = false, listFails: Bool = false, holdsCount: Bool = false,
    holdsList: Bool = false
  ) {
    self.newCount = newCount
    self.seenFails = seenFails
    self.listFails = listFails
    self.holdsCount = holdsCount
    self.holdsList = holdsList
  }

  func needsYou(before cursor: String?, limit: Int) async throws -> NeedsYouPage {
    calls.append(cursor == nil ? "list" : "more")
    if holdsList {
      holdsList = false
      await withCheckedContinuation { heldList = $0 }
    }
    if listFails { throw APIError.transport("offline") }
    let items = (cursor == nil ? firstPage : ["n2"]).map {
      NeedsYouItem(
        id: $0, kind: "workflow_task", title: $0, body: nil, url: nil, reason: nil, createdAt: nil, waiting: true)
    }
    return NeedsYouPage(items: items, nextCursor: cursor == nil ? "c2" : nil)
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
    newCount = 0
  }

  func handle(_ id: String) {
    firstPage.removeAll { $0 == id }
  }

  func arrive(_ id: String) {
    firstPage.insert(id, at: 0)
    newCount += 1
  }

  var isHoldingList: Bool { heldList != nil }

  func releaseList() {
    heldList?.resume()
    heldList = nil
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
      push: push, reconciler: NotificationReconciler(tray: tray), accounts: FakeAccountStore(),
      teardown: { _, _ in TeardownResult(confirmed: true) }, needsYouBackend: { _ in backend },
      pendingUnregisters: FakePendingStore())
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

  func testRefreshesRequestedDuringARunningOneAddExactlyOneFollowUpThatLoadsTheNewItem() async {
    let backend = FakeNeedsYouBackend(newCount: 4, holdsCount: true)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    let first = Task { await model.refreshNeedsYou() }
    let held = await eventually { await backend.isHoldingCount }
    XCTAssertTrue(held)
    await backend.arrive("n3")
    let later = (0..<3).map { _ in Task { await model.refreshNeedsYou() } }
    try? await Task.sleep(nanoseconds: 50_000_000)
    await backend.releaseCount(4)
    await first.value
    for task in later { await task.value }

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count", "seen", "count", "list", "count"])
    XCTAssertEqual(model.needsYou.items.map(\.id), ["n3", "n1"])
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

  func testReturningFromAnArtifactKeepsTheOlderPagesAndOnlyRefreshesTheCountWithoutSeen() async {
    let backend = FakeNeedsYouBackend(newCount: 4)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)
    await model.refreshNeedsYou()
    await model.loadMoreNeedsYou()
    XCTAssertEqual(model.needsYou.items.map(\.id), ["n1", "n2"])

    model.setNeedsYouListShowing(false)
    await backend.arrive("n3")
    model.setNeedsYouListShowing(true)
    await model.needsYouListShownAgain(afterSheet: false)

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count", "seen", "count", "more", "count"])
    XCTAssertEqual(model.needsYou.items.map(\.id), ["n1", "n2"])
    XCTAssertEqual(tray.badge, 1)
  }

  func testARefreshKeepsTheOlderPagesAndDropsOnlyTheHandledItem() async {
    let backend = FakeNeedsYouBackend(newCount: 0)
    let model = NeedsYouModel()
    await backend.arrive("n0")
    _ = await model.reload(api: backend, onUnauthorized: {})
    await model.loadMore(api: backend, onUnauthorized: {})
    XCTAssertEqual(model.items.map(\.id), ["n0", "n1", "n2"])

    await backend.handle("n0")
    _ = await model.reload(api: backend, onUnauthorized: {})

    XCTAssertEqual(model.items.map(\.id), ["n1", "n2"])
    XCTAssertFalse(model.hasMore)
  }

  func testClosingTheNotificationSheetDoesAFullLoadThatMarksSeen() async {
    let backend = FakeNeedsYouBackend(newCount: 4)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray, push: .notDetermined)
    await model.push.refresh()
    await model.refreshNeedsYou()
    XCTAssertEqual(tray.badge, 4)

    await model.push.answerExplainer(allow: false)
    await model.needsYouListShownAgain(afterSheet: true)

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count", "list", "count", "seen", "count"])
    XCTAssertEqual(tray.badge, 0)
  }

  func testShowingTheListBeforeItsFirstPageLoadedAddsNoSecondLoad() async {
    let backend = FakeNeedsYouBackend(newCount: 4, holdsList: true)
    let tray = FakeTray()
    let model = makeModel(backend: backend, tray: tray)

    let startup = Task { await model.refreshNeedsYou() }
    let held = await eventually { await backend.isHoldingList }
    XCTAssertTrue(held)
    await model.needsYouListShownAgain(afterSheet: false)
    await model.needsYouListShownAgain(afterSheet: true)
    await backend.releaseList()
    await startup.value

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count", "seen", "count"])
    XCTAssertEqual(tray.badge, 0)
  }
}
