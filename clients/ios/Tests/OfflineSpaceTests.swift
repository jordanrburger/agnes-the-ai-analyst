import AgnesCore
import XCTest

@testable import AgnesPhone

@MainActor
final class OfflineSpaceTests: XCTestCase {
  private let origin = "https://agnes.example.com"
  private var root: URL!
  private var clock = OfflineArtifactTests.TestDate()
  private var backend = FakeOfflineBackend()
  private var fetcher = FakeFetcher()
  private var stores: [OfflineStore] = []
  private var spaceBudget = OfflineSpaceSave.budget

  override func setUp() async throws {
    root = FileManager.default.temporaryDirectory.appendingPathComponent("offline-\(UUID().uuidString)")
    clock = OfflineArtifactTests.TestDate()
    backend = FakeOfflineBackend()
    fetcher = FakeFetcher()
    fetcher.answer("/p/share1/v/3/embed", Data("<p>home</p>".utf8), type: "text/html")
    backend.setSpace("sp", space(["a1", "a2", "a3"], locked: ["l1"]))
  }

  override func tearDown() async throws {
    for store in stores { store.flush() }
    stores = []
    try? FileManager.default.removeItem(at: root)
  }

  private func space(_ members: [String], locked: [String] = [], isIndex: Bool = true, more: Bool = false) -> OfflineSpace {
    func item(_ id: String, _ locked: Bool) -> SpaceIndexItem {
      SpaceIndexItem(
        id: id, title: "Title \(id)", summary: nil, coverURL: nil, updatedAt: nil, locked: locked, requestAccessURL: nil)
    }
    let items = members.map { item($0, false) } + locked.map { item($0, true) }
    return OfflineSpace(
      homeIsIndex: isIndex,
      index: OfflineSpaceIndex(title: "Space", groups: [SpaceIndexGroup(label: nil, items: items)], more: more))
  }

  private func makeLibrary() -> OfflineLibrary {
    for store in stores { store.flush() }
    let store = OfflineStore(root: root)
    stores.append(store)
    let clock = clock
    let backend = backend
    let fetcher = fetcher
    return OfflineLibrary(
      store: store, device: OfflineDevice(now: { clock.now }, hasPasscode: { true }, freeBytes: { 1 << 40 }),
      backend: { _ in backend }, fetcher: { fetcher }, replay: { _ in .complete }, lowPower: { false }, spaceBudget: spaceBudget)
  }

  private func begun() async -> OfflineLibrary {
    let library = makeLibrary()
    let session = AuthSession(
      origin: origin, token: "pat-secret", tokenID: "tok", email: "a@example.com", expiresAt: nil)
    library.begin(Account(session: session, credential: "c"))
    await library.ready(origin)
    await library.heard(true, library.ask(origin))
    return library
  }

  private func settle(_ library: OfflineLibrary) async {
    await library.waitForSpaces()
    await library.waitForCaptures()
    await library.waitForSpaces()
  }

