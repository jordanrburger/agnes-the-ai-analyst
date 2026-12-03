import AgnesCore
import XCTest

@testable import AgnesPhone

actor FakeHomeBackend: HomeBackend {
  var brief: Result<JSONValue, APIError> = .success(.object(["data": .array([]), "findings": .array([])]))
  var pins: Result<JSONValue, APIError> = .success(.object(["pins": .array([])]))
  var feed: JSONValue = .object(["state": .string("ready"), "items": .array([])])
  private(set) var deliveries: [[String]] = []
  private(set) var pinReads = 0
  private var holdsFeed = false
  private var heldFeed: CheckedContinuation<Void, Never>?

  func setBrief(_ value: Result<JSONValue, APIError>) { brief = value }
  func setPins(_ value: Result<JSONValue, APIError>) { pins = value }
  func holdFeed() { holdsFeed = true }
  var isHoldingFeed: Bool { heldFeed != nil }

  func releaseFeed() {
    heldFeed?.resume()
    heldFeed = nil
  }

  func monitoringBrief() async throws -> JSONValue { try brief.get() }

  func recordDeliveries(_ findings: [FindingLine]) async throws {
    deliveries.append(findings.map(\.deliveryKey))
  }

  func homePins() async throws -> JSONValue {
    pinReads += 1
    return try pins.get()
  }

  func dayFeed(_ kind: DayKind, timeZone: String) async throws -> JSONValue {
    if holdsFeed, kind == .meetings {
      holdsFeed = false
      await withCheckedContinuation { heldFeed = $0 }
    }
    return feed
  }

  func dayBrief(_ kind: DayKind, id: String, timeZone: String) async throws -> JSONValue { .object([:]) }
}

@MainActor
final class HomeTests: XCTestCase {
  private let session = AuthSession(
    origin: "https://agnes.example.com", token: "secret", tokenID: "tok-1", email: "a@example.com", expiresAt: nil)

  private func temporaryCache() -> HomeCache {
    HomeCache(root: FileManager.default.temporaryDirectory.appendingPathComponent("home-\(UUID().uuidString)"))
  }

