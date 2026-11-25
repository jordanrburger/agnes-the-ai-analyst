import AgnesCore
import XCTest

@testable import AgnesPhone

@MainActor
final class OfflineAutomaticTests: XCTestCase {
  private let origin = "https://agnes.example.com"
  private let other = "https://other.example.com"
  private var root: URL!
  private var defaults: UserDefaults!
  private var suite = ""
  private var clock = OfflineArtifactTests.TestDate()
  private var backend = FakeOfflineBackend()
  private var fetcher = FakeFetcher()
  private var stores: [OfflineStore] = []
  private let lowPower = OfflineArtifactTests.Flag()
  private let wifi = OfflineNetwork()
  private let cellular = OfflineNetwork(expensive: true)
  private let lowData = OfflineNetwork(constrained: true)

  override func setUp() async throws {
    root = FileManager.default.temporaryDirectory.appendingPathComponent("offline-\(UUID().uuidString)")
    suite = "OfflineAutomaticTests-\(UUID().uuidString)"
    defaults = UserDefaults(suiteName: suite)
    clock = OfflineArtifactTests.TestDate()
    backend = FakeOfflineBackend()
    fetcher = FakeFetcher()
    serve(nil, version: 3)
  }

  override func tearDown() async throws {
    for store in stores { store.flush() }
    stores = []
    try? FileManager.default.removeItem(at: root)
    defaults.removePersistentDomain(forName: suite)
  }

