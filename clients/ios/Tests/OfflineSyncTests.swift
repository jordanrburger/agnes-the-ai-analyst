import AgnesCore
import XCTest

@testable import AgnesPhone

@MainActor
final class OfflineSyncTests: XCTestCase {
  private let origin = "https://agnes.example.com"
  private let day: TimeInterval = 24 * 60 * 60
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
  private let size = Data("<p>home 3</p>aaaa".utf8).count

  override func setUp() async throws {
    root = FileManager.default.temporaryDirectory.appendingPathComponent("offline-\(UUID().uuidString)")
    suite = "OfflineSyncTests-\(UUID().uuidString)"
    defaults = UserDefaults(suiteName: suite)
    clock = OfflineArtifactTests.TestDate()
    backend = FakeOfflineBackend()
    fetcher = FakeFetcher()
    lowPower.value = false
    backend.setRecent(.success([]))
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

  private func account(_ origin: String? = nil, email: String = "a@example.com", tokenID: String = "tok-1") -> Account {
    Account(
      session: AuthSession(
        origin: origin ?? self.origin, token: "pat-secret", tokenID: tokenID, email: email, expiresAt: nil),
      credential: UUID().uuidString)
  }

  private func makeLibrary(limits: OfflineShelfLimits = OfflineShelfLimits()) -> OfflineLibrary {
    for store in stores { store.flush() }
    let store = OfflineStore(root: root)
    stores.append(store)
    let clock = clock
    let backend = backend
    let fetcher = fetcher
    let lowPower = lowPower
    return OfflineLibrary(
      store: store,
      device: OfflineDevice(
        now: { clock.now }, hasPasscode: { true }, freeBytes: { 1 << 40 },
        uptime: { clock.now.timeIntervalSinceReferenceDate }),
      backend: { _ in backend }, fetcher: { fetcher }, replay: { _ in .complete }, lowPower: { lowPower.value },
      limits: limits, defaults: defaults)
  }

  private func list(_ items: (String, TimeInterval)...) {
    backend.setRecent(
      .success(items.map { OfflineListed(artifactID: $0.0, openedAt: clock.now.addingTimeInterval(-$0.1)) }))
  }

  private func begun(
    _ library: OfflineLibrary? = nil, account: Account? = nil, offered: Bool? = true
  ) async -> OfflineLibrary {
    let library = library ?? makeLibrary()
    let account = account ?? self.account()
    backend.setTime(clock.now)
    library.begin(account)
    await library.ready(account.origin)
    if let offered { await library.heard(offered, library.ask(account.origin)) }
    await settle(library)
    return library
  }

  private func settle(_ library: OfflineLibrary) async {
    await library.waitForRecent()
    await library.waitForCaptures()
    await library.waitForRecent()
    await library.waitForCaptures()
  }

  private func syncAgain(_ library: OfflineLibrary) async {
    clock.advance(OfflineLibrary.recentInterval + 1)
    backend.setTime(clock.now)
    library.enterForeground()
    await settle(library)
  }

  private func read(_ library: OfflineLibrary, _ id: String) async {
    library.saveRead(OfflineRead(artifactID: id, pageID: nil, version: 3), origin: origin)
    await library.waitForCaptures()
  }

  private func ids(_ library: OfflineLibrary) -> [String] { library.recent(origin).map(\.manifest.artifactID) }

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

  func testWhatWasOpenedOnTheWebIsSavedWholeNewestFirst() async throws {
    backend.setPages([("pg_1", 1)])
    serve("pg_1", version: 1)
    list(("art_2", 2 * day), ("art_1", day), ("art_old", 14 * day))
    let library = await begun()
    XCTAssertEqual(ids(library), ["art_1", "art_2"])
    XCTAssertEqual(backend.ids.first, "art_1")
    let saved = try XCTUnwrap(library.copy("art_2", origin: origin)?.manifest)
    XCTAssertTrue(saved.isWhole)
    XCTAssertEqual(saved.documents.map(\.pageID), [nil, "pg_1"])
    XCTAssertEqual(library.kept("art_2", origin: origin), .until(clock.now.addingTimeInterval(12 * day)))
    XCTAssertFalse(fetcher.allowsMetered.contains(true))
    let reads = backend.reads
    await syncAgain(library)
    XCTAssertEqual(backend.recentReads, 2)
    XCTAssertEqual(backend.reads, reads)
    clock.advance(12 * day)
    backend.setTime(clock.now)
    let again = await begun()
    await again.verifyDue()
    XCTAssertNil(again.copy("art_2", origin: origin))
    XCTAssertNotNil(again.copy("art_1", origin: origin))
  }

  func testAListedOpeningMovesTheDateForwardOnlyAndWithoutADownload() async throws {
    let library = await begun()
    await read(library, "art_1")
    let opened = clock.now
    clock.advance(2 * day)
    list(("art_1", 4 * day))
    await syncAgain(library)
    XCTAssertEqual(library.kept("art_1", origin: origin), .until(opened.addingTimeInterval(14 * day)))
    let requests = fetcher.requests.count
    list(("art_1", day))
    let later = clock.now.addingTimeInterval(-day)
    await syncAgain(library)
    XCTAssertEqual(library.kept("art_1", origin: origin), .until(later.addingTimeInterval(14 * day)))
    XCTAssertEqual(fetcher.requests.count, requests)
    library.apply(OfflineNetwork(reachable: false))
    library.opened("art_1", origin: origin)
    list(("art_1", 3 * day))
    library.apply(wifi)
    await syncAgain(library)
    XCTAssertEqual(library.kept("art_1", origin: origin), .until(clock.now.addingTimeInterval(14 * day)))
  }

  func testASyncNeverEvictsACopyOpenedLaterToSaveAnOlderOne() async throws {
    serve(nil, version: 3, body: "aaa1")
    let library = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: 2 * size)))
    await read(library, "art_1")
    clock.advance(1)
    serve(nil, version: 3, body: "aaa2")
    await read(library, "art_2")
    serve(nil, version: 3, body: "aaa3")
    list(("art_3", day))
    let reads = backend.reads
    await syncAgain(library)
    XCTAssertEqual(ids(library), ["art_2", "art_1"])
    XCTAssertEqual(backend.reads, reads)
    list(("art_3", 0))
    await syncAgain(library)
    XCTAssertEqual(ids(library), ["art_3", "art_2"])
    XCTAssertEqual(library.copy("art_2", origin: origin)?.access, .open)
  }

  func testCommentsOfAnOlderCopyNeverTakeThePlaceOfANewerOne() async throws {
    backend.failComments(OfflineFailure.unavailable)
    let library = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: 2 * size + 1000)))
    serve(nil, version: 3, body: "aaa1")
    await read(library, "art_1")
    clock.advance(1)
    serve(nil, version: 3, body: "aaa2")
    await read(library, "art_2")
    await library.waitForComments()
    let newer = try XCTUnwrap(library.content("art_2", pageID: nil, origin: origin))
    backend.failComments(nil)
    backend.setComments(Make.listing([Make.thread("c1", body: String(repeating: "x", count: 100_000))]))
    let older = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    XCTAssertEqual(ids(library), ["art_2", "art_1"])
    XCTAssertEqual(library.copy("art_1", origin: origin)?.commentBytes, 0)
    let asked = backend.commentReads.count
    library.refreshComments("art_1", origin: origin, onlyDue: true)
    await library.waitForComments()
    XCTAssertEqual(backend.commentReads.count, asked)
    withExtendedLifetime([newer, older]) {}
  }

  func testAWriteOfCommentsMakesRoomOnlyFromEarlierOpenings() async throws {
    backend.setComments(Make.listing([Make.thread("c1", body: String(repeating: "x", count: 100_000))]))
    backend.failComments(OfflineFailure.unavailable)
    let library = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: 101_000)))
    await read(library, "art_1")
    clock.advance(1)
    serve(nil, version: 3, body: String(repeating: "y", count: 5_000))
    await read(library, "art_2")
    backend.failComments(nil)
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    XCTAssertEqual(ids(library), ["art_2", "art_1"])
    backend.setComments(Make.listing([Make.thread("c1", body: String(repeating: "x", count: 95_000))]))
    library.refreshComments("art_2", origin: origin)
    await library.waitForComments()
    XCTAssertEqual(ids(library).first, "art_2")
    XCTAssertGreaterThan(library.copy("art_2", origin: origin)?.commentBytes ?? 0, 0)
  }

  func testASizeRefusalIsAskedAgainAfterANewerOpeningOrADay() async throws {
    for newer in [true, false] {
      let library = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: 2 * size)))
      serve(nil, version: 3, body: "aaa1")
      await read(library, "art_1")
      clock.advance(1)
      serve(nil, version: 3, body: String(repeating: "x", count: 3 * size))
      list(("art_2", 60))
      let opened = clock.now.addingTimeInterval(-60)
      await syncAgain(library)
      XCTAssertNil(library.copy("art_2", origin: origin))
      serve(nil, version: 3)
      let reads = backend.ids.filter { $0 == "art_2" }.count
      await syncAgain(library)
      XCTAssertEqual(backend.ids.filter { $0 == "art_2" }.count, reads)
      if newer { list(("art_2", 1)) } else { clock.advance(OfflineLibrary.neededInterval) }
      if !newer { backend.setRecent(.success([OfflineListed(artifactID: "art_2", openedAt: opened)])) }
      await syncAgain(library)
      XCTAssertNotNil(library.copy("art_2", origin: origin), "\(newer)")
      library.end(origin: origin)
      for store in stores { store.flush() }
      backend.setRecent(.success([]))
    }
  }

  func testACommitOverTheLimitIsRefusedAndKeepsWhatIsThere() async throws {
    let library = await begun()
    serve(nil, version: 3, body: "aaa1")
    await read(library, "art_1")
    let base = try XCTUnwrap(library.copy("art_1", origin: origin)?.manifest)
    let scope = try XCTUnwrap(stores.last).scope(for: account().session)
    let next = OfflineManifest(
      copyID: OfflineStore.newCopyID(), kind: .automatic,
      facts: OfflineFacts(
        artifactID: "art_2", title: "Plan", readerURL: base.facts.readerURL, shareID: base.facts.shareID,
        shareGeneration: 1, passwordActive: false, passwordEpoch: 0, dataMode: "none", contentKind: "document",
        status: "final", expiresAt: nil, headVersion: 3),
      readerOrigin: base.readerOrigin, savedAt: base.savedAt, checkedAt: base.checkedAt, documents: base.documents,
      gaps: [:], hasEveryPage: true)
    let older = clock.now.addingTimeInterval(-day)
    let terms = OfflineEntryTerms(
      arrival: .listed(older, phone: older), limits: OfflineShelfLimits(bytes: base.size - 1), now: clock.now)
    XCTAssertThrowsError(
      try scope.commit(
        next, capture: "c", replacing: nil, policy: scope.policy("art_2"), fence: OfflineFence(), terms: terms)
    ) { XCTAssertEqual($0 as? OfflineStoreError, .overBudget) }
    XCTAssertEqual(try scope.load().manifests.map(\.artifactID), ["art_1"])
  }

  func testARemovedCopyReturnsOnlyAfterALaterOpening() async throws {
    let removals: [(OfflineLibrary) -> Void] = [
      { [origin] in $0.remove("art_1", origin: origin) }, { [origin] in $0.removeRecent(origin) },
      { [origin] in $0.removeAll(origin) },
    ]
    for remove in removals {
      list(("art_1", day), ("art_2", 2 * day))
      let library = await begun()
      XCTAssertEqual(ids(library), ["art_1", "art_2"])
      clock.advance(60)
      remove(library)
      await syncAgain(library)
      XCTAssertNil(library.copy("art_1", origin: origin))
      let again = await begun()
      XCTAssertNil(again.copy("art_1", origin: origin))
      list(("art_1", 0))
      await syncAgain(again)
      XCTAssertNotNil(again.copy("art_1", origin: origin))
      again.end(origin: origin)
      for store in stores { store.flush() }
    }
  }

  func testAnOpeningStillBeingReportedDoesNotBringARemovedCopyBack() async throws {
    let removals: [(OfflineLibrary) -> Void] = [
      { [origin] in $0.remove("art_1", origin: origin) }, { [origin] in $0.removeAll(origin) },
    ]
    for remove in removals {
      list(("art_1", day))
      let library = await begun()
      let latch = Latch()
      defer { latch.open() }
      library.reportOpening("art_1", origin: origin) { await latch.wait() }
      try await until { latch.arrivals == 1 }
      clock.advance(5)
      remove(library)
      clock.advance(5)
      list(("art_1", 0))
      await syncAgain(library)
      XCTAssertNil(library.copy("art_1", origin: origin))
      list(("art_1", 0))
      latch.open()
      for _ in 0..<50 { await Task.yield() }
      await syncAgain(library)
      XCTAssertNil(library.copy("art_1", origin: origin))
      clock.advance(OfflineLibrary.openingMargin + 1)
      list(("art_1", 0))
      await syncAgain(library)
      XCTAssertNotNil(library.copy("art_1", origin: origin))
      library.end(origin: origin)
      for store in stores { store.flush() }
      backend.setRecent(.success([]))
    }
  }

  func testABudgetRefusalAfterANewerOpeningIsTriedAgainAtOnce() async throws {
    let library = await begun(makeLibrary(limits: OfflineShelfLimits(bytes: 2 * size)))
    serve(nil, version: 3, body: "aaa1")
    await read(library, "art_1")
    clock.advance(1)
    serve(nil, version: 3, body: "aaa2" + String(repeating: "x", count: size / 2))
    let latch = Latch()
    defer { latch.open() }
    let reads = backend.reads
    backend.onRead { if $0 == reads + 1 { await latch.wait() } }
    clock.advance(OfflineLibrary.recentInterval)
    backend.setTime(clock.now)
    list(("art_2", day))
    library.enterForeground()
    try await until { latch.arrivals == 1 }
    clock.advance(OfflineLibrary.recentInterval + 1)
    backend.setTime(clock.now)
    list(("art_2", 1))
    library.enterForeground()
    await library.waitForRecent()
    latch.open()
    await settle(library)
    XCTAssertEqual(ids(library), ["art_2"])
  }

  func testARefusalOfAMemberWhoseRowChangedDuringTheRunIsNotKept() async throws {
    func space(_ updatedAt: String) -> OfflineSpace {
      let item = SpaceIndexItem(
        id: "a1", title: "a1", summary: nil, coverURL: nil, updatedAt: updatedAt, locked: false, requestAccessURL: nil)
      return OfflineSpace(
        homeIsIndex: true,
        index: OfflineSpaceIndex(title: "Space", groups: [SpaceIndexGroup(label: "All", items: [item])], more: false))
    }
    backend.setSpace("sp", space("1"))
    backend.refuse("a1", OfflineRefusal.password)
    let library = await begun()
    let latch = Latch()
    defer { latch.open() }
    let backend = backend
    backend.onRead { _ in if backend.ids.last == "a1" { await latch.wait() } }
    library.save("sp", origin: origin)
    try await until { latch.arrivals == 1 }
    backend.setSpace("sp", space("2"))
    _ = await library.verify("sp", origin: origin)
    latch.open()
    await library.waitForSpaces()
    library.dismissSpace("sp", origin: origin)
    XCTAssertEqual(library.copy("sp", origin: origin)?.manifest.settledMembers ?? [:], [:])
    XCTAssertTrue(library.isIncomplete("sp", origin: origin))
  }

  func testRefusedMembersAreWrittenOverTheNewestListAndKeptByAnOlderWrite() async throws {
    func index(_ updatedAt: String) -> OfflineSpaceIndex {
      let items = ["a1", "a2"].map { id in
        SpaceIndexItem(
          id: id, title: id, summary: nil, coverURL: nil, updatedAt: id == "a1" ? updatedAt : "1", locked: false,
          requestAccessURL: nil)
      }
      return OfflineSpaceIndex(title: "Space", groups: [SpaceIndexGroup(label: "All", items: items)], more: false)
    }
    backend.setSpace("sp", OfflineSpace(homeIsIndex: true, index: index("1")))
    let library = await begun()
    library.save("sp", origin: origin)
    await library.waitForCaptures()
    await library.waitForSpaces()
    let old = try XCTUnwrap(library.copy("sp", origin: origin)?.manifest)
    let scope = try XCTUnwrap(stores.last).scope(for: account().session)
    var newer = old
    newer.index = index("2")
    newer.checkedAt = old.checkedAt.addingTimeInterval(60)
    try scope.update(newer, policy: scope.policy("sp"))
    let states: [String: OfflineMember] = ["a1": .refused(.password), "a2": .refused(.password)]
    let stored = try XCTUnwrap(try scope.settle(states, asked: index("1"), copyID: old.copyID))
    XCTAssertEqual(stored.index, index("2"))
    XCTAssertEqual(stored.checkedAt, newer.checkedAt)
    XCTAssertEqual(stored.settledMembers, ["a2": .password])
    try scope.update(newer, policy: scope.policy("sp"))
    let kept = try scope.load().manifests.first { $0.artifactID == "sp" }
    XCTAssertEqual(kept?.settledMembers, ["a2": .password])
  }

  func testRefusedMembersOfASavedListSurviveARelaunchUntilTheirRowChanges() async throws {
    func item(_ id: String, updatedAt: String = "1") -> SpaceIndexItem {
      SpaceIndexItem(
        id: id, title: id, summary: nil, coverURL: nil, updatedAt: updatedAt, locked: false, requestAccessURL: nil)
    }
    func space(_ items: [SpaceIndexItem]) -> OfflineSpace {
      OfflineSpace(
        homeIsIndex: true,
        index: OfflineSpaceIndex(title: "Space", groups: [SpaceIndexGroup(label: "All", items: items)], more: false))
    }
    backend.setSpace("sp", space([item("a1"), item("a2")]))
    backend.refuse("a2", OfflineRefusal.password)
    let library = await begun()
    library.save("sp", origin: origin)
    await library.waitForCaptures()
    await library.waitForSpaces()
    XCTAssertEqual(library.spaceSave("sp", origin: origin)?.phase, .finished)
    library.dismissSpace("sp", origin: origin)
    XCTAssertFalse(library.isIncomplete("sp", origin: origin))
    let again = await begun()
    XCTAssertFalse(again.isIncomplete("sp", origin: origin))
    backend.setSpace("sp", space([item("a1"), item("a2", updatedAt: "2")]))
    _ = await again.verify("sp", origin: origin)
    XCTAssertTrue(again.isIncomplete("sp", origin: origin))
  }

  func testAnOpeningHeardDuringACaptureIsItsDate() async throws {
    let latch = Latch()
    defer { latch.open() }
    let library = await begun()
    clock.advance(day)
    list(("art_1", day))
    let reads = backend.reads
    backend.onRead { if $0 == reads + 1 { await latch.wait() } }
    backend.setTime(clock.now)
    library.enterForeground()
    try await until { latch.arrivals == 1 }
    clock.advance(OfflineLibrary.recentInterval + 1)
    list(("art_1", 60))
    let later = clock.now.addingTimeInterval(-60)
    backend.setTime(clock.now)
    library.enterForeground()
    await library.waitForRecent()
    latch.open()
    await settle(library)
    XCTAssertEqual(library.kept("art_1", origin: origin), .until(later.addingTimeInterval(14 * day)))
  }

  func testARemovalWithoutAServerTimeBlocksEverythingOpenedBeforeTheNextConnection() async throws {
    list(("art_1", day))
    let library = await begun()
    XCTAssertEqual(ids(library), ["art_1"])
    for store in stores { store.flush() }
    backend.setRecent(.failure(OfflineFailure.unavailable))
    let offline = makeLibrary()
    offline.apply(OfflineNetwork(reachable: false))
    offline.begin(account())
    await offline.ready(origin)
    offline.remove("art_1", origin: origin)
    clock.advance(day)
    list(("art_1", 60))
    backend.setTime(clock.now)
    offline.apply(wifi)
    await settle(offline)
    XCTAssertNil(offline.copy("art_1", origin: origin))
    clock.advance(day)
    list(("art_1", 60))
    await syncAgain(offline)
    XCTAssertNotNil(offline.copy("art_1", origin: origin))
  }

  func testALateAnswerAfterARemovalSignOutOrSwitchOffSavesNothing() async throws {
    let stops: [(String, (OfflineLibrary) async -> Void)] = [
      ("remove", { [origin] in $0.remove("art_1", origin: origin) }),
      ("remove all", { [origin] in $0.removeAll(origin) }), ("sign-out", { [origin] in $0.end(origin: origin) }),
      ("switch", { [origin] library in await library.heard(false, library.ask(origin)) }),
      ("setting", { [origin] in $0.setSavesAutomatically(false, origin: origin) }),
      ("background", { $0.enterBackground() }), ("cellular", { [cellular] in $0.apply(cellular) }),
      ("low power", { [lowPower] library in
        lowPower.value = true
        library.powerChanged()
      }),
    ]
    for (name, stop) in stops {
      for duringList in [true, false] {
        list(("art_1", 60))
        backend.setTime(clock.now)
        let latch = Latch()
        defer { latch.open() }
        let reads = backend.reads
        if duringList {
          backend.onRecent { await latch.wait() }
        } else {
          backend.onRead { if $0 == reads + 2 { await latch.wait() } }
        }
        let library = makeLibrary()
        library.begin(account())
        await library.ready(origin)
        await library.heard(true, library.ask(origin))
        try await until { latch.arrivals == 1 }
        await stop(library)
        latch.open()
        await settle(library)
        XCTAssertNil(library.copy("art_1", origin: origin), "\(name) \(duringList)")
        backend.onRecent(nil)
        backend.onRead(nil)
        lowPower.value = false
        library.end(origin: origin)
        for store in stores { store.flush() }
        defaults.removePersistentDomain(forName: suite)
      }
    }
  }

  func testAListOfOneAccountNeverReachesAnother() async throws {
    list(("art_1", 60))
    let latch = Latch()
    defer { latch.open() }
    backend.onRecent { await latch.wait() }
    let library = makeLibrary()
    library.begin(account())
    await library.ready(origin)
    await library.heard(true, library.ask(origin))
    try await until { latch.arrivals == 1 }
    library.end(origin: origin)
    backend.onRecent(nil)
    backend.setRecent(.failure(OfflineFailure.denied))
    _ = await begun(library, account: account(email: "b@example.com", tokenID: "tok-2"))
    latch.open()
    await settle(library)
    XCTAssertTrue(library.copies(origin: origin).isEmpty)
  }

  func testAServerWithoutTheListIsAskedHourlyAndReadingInTheAppStillWorks() async throws {
    for failure in [OfflineFailure.denied, .unreadable] {
      backend.setRecent(.failure(failure))
      let library = await begun()
      let asked = backend.recentReads
      await syncAgain(library)
      XCTAssertEqual(backend.recentReads, asked)
      XCTAssertNil(library.activity("art_1", origin: origin))
      await read(library, "art_1")
      XCTAssertEqual(ids(library), ["art_1"])
      clock.advance(OfflineLibrary.checkInterval)
      library.enterForeground()
      await settle(library)
      XCTAssertEqual(backend.recentReads, asked + 1)
      library.end(origin: origin)
      for store in stores { store.flush() }
    }
  }

  func testWhetherSavingIsOfferedIsLearnedFromOneListedArtifact() async throws {
    list(("art_0", 10), ("art_1", 60))
    backend.refuse("art_0", OfflineFailure.denied)
    let learns = await begun(offered: nil)
    XCTAssertEqual(learns.offered(origin), true)
    XCTAssertEqual(ids(learns), ["art_1"])
    learns.end(origin: origin)
    for store in stores { store.flush() }
    for value in [JSONValue.bool(false), nil] {
      backend.set("offline_copies", value)
      let refused = await begun(offered: nil)
      XCTAssertTrue(refused.copies(origin: origin).isEmpty)
      XCTAssertTrue(refused.offered(origin) != true)
      refused.end(origin: origin)
      for store in stores { store.flush() }
    }
  }

  func testARefusedListedArtifactRestsAndTheOthersFollow() async throws {
    list(("art_denied", 10), ("art_1", 60))
    backend.refuse("art_denied", OfflineFailure.denied)
    let library = await begun()
    XCTAssertEqual(ids(library), ["art_1"])
    let asked = backend.ids.filter { $0 == "art_denied" }.count
    await syncAgain(library)
    XCTAssertEqual(backend.ids.filter { $0 == "art_denied" }.count, asked)
    backend.refuse("art_1", OfflineFailure.denied)
    _ = await library.verify("art_1", origin: origin)
    XCTAssertNil(library.copy("art_1", origin: origin))
  }

  func testAWholeCopyGainsANewPageAndAPageReadOnMobileDataBecomesWhole() async throws {
    let library = await begun()
    library.apply(cellular)
    backend.setPages([("pg_1", 1)])
    serve("pg_1", version: 1)
    await read(library, "art_1")
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.isWhole, false)
    list(("art_1", 60))
    library.apply(wifi)
    await syncAgain(library)
    let whole = try XCTUnwrap(library.copy("art_1", origin: origin)?.manifest)
    XCTAssertTrue(whole.isWhole)
    XCTAssertEqual(whole.documents.map(\.pageID), [nil, "pg_1"])
    XCTAssertEqual(whole.allGaps, [:])
    backend.setPages([("pg_1", 1), ("pg_2", 1)])
    serve("pg_2", version: 1)
    clock.advance(OfflineLibrary.checkInterval + 1)
    let check = await library.verify("art_1", origin: origin)
    XCTAssertEqual(check, .outdated)
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.documents.map(\.pageID), [nil, "pg_1", "pg_2"])
  }

  func testACopyWhoseSharingChangedIsSavedAgainByItselfOnlyInTheForegroundWithoutMeteredData() async throws {
    let library = await begun()
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    backend.set("share_generation", .number(2))
    library.enterBackground()
    let background = await library.verify("art_1", origin: origin)
    XCTAssertEqual(background, .suspended)
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .suspended)
    XCTAssertNil(library.activity("art_1", origin: origin))
    library.enterForeground()
    library.apply(cellular)
    await library.verifyDue()
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .suspended)
    var woken = 0
    library.onEligible = { woken += 1 }
    library.apply(wifi)
    XCTAssertEqual(woken, 1)
    await library.verifyDue()
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.kind, .manual)
  }

  func testOnlyReadableAccessibleDocumentsOfTheListCount() throws {
    func row(_ id: String, _ extra: [String: JSONValue] = [:]) -> JSONValue {
      .object(
        ["artifact_id": .string(id), "last_opened_at": .string("2026-11-20T10:00:00.123456Z"), "accessible": .bool(true)]
          .merging(extra) { $1 })
    }
    let value = JSONValue.object([
      "items": .array([
        row("art_1"), row("art_1"), row("art_2", ["accessible": .bool(false)]), row("../x"),
        row("art_3", ["data_mode": .string("viewer")]), row("art_4", ["content_kind": .string("sheet")]),
        row("art_5", ["status": .string("trashed")]), row("art_6", ["last_opened_at": .string("soon")]),
        row("art_7", ["data_mode": .string("none"), "content_kind": .string("document")]),
      ])
    ])
    XCTAssertEqual(try OfflineRecentList.decode(value).items.map(\.artifactID), ["art_1", "art_7"])
    XCTAssertThrowsError(try OfflineRecentList.decode(.object([:])))
  }
}