  private func makeApp(backend: FakeNeedsYouBackend, cache: HomeCache) -> AppModel {
    let push = PushRegistrar(
      system: FakePushSystem(status: .authorized), makeBackend: { _ in FakePushBackend() },
      store: FakePushStore(), environment: "sandbox",
      defaults: UserDefaults(suiteName: "HomeTests-\(UUID().uuidString)")!)
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: FakeTray()), accounts: FakeAccountStore(),
      teardown: { _, _ in TeardownResult(confirmed: true) }, needsYouBackend: { _ in backend },
      pendingUnregisters: FakePendingStore(),
      defaults: UserDefaults(suiteName: "HomeTests-\(UUID().uuidString)")!, homeCache: cache)
    model.adopt(session)
    model.sceneActive = true
    return model
  }

  private func makeHome(
    _ backend: FakeHomeBackend, cache: HomeCache, account: Account, current: @escaping @MainActor () -> Bool = { true }
  ) -> HomeModel {
    HomeModel(
      account: account, backend: backend, cache: cache, isCurrent: current, onUnauthorized: {}, timeZone: "UTC")
  }

  private static func brief(findings: [(String, Int)]) -> JSONValue {
    .object([
      "data": .array([
        .object([
          "name": .string("Revenue set"),
          "indicators": .array([.object(["id": .string("i1"), "name": .string("Revenue")])]),
          "evaluation": .object([
            "result": .object([
              "observations": .array([
                .object([
                  "indicator_id": .string("i1"), "name": .string("Revenue"), "status": .string("ready"),
                  "value": .number(120), "previous": .number(100),
                ])
              ])
            ])
          ]),
        ])
      ]),
      "findings": .array(
        findings.map { id, revision in
          .object([
            "id": .string(id), "status": .string("open"), "new": .bool(true),
            "attention_revision": .number(Double(revision)), "headline": .string("Headline \(id)"),
          ])
        }),
    ])
  }

  func testHomeShowingThreeCardsDoesNotMarkTheInboxSeen() async {
    let backend = FakeNeedsYouBackend(newCount: 4)
    let app = makeApp(backend: backend, cache: temporaryCache())
    app.setNeedsYouListShowing(false)
    XCTAssertEqual(app.tab, .home)
    XCTAssertFalse(app.needsYouOpen)

    await app.refreshNeedsYou()

    let calls = await backend.calls
    XCTAssertEqual(calls, ["list", "count"])
    XCTAssertEqual(app.counts[session.origin], 4)
  }

  func testReplacingOrSigningOutAnAccountPurgesItsHomeCache() async {
    let cache = temporaryCache()
    let app = makeApp(backend: FakeNeedsYouBackend(newCount: 0), cache: cache)
    let first = app.selectedAccount!
    cache.save(HomeSnapshot(numbers: WatchedNumbers(numbers: [], findings: [], origin: .pins)), for: first)
    XCTAssertNotNil(cache.load(first))

    app.adopt(
      AuthSession(
        origin: session.origin, token: "secret-2", tokenID: "tok-2", email: "a@example.com", expiresAt: nil))
    XCTAssertNil(cache.load(first))

    let second = app.selectedAccount!
    cache.save(HomeSnapshot(), for: second)
    await app.signOut()
    XCTAssertNil(cache.load(second))
  }

  func testALateAnswerAfterAnAccountSwitchIsDiscardedAndNotCached() async {
    let backend = FakeHomeBackend()
    await backend.holdFeed()
    let cache = temporaryCache()
    let account = Account.signedIn(session)
    var current = true
    let home = makeHome(backend, cache: cache, account: account, current: { current })

    let load = Task { await home.loadDay(.meetings) }
    while await !backend.isHoldingFeed { await Task.yield() }
    current = false
    await backend.releaseFeed()
    await load.value

    XCTAssertNil(home.meetings.value)
    XCTAssertNil(cache.load(account))
  }

  func testMonitoringOffOrEmptyFallsBackToPins() async {
    let pins = JSONValue.object([
      "pins": .array([
        .object([
          "id": .string("p1"), "available": .bool(true), "position": .number(0), "artifact_title": .string("Sales"),
          "query_name": .string("orders"),
          "last_value": .object([
            "columns": .array([.string("value"), .string("previous")]),
            "rows": .array([.array([.number(42), .number(40)])]),
            "refreshed_at": .string("2026-12-03T08:00:00Z"),
          ]),
        ])
      ])
    ])
    let backend = FakeHomeBackend()
    await backend.setBrief(.failure(.server(status: 404, code: "monitored_indicators_disabled", message: nil)))
    await backend.setPins(.success(pins))
    let home = makeHome(backend, cache: temporaryCache(), account: Account.signedIn(session))

    await home.loadNumbers()
    XCTAssertEqual(home.numbers.value?.origin, .pins)
    XCTAssertEqual(home.numbers.value?.numbers.first?.value, 42)
    XCTAssertEqual(home.numbers.value?.numbers.first?.source, "Sales")

    await backend.setBrief(.success(.object(["data": .array([]), "findings": .array([])])))
    await home.loadNumbers()
    XCTAssertEqual(home.numbers.value?.origin, .pins)
    let reads = await backend.pinReads
    XCTAssertEqual(reads, 2)
  }

  func testNoPercentageIsComputedFromAMissingOrZeroPrevious() {
    XCTAssertNil(NumberChange.of(value: 10, previous: nil, unit: nil))
    XCTAssertNil(NumberChange.of(value: nil, previous: 5, unit: nil))
    XCTAssertEqual(NumberChange.of(value: 10, previous: 0, unit: nil), .difference(10))
    XCTAssertNil(NumberChange.of(value: 0, previous: 0, unit: nil))
    XCTAssertEqual(NumberChange.of(value: 12, previous: 10, unit: "%"), .points(2))
    XCTAssertEqual(NumberChange.of(value: 120, previous: 100, unit: nil), .percent(20))
  }

  func testOnlyFindingsShownOnScreenAreRecordedOnce() async {
    let backend = FakeHomeBackend()
    await backend.setBrief(.success(Self.brief(findings: [("f1", 3), ("f2", 1)])))
    let home = makeHome(backend, cache: temporaryCache(), account: Account.signedIn(session))

    await home.loadNumbers()
    var recorded = await backend.deliveries
    XCTAssertEqual(recorded, [])
    XCTAssertEqual(home.numbers.value?.findings.count, 2)

    let shown = home.numbers.value!.findings[0]
    await home.shown(shown)
    await home.shown(shown)
    await home.shown(FindingLine(id: "f9", attentionRevision: 1, headline: "Not loaded", severity: nil))
    recorded = await backend.deliveries
    XCTAssertEqual(recorded, [["f1:3"]])
  }
}
