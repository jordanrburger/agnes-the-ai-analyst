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
  var feedError: APIError?

  func failFeed(_ error: APIError) { feedError = error }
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

  var metrics: [String: JSONValue] = [:]
  private(set) var metricReads: [String] = []

  func setMetric(_ id: String, _ value: JSONValue) { metrics[id] = value }
  func setFeed(_ value: JSONValue) { feed = value }

  func metricValue(_ metricID: String) async throws -> JSONValue {
    metricReads.append(metricID)
    guard let value = metrics[metricID] else { throw APIError.server(status: 404, code: "metric_gone", message: nil) }
    return value
  }

  func dayFeed(_ kind: DayKind, timeZone: String) async throws -> JSONValue {
    if holdsFeed, kind == .meetings {
      holdsFeed = false
      await withCheckedContinuation { heldFeed = $0 }
    }
    if let feedError { throw feedError }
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

  private static func pin(_ id: String, kind: String, query: String, position: Int, value: JSONValue? = nil) -> JSONValue {
    var pin: [String: JSONValue] = [
      "id": .string(id), "kind": .string(kind), "available": .bool(true), "position": .number(Double(position)),
      "query_name": .string(query), "artifact_id": .string(""),
    ]
    if let value { pin["last_value"] = value }
    return .object(pin)
  }

  func testAMetricPinGetsItsValueFromTheMetricRouteAndAFailedOneStaysUnavailable() async {
    let backend = FakeHomeBackend()
    await backend.setBrief(.failure(.server(status: 404, code: "monitored_indicators_disabled", message: nil)))
    await backend.setPins(
      .success(
        .object([
          "pins": .array([
            Self.pin("p1", kind: "metric", query: "sales.revenue", position: 0),
            Self.pin("p2", kind: "metric", query: "sales.gone", position: 1),
          ])
        ])))
    await backend.setMetric(
      "sales.revenue", .object(["columns": .array([.string("value")]), "rows": .array([.array([.number(7)])])]))
    let home = makeHome(backend, cache: temporaryCache(), account: Account.signedIn(session))

    await home.loadNumbers()

    XCTAssertEqual(home.numbers.value?.numbers.map(\.value), [7, nil])
    XCTAssertEqual(home.numbers.value?.numbers.map(\.status), [.ready, .unavailable])
    let reads = await backend.metricReads
    XCTAssertEqual(Set(reads), ["sales.revenue", "sales.gone"])
  }

  func testAPinWithoutAValueColumnShowsTheFirstNumericColumnInServerOrder() {
    let result = JSONValue.object([
      "columns": .array([.object(["name": .string("revenue")]), .object(["name": .string("orders")])]),
      "rows": .array([.object(["orders": .number(42), "revenue": .number(12000)])]),
    ])
    let numbers = WatchedNumbers.fromPins(
      .object(["pins": .array([Self.pin("p1", kind: "artifact", query: "q", position: 0, value: result)])]))
    XCTAssertEqual(numbers.first?.value, 12000)
  }

  func testAFollowedIndicatorWithoutAnObservationShowsNoValueYetAndKeepsPinsAway() async {
    let backend = FakeHomeBackend()
    await backend.setBrief(
      .success(
        .object([
          "data": .array([
            .object(["name": .string("New set"), "indicators": .array([.object(["id": .string("i1"), "name": .string("Churn")])])])
          ]),
          "findings": .array([]),
        ])))
    let home = makeHome(backend, cache: temporaryCache(), account: Account.signedIn(session))

    await home.loadNumbers()

    XCTAssertEqual(home.numbers.value?.origin, .monitoring)
    XCTAssertEqual(home.numbers.value?.numbers.map(\.status), [.pending])
    let reads = await backend.pinReads
    XCTAssertEqual(reads, 0)
  }

  func testAnUpstreamErrorKeepsTheLastGoodTodayListAndItsCache() async {
    let backend = FakeHomeBackend()
    let cache = temporaryCache()
    let account = Account.signedIn(session)
    await backend.setFeed(
      .object(["state": .string("ready"), "items": .array([.object(["id": .string("m1"), "title": .string("Standup")])])]))
    let home = makeHome(backend, cache: cache, account: account)
    await home.loadDay(.meetings)
    XCTAssertEqual(home.meetings.value?.items.map(\.id), ["m1"])

    await backend.setFeed(.object(["state": .string("error"), "message": .string("down")]))
    await home.loadDay(.meetings)

    XCTAssertEqual(home.meetings.value?.items.map(\.id), ["m1"])
    XCTAssertEqual(home.meetings.load, .failed("down"))
    XCTAssertTrue(home.meetings.isStale)
    XCTAssertEqual(cache.load(account)?.meetings?.items.map(\.id), ["m1"])
  }

  func testNoPercentageIsComputedFromAMissingOrZeroPrevious() {
    XCTAssertNil(NumberChange.of(value: 10, previous: nil, unit: nil))
    XCTAssertNil(NumberChange.of(value: nil, previous: 5, unit: nil))
    XCTAssertEqual(NumberChange.of(value: 10, previous: 0, unit: nil), .difference(10))
    XCTAssertNil(NumberChange.of(value: 0, previous: 0, unit: nil))
    XCTAssertEqual(NumberChange.of(value: 12, previous: 10, unit: "%"), .points(2))
    XCTAssertEqual(NumberChange.of(value: 120, previous: 100, unit: nil), .percent(20))
  }

  func testFindingsAreRecordedOnlyInsideTheViewportOfAnUnobscuredHomeAndAgainForANewRevision() async {
    let backend = FakeHomeBackend()
    await backend.setBrief(.success(Self.brief(findings: [("f1", 3), ("f2", 1)])))
    let home = makeHome(backend, cache: temporaryCache(), account: Account.signedIn(session))
    let viewport = CGRect(x: 0, y: 100, width: 390, height: 600)

    await home.loadNumbers()
    let first = home.numbers.value!.findings[0]
    let second = home.numbers.value!.findings[1]
    home.setViewport(viewport)
    home.findingFrame(first, CGRect(x: 0, y: 300, width: 390, height: 44))
    home.findingFrame(second, CGRect(x: 0, y: 900, width: 390, height: 44))
    await home.pendingDelivery?.value
    var recorded = await backend.deliveries
    XCTAssertEqual(recorded, [])

    home.setUnobscured(true)
    await home.pendingDelivery?.value
    home.findingFrame(first, CGRect(x: 0, y: 310, width: 390, height: 44))
    await home.pendingDelivery?.value
    recorded = await backend.deliveries
    XCTAssertEqual(recorded, [["f1:3"]])

    await backend.setBrief(.success(Self.brief(findings: [("f1", 4), ("f2", 1)])))
    await home.loadNumbers()
    await home.pendingDelivery?.value
    recorded = await backend.deliveries
    XCTAssertEqual(recorded, [["f1:3"], ["f1:4"]])

    home.findingFrame(second, CGRect(x: 0, y: 680, width: 390, height: 44))
    await home.pendingDelivery?.value
    recorded = await backend.deliveries
    XCTAssertEqual(recorded, [["f1:3"], ["f1:4"]])

    home.setUnobscured(false)
    home.findingFrame(second, CGRect(x: 0, y: 400, width: 390, height: 44))
    await home.pendingDelivery?.value
    recorded = await backend.deliveries
    XCTAssertEqual(recorded, [["f1:3"], ["f1:4"]])
  }

  func testANewHomeModelIsSeededWithTheViewportSeenBeforeIt() async {
    let app = makeApp(backend: FakeNeedsYouBackend(newCount: 0), cache: temporaryCache())
    let backend = FakeHomeBackend()
    await backend.setBrief(.success(Self.brief(findings: [("f1", 2)])))
    let home = HomeModel.make(for: app, backend: backend, viewport: CGRect(x: 0, y: 100, width: 390, height: 600))!

    await home.loadNumbers()
    home.setUnobscured(true)
    home.findingFrame(home.numbers.value!.findings[0], CGRect(x: 0, y: 300, width: 390, height: 44))
    await home.pendingDelivery?.value
    let recorded = await backend.deliveries
    XCTAssertEqual(recorded, [["f1:2"]])
  }

  private func twoAccounts(cache: HomeCache) -> (AppModel, Account, Account) {
    let app = makeApp(backend: FakeNeedsYouBackend(newCount: 0), cache: cache)
    let a = app.selectedAccount!
    app.adopt(
      AuthSession(
        origin: "https://other.example.com", token: "other", tokenID: "tok-b", email: "b@example.com",
        expiresAt: nil))
    let b = app.selectedAccount!
    return (app, a, b)
  }

  func testALate401ForAnAccountNoLongerSelectedStillExpiresItAndPurgesItsCache() async {
    let cache = temporaryCache()
    let (app, a, b) = twoAccounts(cache: cache)
    app.select(a.origin)
    let backend = FakeHomeBackend()
    await backend.holdFeed()
    await backend.failFeed(.unauthorized)
    let home = HomeModel.make(for: app, backend: backend)!
    cache.save(HomeSnapshot(), for: a)

    let load = Task { await home.loadDay(.meetings) }
    while await !backend.isHoldingFeed { await Task.yield() }
    app.select(b.origin)
    await backend.releaseFeed()
    await load.value

    XCTAssertFalse(app.accounts.contains(a))
    XCTAssertEqual(app.selectedAccount, b)
    XCTAssertNil(cache.load(a))
  }

  func testAnObsoleteHomeNeverAppliesOrCachesAfterSwitchingAwayAndBack() async {
    let cache = temporaryCache()
    let (app, a, b) = twoAccounts(cache: cache)
    app.select(a.origin)
    let backend = FakeHomeBackend()
    await backend.holdFeed()
    let home = HomeModel.make(for: app, backend: backend)!

    let load = Task { await home.loadDay(.meetings) }
    while await !backend.isHoldingFeed { await Task.yield() }
    app.select(b.origin)
    app.select(a.origin)
    await backend.releaseFeed()
    await load.value

    XCTAssertEqual(app.selectedAccount, a)
    XCTAssertFalse(home.belongs(to: app))
    XCTAssertNil(home.meetings.value)
    XCTAssertNil(cache.load(a))
  }

  func testAnUncertainTopicCreationIsNeverRetriedAndKeepsTheText() async {
    let backend = FakeAskBackend()
    let model = AgnesComposerModel(attached: nil)
    let typed = "How did sales do?"
    model.text = typed

    let outcome = await model.start(backend: backend, stillCurrent: { true })

    guard case .notice = outcome else { return XCTFail("expected a notice") }
    XCTAssertTrue(model.uncertain)
    XCTAssertFalse(model.canSend)
    XCTAssertEqual(model.text, typed)

    let again = await model.start(backend: backend, stillCurrent: { true })
    guard case .notice = again else { return XCTFail("expected a notice") }
    var creates = await backend.creates
    XCTAssertEqual(creates, 1)

    model.text = typed + " Thanks."
    XCTAssertFalse(model.uncertain)
    _ = await model.start(backend: backend, stillCurrent: { true })
    creates = await backend.creates
    XCTAssertEqual(creates, 2)
  }

  func testTextArrivingWhileAskIsSendingIsRejectedSoNothingIsLostAfterTheSnapshot() async {
    let backend = HeldAskBackend()
    let model = AgnesComposerModel(attached: nil)
    let typed = "Show December sales"
    model.text = typed

    let sending = Task { await model.start(backend: backend, stillCurrent: { true }) }
    while await !backend.isHolding { await Task.yield() }
    XCTAssertTrue(model.sending)
    for word in ["Break", "them", "down", "by", "region"] {
      model.text = model.text + " " + word
      XCTAssertEqual(model.text, typed)
    }
    XCTAssertTrue(model.sending)

    await backend.release()
    let outcome = await sending.value
    XCTAssertEqual(outcome, .opened(AgentRoute(slug: "agnes", name: "Agnes", threadID: "s-new")))
    XCTAssertEqual(model.message, typed)
  }

  func testASavedArtifactGivesItsCanonicalReaderLink() {
    XCTAssertEqual(
      AgnesContext.savedLink(readerURL: "https://reader.example.com/p/Ab12Cd34", shareID: "Ab12Cd34")?.absoluteString,
      "https://reader.example.com/p/Ab12Cd34")
    XCTAssertNil(AgnesContext.savedLink(readerURL: "https://reader.example.com/p/other", shareID: "Ab12Cd34"))
  }

  func testAnObservationNamesItsOwnSourceNotItsSet() {
    let numbers = WatchedNumbers.fromBrief(
      .object([
        "data": .array([
          .object([
            "name": .string("My set"),
            "indicators": .array([.object(["id": .string("i1")])]),
            "evaluation": .object([
              "result": .object([
                "observations": .array([
                  .object([
                    "indicator_id": .string("i1"), "name": .string("Orders"), "status": .string("ready"),
                    "value": .number(5),
                    "source": .object(["kind": .string("metric"), "metric_id": .string("sales.orders")]),
                  ])
                ])
              ])
            ]),
          ])
        ])
      ]))
    XCTAssertEqual(numbers.numbers.first?.source, "sales.orders")
  }

  func testEachTodayFeedKeepsItsOwnStaleness() async {
    let cache = temporaryCache()
    let account = Account.signedIn(session)
    let feed = DayFeed(state: .ready, items: [], message: nil, moreURL: nil)
    cache.save(HomeSnapshot(meetings: feed, meetingsAt: Date(), tasks: feed, tasksAt: Date()), for: account)
    let backend = FakeHomeBackend()
    let home = makeHome(backend, cache: cache, account: account)
    XCTAssertTrue(home.meetings.isStale)
    XCTAssertTrue(home.tasks.isStale)

    await home.loadDay(.tasks)
    XCTAssertTrue(home.meetings.isStale)
    XCTAssertFalse(home.tasks.isStale)
  }
}

actor HeldAskBackend: AskBackend {
  private(set) var creates = 0
  private var held: CheckedContinuation<Void, Never>?

  var isHolding: Bool { held != nil }

  func release() {
    held?.resume()
    held = nil
  }

  func agents() async throws -> [AgentSummary] {
    [AgentSummary(id: "a1", slug: "agnes", name: "Agnes", role: nil, initials: "A", isDefault: true, mine: false)]
  }

  func createTopic(agentSlug: String, title: String) async throws -> AgentThreadRow {
    creates += 1
    await withCheckedContinuation { held = $0 }
    return AgentThreadRow.decode(.object(["session_id": .string("s-new"), "title": .string(title)]))!
  }
}

actor FakeAskBackend: AskBackend {
  private(set) var creates = 0

  func agents() async throws -> [AgentSummary] {
    [AgentSummary(id: "a1", slug: "agnes", name: "Agnes", role: nil, initials: "A", isDefault: true, mine: false)]
  }

  func createTopic(agentSlug: String, title: String) async throws -> AgentThreadRow {
    creates += 1
    throw APIError.transport("timed out")
  }
}
