import AgnesCore
import WebKit
import XCTest

@testable import AgnesPhone

@MainActor
final class OfflineCommentsTests: XCTestCase {
  private let origin = "https://agnes.example.com"
  private let other = "https://other.example.com"
  private var root: URL!
  private var drafts: CommentDraftStore!
  private var clock = OfflineArtifactTests.TestDate()
  private var backend = FakeOfflineBackend()
  private var fetcher = FakeFetcher()
  private var stores: [OfflineStore] = []
  private let free = Free()
  private var limits = OfflineShelfLimits()
  private let lowPower = Free(0)

  override func setUp() async throws {
    root = FileManager.default.temporaryDirectory.appendingPathComponent("offline-\(UUID().uuidString)")
    drafts = CommentDraftStore(root: root.appendingPathComponent("drafts"))
    clock = OfflineArtifactTests.TestDate()
    backend = FakeOfflineBackend()
    fetcher = FakeFetcher()
    serve(nil, version: 3)
  }

  override func tearDown() async throws {
    for store in stores { store.flush() }
    stores = []
    try? FileManager.default.removeItem(at: root)
  }

  private func serve(_ page: String?, version: Int) {
    let path = page.map { "/p/share1/pages/\($0)/v/\(version)/embed" } ?? "/p/share1/v/\(version)/embed"
    fetcher.answer(path, Data("<p>Costs fall in \(page ?? "home").</p>".utf8), type: "text/html")
  }

  private func session(_ origin: String? = nil, email: String = "a@example.com") -> AuthSession {
    AuthSession(origin: origin ?? self.origin, token: "pat-secret", tokenID: "tok", email: email, expiresAt: nil)
  }

  private func makeLibrary() -> OfflineLibrary {
    for store in stores { store.flush() }
    let store = OfflineStore(root: root.appendingPathComponent("copies"))
    stores.append(store)
    let clock = clock
    let backend = backend
    let fetcher = fetcher
    let free = free
    let lowPower = lowPower
    return OfflineLibrary(
      store: store, device: OfflineDevice(now: { clock.now }, hasPasscode: { true }, freeBytes: { free.bytes }),
      backend: { _ in backend }, fetcher: { fetcher }, replay: { _ in .complete }, lowPower: { lowPower.bytes > 0 }, limits: limits)
  }

  private func begun(_ library: OfflineLibrary? = nil, _ session: AuthSession? = nil) async -> OfflineLibrary {
    let library = library ?? makeLibrary()
    let account = Account(session: session ?? self.session(), credential: UUID().uuidString)
    library.begin(account)
    await library.ready(account.origin)
    await library.heard(true, library.ask(account.origin))
    return library
  }

  private func save(_ library: OfflineLibrary, _ id: String = "art_1", origin: String? = nil) async {
    library.save(id, origin: origin ?? self.origin)
    await library.waitForCaptures()
    await library.waitForComments()
  }

  private func stored(_ library: OfflineLibrary, page: String? = nil, origin: String? = nil) async -> OfflineCommentPage? {
    await library.comments("art_1", pageID: page, origin: origin ?? self.origin)
  }

  private func check(_ library: OfflineLibrary) async {
    clock.advance(OfflineLibrary.checkInterval + 1)
    await library.verify("art_1", origin: origin)
    await library.waitForCaptures()
    await library.waitForComments()
  }

  private func ids(_ page: OfflineCommentPage?) -> [String]? { page?.listing.threads.map(\.id) }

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

  private func target(_ version: Int = 3, page: String? = nil) -> CommentTarget {
    CommentTarget(artifactID: "art_1", artifactTitle: "Plan", pageID: page, pageTitle: "Home Page", version: version)
  }

  private func model(
    _ library: OfflineLibrary, page: String? = nil, drafts scope: CommentDraftScope? = nil
  ) -> ArtifactCommentsModel {
    let origin = origin
    return ArtifactCommentsModel(
      target: target(page: page), backend: OfflineCommentsBackend(), drafts: scope ?? drafts.scope(for: session()),
      readSaved: { await library.comments("art_1", pageID: page, origin: origin) }, marksShownVersion: true,
      onUnauthorized: {})
  }

  private func live(_ comments: FakeComments, version: Int = 3) -> ArtifactCommentsModel {
    ArtifactCommentsModel(
      target: target(version), backend: comments, drafts: drafts.scope(for: session()), onUnauthorized: {})
  }