  private func saveSpace(_ library: OfflineLibrary) async {
    library.saveSpace("sp", origin: origin)
    await settle(library)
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

  private func state(_ library: OfflineLibrary) -> OfflineSpaceSave? { library.spaceSave("sp", origin: origin) }

  private func kept(_ library: OfflineLibrary) -> Set<String> {
    Set(library.copies(origin: origin).map(\.manifest.artifactID))
  }

  func testASpaceIsSavedWithItsListAndEveryReadableMemberAndNamesTheRest() async throws {
    backend.refuse("a2", OfflineFailure.denied)
    backend.set("head_version", .number(3))
    let library = await begun()
    await saveSpace(library)
    let save = try XCTUnwrap(state(library))
    XCTAssertEqual(save.phase, .finished)
    XCTAssertEqual([save.saved, save.total], [2, 3])
    XCTAssertEqual(save.excluded.map(\.item.id), ["a2", "l1"])
    XCTAssertEqual(save.excluded.first?.reason, .denied)
    XCTAssertEqual(kept(library), ["sp", "a1", "a3"])
    XCTAssertEqual(library.copy("a1", origin: origin)?.manifest.kind, .manual)
    let relaunched = await begun()
    XCTAssertEqual(relaunched.index("sp", origin: origin)?.members.map(\.id), ["a1", "a2", "a3"])
    XCTAssertEqual(relaunched.copy("sp", origin: origin)?.manifest.documents, [])
    XCTAssertNil(relaunched.copy("sp", origin: origin)?.manifest.landing)
    let route = relaunched.route(for: ArtifactLink(ref: .id("sp")), origin: origin)
    XCTAssertEqual(route?.spaceIndex, true)
    let fallback = OfflineFallback(sleep: { _ in })
    let attempt = await fallback.begin(
      relaunched, artifactID: "sp", origin: origin, pageID: nil, pinned: nil, patient: true)
    XCTAssertTrue(fallback.failed(attempt, APIError.transport("gone")))
    XCTAssertEqual(fallback.index?.members.count, 3)
    XCTAssertNil(fallback.content)
    fallback.close()
    XCTAssertFalse(fallback.showsSaved)
  }

  func testASpaceInsideASpaceIsNamedAndNeverFollowed() async throws {
    backend.setSpace("a2", space(["b1"]))
    let library = await begun()
    await saveSpace(library)
    XCTAssertEqual(state(library)?.excluded.first?.reason, .space)
    XCTAssertEqual(kept(library), ["sp", "a1", "a3"])
  }

  func testALostConnectionStopsWithWhatIsSavedAndTheRestContinuesLater() async throws {
    backend.refuse("a2", OfflineFailure.unavailable)
    let library = await begun()
    await saveSpace(library)
    XCTAssertEqual(state(library)?.phase, .stopped(.offline))
    XCTAssertEqual(state(library)?.saved, 1)
    XCTAssertEqual(kept(library), ["sp", "a1"])
    let copy = library.copy("a1", origin: origin)?.manifest.copyID
    backend.refuse("a2", nil)
    let relaunched = await begun()
    await saveSpace(relaunched)
    XCTAssertEqual(state(relaunched)?.phase, .finished)
    XCTAssertEqual(state(relaunched)?.saved, 3)
    XCTAssertEqual(relaunched.copy("a1", origin: origin)?.manifest.copyID, copy)
  }

  func testStoppingSigningOutOrTurningOffDuringAMemberSavesNothingMore() async throws {
    let acts: [(OfflineLibrary) async -> Void] = [
      { [origin] in $0.stopSpace("sp", origin: origin) }, { [origin] in $0.end(origin: origin) },
      { [origin] in await $0.heard(false, $0.ask(origin)) },
    ]
    for (number, act) in acts.enumerated() {
      let library = await begun()
      let gate = Pass()
      defer { gate.open() }
      let ids = { [backend] in backend.ids }
      backend.onRead { _ in if ids().last == "a2" { await gate.wait() } }
      library.saveSpace("sp", origin: origin)
      try await until { gate.arrived }
      XCTAssertTrue(gate.arrived)
      await act(library)
      gate.open()
      await settle(library)
      for store in stores { store.flush() }
      XCTAssertFalse(backend.ids.contains("a3"))
      XCTAssertEqual(kept(library), number == 0 ? ["sp", "a1"] : [])
      XCTAssertEqual(state(library)?.phase, number == 0 ? .stopped(nil) : nil)
      library.end(origin: origin)
      for store in stores { store.flush() }
    }
  }

  private final class Pass: @unchecked Sendable {
    private let lock = NSLock()
    private var waiting: [CheckedContinuation<Void, Never>] = []
    private var opened = false
    private var reached = false
    var arrived: Bool { lock.withLock { reached } }
    func wait() async {
      await withCheckedContinuation { continuation in
        let now = lock.withLock { () -> Bool in
          reached = true
          if !opened { waiting.append(continuation) }
          return opened
        }
        if now { continuation.resume() }
      }
    }
    func open() {
      let held = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
        opened = true
        defer { waiting = [] }
        return waiting
      }
      for continuation in held { continuation.resume() }
    }
  }