  private final class Latch: @unchecked Sendable {
    private let lock = NSLock()
    private var waiting: [CheckedContinuation<Void, Never>] = []
    private var opened = false
    private var arrived = 0
    var arrivals: Int { lock.withLock { arrived } }
    func wait() async {
      await withCheckedContinuation { continuation in
        let resume = lock.withLock { () -> Bool in
          arrived += 1
          if !opened { waiting.append(continuation) }
          return opened
        }
        if resume { continuation.resume() }
      }
    }
    func open() {
      let all = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
        opened = true
        defer { waiting = [] }
        return waiting
      }
      for continuation in all { continuation.resume() }
    }
  }

  private func serve(_ page: String?, version: Int, body: String = "") {
    let path = page.map { "/p/share1/pages/\($0)/v/\(version)/embed" } ?? "/p/share1/v/\(version)/embed"
    fetcher.answer(path, Data("<p>\(page ?? "home") \(version)</p>\(body)".utf8), type: "text/html")
  }

  private func pass(_ seconds: TimeInterval) { clock.advance(seconds) }

  private let day: TimeInterval = 24 * 60 * 60
  private let size = Data("<p>home 3</p>aaaa".utf8).count

  private func account(_ origin: String? = nil, email: String = "a@example.com", tokenID: String = "tok-1") -> Account {
    Account(
      session: AuthSession(
        origin: origin ?? self.origin, token: "pat-secret", tokenID: tokenID, email: email, expiresAt: nil),
      credential: UUID().uuidString)
  }

  private func makeLibrary(
    hasPasscode: Bool = true, freeBytes: Int64 = 1 << 40, replay: OfflineReplay? = nil, limits: OfflineShelfLimits = OfflineShelfLimits(),
    sleep: (@Sendable (TimeInterval) async -> Void)? = nil
  ) -> OfflineLibrary {
    for store in stores { store.flush() }
    let store = OfflineStore(root: root)
    stores.append(store)
    let clock = clock
    let backend = backend
    let fetcher = fetcher
    let lowPower = lowPower
    return OfflineLibrary(
      store: store, device: OfflineDevice(now: { clock.now }, hasPasscode: { hasPasscode }, freeBytes: { freeBytes }),
      backend: { _ in backend }, fetcher: { fetcher }, replay: replay ?? { _ in .complete },
      lowPower: { lowPower.value }, limits: limits, defaults: defaults,
      sleep: sleep ?? { try? await Task.sleep(for: .seconds($0)) })
  }

  private func begun(_ library: OfflineLibrary? = nil, _ account: Account? = nil) async -> OfflineLibrary {
    let library = library ?? makeLibrary()
    let account = account ?? self.account()
    library.begin(account)
    await library.ready(account.origin)
    await library.heard(true, library.ask(account.origin))
    return library
  }

  private func read(
    _ library: OfflineLibrary, _ id: String = "art_1", page: String? = nil, version: Int = 3, origin: String? = nil
  ) async {
    library.saveRead(OfflineRead(artifactID: id, pageID: page, version: version), origin: origin ?? self.origin)
    await library.waitForCaptures()
  }

  private func save(_ library: OfflineLibrary, _ id: String = "art_1") async {
    library.save(id, origin: origin)
    await library.waitForCaptures()
  }

  private func manifest(_ library: OfflineLibrary, _ id: String = "art_1", origin: String? = nil) -> OfflineManifest? {
    library.copy(id, origin: origin ?? self.origin)?.manifest
  }

  private func until(_ condition: () -> Bool) async throws {
    let end = ContinuousClock.now.advanced(by: .seconds(30))
    while !condition() {
      guard ContinuousClock.now < end else {
        XCTFail("timed out")
        throw CancellationError()
      }
      try await Task.sleep(for: .milliseconds(5))
    }
  }

  private func relaunched() async -> OfflineLibrary { await begun(makeLibrary()) }

  func testAPageThatStaysOpenForFiveSecondsIsSavedAndLeavingBeforeSavesNothing() async throws {
    backend.setPages([("pg_1", 1), ("pg_2", 1)])
    serve("pg_1", version: 1)
    serve("pg_2", version: 1)
    for leaves in [true, false] {
      let timer = Latch()
      defer { timer.open() }
      let library = await begun(
        makeLibrary(sleep: { seconds in
          if seconds == 5 { await timer.wait() } else { try? await Task.sleep(for: .seconds(seconds)) }
        }))
      let origin = origin
      let reading = Task {
        await library.stayed(OfflineRead(artifactID: "art_1", pageID: "pg_1", version: 1), origin: origin)
      }
      try await until { timer.arrivals == 1 }
      XCTAssertEqual(backend.reads, 0)
      if leaves { reading.cancel() }
      timer.open()
      await reading.value
      await library.waitForCaptures()
      XCTAssertNil(library.activity("art_1", origin: origin))
      if leaves {
        XCTAssertEqual(backend.reads, 0)
        XCTAssertNil(library.copy("art_1", origin: origin))
      } else {
        let copy = try XCTUnwrap(library.copy("art_1", origin: origin))
        XCTAssertEqual(copy.manifest.kind, .automatic)
        XCTAssertEqual(copy.manifest.documents.map(\.pageID), [nil, "pg_1", "pg_2"])
        XCTAssertTrue(copy.manifest.isWhole)
        XCTAssertFalse(copy.manifest.isPartial)
        XCTAssertNotNil(library.content("art_1", pageID: "pg_1", origin: origin))
      }
    }
  }

  func testNothingIsSavedUnlessEveryConditionHolds() async {
    let blocks: [(OfflineLibrary) -> Void] = [
      { [origin] in $0.setSavesAutomatically(false, origin: origin) }, { [lowData] in $0.apply(lowData) },
      { $0.apply(OfflineNetwork(reachable: false)) }, { [lowPower] _ in lowPower.value = true },
      { $0.enterBackground() },
    ]
    for block in blocks {
      let library = await begun()
      block(library)
      await read(library)
      XCTAssertEqual(backend.reads, 0)
      library.setSavesAutomatically(true, origin: origin)
      lowPower.value = false
      library.end(origin: origin)
    }
    let unprotected = await begun(makeLibrary(hasPasscode: false))
    await read(unprotected)
    let unoffered = makeLibrary()
    unoffered.begin(account())
    await unoffered.ready(origin)
    await read(unoffered)
    XCTAssertEqual(backend.reads, 0)
  }

  func testARefusedOrFailedAutomaticSaveIsSilentAndBacksOff() async {
    let library = await begun()
    for (key, value) in [("password_active", JSONValueBox.yes), ("data_mode", .live)] {
      backend = FakeOfflineBackend()
      let refusing = await begun()
      backend.set(key, value.json)
      await read(refusing)
      XCTAssertNil(refusing.copy("art_1", origin: origin))
      XCTAssertNil(refusing.activity("art_1", origin: origin))
      let reads = backend.reads
      XCTAssertGreaterThan(reads, 0)
      await read(refusing)
      XCTAssertEqual(backend.reads, reads)
    }
    fetcher.fail("/p/share1/v/3/embed", URLError(.networkConnectionLost))
    await read(library)
    XCTAssertNil(library.activity("art_1", origin: origin))
    var requests = fetcher.requests.count
    await read(library)
    XCTAssertEqual(fetcher.requests.count, requests)
    fetcher.fail("/p/share1/v/3/embed", nil)
    await read(library, "art_2")
    XCTAssertNotNil(library.copy("art_2", origin: origin))
    XCTAssertNil(library.copy("art_1", origin: origin))
    pass(OfflineLibrary.firstBackoff + 1)
    library.enterForeground()
    await library.waitForCaptures()
    XCTAssertNotNil(library.copy("art_1", origin: origin))
    fetcher.fail("/p/share1/v/3/embed", URLError(.networkConnectionLost))
    for id in ["art_3", "art_4", "art_5"] { await read(library, id) }
    fetcher.fail("/p/share1/v/3/embed", nil)
    requests = fetcher.requests.count
    await read(library, "art_6")
    XCTAssertEqual(fetcher.requests.count, requests)
    pass(OfflineLibrary.defaultBackoff + 1)
    library.enterForeground()
    await library.waitForCaptures()
    XCTAssertEqual(library.recent(origin).count, 6)
  }

  private enum JSONValueBox {
    case yes
    case live
    var json: JSONValue { self == .yes ? .bool(true) : .string("viewer") }
  }

  func testTheCopyGrowsByReadPagesAndANewerVersionReplacesOneOnlyWhenComplete() async throws {
    backend.setPages([("pg_1", 1)])
    serve("pg_1", version: 1)
    let library = await begun()
    library.apply(cellular)
    await read(library)
    XCTAssertEqual(manifest(library)?.documents.map(\.pageID), [nil])
    let open = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let before = fetcher.requests.count
    await read(library, page: "pg_1", version: 1)
    XCTAssertEqual(manifest(library)?.documents.map(\.pageID), [nil, "pg_1"])
    XCTAssertEqual(fetcher.requests.dropFirst(before).map(\.path), ["/p/share1/pages/pg_1/v/1/embed"])
    XCTAssertNotNil(open.data(open.document.html))
    library.apply(wifi)
    await read(library)
    XCTAssertEqual(manifest(library)?.allGaps, [:])

    backend.set("head_version", .number(4))
    serve(nil, version: 4, body: "<script src='/_static/gone.js'></script>")
    await read(library, version: 4)
    XCTAssertEqual(manifest(library)?.documents.map(\.version), [3, 1])
    XCTAssertEqual(library.copy("art_1", origin: origin)?.outdated, true)
    XCTAssertNil(library.activity("art_1", origin: origin))
    serve(nil, version: 4)
    clock.advance(3601)
    await read(library, version: 4)
    XCTAssertEqual(manifest(library)?.documents.map(\.version), [4, 1])
    let reads = backend.reads
    await read(library, version: 3)
    await read(library, version: 4)
    XCTAssertEqual(backend.reads, reads)
    let again = await relaunched()
    XCTAssertEqual(manifest(again), manifest(library))
  }

  func testKeepPromotesTheReadableCopyWithEveryPageAndAutomaticSavingNeverTouchesItAgain() async throws {
    backend.setPages([("pg_1", 1), ("pg_2", 1)])
    serve("pg_1", version: 1)
    serve("pg_2", version: 1)
    let library = await begun()
    await read(library, page: "pg_1", version: 1)
    let open = try XCTUnwrap(library.content("art_1", pageID: "pg_1", origin: origin))
    let latch = Latch()
    defer { latch.open() }
    let reads = backend.reads
    backend.onRead { if $0 == reads + 2 { await latch.wait() } }
    let before = fetcher.requests.count
    library.save("art_1", origin: origin)
    try await until { latch.arrivals == 1 }
    XCTAssertEqual(manifest(library)?.kind, .automatic)
    XCTAssertNotNil(library.content("art_1", pageID: "pg_1", origin: origin))
    library.removeRecent(origin)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    latch.open()
    await library.waitForCaptures()
    let kept = try XCTUnwrap(manifest(library))
    XCTAssertEqual(kept.kind, .manual)
    XCTAssertEqual(kept.documents.map(\.pageID), [nil, "pg_1", "pg_2"])
    XCTAssertFalse(fetcher.requests.dropFirst(before).contains { $0.path.contains("pg_1") })
    XCTAssertNotNil(open.data(open.document.html))

    backend.set("head_version", .number(4))
    serve(nil, version: 4)
    let settled = backend.reads
    await read(library, version: 4)
    XCTAssertEqual(backend.reads, settled)
    let scope = OfflineStore(root: root).scope(for: account().session)
    let intruder = OfflineManifest(
      copyID: OfflineStore.newCopyID(), kind: .automatic, facts: kept.facts, readerOrigin: kept.readerOrigin,
      savedAt: kept.savedAt, checkedAt: kept.checkedAt, documents: kept.documents, gaps: [:])
    XCTAssertThrowsError(
      try scope.commit(intruder, capture: "c", replacing: nil, policy: scope.policy("art_1"), fence: OfflineFence()))
    library.removeRecent(origin)
    let again = await relaunched()
    XCTAssertEqual(manifest(again)?.kind, .manual)
  }

  func testAManualSaveGoesFirstAndThePausedAutomaticOneFollows() async throws {
    let library = await begun()
    for manual in ["art_2", "art_1"] {
      let latch = Latch()
      defer { latch.open() }
      let reads = backend.reads
      backend.onRead { if $0 == reads + 1 { await latch.wait() } }
      library.saveRead(OfflineRead(artifactID: "art_1", pageID: nil, version: 3), origin: origin)
      try await until { latch.arrivals == 1 }
      library.save(manual, origin: origin)
      latch.open()
      await library.waitForCaptures()
      backend.onRead(nil)
      XCTAssertEqual(manifest(library, manual)?.kind, .manual)
      XCTAssertEqual(manifest(library, "art_1")?.kind, manual == "art_1" ? .manual : .automatic)
      let first = try XCTUnwrap(backend.ids.dropFirst(reads + 1).first)
      XCTAssertEqual(first, manual)
      library.remove("art_1", origin: origin)
    }
  }

  func testARunningAutomaticSaveStopsWhenAConditionEnds() async throws {
    let stops: [(String, (OfflineLibrary) async -> Void)] = [
      ("low data", { [lowData] in $0.apply(lowData) }), ("cellular", { [cellular] in $0.apply(cellular) }),
      ("low power", { [lowPower] library in
        lowPower.value = true
        library.powerChanged()
      }),
      ("background", { $0.enterBackground() }),
      ("setting", { [origin] in $0.setSavesAutomatically(false, origin: origin) }),
      ("remove recent", { [origin] in $0.removeRecent(origin) }), ("remove all", { [origin] in $0.removeAll(origin) }),
      ("sign-out", { [origin] in $0.end(origin: origin) }),
      ("switch", { [origin] library in await library.heard(false, library.ask(origin)) }),
    ]
    for (name, stop) in stops {
      for moment in [1, 2] {
        let library = await begun()
        let latch = Latch()
        defer { latch.open() }
        let reads = backend.reads
        backend.onRead { if $0 == reads + moment { await latch.wait() } }
        library.saveRead(OfflineRead(artifactID: "art_1", pageID: nil, version: 3), origin: origin)
        try await until { latch.arrivals == 1 }
        await stop(library)
        latch.open()
        await library.waitForCaptures()
        if name == "cellular" {
          XCTAssertEqual(manifest(library)?.allGaps, [.unchecked: 1])
        } else {
          XCTAssertNil(library.copy("art_1", origin: origin), name)
        }
        XCTAssertNil(library.activity("art_1", origin: origin), name)
        backend.onRead(nil)
        lowPower.value = false
        library.setSavesAutomatically(true, origin: origin)
        library.end(origin: origin)
        let again = await relaunched()
        XCTAssertTrue(again.copies(origin: origin).isEmpty, name)
        again.end(origin: origin)
      }
    }
  }

  func testOnCellularAtMostFiveMegabytesAreSavedWithoutAReplayAndWiFiCompletesThem() async throws {
    var replays = 0
    let library = await begun(
      makeLibrary(replay: { _ in
        replays += 1
        return .complete
      }))
    library.apply(cellular)
    await read(library)
    XCTAssertEqual(manifest(library)?.allGaps, [.unchecked: 1])
    XCTAssertEqual(replays, 0)
    serve(nil, version: 3, body: String(repeating: "x", count: OfflineLimits.metered))
    await read(library, "art_2")
    XCTAssertNil(library.copy("art_2", origin: origin))
    XCTAssertNil(library.activity("art_2", origin: origin))
    let requests = fetcher.requests.count
    await read(library, "art_2")
    XCTAssertEqual(fetcher.requests.count, requests)
    library.apply(wifi)
    await read(library, "art_2")
    XCTAssertEqual(manifest(library, "art_2")?.isPartial, false)
    library.apply(cellular)
    let latch = Latch()
    defer { latch.open() }
    let reads = backend.reads
    backend.onRead { if $0 == reads + 1 { await latch.wait() } }
    library.saveRead(OfflineRead(artifactID: "art_3", pageID: nil, version: 3), origin: origin)
    try await until { latch.arrivals == 1 }
    library.apply(wifi)
    latch.open()
    await library.waitForCaptures()
    XCTAssertEqual(manifest(library, "art_3")?.isPartial, false)
    serve(nil, version: 3)
    await read(library)
    XCTAssertEqual(manifest(library)?.allGaps, [:])
    library.apply(cellular)
    backend.set("head_version", .number(4))
    serve(nil, version: 4)
    let before = fetcher.requests.count
    await read(library, version: 4)
    clock.advance(3601)
    let check = await library.verify("art_1", origin: origin)
    XCTAssertEqual(check, .outdated)
    await library.waitForCaptures()
    XCTAssertEqual(fetcher.requests.count, before)
    XCTAssertEqual(manifest(library)?.document(pageID: nil)?.version, 3)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.outdated, true)
  }

  final class Stream: URLProtocol {
    nonisolated(unsafe) static var seen: [URLRequest] = []
    static let chunk = Data(count: 1024)
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
      Self.seen.append(request)
      let count = Int(request.url?.lastPathComponent ?? "") ?? 0
      let head = HTTPURLResponse(
        url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "text/html"])!
      client?.urlProtocol(self, didReceive: head, cacheStoragePolicy: .notAllowed)
      for _ in 0..<count { client?.urlProtocol(self, didLoad: Self.chunk) }
      client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
  }

  func testTheByteLimitCoversTheWholeSaveWhileItDownloadsAndNeverALowDataPath() async throws {
    for expensive in [true, false] {
      Stream.seen = []
      let budget = OfflineBudget(ReaderFetcher(protocols: [Stream.self]), limit: 8 * 1024, expensive: expensive)
      func ask(_ chunks: Int, limit: Int = 1 << 20) async throws -> Int {
        try await budget.fetch(
          OfflineRequest(
            url: URL(string: "https://reader.example.com/\(chunks)")!, limit: limit, types: ["text/html"])
        ).data.count
      }
      let first = try await ask(3)
      XCTAssertEqual(first, 3 * 1024)
      for (chunks, limit, expected) in [(4, 1024, OfflineFetchError.tooLarge as Error), (4, 1 << 20, OfflineRefusal.tooLarge)] {
        do {
          _ = try await ask(chunks, limit: limit)
          XCTFail("\(chunks)")
        } catch {
          XCTAssertEqual(String(describing: error), String(describing: expected))
          XCTAssertEqual(error is OfflineRefusal, expected is OfflineRefusal)
        }
      }
      budget.finish()
      XCTAssertEqual(Stream.seen.count, 3)
      for request in Stream.seen {
        XCTAssertEqual(request.allowsExpensiveNetworkAccess, expensive)
        XCTAssertFalse(request.allowsConstrainedNetworkAccess)
      }
    }
  }

  private func readDistinct(_ library: OfflineLibrary, _ number: Int) async {
    pass(1)
    serve(nil, version: 3, body: "aaa\(number)")
    await read(library, "art_\(number)")
  }

  private func recentIDs(_ library: OfflineLibrary) -> [String] { library.recent(origin).map(\.manifest.artifactID) }

  func testOverTheSafetyLimitTheLeastRecentlyOpenedGoesFirstNeverAReadOrManualOne() async throws {
    let library = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: 2 * size)))
    serve(nil, version: 3, body: "aaa0")
    await save(library, "art_0")
    for number in 1...2 { await readDistinct(library, number) }
    pass(1)
    let fallback = OfflineFallback(sleep: { _ in })
    let attempt = await fallback.begin(
      library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: true)
    fallback.fallBack(attempt)
    XCTAssertTrue(fallback.showsSaved)
    fallback.close()
    await readDistinct(library, 3)
    XCTAssertEqual(recentIDs(library), ["art_3", "art_1"])
    XCTAssertEqual(library.saved(origin).map(\.manifest.artifactID), ["art_0"])
    let open = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    await readDistinct(library, 4)
    XCTAssertEqual(recentIDs(library), ["art_4", "art_1"])
    XCTAssertNotNil(open.data(open.document.html))
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    let again = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: size)))
    await again.verifyDue()
    XCTAssertEqual(recentIDs(again), ["art_4"])
    XCTAssertNotNil(again.copy("art_0", origin: origin))
  }

  private func checkAll(_ library: OfflineLibrary, serverTime: Date?) async {
    backend.setTime(serverTime)
    for id in recentIDs(library) { _ = await library.verify(id, origin: origin) }
    await library.verifyDue()
    await library.waitForCaptures()
  }

  func testFourteenDaysOfServerTimeRemoveExactlyTheDueRecentCopies() async throws {
    let library = await begun()
    let start = clock.now
    await read(library, "art_1")
    await read(library, "art_2")
    await checkAll(library, serverTime: start)
    XCTAssertEqual(library.kept("art_1", origin: origin), .until(start.addingTimeInterval(14 * day)))
    pass(8 * day)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    await checkAll(library, serverTime: nil)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    library.opened("art_1", origin: origin)
    await checkAll(library, serverTime: clock.now)
    pass(6 * day - 1)
    await checkAll(library, serverTime: clock.now)
    XCTAssertEqual(Set(recentIDs(library)), ["art_1", "art_2"])
    pass(1)
    await checkAll(library, serverTime: clock.now)
    XCTAssertEqual(recentIDs(library), ["art_1"])
    let open = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    pass(8 * day)
    XCTAssertEqual(library.kept("art_1", origin: origin), .nextConnection)
    await checkAll(library, serverTime: clock.now)
    XCTAssertEqual(recentIDs(library), ["art_1"])
    withExtendedLifetime(open) {}
    let again = await relaunched()
    XCTAssertEqual(recentIDs(again), ["art_1"])
    await checkAll(again, serverTime: clock.now)
    XCTAssertTrue(again.copies(origin: origin).isEmpty)
  }

  func testAnOfflineOpeningCountsFromTheFirstServerTimeAfterARestart() async throws {
    let library = await begun()
    await read(library, "art_1")
    await read(library, "art_2")
    await checkAll(library, serverTime: clock.now)
    let checked = clock.now
    pass(5 * day)
    library.opened("art_1", origin: origin)
    pass(15 * day)
    let again = await relaunched()
    XCTAssertEqual(again.kept("art_1", origin: origin), .undated)
    XCTAssertEqual(again.kept("art_2", origin: origin), .nextConnection)
    await checkAll(again, serverTime: nil)
    XCTAssertEqual(Set(recentIDs(again)), ["art_1", "art_2"])
    let connected = checked.addingTimeInterval(20 * day)
    await checkAll(again, serverTime: connected)
    XCTAssertEqual(recentIDs(again), ["art_1"])
    await checkAll(again, serverTime: connected.addingTimeInterval(14 * day - 1))
    XCTAssertEqual(recentIDs(again), ["art_1"])
    await checkAll(again, serverTime: connected.addingTimeInterval(14 * day))
    XCTAssertTrue(recentIDs(again).isEmpty)
  }

  func testASaveAnchorsAndRemovesWhatIsDueLikeACheck() async throws {
    let library = await begun()
    let truth = clock.now
    backend.setTime(truth)
    pass(-100 * day)
    await read(library, "art_1")
    pass(100 * day)
    XCTAssertEqual(library.kept("art_1", origin: origin), .until(truth.addingTimeInterval(14 * day)))
    backend.setTime(truth.addingTimeInterval(14 * day - 1))
    await read(library, "art_2")
    XCTAssertEqual(Set(recentIDs(library)), ["art_1", "art_2"])
    backend.setTime(truth.addingTimeInterval(14 * day))
    await save(library, "art_3")
    XCTAssertEqual(recentIDs(library), ["art_2"])
  }

  func testOneCheckOfSeveralOpeningsKeepsTheirOrder() async throws {
    let library = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: 3 * size)))
    for number in 1...3 { await readDistinct(library, number) }
    for id in ["art_2", "art_1", "art_3"] {
      pass(60)
      library.opened(id, origin: origin)
    }
    await checkAll(library, serverTime: clock.now)
    XCTAssertEqual(recentIDs(library), ["art_3", "art_1", "art_2"])
    await readDistinct(library, 4)
    XCTAssertEqual(recentIDs(library), ["art_4", "art_3", "art_1"])
    let again = await relaunched()
    XCTAssertEqual(recentIDs(again), ["art_4", "art_3", "art_1"])
  }

  func testTheSavedVersionIsTheCurrentOneEvenWhenItIsNewerThanTheOneRead() async throws {
    backend.set("head_version", .number(4))
    serve(nil, version: 4)
    let library = await begun()
    await read(library, version: 3)
    XCTAssertEqual(manifest(library)?.document(pageID: nil)?.version, 4)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
  }

  func testWithoutServerTimeAClockSetForwardOrBackRemovesNothing() async throws {
    let library = await begun()
    await read(library)
    for jump in [400 * day, -800 * day, 400 * day] {
      pass(jump)
      library.reassess()
      backend.fail(OfflineFailure.unavailable)
      await library.verifyDue()
      backend.fail(nil)
      await checkAll(library, serverTime: nil)
      XCTAssertEqual(recentIDs(library), ["art_1"])
    }
  }

  func testAWrongPhoneClockNeitherRemovesEarlyNorKeepsForever() async throws {
    for wrong in [-400 * day, 400 * day] {
      let truth = clock.now
      let library = await begun()
      await checkAll(library, serverTime: truth)
      pass(wrong)
      await read(library)
      await checkAll(library, serverTime: truth)
      XCTAssertEqual(recentIDs(library), ["art_1"])
      pass(-wrong)
      await checkAll(library, serverTime: truth.addingTimeInterval(14 * day - 1))
      XCTAssertEqual(recentIDs(library), ["art_1"])
      await checkAll(library, serverTime: truth.addingTimeInterval(14 * day))
      XCTAssertTrue(recentIDs(library).isEmpty)
      backend.setTime(nil)
      library.end(origin: origin)
    }
    let future = await begun()
    await read(future)
    pass(5 * day)
    future.opened("art_1", origin: origin)
    pass(-5 * day)
    XCTAssertEqual(future.kept("art_1", origin: origin), .undated)
    await checkAll(future, serverTime: clock.now)
    XCTAssertEqual(future.kept("art_1", origin: origin), .until(clock.now.addingTimeInterval(14 * day)))
  }

  func testOnlyAReadableDateHeaderIsServerTime() {
    XCTAssertEqual(
      OfflineTerms.time("Sun, 06 Nov 1994 08:49:37 GMT"), Date(timeIntervalSince1970: 784_111_777))
    for header in [nil, "", "soon", "1994-11-06T08:49:37Z"] as [String?] { XCTAssertNil(OfflineTerms.time(header)) }
  }

  func testAWaitingReadWakesAfterItsRestUnlessTheAppLeftItOrThePersonDeclined() async throws {
    let declines: [(String, (OfflineLibrary) -> Void)] = [
      ("", { _ in }), ("background", { $0.enterBackground() }),
      ("off", { [origin] in $0.setSavesAutomatically(false, origin: origin) }),
      ("sign-out", { [origin] in $0.end(origin: origin) }), ("low power", { [lowPower] _ in lowPower.value = true }),
    ]
    for (name, decline) in declines {
      let timer = Latch()
      defer { timer.open() }
      let library = await begun(
        makeLibrary(sleep: { seconds in
          if seconds <= 60 { await timer.wait() } else { try? await Task.sleep(for: .seconds(seconds)) }
        }))
      fetcher.fail("/p/share1/v/3/embed", URLError(.networkConnectionLost))
      await read(library)
      try await until { timer.arrivals >= 1 }
      fetcher.fail("/p/share1/v/3/embed", nil)
      decline(library)
      let reads = backend.reads
      pass(OfflineLibrary.firstBackoff)
      timer.open()
      if name.isEmpty {
        try await until { library.copy("art_1", origin: origin) != nil }
      } else {
        for _ in 0..<20 { await Task.yield() }
        await library.waitForCaptures()
        XCTAssertEqual(backend.reads, reads, name)
      }
      lowPower.value = false
      library.setSavesAutomatically(true, origin: origin)
      library.end(origin: origin)
      defaults.removePersistentDomain(forName: suite)
    }
  }

  func testAnAutomaticRefreshNeverCountsAsAnOpening() async throws {
    let library = await begun()
    for id in ["art_1", "art_2"] {
      pass(60)
      await read(library, id)
    }
    let before = try XCTUnwrap(library.kept("art_1", origin: origin))
    backend.set("head_version", .number(4))
    serve(nil, version: 4)
    pass(3601)
    let check = await library.verify("art_1", origin: origin)
    XCTAssertEqual(check, .outdated)
    await library.waitForCaptures()
    XCTAssertEqual(manifest(library)?.document(pageID: nil)?.version, 4)
    XCTAssertEqual(recentIDs(library), ["art_2", "art_1"])
    XCTAssertEqual(library.kept("art_1", origin: origin), before)
  }

  func testAPageReadDuringTheSaveOfAnotherIsSavedAfterIt() async throws {
    backend.setPages([("pg_1", 1)])
    serve("pg_1", version: 1)
    let library = await begun()
    let latch = Latch()
    defer { latch.open() }
    backend.onRead { if $0 == 1 { await latch.wait() } }
    library.saveRead(OfflineRead(artifactID: "art_1", pageID: nil, version: 3), origin: origin)
    try await until { latch.arrivals == 1 }
    library.saveRead(OfflineRead(artifactID: "art_1", pageID: "pg_1", version: 1), origin: origin)
    latch.open()
    await library.waitForCaptures()
    XCTAssertEqual(manifest(library)?.documents.map(\.pageID), [nil, "pg_1"])
  }

  func testAStoppedReadIsRetriedWhenItCanBeAndNeverAfterItWasDeclined() async throws {
    let interruptions: [((OfflineLibrary) -> Void, (OfflineLibrary) -> Void)] = [
      ({ $0.apply(OfflineNetwork(reachable: false)) }, { [wifi] in $0.apply(wifi) }),
      ({ $0.enterBackground() }, { $0.enterForeground() }),
      ({ [lowPower] in
        lowPower.value = true
        $0.powerChanged()
      }, { [lowPower] in
        lowPower.value = false
        $0.powerChanged()
      }),
    ]
    let declines: [(OfflineLibrary) -> Void] = [
      { _ in }, { [origin] in $0.remove("art_1", origin: origin) }, { [origin] in $0.removeRecent(origin) },
      { [origin] in
        $0.setSavesAutomatically(false, origin: origin)
        $0.setSavesAutomatically(true, origin: origin)
      },
    ]
    for (stop, resume) in interruptions {
      for (index, decline) in declines.enumerated() {
        let library = await begun()
        let latch = Latch()
        defer { latch.open() }
        let reads = backend.reads
        backend.onRead { if $0 == reads + 1 { await latch.wait() } }
        library.saveRead(OfflineRead(artifactID: "art_1", pageID: nil, version: 3), origin: origin)
        try await until { latch.arrivals == 1 }
        stop(library)
        decline(library)
        latch.open()
        await library.waitForCaptures()
        XCTAssertNil(library.copy("art_1", origin: origin))
        resume(library)
        await library.waitForCaptures()
        XCTAssertEqual(library.copy("art_1", origin: origin) != nil, index == 0)
        library.end(origin: origin)
      }
    }
  }

  func testACancelledCommitLeavesThePreviousCopy() async throws {
    let library = await begun()
    await read(library)
    let base = try XCTUnwrap(manifest(library))
    let scope = try XCTUnwrap(stores.last).scope(for: account().session)
    let next = OfflineManifest(
      copyID: OfflineStore.newCopyID(), kind: .automatic, facts: base.facts, readerOrigin: base.readerOrigin,
      savedAt: base.savedAt.addingTimeInterval(1), checkedAt: base.checkedAt, documents: base.documents, gaps: [:])
    let fence = OfflineFence()
    fence.close()
    XCTAssertThrowsError(
      try scope.commit(next, capture: "c", replacing: base.copyID, policy: scope.policy("art_1"), fence: fence)
    ) { XCTAssertTrue($0 is CancellationError) }
    XCTAssertEqual(try scope.load().manifests.map(\.copyID), [base.copyID])
  }

  func testDamagedOrUnreadableDatesEvictNothing() async throws {
    let library = await begun()
    for number in 1...3 { await readDistinct(library, number) }
    stores.forEach { $0.flush() }
    let file = root.appendingPathComponent(
      "\(CommentDraftStore.path(origin, CommentDraftStore.owner(of: account().session)))/dates.json")
    XCTAssertTrue(FileManager.default.fileExists(atPath: file.path))
    let locked = OfflineStore(root: root, readData: { $0.lastPathComponent == "dates.json" ? nil : try? Data(contentsOf: $0) })
    let lockedScope = locked.scope(for: account().session)
    XCTAssertEqual(try lockedScope.load().complete, false)
    XCTAssertTrue(lockedScope.evict(OfflineShelfLimits(bytes: 0, keep: 0), now: clock.now, serverTime: clock.now).isEmpty)
    try Data("{".utf8).write(to: file)
    let damaged = OfflineStore(root: root).scope(for: account().session)
    XCTAssertEqual(try damaged.load().complete, true)
    XCTAssertTrue(damaged.evict(OfflineShelfLimits(bytes: 0, keep: 0), now: clock.now, serverTime: clock.now).isEmpty)
    XCTAssertEqual(try damaged.load().manifests.count, 3)
  }

  func testAKillRightAfterRemoveAllBringsNothingBack() async throws {
    let library = await begun()
    await save(library, "art_0")
    await read(library)
    OfflineStore(root: root).scope(for: account().session).markCleared()
    let again = await relaunched()
    XCTAssertTrue(again.copies(origin: origin).isEmpty)
    await save(again, "art_0")
    let later = await relaunched()
    XCTAssertEqual(later.copies(origin: origin).map(\.manifest.artifactID), ["art_0"])
  }

  func testAnOutdatedCopyThatCannotBeRefreshedIsCheckedAtMostHourly() async throws {
    let library = await begun()
    await read(library)
    library.setSavesAutomatically(false, origin: origin)
    backend.set("head_version", .number(4))
    pass(3601)
    await library.verifyDue()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.outdated, true)
    let reads = backend.reads
    await library.verifyDue()
    XCTAssertEqual(backend.reads, reads)
  }

  func testSettingsSayWhyNothingIsSavedNow() async {
    let library = makeLibrary()
    library.begin(account())
    await library.ready(origin)
    XCTAssertEqual(library.obstacle(origin), .unknown)
    XCTAssertFalse(library.offersSettings(origin))
    await library.heard(true, library.ask(origin))
    XCTAssertTrue(library.offersSettings(origin))
    XCTAssertNil(library.obstacle(origin))
    library.apply(lowData)
    XCTAssertEqual(library.obstacle(origin), .lowData)
    library.apply(wifi)
    lowPower.value = true
    XCTAssertEqual(library.obstacle(origin), .lowPower)
    lowPower.value = false
    library.setSavesAutomatically(false, origin: origin)
    XCTAssertNil(library.obstacle(origin))
    library.setSavesAutomatically(true, origin: origin)
    await library.heard(false, library.ask(origin))
    XCTAssertEqual(library.obstacle(origin), .turnedOff)
    let unprotected = await begun(makeLibrary(hasPasscode: false))
    XCTAssertEqual(unprotected.obstacle(origin), .passcode)
    let full = await begun(makeLibrary(freeBytes: 1 << 20))
    XCTAssertEqual(full.obstacle(origin), .space)
  }

  func testARowOffersSaveStopOrRemoveAndReportsTheReason() async throws {
    let library = makeLibrary()
    library.begin(account())
    await library.ready(origin)
    func actions(_ id: String) -> [OfflineRowAction] {
      OfflineRowAction.available(id, origin: origin, library: library)
    }
    func swipe(_ id: String = "art_1") async {
      library.save(id, origin: origin, asking: true)
      await library.waitForCaptures()
    }
    XCTAssertEqual(actions("art_1"), [.save])
    backend.set("offline_copies", nil)
    await swipe()
    XCTAssertEqual(library.activity("art_1", origin: origin), .refused(.notOffered))
    library.clearRefusals(origin)
    XCTAssertNil(library.activity("art_1", origin: origin))
    backend.set("offline_copies", .bool(true))
    for (key, value, fine, refusal) in [
      ("password_active", JSONValue.bool(true), JSONValue.bool(false), OfflineRefusal.password),
      ("data_mode", .string("viewer"), .string("none"), .liveData),
      ("content_kind", .string("sheet"), .string("document"), .sheet),
    ] {
      backend.set(key, value)
      await swipe()
      XCTAssertEqual(library.activity("art_1", origin: origin), .refused(refusal))
      backend.set(key, fine)
    }
    let latch = Latch()
    defer { latch.open() }
    let reads = backend.reads
    backend.onRead { if $0 == reads + 1 { await latch.wait() } }
    library.save("art_1", origin: origin, asking: true)
    try await until { latch.arrivals == 1 }
    XCTAssertEqual(actions("art_1"), [.stop])
    latch.open()
    await library.waitForCaptures()
    XCTAssertEqual(library.offered(origin), true)
    XCTAssertEqual(actions("art_1"), [.remove])
    let saved = try XCTUnwrap(library.copy("art_1", origin: origin))
    let outdated = OfflineCopy(manifest: saved.manifest, access: .open, outdated: true)
    XCTAssertEqual(OfflineRowAction.available(outdated, saving: false, offered: true), [.remove])
    XCTAssertEqual(OfflineRowAction.available(outdated, saving: false, offered: true, mayRefresh: false), [.save, .remove])
    await library.suspend("art_1", origin: origin)
    XCTAssertEqual(actions("art_1"), [.save, .remove])
    await read(library, "art_2")
    XCTAssertEqual(actions("art_2"), [.save, .remove])
    backend.set("offline_copies", .bool(false))
    await swipe("art_3")
    XCTAssertEqual(library.activity("art_3", origin: origin), .refused(.turnedOff))
    XCTAssertEqual(actions("art_3"), [])
    let settled = backend.reads
    await swipe("art_3")
    XCTAssertEqual(backend.reads, settled)
    let unprotected = await begun(makeLibrary(hasPasscode: false))
    unprotected.save("art_1", origin: origin, asking: true)
    await unprotected.waitForCaptures()
    XCTAssertEqual(unprotected.activity("art_1", origin: origin), .refused(.noPasscode))
  }

  func testAnAttemptedCheckKeepsItsPlaceInTheOrderAfterARelaunch() async {
    let library = await begun()
    for number in 1...30 {
      pass(1)
      await read(library, "art_\(number)")
    }
    pass(3601)
    backend.fail(OfflineFailure.unreadable)
    let reads = backend.reads
    await library.verifyDue()
    let again = await relaunched()
    await again.verifyDue()
    XCTAssertEqual(Set(backend.ids.dropFirst(reads)).count, 30)
  }

  func testSharedBytesCountOnceAndStayWhileAnyCopyUsesThem() async throws {
    let first = await begun()
    for id in ["art_1", "art_2", "art_3"] {
      clock.advance(1)
      await read(first, id)
    }
    let size = try XCTUnwrap(manifest(first)?.size)
    XCTAssertEqual(first.usage(origin).automatic, size)
    let fits = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: size)))
    await fits.verifyDue()
    XCTAssertEqual(fits.recent(origin).count, 3)
    await save(fits, "art_3")
    XCTAssertEqual(fits.usage(origin).manual, size)
    XCTAssertEqual(fits.usage(origin).automatic, 0)
    pass(3601)
    backend.setTime(clock.now)
    defer { backend.setTime(nil) }
    let none = await begun(makeLibrary(limits: OfflineShelfLimits(keep: 0)))
    await none.verifyDue()
    XCTAssertTrue(none.recent(origin).isEmpty)
    let content = try XCTUnwrap(none.content("art_3", pageID: nil, origin: origin))
    XCTAssertNotNil(content.data(content.document.html))
  }

  func testEvictionAndAnOpeningReaderNeverMeetHalfway() async throws {
    let library = await begun()
    await read(library)
    let saved = try XCTUnwrap(manifest(library))
    let scope = try XCTUnwrap(stores.last).scope(for: account().session)
    let none = OfflineShelfLimits(bytes: 0, keep: 0)
    var open = scope.content(saved, pageID: nil)
    XCTAssertNotNil(open)
    XCTAssertTrue(scope.evict(none, now: clock.now, serverTime: clock.now).isEmpty)
    open = nil
    XCTAssertEqual(scope.evict(OfflineShelfLimits(bytes: 0), now: clock.now, serverTime: nil).map(\.copyID), [saved.copyID])
    XCTAssertNil(scope.content(saved, pageID: nil))
    await save(library)
    XCTAssertEqual(manifest(library)?.kind, .manual)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
  }

  func testEachServerKeepsItsOwnSettingCopiesAndLimits() async throws {
    let library = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: size)))
    serve(nil, version: 3, body: "aaaa")
    _ = await begun(library, account(other, tokenID: "tok-2"))
    for server in [origin, other] { await read(library, origin: server) }
    XCTAssertNotNil(manifest(library))
    XCTAssertNotNil(manifest(library, origin: other))
    library.setSavesAutomatically(false, origin: origin)
    XCTAssertFalse(library.savesAutomatically(origin))
    XCTAssertTrue(library.savesAutomatically(other))
    pass(1)
    serve(nil, version: 3, body: "bbbb")
    for server in [origin, other] { await read(library, "art_2", origin: server) }
    XCTAssertEqual(library.recent(origin).map(\.manifest.artifactID), ["art_1"])
    XCTAssertEqual(library.recent(other).map(\.manifest.artifactID), ["art_2"])
    library.removeRecent(origin)
    XCTAssertEqual(library.usage(origin).automatic, 0)
    XCTAssertGreaterThan(library.usage(other).automatic, 0)
    library.end(origin: origin)
    _ = await begun(library)
    XCTAssertFalse(library.savesAutomatically(origin))
    library.end(origin: origin)
    _ = await begun(library, account(email: "b@example.com", tokenID: "tok-3"))
    XCTAssertTrue(library.savesAutomatically(origin))
  }

  func testRemovingRecentlyReadOrAllLeavesNothingBehindAfterARelaunch() async throws {
    for all in [false, true] {
      let library = await begun()
      await save(library, "art_0")
      await read(library, "art_1")
      XCTAssertEqual(library.recent(origin).count, 1)
      if all { library.removeAll(origin) } else { library.removeRecent(origin) }
      XCTAssertTrue(library.recent(origin).isEmpty)
      XCTAssertEqual(library.saved(origin).count, all ? 0 : 1)
      let again = await relaunched()
      XCTAssertEqual(again.copies(origin: origin).map(\.manifest.artifactID), all ? [] : ["art_0"])
    }
  }

  func testAPassChecksAtMostTwentyFiveCopiesOldestCheckFirst() async {
    let library = await begun(makeLibrary())
    for number in 1...30 {
      clock.advance(1)
      await read(library, "art_\(number)")
    }
    clock.advance(3601)
    let reads = backend.reads
    await library.verifyDue()
    XCTAssertEqual(Array(backend.ids.dropFirst(reads)), (1...25).map { "art_\($0)" })
    await library.verifyDue()
    XCTAssertEqual(Array(backend.ids.dropFirst(reads + 25)), (26...30).map { "art_\($0)" })
    clock.advance(OfflineAccess.lockAfter)
    backend.fail(OfflineFailure.unreadable)
    let failing = backend.reads
    await library.verifyDue()
    await library.verifyDue()
    XCTAssertEqual(Set(backend.ids.dropFirst(failing)).count, 30)
  }

  func testACopyWithoutTheHomePageIsCheckedAndGoesWithItsLastPage() async throws {
    backend.setPages([("pg_1", 1)])
    serve("pg_1", version: 1)
    let library = await begun()
    library.apply(cellular)
    await read(library, page: "pg_1", version: 1)
    XCTAssertEqual(manifest(library)?.documents.map(\.pageID), ["pg_1"])
    XCTAssertEqual(manifest(library)?.landing, "pg_1")
    XCTAssertNil(library.content("art_1", pageID: nil, origin: origin))
    XCTAssertNil(library.route(for: ArtifactLink(ref: .id("art_1")), origin: origin))
    library.apply(wifi)
    backend.set("head_version", .number(9))
    clock.advance(3601)
    let current = await library.verify("art_1", origin: origin)
    XCTAssertEqual(current, .current)
    XCTAssertEqual(manifest(library)?.checkedAt, clock.now)
    backend.setPages([("pg_1", 2)])
    serve("pg_1", version: 2)
    let newer = await library.verify("art_1", origin: origin)
    XCTAssertEqual(newer, .outdated)
    await library.waitForCaptures()
    XCTAssertEqual(manifest(library)?.documents.map(\.version), [2])
    XCTAssertEqual(manifest(library)?.kind, .automatic)
    backend.set("share_generation", .number(2))
    let shared = await library.verify("art_1", origin: origin)
    XCTAssertEqual(shared, .suspended)
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    backend.setPages([])
    let gone = await library.verify("art_1", origin: origin)
    XCTAssertEqual(gone, .removed)
    XCTAssertNil(library.copy("art_1", origin: origin))
  }
}