  private let denied = OfflineFailure.denied

  func testThreadsOfEachPageAreStoredWithTheCopyAndSurviveARelaunch() async throws {
    backend.setPages([("pg_1", 1)])
    serve("pg_1", version: 1)
    let reply = Make.reply("r1", body: "Yes", author: "bob")
    backend.setComments(
      Make.listing([
        Make.thread("c1", quote: "Costs fall", replies: [reply]), Make.thread("c2", pageID: "ap_home"),
        Make.thread("p1", version: 1, pageID: "pg_1"), Make.thread("x", pageID: "pg_9"),
      ], mayModerate: true))
    let library = await begun()
    await save(library)
    let before = library.copy("art_1", origin: origin)?.manifest
    for shelf in [library, await begun()] {
      let home = await stored(shelf)
      XCTAssertEqual(ids(home), ["c1", "c2"])
      XCTAssertEqual(home?.listing.threads.first?.replies, [reply])
      XCTAssertEqual(home?.listing.mayModerate, false)
      XCTAssertEqual(home?.version, 3)
      XCTAssertEqual(home?.readAt, clock.now)
      let page = await stored(shelf, page: "pg_1")
      XCTAssertEqual(ids(page), ["p1"])
    }
    backend.setComments(Make.listing([Make.thread("c9")]))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let refreshed = await stored(library)
    XCTAssertEqual(ids(refreshed), ["c9"])
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest, before)
    backend.setPages([])
    await check(library)
    let gone = await stored(library, page: "pg_1")
    XCTAssertNil(gone)
  }

  func testADenialRemovesTheCommentsAndAnythingElseKeepsTheLastSet() async throws {
    backend.setComments(Make.listing([Make.thread("c1")]))
    let library = await begun()
    await save(library)
    for failure in [OfflineFailure.unavailable, .unreadable] {
      backend.failComments(failure)
      await check(library)
      let kept = await stored(library)
      XCTAssertEqual(ids(kept), ["c1"])
    }
    backend.failComments(denied)
    await check(library)
    let removed = await stored(library)
    XCTAssertNil(removed)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    let relaunched = await begun()
    let after = await stored(relaunched)
    XCTAssertNil(after)
  }

  func testARefreshedCopyKeepsTheLastCommentsWhenTheirOwnReadFails() async throws {
    backend.setComments(Make.listing([Make.thread("c1")]))
    let library = await begun()
    await save(library)
    backend.failComments(OfflineFailure.unavailable)
    serve(nil, version: 4)
    backend.set("head_version", .number(4))
    await check(library)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.documents.first?.version, 4)
    let kept = await stored(library)
    XCTAssertEqual(ids(kept), ["c1"])
    XCTAssertEqual(kept?.version, 3)
    XCTAssertTrue(OfflineText.comments(kept, shown: 4).first?.contains("from version 3") == true)
    XCTAssertFalse(OfflineText.comments(kept, shown: 3).first?.contains("from version") == true)
    let shown = ArtifactCommentsModel(
      target: target(4), backend: OfflineCommentsBackend(), drafts: nil, readSaved: { kept }, marksShownVersion: true, onUnauthorized: {})
    await shown.reload()
    XCTAssertEqual(shown.passageMarks, [])
    let older = try XCTUnwrap(shown.thread("c1"))
    XCTAssertFalse(shown.mayPlace(older))
    let same = ArtifactCommentsModel(
      target: target(3), backend: OfflineCommentsBackend(), drafts: nil, readSaved: { kept }, marksShownVersion: true,
      onUnauthorized: {})
    await same.reload()
    XCTAssertTrue(same.mayPlace(try XCTUnwrap(same.thread("c1"))))
    XCTAssertTrue(live(FakeComments(Make.listing([])), version: 4).mayPlace(older))
  }

  func testALockedCopyShowsNoCommentsAndReadsNone() async throws {
    backend.setComments(Make.listing([Make.thread("c1")]))
    let library = await begun()
    await save(library)
    await library.suspend("art_1", origin: origin)
    let locked = await stored(library)
    XCTAssertNil(locked)
    let reads = backend.commentReads.count
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    XCTAssertEqual(backend.commentReads.count, reads)
    let late = await begun()
    clock.advance(OfflineAccess.lockAfter + 1)
    let overdue = await stored(late)
    XCTAssertNil(overdue)
  }

  func testAnAnswerAfterRemovalSignOutOrRevocationStoresNothing() async throws {
    let acts: [(OfflineLibrary) async -> Void] = [
      { [origin] in $0.remove("art_1", origin: origin) }, { [origin] in $0.end(origin: origin) },
      { [origin] in await $0.suspend("art_1", origin: origin) },
      { [origin] in await $0.heard(false, $0.ask(origin)) },
    ]
    for act in acts {
      backend.onComments(nil)
      let library = await begun()
      await save(library)
      library.refreshComments("art_1", origin: origin)
      await library.waitForComments()
      let gate = Gate()
      defer { gate.open() }
      backend.setComments(Make.listing([Make.thread("secret")]))
      backend.onComments { await gate.wait() }
      library.refreshComments("art_1", origin: origin)
      try await until { gate.arrived }
      await act(library)
      gate.open()
      await library.waitForComments()
      for store in stores { store.flush() }
      XCTAssertFalse(files(containing: "secret"))
      backend.setComments(Make.listing([]))
      library.end(origin: origin)
      for store in stores { store.flush() }
    }
  }

  private final class Free: @unchecked Sendable {
    private let lock = NSLock()
    private var value: Int64
    init(_ value: Int64 = 1 << 40) { self.value = value }
    var bytes: Int64 {
      get { lock.withLock { value } }
      set { lock.withLock { value = newValue } }
    }
  }

  func testALiveDenialClearsTheSavedCommentsAtOnceAlsoInLowDataModeAndFencesARunningRead() async throws {
    backend.setComments(Make.listing([Make.thread("secret")]))
    let library = await begun()
    await save(library)
    let shown = model(library)
    await shown.reload()
    XCTAssertEqual(shown.listing?.threads.map(\.id), ["secret"])
    let gate = Gate()
    defer { gate.open() }
    backend.onComments { await gate.wait() }
    library.refreshComments("art_1", origin: origin)
    try await until { gate.arrived }
    library.apply(OfflineNetwork(constrained: true))
    let fake = FakeComments(Make.listing([]))
    for (error, denies) in [
      (APIError.server(status: 403, code: nil, message: nil), false),
      (APIError.server(status: 403, code: "artifact_not_found", message: nil), true),
    ] {
      fake.readError = error
      let live = live(fake)
      await live.reload()
      XCTAssertEqual(live.phase, .unavailable)
      XCTAssertEqual(live.denied, denies)
    }
    await library.dropComments("art_1", origin: origin, ask: library.ask(origin))
    gate.open()
    await library.waitForComments()
    await shown.reload()
    XCTAssertEqual(shown.listing?.threads, [])
    XCTAssertNil(shown.saved)
    XCTAssertFalse(files(containing: "secret"))
    let relaunched = await begun()
    let after = await stored(relaunched)
    XCTAssertNil(after)
    library.apply(OfflineNetwork())
    backend.onComments(nil)
    backend.setComments(Make.listing([Make.thread("allowed")]))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let again = await stored(library)
    XCTAssertEqual(ids(again), ["allowed"])
  }

  func testADenialHeardForAnEndedAccountDropsNothing() async throws {
    backend.setComments(Make.listing([Make.thread("c1")]))
    let library = await begun()
    let old = library.ask(origin)
    _ = await begun(library)
    await save(library)
    await library.dropComments("art_1", origin: origin, ask: old)
    let kept = await stored(library)
    XCTAssertEqual(ids(kept), ["c1"])
  }

  func testANarrowerScopeIsEnforcedEvenWithoutFreeSpace() async throws {
    backend.setComments(Make.listing([Make.thread("theirs"), Make.thread("mine", mine: true)]))
    let library = await begun()
    await save(library)
    free.bytes = 1
    backend.setComments(
      CommentListing(threads: [Make.thread("mine", mine: true)], seesEveryone: false, mayComment: true, mayModerate: false))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let narrowed = await stored(library)
    XCTAssertNil(narrowed)
    XCTAssertFalse(files(containing: "theirs"))
    free.bytes = 1 << 40
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let own = await stored(library)
    XCTAssertEqual(ids(own), ["mine"])
  }

  func testALiveOwnListingRemovesWiderCommentsAlsoInLowDataModeAndFencesABroaderWrite() async throws {
    backend.setComments(Make.listing([Make.thread("theirs"), Make.thread("mine", mine: true)]))
    let library = await begun()
    await save(library)
    let gate = Gate()
    defer { gate.open() }
    backend.onComments { await gate.wait() }
    library.refreshComments("art_1", origin: origin)
    try await until { gate.arrived }
    library.apply(OfflineNetwork(constrained: true))
    await library.narrowComments("art_1", origin: origin, ask: library.ask(origin))
    gate.open()
    await library.waitForComments()
    let narrowed = await stored(library)
    XCTAssertNil(narrowed)
    XCTAssertFalse(files(containing: "theirs"))
    let relaunched = await begun()
    let after = await stored(relaunched)
    XCTAssertNil(after)
    library.apply(OfflineNetwork())
    backend.onComments(nil)
    backend.setComments(
      CommentListing(threads: [Make.thread("mine", mine: true)], seesEveryone: false, mayComment: true, mayModerate: false))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let own = await stored(library)
    XCTAssertEqual(ids(own), ["mine"])
    await library.narrowComments("art_1", origin: origin, ask: library.ask(origin))
    let still = await stored(library)
    XCTAssertEqual(ids(still), ["mine"])
    backend.setComments(Make.listing([Make.thread("theirs")]))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let wide = await stored(library)
    XCTAssertEqual(ids(wide), ["theirs"])
  }

  func testLiveCommentsOverASavedDocumentMarkOnlyItsVersion() async throws {
    let fake = FakeComments(
      Make.listing([
        Make.thread("new", version: 4, quote: "Costs fall"), Make.thread("same", version: 3, quote: "Costs fall"),
      ]))
    func model(_ bound: Bool) -> ArtifactCommentsModel {
      ArtifactCommentsModel(
        target: target(3), backend: fake, drafts: nil, marksShownVersion: bound, onUnauthorized: {})
    }
    let overSaved = model(true)
    await overSaved.reload()
    XCTAssertEqual(overSaved.passageMarks.map(\.id), ["same"])
    let online = model(false)
    await online.reload()
    XCTAssertEqual(online.passageMarks.count, 2)
  }

  private final class Gate: @unchecked Sendable {
    private let lock = NSLock()
    private var waiting: CheckedContinuation<Void, Never>?
    private var opened = false
    private var reached = false
    var arrived: Bool { lock.withLock { reached } }
    func wait() async {
      await withCheckedContinuation { continuation in
        let now = lock.withLock { () -> Bool in
          reached = true
          if !opened { waiting = continuation }
          return opened
        }
        if now { continuation.resume() }
      }
    }
    func open() {
      let held = lock.withLock { () -> CheckedContinuation<Void, Never>? in
        opened = true
        defer { waiting = nil }
        return waiting
      }
      held?.resume()
    }
  }

  private func files(containing text: String) -> Bool {
    let all = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)?.allObjects as? [URL] ?? []
    return all.contains { (try? Data(contentsOf: $0))?.range(of: Data(text.utf8)) != nil }
  }

  func testTwoAccountsAndServersKeepTheirOwnComments() async throws {
    backend.setComments(Make.listing([Make.thread("mine")]))
    let library = await begun()
    await save(library)
    _ = await begun(library, session(other))
    let elsewhere = await stored(library, origin: other)
    XCTAssertNil(elsewhere)
    await save(library, origin: other)
    library.end(origin: origin, keeping: session(email: "b@example.com"))
    _ = await begun(library, session(email: "b@example.com"))
    let next = await stored(library)
    XCTAssertNil(next)
    let kept = await stored(library, origin: other)
    XCTAssertEqual(ids(kept), ["mine"])
  }

  func testCommentsAreReadAtMostHourlyWithChecksOnceWithAnOpenAndNeverInLowDataMode() async throws {
    let library = await begun()
    await save(library)
    let reads = backend.commentReads.count
    clock.advance(600)
    await library.verify("art_1", origin: origin)
    await library.waitForComments()
    XCTAssertEqual(backend.commentReads.count, reads)
    library.refreshComments("art_1", origin: origin)
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    XCTAssertEqual(backend.commentReads.count, reads + 1)
    for network in [OfflineNetwork(constrained: true), OfflineNetwork(reachable: false)] {
      library.apply(network)
      library.refreshComments("art_1", origin: origin)
      await library.waitForComments()
    }
    XCTAssertEqual(backend.commentReads.count, reads + 1)
    library.apply(OfflineNetwork())
    backend.failComments(OfflineFailure.rateLimited(600))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    XCTAssertEqual(backend.commentReads.count, reads + 2)
  }

  func testTooManyOrTooLargeThreadsAreCutOpenOnesFirstAndCounted() async throws {
    let many = (0..<600).map { Make.thread("c\($0)", status: $0 < 200 ? .dismissed : .open) }
    let library = await begun()
    backend.setComments(Make.listing(many))
    await save(library)
    let cut = await stored(library)
    XCTAssertEqual(cut?.listing.threads.count, OfflineCommentLimits.threads)
    XCTAssertEqual(cut?.omitted, 100)
    XCTAssertEqual(cut?.listing.openCount, 400)
    let huge = Make.thread("huge", body: String(repeating: "x", count: OfflineCommentLimits.page + 1))
    backend.setComments(Make.listing([huge, Make.thread("small")]))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let small = await stored(library)
    XCTAssertEqual(ids(small), ["small"])
    XCTAssertEqual(small?.omitted, 1)
  }

  func testOnlyACompleteAnswerOfTheServerIsAListOfComments() async throws {
    for (body, accepted) in [
      (#"{"data": [], "scope": "own", "may_comment": true}"#, true), (#"{"data": []}"#, false),
      (#"{"data": [], "scope": "new", "may_comment": true}"#, false),
    ] {
      CommentReply.body = Data(body.utf8)
      let configuration = URLSessionConfiguration.ephemeral
      configuration.protocolClasses = [CommentReply.self]
      let api = AgnesAPI(
        origin: URL(string: origin)!, token: "t", session: URLSession(configuration: configuration))
      do {
        let listing = try await api.offlineComments(id: "art_1", expensive: true)
        XCTAssertTrue(accepted)
        XCTAssertFalse(listing.seesEveryone)
      } catch {
        XCTAssertFalse(accepted)
        XCTAssertEqual(OfflineFailure.of(error), .unreadable)
      }
    }
  }

  func testAnAnswerOverTheLimitIsStoppedAndLeavesOnlyTheNotice() async throws {
    CommentReply.body = Data(repeating: 32, count: OfflineCommentLimits.answer + 1)
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [CommentReply.self]
    let api = AgnesAPI(origin: URL(string: origin)!, token: "t", session: URLSession(configuration: configuration))
    do {
      _ = try await api.offlineComments(id: "art_1", expensive: true)
      XCTFail("accepted")
    } catch {
      XCTAssertEqual(OfflineFailure.of(error), .refused(.tooLarge))
    }
    backend.failComments(OfflineFailure.refused(.tooLarge))
    let library = await begun()
    await save(library)
    let none = await stored(library)
    XCTAssertEqual(none?.listing.threads, [])
    XCTAssertEqual(OfflineText.comments(none, shown: 3), [OfflineText.commentsTooLarge])
    backend.failComments(nil)
    backend.setComments(Make.listing([Make.thread("c1")]))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let fresh = await stored(library)
    XCTAssertEqual(fresh?.tooLarge, false)
    backend.failComments(OfflineFailure.refused(.tooLarge))
    library.refreshComments("art_1", origin: origin)
    await library.waitForComments()
    let kept = await stored(library)
    XCTAssertEqual(ids(kept), [])
    XCTAssertEqual(OfflineText.comments(kept, shown: 3), [OfflineText.commentsTooLarge])
    XCTAssertFalse(files(containing: "\"c1\""))
    let relaunched = await begun()
    let after = await stored(relaunched)
    XCTAssertEqual(ids(after), [])
    XCTAssertEqual(after?.tooLarge, true)
  }

  func testCommentsAreReadInTheForegroundAndForAutomaticCopiesOnlyUnmeteredWithPower() async throws {
    let library = await begun()
    library.saveRead(OfflineRead(artifactID: "art_1", pageID: nil, version: 3), origin: origin)
    await library.waitForCaptures()
    await library.waitForComments()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.kind, .automatic)
    var reads = backend.commentReads.count
    XCTAssertEqual(reads, 1)
    func refresh() async {
      library.refreshComments("art_1", origin: origin)
      await library.waitForComments()
    }
    library.apply(OfflineNetwork(expensive: true))
    await refresh()
    library.apply(OfflineNetwork())
    lowPower.bytes = 1
    await refresh()
    XCTAssertEqual(backend.commentReads.count, reads)
    lowPower.bytes = 0
    await save(library)
    library.apply(OfflineNetwork(expensive: true))
    reads = backend.commentReads.count
    await refresh()
    XCTAssertEqual(backend.commentReads.count, reads + 1)
    library.enterBackground()
    await refresh()
    XCTAssertEqual(backend.commentReads.count, reads + 1)
  }

  func testCommentBytesCountInTheSizeOfTheCopyAndInTheAutomaticLimit() async throws {
    backend.setComments(Make.listing([Make.thread("c1", body: String(repeating: "x", count: 100_000))]))
    let library = await begun()
    await save(library)
    let size = try XCTUnwrap(library.copy("art_1", origin: origin))
    XCTAssertGreaterThan(size.size, size.manifest.size + 100_000)
    XCTAssertEqual(library.usage(origin).manual, size.size)
    let relaunched = await begun()
    XCTAssertEqual(relaunched.copy("art_1", origin: origin)?.size, size.size)
    await relaunched.dropComments("art_1", origin: origin, ask: relaunched.ask(origin))
    XCTAssertEqual(relaunched.copy("art_1", origin: origin)?.size, size.manifest.size)
    relaunched.remove("art_1", origin: origin)
    for store in stores { store.flush() }
    limits = OfflineShelfLimits(bytes: 150_000)
    let small = await begun()
    for id in ["art_1", "art_2"] {
      small.saveRead(OfflineRead(artifactID: id, pageID: nil, version: 3), origin: origin)
      await small.waitForCaptures()
      await small.waitForComments()
      clock.advance(1)
    }
    XCTAssertEqual(small.copies(origin: origin).map(\.manifest.artifactID), ["art_2"])
  }

  private final class CommentReply: URLProtocol {
    nonisolated(unsafe) static var body = Data()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
      let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(self, didLoad: Self.body)
      client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
  }

  func testSavedThreadsAreReadOnlyAndOnlyThoseOfTheShownVersionAreMarked() async throws {
    backend.setComments(
      Make.listing([
        Make.thread("now", version: 3, quote: "Costs fall", mine: true),
        Make.thread("old", version: 2, quote: "Costs fall", mine: true),
      ], mayModerate: true))
    let library = await begun()
    await save(library)
    let model = model(library)
    await model.reload()
    XCTAssertEqual(model.listing?.threads.map(\.id), ["now", "old"])
    XCTAssertEqual(model.passageMarks.map(\.id), ["now"])
    let thread = try XCTUnwrap(model.thread("now"))
    XCTAssertEqual(model.actions(thread), [])
    await model.change(.dismiss, threadID: "now")
    XCTAssertEqual(model.thread("now")?.status, .open)
    let composer = model.composer(threadID: "now")
    composer.edit("A reply @")
    XCTAssertFalse(composer.canSend)
    composer.send()
    XCTAssertNil(composer.work)
    XCTAssertEqual(composer.suggestions, [])
  }

  func testAWaitingCommentIsKeptWithoutTheCopyAndCanBePostedByHand() async throws {
    let library = await begun()
    await save(library)
    let offline = model(library)
    await offline.reload()
    let document = offline.composer(threadID: nil)
    document.edit("Please add a source")
    document.sendLater()
    XCTAssertEqual(document.savedCount, 1)
    let anchor = PassageAnchor(exact: "Costs fall")
    let passage = offline.composer(threadID: nil, anchor: anchor)
    passage.edit("Since when?")
    passage.sendLater()
    let reply = offline.composer(threadID: "c1")
    reply.edit("Agreed")
    reply.flush()
    offline.readWaiting()
    XCTAssertEqual(offline.waiting.count, 3)
    library.remove("art_1", origin: origin)
    let fake = FakeComments(Make.listing([Make.thread("c1")]))
    let online = live(fake, version: 5)
    await online.reload()
    XCTAssertEqual(online.waiting.count, 3)
    XCTAssertEqual(online.unsentPassages(), [])
    XCTAssertTrue(fake.posted.isEmpty)
    let waiting = try XCTUnwrap(online.waiting.first { $0.anchor == anchor })
    XCTAssertEqual(online.open(waiting), .passage(PassageSelection(anchor: anchor)))
    XCTAssertTrue(fake.posted.isEmpty)
    XCTAssertTrue(fake.replied.isEmpty)
    let composer = online.composer(threadID: nil, anchor: anchor)
    XCTAssertEqual(composer.text, "Since when?")
    XCTAssertEqual(composer.target.version, 3)
    XCTAssertEqual(CommentText.startedOn(3, shown: 5), "Written on version 3, you are reading version 5.")
    composer.send()
    await composer.work?.value
    XCTAssertEqual(fake.posted.map(\.body), ["Since when?"])
    XCTAssertEqual(fake.posted.map(\.target.version), [3])
    XCTAssertEqual(online.waiting.count, 2)
    for left in online.waiting { online.discard(left) }
    XCTAssertEqual(online.waiting, [])
    let relaunched = live(fake)
    await relaunched.reload()
    XCTAssertEqual(relaunched.waiting, [])
    XCTAssertEqual(fake.posted.count, 1)
  }

  func testAnUnconfirmedSendIsNeitherCheckedNorRepeatedOfflineAndOnlyCheckedWhenOnlineAgain() async throws {
    let scope = drafts.scope(for: session())
    let key = CommentDraftKey(artifactID: "art_1", pageID: nil, threadID: nil)
    let attempt = CommentAttempt(body: "Hello", version: 3, mentions: [], known: [])
    XCTAssertTrue(scope.save(CommentDraft(text: "Hello", version: 3, attempt: attempt), for: key))
    let library = await begun()
    await save(library)
    let offline = model(library)
    await offline.reload()
    let composer = offline.composer(threadID: nil)
    composer.restore()
    XCTAssertEqual(composer.phase, .unconfirmed(checked: false))
    composer.tryAgain()
    XCTAssertNil(composer.work)
    composer.editAgain()
    composer.edit("Hello again")
    composer.sendLater()
    XCTAssertEqual(scope.load(key)?.attempt, attempt)
    let fake = FakeComments(Make.listing([]))
    let online = live(fake)
    await online.reload()
    _ = online.open(try XCTUnwrap(online.waiting.first))
    let restored = online.composer(threadID: nil)
    await restored.work?.value
    XCTAssertTrue(fake.posted.isEmpty)
    XCTAssertEqual(restored.text, "Hello again")
  }

  func testAPassageThatIsGoneCanBecomeADocumentCommentOrStay() async throws {
    let anchor = PassageAnchor(exact: "Costs fall")
    let offline = model(await begun())
    await offline.reload()
    let passage = offline.composer(threadID: nil, anchor: anchor)
    passage.edit("Since when?")
    passage.sendLater()
    let fake = FakeComments(Make.listing([]))
    let online = live(fake, version: 5)
    await online.reload()
    _ = online.open(try XCTUnwrap(online.waiting.first))
    let composer = online.composer(threadID: nil, anchor: anchor)
    XCTAssertEqual(online.moveToDocument(composer), .busy)
    composer.passageGone = true
    XCTAssertEqual(online.moveToDocument(composer), .merged)
    XCTAssertEqual(online.composer(threadID: nil).text, "> Costs fall\n\nSince when?")
    XCTAssertEqual(online.composer(threadID: nil).target.version, 3)
    XCTAssertTrue(fake.posted.isEmpty)
    online.readWaiting()
    XCTAssertEqual(online.waiting.map(\.anchor), [nil])
    XCTAssertEqual(online.waiting.first?.text, "> Costs fall\n\nSince when?")
  }

  func testAPassageCommentIsNeverJoinedWithADocumentCommentOfAnotherVersion() async throws {
    let anchor = PassageAnchor(exact: "Costs fall")
    let offline = model(await begun())
    await offline.reload()
    let passage = offline.composer(threadID: nil, anchor: anchor)
    passage.edit("Since when?")
    passage.sendLater()
    let online = live(FakeComments(Make.listing([])), version: 4)
    await online.reload()
    online.composer(threadID: nil).edit("On version four")
    _ = online.open(try XCTUnwrap(online.waiting.first))
    let composer = online.composer(threadID: nil, anchor: anchor)
    composer.passageGone = true
    XCTAssertEqual(online.moveToDocument(composer), .otherVersion)
    XCTAssertEqual(composer.text, "Since when?")
    XCTAssertEqual(composer.target.version, 3)
    let document = online.composer(threadID: nil)
    XCTAssertEqual(document.text, "On version four")
    XCTAssertEqual(document.target.version, 4)
    let relaunched = live(FakeComments(Make.listing([])), version: 4)
    await relaunched.reload()
    XCTAssertEqual(relaunched.waiting.map(\.text), ["Since when?"])
  }

  func testAWaitingCommentOfAnotherPageAlwaysHasAWay() async throws {
    let library = await begun()
    await save(library)
    let saved = library.copy("art_1", origin: origin)?.manifest
    XCTAssertEqual(WaitingStep.of(here: true, pageID: nil, saved: saved, live: false), .here)
    XCTAssertEqual(WaitingStep.of(here: false, pageID: nil, saved: saved, live: true), .savedPage)
    XCTAssertEqual(WaitingStep.of(here: false, pageID: "pg_9", saved: saved, live: true), .livePage)
    XCTAssertEqual(WaitingStep.of(here: false, pageID: "pg_9", saved: saved, live: false), .online)
    XCTAssertEqual(WaitingStep.of(here: false, pageID: "pg_9", saved: nil, live: true), .livePage)
    let panel = CommentsPanel()
    panel.open([.compose])
    panel.say(OfflineText.pageNotSaved)
    XCTAssertEqual(panel.path, [])
    XCTAssertEqual(panel.notice, OfflineText.pageNotSaved)
  }

  func testAWaitingCommentWaitsForTheClosingSheetBeforeItOpensAgain() async throws {
    let panel = CommentsPanel()
    panel.open()
    panel.sheetAppeared()
    panel.documentReplaced()
    XCTAssertFalse(panel.sheetIsGone)
    var returned = false
    let waiting = Task {
      await panel.waitForSheet(pause: .milliseconds(5), tries: 6000)
      returned = true
    }
    try await Task.sleep(for: .milliseconds(20))
    XCTAssertFalse(returned)
    panel.sheetDismissed()
    await waiting.value
    XCTAssertTrue(panel.sheetIsGone)
    panel.open([.compose])
    XCTAssertEqual(panel.path, [.compose])
  }

  func testAnArtifactWithoutCommentsTakesNoSpaceAndEvictsNothing() async throws {
    limits = OfflineShelfLimits(bytes: 60)
    let library = await begun()
    for id in ["art_1", "art_2"] {
      library.saveRead(OfflineRead(artifactID: id, pageID: nil, version: 3), origin: origin)
      await library.waitForCaptures()
      await library.waitForComments()
      clock.advance(1)
    }
    XCTAssertEqual(library.copies(origin: origin).count, 2)
    let page = await stored(library)
    XCTAssertEqual(ids(page), [])
    for shelf in [library, await begun()] {
      for copy in shelf.copies(origin: origin) { XCTAssertEqual(copy.size, copy.manifest.size) }
    }
  }

  func testSigningOutRemovesWaitingCommentsAndAnotherServerNeverSeesThem() async throws {
    let offline = model(await begun())
    await offline.reload()
    let composer = offline.composer(threadID: nil)
    composer.edit("Mine")
    composer.sendLater()
    XCTAssertEqual(drafts.scope(for: session()).waiting.count, 1)
    XCTAssertEqual(drafts.scope(for: session(other)).waiting, [])
    XCTAssertEqual(drafts.scope(for: session(email: "b@example.com")).waiting, [])
    drafts.purge(origin: origin)
    composer.edit("Mine again")
    composer.sendLater()
    XCTAssertEqual(composer.savedCount, 1)
    XCTAssertEqual(drafts.scope(for: session()).waiting, [])
  }

  func testTheSavedReaderMarksAndSelectsThroughItsOwnWorldOnly() async throws {
    let library = await begun()
    await save(library)
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let passages = PassageReader(markDelays: [.zero])
    let reader = OfflineReader()
    reader.passages = passages
    await reader.open(content, fragment: nil)
    try await until { reader.phase == .shown || reader.phase == .failed || reader.phase == .unsafe }
    XCTAssertEqual(reader.phase, .shown)
    await passages.mark([PassageMark(id: "c1", anchor: PassageAnchor(exact: "Costs fall"), open: true)])
    XCTAssertNotNil(passages.places["c1"]?.range)
    let missing = await passages.locate(PassageAnchor(exact: "Never written"))
    XCTAssertEqual(missing, .missing)
    let view = try XCTUnwrap(reader.webView)
    let seen = try await view.callAsyncJavaScript(
      "return [typeof passages, typeof (window.webkit && window.webkit.messageHandlers), document.body.innerHTML]",
      arguments: [:], in: nil, contentWorld: .page) as? [String]
    XCTAssertEqual(seen?.prefix(2), ["undefined", "undefined"])
    XCTAssertEqual(seen?.last, "<p>Costs fall in home.</p>")
    reader.close()
    let after = await passages.locate(PassageAnchor(exact: "Costs fall"))
    XCTAssertNil(after)
  }
}
