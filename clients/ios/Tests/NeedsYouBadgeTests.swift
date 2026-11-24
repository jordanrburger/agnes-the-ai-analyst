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

  private var arrivals: [String: String] = [:]
  private var asOf: Int64?
  private var unseen: Int?
  private var reportsBadge = true

  func dropBadgeField() { reportsBadge = false }

  func setUnseen(_ value: Int) { unseen = value }

  func set(count: Int, asOf: Int64?) {
    newCount = count
    self.asOf = asOf
  }

  private var holdsAfterSeen = false
  func holdAfterSeen() { holdsAfterSeen = true }

  func arrived(_ id: String, at iso: String) { arrivals[id] = iso }

  func needsYouNewCountReading() async throws -> NeedsYouCountReading? {
    let stamp = asOf
    let unseen = unseen
    let reportsBadge = reportsBadge
    return try await needsYouNewCount().map { NeedsYouCountReading(count: $0, asOf: stamp, unseen: unseen, reportsBadge: reportsBadge) }
  }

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
        id: $0, kind: "workflow_task", title: $0, body: nil, url: nil, reason: nil, createdAt: arrivals[$0],
        waiting: true)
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
    if holdsAfterSeen {
      holdsAfterSeen = false
      holdsCount = true
    }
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
    backend: FakeNeedsYouBackend, tray: FakeTray, push status: PushAuthorization = .authorized,
    defaults: UserDefaults? = nil
  ) -> AppModel {
    let push = PushRegistrar(
      system: FakePushSystem(status: status), makeBackend: { _ in FakePushBackend() },
      store: FakePushStore(), environment: "sandbox",
      defaults: UserDefaults(suiteName: "NeedsYouBadgeTests-\(UUID().uuidString)")!)
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray), accounts: FakeAccountStore(),
      teardown: { _, _ in TeardownResult(confirmed: true) }, needsYouBackend: { _ in backend },
      pendingUnregisters: FakePendingStore(),
      defaults: defaults ?? UserDefaults(suiteName: "NeedsYouBadgeTests-\(UUID().uuidString)")!)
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

  func testTheBadgeFieldWinsAndAnOlderServerFallsBack() {
    let both: JSONValue = .object(["needs_you_new": .number(794), "needs_you_badge": .number(2)])
    XCTAssertEqual(NeedsYouCount.newItems(both), 2)
    XCTAssertEqual(NeedsYouCount.newItems(.object(["needs_you_new": .number(5), "needs_you_badge": .number(0)])), 0)
    XCTAssertEqual(NeedsYouCount.newItems(.object(["needs_you_new": .number(5), "needs_you_badge": .null])), 5)
    XCTAssertEqual(NeedsYouCount.newItems(.object(["needs_you_new": .number(5)])), 5)
  }

  private func item(_ id: String, _ created: String?, visibleAfter: String? = nil) -> NeedsYouItem {
    NeedsYouItem(
      id: id, kind: "workflow_task", title: id, body: nil, url: nil, reason: nil, createdAt: created, waiting: true,
      visibleAfter: visibleAfter)
  }

  func testTheMarksAreTheItemsTheNumberMeant() {
    let items = [
      item("a", "2026-11-24T10:00:00Z"), item("b", "2026-11-24T09:00:00Z"), item("c", "2026-11-24T08:00:00Z"),
      item("d", nil),
    ]
    func marked(_ count: Int, _ lastSeen: String) -> [String] {
      NeedsYouMarks.rows(items, count: count, lastSeen: RelativeStamp.parse(lastSeen)!).sorted()
    }
    XCTAssertEqual(marked(0, "2026-11-24T07:00:00Z"), [])
    XCTAssertEqual(marked(9, "2026-11-24T07:00:00Z"), ["a", "b", "c"])
    XCTAssertEqual(marked(3, "2026-11-24T09:30:00Z"), ["a"])
    XCTAssertEqual(marked(1, "2026-11-24T07:00:00Z"), ["a"])
    XCTAssertEqual(
      item("e", "2026-11-24T07:00:00Z", visibleAfter: "2026-11-24T11:00:00Z").arrivedAt,
      RelativeStamp.parse("2026-11-24T11:00:00Z"))
  }

  private func seenBefore() -> UserDefaults {
    let defaults = UserDefaults(suiteName: "NeedsYouBadgeTests-\(UUID().uuidString)")!
    NeedsYouSeenStore(defaults: defaults).save(RelativeStamp.parse("2026-11-24T09:00:00Z")!, for: session)
    return defaults
  }

  private func stamp(_ iso: String) -> Int64 { Int64(RelativeStamp.parse(iso)!.timeIntervalSince1970 * 1000) }

  func testNewRowsStayMarkedAfterSeenUntilAnotherTabAndTheNextVisitMarksOnlyLaterOnes() async {
    let backend = FakeNeedsYouBackend(newCount: 0)
    let model = makeModel(backend: backend, tray: FakeTray(), defaults: seenBefore())
    await backend.arrived("n1", at: "2026-11-24T10:00:00Z")
    await backend.set(count: 1, asOf: stamp("2026-11-24T10:05:00Z"))
    await model.refreshNeedsYou()
    XCTAssertEqual(model.counts[session.origin], 0)
    XCTAssertEqual(model.needsYou.marked, ["n1"])

    await model.refreshNeedsYou()
    XCTAssertEqual(model.needsYou.marked, ["n1"])

    model.tab = .agents
    XCTAssertEqual(model.needsYou.marked, [])

    model.tab = .needsYou
    await backend.arrive("n3")
    await backend.arrived("n3", at: "2026-11-24T10:10:00Z")
    await model.refreshNeedsYou()
    XCTAssertEqual(model.needsYou.marked, ["n3"])
  }

  func testWithoutASeenTimeThereAreNoDotsAndAnEmptyVisitSavesOne() async {
    let backend = FakeNeedsYouBackend(newCount: 1)
    let model = makeModel(backend: backend, tray: FakeTray())
    await backend.arrived("n1", at: "2026-11-24T10:00:00Z")
    await model.refreshNeedsYou()
    XCTAssertEqual(model.needsYou.marked, [])

    let quiet = FakeNeedsYouBackend(newCount: 0)
    await quiet.set(count: 0, asOf: stamp("2026-11-24T10:05:00Z"))
    let later = makeModel(backend: quiet, tray: FakeTray())
    await later.refreshNeedsYou()
    await quiet.arrive("n3")
    await quiet.arrived("n3", at: "2026-11-24T10:10:00Z")
    await later.refreshNeedsYou()
    XCTAssertEqual(later.needsYou.marked, ["n3"])
  }

  func testAServerWithoutTheBadgeFieldGetsNoDots() async {
    let backend = FakeNeedsYouBackend(newCount: 1)
    await backend.dropBadgeField()
    let model = makeModel(backend: backend, tray: FakeTray(), defaults: seenBefore())
    await backend.arrived("n1", at: "2026-11-24T10:00:00Z")
    await model.refreshNeedsYou()
    XCTAssertEqual(model.needsYou.marked, [])
  }

  func testDotsThatWereNotSeenSurviveAnotherTabButNotAZeroFromElsewhere() async {
    let backend = FakeNeedsYouBackend(newCount: 1)
    let model = makeModel(backend: backend, tray: FakeTray(), defaults: seenBefore())
    model.setNeedsYouListShowing(false)
    await backend.arrived("n1", at: "2026-11-24T10:00:00Z")
    await model.refreshNeedsYou()
    model.tab = .agents
    XCTAssertEqual(model.needsYou.marked, ["n1"])

    await backend.set(count: 0, asOf: nil)
    await model.refreshNeedsYou()
    XCTAssertEqual(model.needsYou.marked, [])
  }

  func testTheSeenTimeBelongsToOnePersonOnOneServer() {
    let store = NeedsYouSeenStore(defaults: UserDefaults(suiteName: "NeedsYouBadgeTests-\(UUID().uuidString)")!)
    let early = Date(timeIntervalSince1970: 100)
    let late = Date(timeIntervalSince1970: 200)
    store.save(late, for: session)
    store.save(early, for: session)
    XCTAssertEqual(store.load(session), late)
    let other = AuthSession(
      origin: session.origin, token: "t", tokenID: "tok-9", email: "b@example.com", expiresAt: nil)
    XCTAssertNil(store.load(other))
  }

  func testAQueueRollUpGetsNoDotASingleRequestDoesAndBothAreMarkedSeen() async {
    let reading = NeedsYouCount.reading(
      .object(["needs_you_new": .number(2), "needs_you_badge": .number(1), "needs_you_new_as_of": .number(5)]))!
    XCTAssertTrue(reading.reportsBadge)
    func queue(_ id: String, type: String?, target: String?) -> NeedsYouItem {
      NeedsYouItem(
        id: id, kind: "admin_queue", title: id, body: nil, url: nil, reason: nil, createdAt: "2026-11-24T11:00:00Z",
        waiting: true, targetType: type, targetID: target)
    }
    let items = [
      queue("rolled", type: "source_gaps", target: "source_gaps"),
      queue("backlog", type: "admin_queue", target: "store_submissions"),
      queue("single", type: "store_submissions", target: "sub-1"), item("a", "2026-11-24T10:00:00Z"),
    ]
    let seen = RelativeStamp.parse("2026-11-24T09:00:00Z")!
    XCTAssertEqual(NeedsYouMarks.rows(items, count: 1, lastSeen: seen), ["single"])
    XCTAssertEqual(NeedsYouMarks.rows(items, count: 4, lastSeen: seen), ["single", "a"])
    let onlyQueue = NeedsYouCount.reading(.object(["needs_you_new": .number(1), "needs_you_badge": .number(0)]))!
    XCTAssertEqual(onlyQueue.count, 0)
    XCTAssertTrue(onlyQueue.hasUnseen)

    let backend = FakeNeedsYouBackend(newCount: 0)
    await backend.setUnseen(1)
    let model = makeModel(backend: backend, tray: FakeTray())
    await model.refreshNeedsYou()
    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count", "seen", "count"])
    XCTAssertTrue(model.needsYou.items.filter(model.needsYou.isNew).isEmpty)
  }

  func testALaterPageGetsNoDots() async {
    let backend = FakeNeedsYouBackend(newCount: 1)
    let model = makeModel(backend: backend, tray: FakeTray(), defaults: seenBefore())
    await backend.arrived("n1", at: "2026-11-24T10:00:00Z")
    await backend.arrived("n2", at: "2026-11-24T09:30:00Z")
    await model.refreshNeedsYou()
    await model.loadMoreNeedsYou()
    XCTAssertEqual(model.needsYou.items.map(\.id), ["n1", "n2"])
    XCTAssertEqual(model.needsYou.items.filter(model.needsYou.isNew).map(\.id), ["n1"])
  }

  func testAnArrivalDuringTheVisitKeepsTheEarlierDots() async {
    let backend = FakeNeedsYouBackend(newCount: 1)
    let model = makeModel(backend: backend, tray: FakeTray(), defaults: seenBefore())
    await backend.arrived("n1", at: "2026-11-24T10:00:00Z")
    await backend.set(count: 1, asOf: Int64(RelativeStamp.parse("2026-11-24T10:05:00Z")!.timeIntervalSince1970 * 1000))
    await model.refreshNeedsYou()
    await backend.arrive("n3")
    await backend.arrived("n3", at: "2026-11-24T10:10:00Z")
    await model.refreshNeedsYou()
    XCTAssertEqual(model.needsYou.marked, ["n1", "n3"])
  }
}