  func testSavingARevokedSpaceAgainRemovesItsListAndKeepsItsMembers() async throws {
    let library = await begun()
    await saveSpace(library)
    backend.refuse("sp", OfflineFailure.denied)
    await saveSpace(library)
    XCTAssertEqual(state(library)?.phase, .stopped(.denied))
    XCTAssertEqual(kept(library), ["a1", "a2", "a3"])
    let relaunched = await begun()
    XCTAssertNil(relaunched.index("sp", origin: origin))
  }

  func testStoppingWhileTheListItselfIsSavedStartsNothingAgain() async throws {
    let library = await begun()
    let gate = Pass()
    defer { gate.open() }
    backend.onRead { count in if count == 3 { await gate.wait() } }
    library.saveSpace("sp", origin: origin)
    try await until { gate.arrived }
    XCTAssertTrue(gate.arrived)
    library.stopSpace("sp", origin: origin)
    gate.open()
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .stopped(nil))
    XCTAssertEqual(Set(backend.ids), ["sp"])
    XCTAssertEqual(kept(library), [])
    backend.onRead(nil)
    await saveSpace(library)
    let before = library.copy("sp", origin: origin)?.manifest.copyID
    XCTAssertNotNil(before)
  }

  func testSwipingASpaceOnAMeteredNetworkAsksBeforeAnyOfItsPagesIsDownloaded() async throws {
    backend.setPages([("pg_1", 1)])
    fetcher.answer("/p/share1/pages/pg_1/v/1/embed", Data("<p>page</p>".utf8), type: "text/html")
    let library = await begun()
    library.apply(OfflineNetwork(expensive: true))
    library.save("sp", origin: origin, asking: true)
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .asking(.metered))
    XCTAssertEqual(fetcher.requests, [])
    XCTAssertEqual(kept(library), [])
    XCTAssertNil(library.activity("sp", origin: origin))
    library.saveSpace("sp", origin: origin, accepting: .metered)
    await settle(library)
    XCTAssertEqual(library.copy("sp", origin: origin)?.manifest.documents.map(\.pageID), ["pg_1"])
  }

  func testANetworkThatBecomesMeteredBeforeTheListIsSavedAsksFirst() async throws {
    let library = await begun()
    let gate = Pass()
    defer { gate.open() }
    backend.onRead { count in if count == 1 { await gate.wait() } }
    library.saveSpace("sp", origin: origin)
    try await until { gate.arrived }
    library.apply(OfflineNetwork(expensive: true))
    gate.open()
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .asking(.metered))
    XCTAssertEqual(fetcher.requests, [])
  }

  func testTheRestRightAfterStopWaitsAndAnUnchangedListIsNotSavedAgain() async throws {
    let library = await begun()
    let gate = Pass()
    defer { gate.open() }
    let ids = { [backend] in backend.ids }
    backend.onRead { _ in if ids().last == "a2" { await gate.wait() } }
    library.saveSpace("sp", origin: origin)
    try await until { gate.arrived }
    let list = library.copy("sp", origin: origin)?.manifest.copyID
    library.stopSpace("sp", origin: origin)
    library.saveSpace("sp", origin: origin)
    XCTAssertEqual(state(library)?.phase, .running)
    backend.onRead(nil)
    gate.open()
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .finished)
    XCTAssertEqual(state(library)?.saved, 3)
    XCTAssertEqual(kept(library), ["sp", "a1", "a2", "a3"])
    XCTAssertEqual(library.copy("sp", origin: origin)?.manifest.copyID, list)
  }

  func testTheSpaceItselfIsNoMemberAndALockedRowKeepsItsTitleOnly() async throws {
    backend.setSpace("sp", space(["sp", "a1"]))
    let library = await begun()
    await saveSpace(library)
    XCTAssertEqual(state(library)?.total, 1)
    XCTAssertEqual(state(library)?.excluded.count, 0)
    let row = SpaceIndexItem(
      id: "l", title: "Title", summary: "s", coverURL: "/c", updatedAt: "2026", locked: true, requestAccessURL: "https://x")
    XCTAssertEqual(
      row.stored,
      SpaceIndexItem(
        id: "l", title: "Title", summary: nil, coverURL: nil, updatedAt: nil, locked: true, requestAccessURL: nil))
  }

  func testSavingASpaceHearsTheSwitchOffAndAMissingFieldDeletesNothing() async throws {
    let library = await begun()
    await saveSpace(library)
    backend.set("offline_copies", nil)
    await saveSpace(library)
    XCTAssertEqual(state(library)?.phase, .stopped(.notOffered))
    XCTAssertEqual(kept(library), ["sp", "a1", "a2", "a3"])
    XCTAssertNil(library.offered(origin))
    backend.set("offline_copies", .bool(true))
    await library.heard(true, library.ask(origin))
    backend.set("offline_copies", .bool(false))
    await saveSpace(library)
    XCTAssertEqual(kept(library), [])
    XCTAssertEqual(library.offered(origin), false)
    let relaunched = await begun()
    XCTAssertEqual(kept(relaunched), [])
  }

  func testRemovingTheListKeepsItsArtifacts() async throws {
    let library = await begun()
    library.save("other", origin: origin)
    await settle(library)
    await saveSpace(library)
    library.remove("sp", origin: origin)
    XCTAssertEqual(kept(library), ["a1", "a2", "a3", "other"])
    XCTAssertNil(state(library))
    let relaunched = await begun()
    XCTAssertEqual(kept(relaunched), ["a1", "a2", "a3", "other"])
  }

  func testRemovingTheListStopsARunningSave() async throws {
    let library = await begun()
    let gate = Pass()
    defer { gate.open() }
    let ids = { [backend] in backend.ids }
    backend.onRead { _ in if ids().last == "a2" { await gate.wait() } }
    library.saveSpace("sp", origin: origin)
    try await until { gate.arrived }
    library.remove("sp", origin: origin)
    gate.open()
    await settle(library)
    XCTAssertEqual(kept(library), ["a1"])
    XCTAssertFalse(backend.ids.contains("a3"))
    XCTAssertNil(state(library))
  }

  func testAnArtifactThatIsTooLargeItselfIsNamedAndTheRestIsSaved() async throws {
    backend.setPages([("pg_1", 1)])
    let library = await begun()
    fetcher.fail("/p/share1/pages/pg_1/v/1/embed", OfflineFetchError.tooLarge)
    backend.setSpace("sp", space(["a1", "a2"], isIndex: false))
    await saveSpace(library)
    XCTAssertEqual(state(library)?.phase, .finished)
    XCTAssertEqual(state(library)?.excluded.map(\.reason), [.tooLarge, .tooLarge])
    fetcher.fail("/p/share1/pages/pg_1/v/1/embed", nil)
    backend.setPages([])
    await saveSpace(library)
    XCTAssertEqual(kept(library), ["a1", "a2"])
  }

  func testASpentBudgetIsItsOwnRefusalAndAnOversizedRequestIsNot() async throws {
    fetcher.answer("/big", Data(count: 20), type: "text/html")
    let url = try XCTUnwrap(URL(string: "https://reader.example.com/big"))
    for (shares, expected) in [(true, OfflineRefusal.budget), (false, .tooLarge)] {
      let budget = OfflineBudget(fetcher, limit: 10, expensive: false, reports: true, sharesBudget: shares)
      for _ in 0..<2 {
        do {
          _ = try await budget.fetch(OfflineRequest(url: url, limit: 100, types: ["text/html"]))
          XCTFail("fetched")
        } catch {
          XCTAssertEqual(error as? OfflineRefusal, expected)
        }
      }
    }
    fetcher.fail("/big", OfflineFetchError.tooLarge)
    do {
      _ = try await OfflineBudget(fetcher, limit: 10, expensive: false, reports: true, sharesBudget: true)
        .fetch(OfflineRequest(url: url, limit: 5, types: ["text/html"]))
      XCTFail("fetched")
    } catch {
      XCTAssertEqual(error as? OfflineFetchError, .tooLarge)
    }
  }

  func testAPageOfASavedListLeadsBackToTheList() async throws {
    backend.setPages([("pg_1", 1)])
    fetcher.answer("/p/share1/pages/pg_1/v/1/embed", Data("<p>page</p>".utf8), type: "text/html")
    let library = await begun()
    await saveSpace(library)
    let manifest = try XCTUnwrap(library.copy("sp", origin: origin)?.manifest)
    for home in [nil, "home", "ap_home"] as [String?] {
      XCTAssertEqual(
        OfflineLink.of(.showPage(home, fragment: nil, version: nil), manifest: manifest),
        .page(nil, fragment: nil, version: nil))
      XCTAssertEqual(OfflineLink.of(.showPage(home, fragment: nil, version: 3), manifest: manifest), .notSaved)
    }
    let fallback = OfflineFallback(sleep: { _ in })
    let attempt = await fallback.begin(
      library, artifactID: "sp", origin: origin, pageID: nil, pinned: nil, patient: true)
    XCTAssertTrue(fallback.failed(attempt, APIError.transport("gone")))
    XCTAssertNotNil(fallback.index)
    XCTAssertTrue(fallback.showPage("pg_1"))
    XCTAssertEqual(fallback.content?.document.pageID, "pg_1")
    XCTAssertNil(fallback.index)
    XCTAssertTrue(fallback.showPage(nil))
    XCTAssertNil(fallback.content)
    XCTAssertNil(fallback.reader)
    XCTAssertEqual(fallback.index?.members.count, 3)
    fallback.close()
  }

  func testTheMemberThatWouldPassTheBudgetIsStoppedBeforeItsCommitAndAsked() async throws {
    let page = Data("<p>home</p>".utf8)
    spaceBudget = page.count * 2 + 1
    backend.setSpace("sp", space(["a1", "a2"]))
    let library = await begun()
    await saveSpace(library)
    XCTAssertEqual(state(library)?.phase, .finished)
    backend.setSpace("sp", space(["a1", "a2", "a3"]))
    spaceBudget = page.count * 3 - 1
    let next = await begun()
    await saveSpace(next)
    XCTAssertEqual(state(next)?.phase, .asking(.size(spaceBudget)))
    XCTAssertEqual(kept(next), ["sp", "a1", "a2"])
    XCTAssertEqual(state(next)?.states["a3"], .waiting)
    XCTAssertNil(next.activity("a3", origin: origin))
    next.saveSpace("sp", origin: origin, accepting: .size(spaceBudget))
    await settle(next)
    XCTAssertEqual(state(next)?.phase, .finished)
    XCTAssertEqual(kept(next), ["sp", "a1", "a2", "a3"])
  }

  func testAMemberNeverUsesMeteredDataWithoutConsentAlsoWhenTheNetworkSwitchesMeanwhile() async throws {
    let library = await begun()
    await saveSpace(library)
    XCTAssertFalse(fetcher.allowsMetered.isEmpty)
    XCTAssertFalse(fetcher.allowsMetered.contains(true))
    library.remove("sp", origin: origin)
    for id in ["a1", "a2", "a3"] { library.remove(id, origin: origin) }
    fetcher.fail(
      "/p/share1/v/3/embed",
      URLError(.notConnectedToInternet, userInfo: [NSURLErrorNetworkUnavailableReasonKey: 1]))
    await saveSpace(library)
    XCTAssertEqual(state(library)?.phase, .asking(.metered))
    XCTAssertEqual(kept(library), ["sp"])
    fetcher.fail("/p/share1/v/3/embed", nil)
    let gate = Pass()
    defer { gate.open() }
    let reads = backend.reads
    backend.onRead { count in if count == reads + 1 { await gate.wait() } }
    library.save("a9", origin: origin)
    try await until { gate.arrived }
    library.saveSpace("sp", origin: origin)
    try await until { self.state(library)?.states["a1"] == .saving }
    let requests = fetcher.requests.count
    library.apply(OfflineNetwork(expensive: true))
    gate.open()
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .asking(.metered))
    XCTAssertEqual(fetcher.requests.count, requests + 1)
    XCTAssertEqual(kept(library), ["sp", "a9"])
  }

  func testAPasswordMetWhileSavingAgainRemovesTheListAtOnceAndKeepsTheMembers() async throws {
    let library = await begun()
    await saveSpace(library)
    for (key, value) in [("password_active", JSONValue.bool(true)), ("status", .string("trashed"))] {
      backend.set(key, value)
      await saveSpace(library)
      XCTAssertNil(library.index("sp", origin: origin))
      XCTAssertEqual(kept(library), ["a1", "a2", "a3"])
      backend.set("password_active", .bool(false))
      backend.set("status", .string("final"))
      await saveSpace(library)
      XCTAssertNotNil(library.index("sp", origin: origin))
    }
  }

  func testAMeteredNetworkAsksFirstAndTheSizeQuestionComesBeforeTheNextMember() async throws {
    let library = await begun()
    library.apply(OfflineNetwork(expensive: true))
    await saveSpace(library)
    XCTAssertEqual(state(library)?.phase, .asking(.metered))
    XCTAssertEqual(backend.reads, 0)
    library.saveSpace("sp", origin: origin, accepting: .metered)
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .finished)
    XCTAssertTrue(fetcher.allowsMetered.allSatisfy { $0 })
    var save = OfflineSpaceSave(index: space(Array(repeating: "x", count: 100)).index)
    XCTAssertNil(save.question(sizes: [1 << 20, 1 << 20], list: 0, metered: false))
    XCTAssertEqual(save.question(sizes: [6 << 20, 6 << 20, 6 << 20], list: 0, metered: false), .size(600 << 20))
    XCTAssertEqual(save.question(sizes: [501 << 20], list: 0, metered: false), .size(501 << 20))
    save.acceptsSize = true
    XCTAssertNil(save.question(sizes: [501 << 20], list: 0, metered: false))
  }

  func testACheckRefreshesTheListAndADeniedSpaceLeavesItsMembers() async throws {
    let library = await begun()
    await saveSpace(library)
    backend.setSpace("sp", space(["a1"], more: true))
    clock.advance(OfflineLibrary.checkInterval + 1)
    let current = await library.verify("sp", origin: origin)
    XCTAssertEqual(current, .current)
    XCTAssertEqual(library.index("sp", origin: origin)?.members.map(\.id), ["a1"])
    XCTAssertEqual(library.index("sp", origin: origin)?.more, true)
    backend.refuse("sp", OfflineFailure.denied)
    clock.advance(OfflineLibrary.checkInterval + 1)
    let removed = await library.verify("sp", origin: origin)
    XCTAssertEqual(removed, .removed)
    XCTAssertEqual(kept(library), ["a1", "a2", "a3"])
  }

  func testASpaceWithoutAVersionIsSavedAndOneWithAWrittenHomeSavesNoMembers() async throws {
    backend.set("head_version", .null)
    let library = await begun()
    library.save("sp", origin: origin)
    await settle(library)
    XCTAssertNotNil(library.copy("sp", origin: origin)?.manifest.index)
    XCTAssertEqual(state(library)?.excluded.prefix(3).map(\.reason), [.noVersion, .noVersion, .noVersion])
    backend.set("head_version", .number(3))
    backend.setSpace("sp", space(["a1"], isIndex: false))
    library.remove("sp", origin: origin)
    for id in ["a1", "a2", "a3"] { library.remove(id, origin: origin) }
    await saveSpace(library)
    XCTAssertEqual(kept(library), [])
    XCTAssertEqual(state(library)?.phase, .stopped(.changed))
  }

  func testAMemberThatFailedForNowKeepsSaveForOfflineAndOneThatCannotBeSavedDoesNot() async throws {
    for (refusal, offers) in [(OfflineRefusal.changed, true), (.superseded, true), (.reader, true), (.password, false), (.sheet, false)] {
      backend.refuse("a2", OfflineFailure.refused(refusal))
      let library = await begun()
      await saveSpace(library)
      XCTAssertEqual(state(library)?.phase, .finished)
      XCTAssertEqual(state(library)?.states["a2"], .refused(refusal))
      XCTAssertEqual(library.isIncomplete("sp", origin: origin), offers)
      library.removeAll(origin)
    }
  }

  func testContinuingASpaceWhoseHomeBecameAWrittenPageSavesOnlyThatPage() async throws {
    let gate = Pass()
    defer { gate.open() }
    let library = await begun()
    let ids = { [backend] in backend.ids }
    backend.onRead { _ in if ids().last == "a1" { await gate.wait() } }
    library.saveSpace("sp", origin: origin)
    try await until { gate.arrived }
    library.stopSpace("sp", origin: origin)
    backend.onRead(nil)
    gate.open()
    await settle(library)
    XCTAssertEqual(kept(library), ["sp"])
    fetcher.answer("/p/share1/v/3/embed", Data("<video src=\"/m.mp4\"></video>".utf8), type: "text/html")
    backend.setSpace("sp", space(["a1", "a2"], isIndex: false))
    library.continueSpace("sp", origin: origin)
    await settle(library)
    XCTAssertEqual(kept(library), ["sp"])
    let copy = try XCTUnwrap(library.copy("sp", origin: origin))
    XCTAssertNil(copy.manifest.index)
    XCTAssertEqual(copy.manifest.documents.map(\.version), [3])
    XCTAssertTrue(copy.manifest.isPartial)
    XCTAssertNil(state(library))
  }

  func testContinuingAskedOnMobileDataKeepsTheConsentThroughTheOrdinarySave() async throws {
    let library = await begun()
    library.apply(OfflineNetwork(expensive: true))
    library.save("sp", origin: origin, asking: true)
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .asking(.metered))
    library.continueSpace("sp", origin: origin, accepting: .metered)
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .finished)
    XCTAssertEqual(kept(library), ["sp", "a1", "a2", "a3"])
  }

  func testLeavingWhileAContinuedSpaceIsLookedUpNeverStartsItsMembers() async throws {
    let acts: [(OfflineLibrary) -> Void] = [
      { [origin] in $0.dismissSpace("sp", origin: origin) }, { [origin] in $0.stopSpace("sp", origin: origin) },
      { [origin] in OfflineRowAction.stop.perform("sp", origin: origin, library: $0) },
    ]
    for (number, act) in acts.enumerated() {
      let library = await begun()
      library.apply(OfflineNetwork(expensive: true))
      library.saveSpace("sp", origin: origin)
      await settle(library)
      XCTAssertEqual(state(library)?.phase, .asking(.metered))
      library.apply(OfflineNetwork())
      let gate = Pass()
      defer { gate.open() }
      backend.onRead { _ in await gate.wait() }
      library.continueSpace("sp", origin: origin, accepting: .metered)
      XCTAssertEqual(state(library)?.phase, .running)
      try await until { gate.arrived }
      act(library)
      XCTAssertEqual(state(library)?.phase, number == 0 ? nil : .stopped(nil))
      XCTAssertNil(library.activity("sp", origin: origin))
      backend.onRead(nil)
      gate.open()
      await settle(library)
      XCTAssertEqual(kept(library), [])
      XCTAssertFalse(backend.ids.contains("a1"))
      XCTAssertEqual(state(library)?.phase, number == 0 ? nil : .stopped(nil))
      library.end(origin: origin)
      for store in stores { store.flush() }
    }
  }

  func testAContinuedSpaceThatCannotBeLookedUpStopsWithTheReason() async throws {
    let library = await begun()
    library.apply(OfflineNetwork(expensive: true))
    library.saveSpace("sp", origin: origin)
    await settle(library)
    backend.refuse("sp", OfflineFailure.unavailable)
    library.apply(OfflineNetwork())
    library.continueSpace("sp", origin: origin, accepting: .metered)
    XCTAssertEqual(state(library)?.phase, .running)
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .stopped(.offline))
    backend.refuse("sp", nil)
    library.continueSpace("sp", origin: origin)
    await settle(library)
    XCTAssertEqual(state(library)?.phase, .finished)
    XCTAssertEqual(kept(library), ["sp", "a1", "a2", "a3"])
  }

  func testASpaceIsNeverSavedByItself() async throws {
    let library = await begun()
    library.saveRead(OfflineRead(artifactID: "sp", pageID: nil, version: 3), origin: origin)
    await settle(library)
    XCTAssertEqual(kept(library), [])
    XCTAssertNil(state(library))
  }
}
