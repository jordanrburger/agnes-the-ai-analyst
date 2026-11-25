import AgnesCore
import Network
import WebKit
import XCTest

@testable import AgnesPhone

final class FakeOfflineBackend: OfflineBackend, @unchecked Sendable {
  private let lock = NSLock()
  private var storedFacts: [String: JSONValue] = [:]
  private var storedPages: [(id: String, version: Int)] = []
  private var failure: Error?
  private var storedReads = 0
  private var storedTime: Date?
  private var storedIDs: [String] = []
  private var hook: (@Sendable (Int) async -> Void)?

  init(id: String = "art_1", share: String = "share1") {
    storedFacts = FakeOfflineBackend.row(id: id, share: share)
    storedFacts["offline_copies"] = .bool(true)
  }

  static func row(id: String = "art_1", share: String = "share1") -> [String: JSONValue] {
    [
      "id": .string(id), "title": .string("Plan"), "url": .string("https://reader.example.com/p/\(share)"),
      "share_id": .string(share), "share_generation": .number(1), "password_active": .bool(false),
      "password_epoch": .number(0), "data_mode": .string("none"), "content_kind": .string("document"),
      "status": .string("final"), "expires_at": .null, "head_version": .number(3),
    ]
  }

  var reads: Int { lock.withLock { storedReads } }

  var ids: [String] { lock.withLock { storedIDs } }

  func set(_ key: String, _ value: JSONValue?) { lock.withLock { storedFacts[key] = value } }

  func setPages(_ pages: [(id: String, version: Int)]) { lock.withLock { storedPages = pages } }

  func fail(_ error: Error?) { lock.withLock { failure = error } }

  func setTime(_ time: Date?) { lock.withLock { storedTime = time } }

  func onRead(_ hook: (@Sendable (Int) async -> Void)?) { lock.withLock { self.hook = hook } }

  private var storedRecent: Result<[OfflineListed], Error> = .failure(OfflineFailure.denied)
  private var storedRecentReads = 0
  private var recentHook: (@Sendable () async -> Void)?

  var recentReads: Int { lock.withLock { storedRecentReads } }

  func setRecent(_ recent: Result<[OfflineListed], Error>) { lock.withLock { storedRecent = recent } }

  func onRecent(_ hook: (@Sendable () async -> Void)?) { lock.withLock { recentHook = hook } }

  func offlineRecent() async throws -> OfflineRecentList {
    let (answer, time, hook) = lock.withLock {
      storedRecentReads += 1
      return (storedRecent, storedTime, recentHook)
    }
    await hook?()
    return OfflineRecentList(items: try answer.get(), serverTime: time)
  }

  func offlineFacts(id: String) async throws -> OfflineTerms {
    let (count, hook) = lock.withLock { () -> (Int, (@Sendable (Int) async -> Void)?) in
      storedReads += 1
      storedIDs.append(id)
      return (storedReads, self.hook)
    }
    await hook?(count)
    var row = try lock.withLock { () throws -> [String: JSONValue] in
      if let failure = refused[id] ?? failure { throw failure }
      return storedFacts
    }
    row["id"] = .string(id)
    var terms = try OfflineTerms.decode(.object(row), requested: id)
    terms.serverTime = lock.withLock { storedTime }
    return terms
  }

  func offlinePages(id: String) async throws -> OfflinePageList {
    let pages = lock.withLock { storedPages }
    return OfflinePageList(
      homeID: "ap_home", pages: pages.map { OfflinePageRef(id: $0.id, title: $0.id, version: $0.version, savable: true) })
  }

  func linkedPage(artifactID: String, ref: String) async throws -> LinkedPage {
    switch ref {
    case "pg_moved": return .page("pg_1")
    case "pg_home": return .home
    case "pg_elsewhere": return .page("pg_9")
    case "pg_gateway": throw APIError.unauthorized
    default: throw APIError.server(status: 404, code: "not_found", message: nil)
    }
  }

  private var storedSpaces: [String: OfflineSpace] = [:]
  private var refused: [String: Error] = [:]

  func setSpace(_ id: String, _ space: OfflineSpace?) { lock.withLock { storedSpaces[id] = space } }

  func refuse(_ id: String, _ error: Error?) { lock.withLock { refused[id] = error } }

  func offlineSpace(id: String) async throws -> OfflineSpace? { lock.withLock { storedSpaces[id] } }

  private var storedComments = Make.listing()
  private var commentsFailure: Error?
  private var storedCommentReads: [String] = []
  private var commentsHook: (@Sendable () async -> Void)?

  var commentReads: [String] { lock.withLock { storedCommentReads } }

  func setComments(_ listing: CommentListing) { lock.withLock { storedComments = listing } }

  func failComments(_ error: Error?) { lock.withLock { commentsFailure = error } }

  func onComments(_ hook: (@Sendable () async -> Void)?) { lock.withLock { commentsHook = hook } }

  func offlineComments(id: String, expensive: Bool) async throws -> CommentListing {
    let hook = lock.withLock { () -> (@Sendable () async -> Void)? in
      storedCommentReads.append(id)
      return commentsHook
    }
    let answer = try lock.withLock { () throws -> CommentListing in
      if let commentsFailure { throw commentsFailure }
      return storedComments
    }
    await hook?()
    return answer
  }

  func plainEmbedCode(artifactID: String, version: Int, pageID: String?) async throws -> String {
    "code-\(pageID ?? "home")-\(version)"
  }
}

final class FakeFetcher: OfflineFetching, @unchecked Sendable {
  private let lock = NSLock()
  private var answers: [String: OfflineResponse] = [:]
  private var failures: [String: Error] = [:]
  private var storedRequests: [URL] = []

  private var storedAllowances: [Bool] = []

  var requests: [URL] { lock.withLock { storedRequests } }

  var allowsMetered: [Bool] { lock.withLock { storedAllowances } }

  func answer(_ path: String, _ data: Data, type: String, status: Int = 200, policy: String = "sandbox allow-scripts") {
    lock.withLock { answers[path] = OfflineResponse(status: status, type: type, policy: policy, data: data) }
  }

  func fail(_ path: String, _ error: Error?) { lock.withLock { failures[path] = error } }

  func fetch(_ request: OfflineRequest) async throws -> OfflineResponse {
    try lock.withLock {
      storedRequests.append(request.url)
      storedAllowances.append(request.allowsExpensive || request.allowsConstrained)
      if let failure = failures[request.url.path] { throw failure }
      guard let answer = answers[request.url.path] else {
        return OfflineResponse(status: 404, type: "application/json", policy: "", data: Data())
      }
      if answer.status == 200, !request.types.contains(answer.type) { throw OfflineFetchError.type(answer.type) }
      if request.meter?.take(answer.data.count) == false { throw OfflineRefusal.tooLarge }
      return answer
    }
  }

  func finish() {}
}

@MainActor
final class OfflineArtifactTests: XCTestCase {
  private let origin = "https://agnes.example.com"
  private let image = Data([0x89, 0x50, 0x4E, 0x47, 1, 2, 3])
  private var root: URL!
  private var clock = TestDate()
  private var backend = FakeOfflineBackend()
  private var stores: [OfflineStore] = []
  private var fetcher = FakeFetcher()

  final class TestDate: @unchecked Sendable {
    private let lock = NSLock()
    private var value = Date(timeIntervalSince1970: 1_800_000_000)
    var now: Date { lock.withLock { value } }
    func advance(_ seconds: TimeInterval) { lock.withLock { value += seconds } }
  }

  override func setUp() async throws {
    root = FileManager.default.temporaryDirectory.appendingPathComponent("offline-\(UUID().uuidString)")
    clock = TestDate()
    backend = FakeOfflineBackend()
    fetcher = FakeFetcher()
    serveHome()
  }

  override func tearDown() async throws {
    try? FileManager.default.removeItem(at: root)
  }

  private var imageHash: String { OfflineStore.sha256(image) }

  nonisolated static func token(_ claims: [String: Any]) -> String {
    func part(_ value: [String: Any]) -> String {
      try! JSONSerialization.data(withJSONObject: value, options: .sortedKeys).base64EncodedString()
        .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: "=", with: "")
    }
    return "\(part(["alg": "HS256"])).\(part(claims)).c2lnbmF0dXJl"
  }

  nonisolated static func assetToken(_ sha256: String, artifact: String = "art_1") -> String {
    token(["typ": "artasset", "h": sha256, "art": artifact])
  }

  private func serveHome(version: Int = 3, extra: String = "") {
    let html = """
      <!doctype html><link rel="stylesheet" href="/_static/fonts/fonts.css"><script src="/_static/chart.umd.min.js"></script>
      <h1>Version \(version)</h1><img src="/p/share1/assets/\(imageHash)?t=\(Self.assetToken(imageHash))">\(extra)
      """
    fetcher.answer("/p/share1/v/\(version)/embed", Data(html.utf8), type: "text/html")
    fetcher.answer("/_static/fonts/fonts.css", Data("@font-face{src:url(inter/inter-400.woff2)}".utf8), type: "text/css")
    fetcher.answer("/_static/fonts/inter/inter-400.woff2", Data("font".utf8), type: "font/woff2")
    fetcher.answer("/_static/chart.umd.min.js", Data("window.Chart=1".utf8), type: "application/javascript")
    fetcher.answer("/p/share1/assets/\(imageHash)", image, type: "image/png")
  }

  private func servePage(_ id: String, version: Int) {
    fetcher.answer(
      "/p/share1/pages/\(id)/v/\(version)/embed", Data("<p>\(id) \(version)</p>".utf8), type: "text/html")
  }

  private func session(_ origin: String? = nil, email: String = "a@example.com", tokenID: String = "tok-1") -> AuthSession {
    AuthSession(origin: origin ?? self.origin, token: "pat-secret", tokenID: tokenID, email: email, expiresAt: nil)
  }

  private func account(_ session: AuthSession? = nil) -> Account {
    Account(session: session ?? self.session(), credential: UUID().uuidString)
  }

  private func makeLibrary(
    hasPasscode: Bool = true, freeBytes: Int64? = 1 << 40, replay: OfflineReplay? = nil, store: OfflineStore? = nil,
    total: Int = OfflineLimits.total
  ) -> OfflineLibrary {
    let clock = clock
    let backend = backend
    let fetcher = fetcher
    let lowPower = lowPower
    return OfflineLibrary(
      store: store ?? newStore(),
      device: OfflineDevice(now: { clock.now }, hasPasscode: { hasPasscode }, freeBytes: { freeBytes }),
      backend: { _ in backend }, fetcher: { fetcher }, replay: replay ?? { _ in .complete }, lowPower: { lowPower.value }, total: total)
  }

  final class Flag: @unchecked Sendable { var value = false }
  private let lowPower = Flag()

  private func newStore() -> OfflineStore {
    let store = OfflineStore(root: root)
    stores.append(store)
    return store
  }

  private func saved(_ library: OfflineLibrary? = nil) async -> OfflineLibrary {
    for store in stores { store.flush() }
    let library = library ?? makeLibrary()
    await begin(library)
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    return library
  }

  private func begin(_ library: OfflineLibrary, _ account: Account? = nil) async {
    let account = account ?? self.account()
    library.begin(account)
    await library.ready(account.origin)
    await library.heard(true, library.ask(account.origin))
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

  private func files() -> [URL] {
    for store in stores { store.flush() }
    return FileManager.default.enumerator(at: root, includingPropertiesForKeys: [.isRegularFileKey])
      .map { ($0.allObjects as? [URL] ?? []).filter { (try? $0.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true } } ?? []
  }

  private func accountFiles() -> [URL] { files().filter { !$0.pathComponents.contains("trash") } }

  func testUnknownOrMissingPolicyValuesAreNeverReadAsSavable() throws {
    let valid = FakeOfflineBackend.row()
    XCTAssertNil(try OfflineFacts.decode(.object(valid), requested: "art_1").refusal(now: clock.now))
    for key in valid.keys {
      var row = valid
      row[key] = nil
      XCTAssertThrowsError(try OfflineFacts.decode(.object(row), requested: "art_1"), key)
      row[key] = .array([])
      XCTAssertThrowsError(try OfflineFacts.decode(.object(row), requested: "art_1"), key)
    }
    let unknown: [String: JSONValue] = [
      "data_mode": .string("team"), "status": .string("held"), "content_kind": .string("canvas"),
      "url": .string("https://reader.example.com/p/other"), "expires_at": .string("soon"), "id": .string("art_2"),
    ]
    for (key, value) in unknown {
      var row = valid
      row[key] = value
      XCTAssertThrowsError(try OfflineFacts.decode(.object(row), requested: "art_1"), key)
    }
    let refused: [(String, JSONValue, OfflineRefusal)] = [
      ("password_active", .bool(true), .password), ("data_mode", .string("viewer"), .liveData),
      ("data_mode", .string("shared"), .liveData), ("content_kind", .string("sheet"), .sheet),
      ("status", .string("trashed"), .trashed), ("head_version", .null, .noVersion),
      ("expires_at", .string("2020-01-01T00:00:00Z"), .expired),
    ]
    for (key, value, refusal) in refused {
      var row = valid
      row[key] = value
      XCTAssertEqual(try OfflineFacts.decode(.object(row), requested: "art_1").refusal(now: clock.now), refusal)
    }
    let page: [String: JSONValue] = [
      "id": .string("pg_1"), "kind": .string("page"), "title": .string("P"), "trashed_at": .null,
      "head_version": .number(2), "source_type": .string("markdown"),
    ]
    XCTAssertEqual(
      try OfflinePageRef.decodeList(.object(["data": .array([.object(page)])])),
      [OfflinePageRef(id: "pg_1", title: "P", version: 2, savable: true)])
    for key in ["id", "kind", "trashed_at", "head_version", "source_type"] {
      var row = page
      row[key] = nil
      XCTAssertThrowsError(try OfflinePageRef.decodeList(.object(["data": .array([.object(row)])])), key)
    }
  }

  func testTokensLeaveTheBytesAndAnythingThatStillLooksLikeOneRefusesTheCopy() throws {
    let sha = String(repeating: "a", count: 64)
    let owner = OfflineOwner(artifactID: "art_1", share: "s1")
    let token = Self.assetToken(sha)
    let source = "<img src='/p/s1/assets/\(sha)?t=\(token)'> caf\u{E9}"
    let cleaned = try OfflineBytes.cleaned(Data(source.utf8), code: "one-time", owner: owner)
    XCTAssertEqual(String(decoding: cleaned.data, as: UTF8.self), "<img src='/p/s1/assets/\(sha)'> caf\u{E9}")
    XCTAssertEqual(cleaned.tokens, [.asset(share: "s1", sha256: sha): token])
    let data = Self.token(["typ": "artdata", "h": sha, "art": "art_1"])
    for refused in [
      "<script data-token=\"\(data)\"></script>", "<a href='?c=one-time'>x</a>",
      "<img src='/p/s1/assets/\(sha)?x=1&t=\(token)'>", "<img src='/p/s1/assets/\(sha)?t=\(data)'>",
      "<img src='/p/s1/assets/\(sha)?t=\(Self.assetToken(sha, artifact: "art_2"))'>",
      "<img src='/p/s1/assets/\(sha)?t=\(Self.assetToken(String(repeating: "b", count: 64)))'>",
      "<img src='/p/s1/assets/\(sha)?t=opaque'>",
    ] {
      XCTAssertThrowsError(try OfflineBytes.cleaned(Data(refused.utf8), code: "one-time", owner: owner), refused)
    }
    XCTAssertThrowsError(try OfflineBytes.screen(Data([0x89, 0x50, 0xFF]) + Data(data.utf8) + Data([0])))
    XCTAssertNoThrow(try OfflineBytes.screen(Data([0x89, 0x50, 0xFF])))
  }

  func testOnlyCanonicalPathsOfThisArtifactAreEverDownloadable() {
    let sha = String(repeating: "b", count: 64)
    let html = """
      <script src="/_static/chart.umd.min.js?v=1"></script><link href='/ds/brand/css'><link href="/ds/brand/css?v=4">
      <img srcset="/p/s1/assets/\(sha) 1x, /p/other/assets/\(sha) 2x"><img src="/_static/../api/me">
      <img src="/_static/x?secret=1"><img src="/p/s1/assets/short"><img src="//evil.example.com/_static/a.js">
      <img src="https://evil.example.com/_static/b.js"><script src="https://reader.example.com/_static/c.js"></script>
      <code>/_static/prose.js</code><a href="/_static/fonts/../../etc/passwd.woff2">x</a>
      """
    let scan = OfflineBytes.scan(Data(html.utf8), share: "s1", readerHost: "reader.example.com")
    XCTAssertEqual(
      Set(scan.resources.map(\.path)), ["/_static/chart.umd.min.js", "/ds/brand/css", "/p/s1/assets/\(sha)"])
    XCTAssertEqual(scan.unsupported, 7)
    let escaped = [
      #""\/p\/s1\/assets\/\#(sha)""#, #""\u002fp\x2fs1\u{2f}assets\57\#(sha.dropLast())\u0062""#,
      #"<img src="&#47;p&#x2F;s1&sol;assets&#x2f;\#(sha.dropLast())&#98;">"#,
      #"<a onclick="load('&sol;p\/s1\/assets\/\#(sha)')">"#,
      #"url(\2f p\2f s1\2f assets\2f \#(sha.dropLast())\62 )"#, #"url("\/p/s1/assets/\#(sha)")"#,
    ]
    for text in escaped {
      XCTAssertEqual(
        OfflineBytes.scan(Data(text.utf8), share: "s1", readerHost: "r").resources.map(\.path), ["/p/s1/assets/\(sha)"], text)
    }
    for text in [
      "load('/_static/' + name)", "load(`/p/s1/assets/${hash}`)", "src='/_static/%63hart.js'",
      #"src="/p/s1/assets/\#(sha.dropLast())\q""#,
    ] {
      let found = OfflineBytes.scan(Data(text.utf8), share: "s1", readerHost: "r")
      XCTAssertEqual(found.unsupported, 1, text)
      XCTAssertEqual(found.resources, [], text)
    }
    let css = "@import 'base.css'; a{background:url(inter/inter-400.woff2)} b{src:url(https://evil.example.com/x.woff2)}"
    XCTAssertEqual(
      OfflineBytes.scan(
        Data(css.utf8), share: "s1", readerHost: "reader.example.com", sheetAt: "/_static/fonts/fonts.css"
      ).resources.map(\.path), ["/_static/fonts/inter/inter-400.woff2"])
  }

  func testASavedArtifactIsCompleteCarriesNoCredentialAndAsksForNothingElse() async throws {
    let library = await saved()
    let copy = try XCTUnwrap(library.copy("art_1", origin: origin))
    XCTAssertFalse(copy.manifest.isPartial)
    XCTAssertEqual(copy.access, .open)
    XCTAssertEqual(
      Set(copy.manifest.documents[0].resources.map(\.path)),
      [
        "/_static/fonts/fonts.css", "/_static/fonts/inter/inter-400.woff2", "/_static/chart.umd.min.js",
        "/p/share1/assets/\(imageHash)",
      ])
    XCTAssertEqual(
      Set(fetcher.requests.compactMap(\.query)), ["c=code-home-3", "t=\(Self.assetToken(imageHash))"])
    for url in fetcher.requests { XCTAssertEqual(url.host, "reader.example.com") }
    for file in files() {
      let bytes = try Data(contentsOf: file)
      for secret in [Self.assetToken(imageHash), "code-home-3", "pat-secret"] {
        XCTAssertNil(bytes.range(of: Data(secret.utf8)), secret)
      }
    }
    XCTAssertEqual(try root.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    XCTAssertTrue(String(decoding: content.data(content.document.html)!, as: UTF8.self).contains("Version 3"))
    XCTAssertTrue(files().filter { $0.pathComponents.dropFirst(root.pathComponents.count).contains("tmp") }.isEmpty)
  }

  func testAFailedCaptureLeavesNothingAndTheNextTryCompletes() async throws {
    fetcher.fail("/p/share1/assets/\(imageHash)", URLError(.networkConnectionLost))
    let library = await saved()
    XCTAssertNil(library.copy("art_1", origin: origin))
    XCTAssertEqual(library.activity("art_1", origin: origin), .refused(.offline))
    XCTAssertTrue(accountFiles().filter { $0.lastPathComponent != "clock.json" }.isEmpty)
    fetcher.fail("/p/share1/assets/\(imageHash)", nil)
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.isPartial, false)
  }

  func testWhatCouldNotBeSavedMakesTheCopyPartialAndAMissNeverCausesADownload() async throws {
    let video = String(repeating: "c", count: 64)
    serveHome(extra: "<video src=\"/p/share1/assets/\(video)\"></video><script src=\"/_static/gone.js\"></script>")
    fetcher.answer("/p/share1/assets/\(video)", Data(), type: "video/mp4")
    var replays = 0
    var before = 0
    let fetcher = fetcher
    let library = makeLibrary(replay: { _ in
      replays += 1
      before = fetcher.requests.count
      return .missing(2)
    })
    _ = await saved(library)
    XCTAssertEqual(
      library.copy("art_1", origin: origin)?.manifest.allGaps, [.media: 1, .resource: 1, .script: 2])
    XCTAssertEqual(replays, 1)
    XCTAssertEqual(fetcher.requests.count, before)
  }

  func testAnAnswerThatIsNotTheSandboxedDocumentIsNeverStored() async {
    let refusals: [(String, Int, String, OfflineRefusal)] = [
      ("text/html", 200, "default-src 'none'", .reader), ("text/html", 200, "sandbox allow-same-origin", .reader),
      ("text/html", 302, "sandbox", .reader), ("text/html", 401, "sandbox", .reader),
      ("text/html", 503, "sandbox", .offline), ("text/html", 429, "sandbox", .busy),
      ("application/pdf", 200, "sandbox", .reader),
    ]
    for (type, status, policy, refusal) in refusals {
      fetcher.answer("/p/share1/v/3/embed", Data("<p>x</p>".utf8), type: type, status: status, policy: policy)
      var expired = false
      let library = makeLibrary()
      library.onUnauthorized = { _ in expired = true }
      _ = await saved(library)
      XCTAssertEqual(library.activity("art_1", origin: origin), .refused(refusal), "\(status) \(policy)")
      XCTAssertNil(library.copy("art_1", origin: origin))
      XCTAssertFalse(expired)
    }
  }

  func testAPolicyThatChangesDuringTheCaptureRefusesTheCopy() async {
    let backend = backend
    backend.onRead { read in if read == 2 { backend.set("password_active", .bool(true)) } }
    let library = await saved()
    XCTAssertEqual(library.activity("art_1", origin: origin), .refused(.password))
    XCTAssertNil(library.copy("art_1", origin: origin))

    backend.set("password_active", .bool(false))
    backend.onRead { read in backend.set("share_generation", .number(Double(read))) }
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertEqual(library.activity("art_1", origin: origin), .refused(.changed))
    XCTAssertNil(library.copy("art_1", origin: origin))
  }

  func testWithoutAPasscodeOrEnoughSpaceNothingIsFetched() async {
    for (library, refusal) in [
      (makeLibrary(hasPasscode: false), OfflineRefusal.noPasscode), (makeLibrary(freeBytes: 400 << 20), .noSpace),
    ] {
      _ = await saved(library)
      XCTAssertEqual(library.activity("art_1", origin: origin), .refused(refusal))
    }
    XCTAssertTrue(fetcher.requests.isEmpty)
    XCTAssertEqual(backend.reads, 0)
  }

  func testSigningOutDuringACaptureBringsNothingBack() async {
    let library = makeLibrary(replay: { [origin] _ in
      await MainActor.run { self.signOutNow?(origin) }
      return .complete
    })
    signOutNow = { library.end(origin: $0) }
    _ = await saved(library)
    XCTAssertTrue(accountFiles().isEmpty)
    XCTAssertNil(library.copy("art_1", origin: origin))
    await begin(library)
    XCTAssertTrue(library.copies(origin: origin).isEmpty)
  }

  private var signOutNow: ((String) -> Void)?

  func testAccountsAndServersShareNoBytesAndOnePurgeLeavesTheOthers() async throws {
    let store = newStore()
    let sessions = [
      session(), session(email: "b@example.com", tokenID: "tok-2"),
      session("https://other.example.com", tokenID: "tok-3"),
    ]
    var contents: [OfflineContent] = []
    for session in sessions {
      let library = makeLibrary(store: store)
      await begin(library, account(session))
      library.save("art_1", origin: session.origin)
      await library.waitForCaptures()
      contents.append(try XCTUnwrap(library.content("art_1", pageID: nil, origin: session.origin)))
    }
    let blob = contents[0].document.html.sha256
    XCTAssertEqual(files().filter { $0.lastPathComponent == blob }.count, 3)
    store.purge(origin: origin, keeping: sessions[1])
    XCTAssertEqual(contents.map { $0.data($0.document.html) != nil }, [false, true, true])
    store.purge(origin: origin)
    XCTAssertEqual(contents.map { $0.data($0.document.html) != nil }, [false, false, true])
  }

  func testACrashBeforeTheManifestLeavesNoCopyAndTheNextLaunchCleansUp() async throws {
    let store = newStore()
    let scope = store.scope(for: session())
    let sha = try scope.stage(Data("<p>half</p>".utf8), capture: "c1")
    let folder = root.appendingPathComponent(CommentDraftStore.path(origin, CommentDraftStore.owner(of: session())))
    let blobs = folder.appendingPathComponent("blobs")
    let orphanCopy = folder.appendingPathComponent("copies/\(OfflineStore.newCopyID())")
    try FileManager.default.createDirectory(at: blobs, withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: orphanCopy, withIntermediateDirectories: true)
    try Data("orphan".utf8).write(to: blobs.appendingPathComponent(OfflineStore.sha256(Data("orphan".utf8))))
    XCTAssertNotNil(scope.read(sha, capture: "c1"))
    XCTAssertTrue(try scope.load().manifests.isEmpty)

    let relaunched = newStore()
    relaunched.sweep(keeping: [session()])
    XCTAssertTrue(files().isEmpty)
    XCTAssertFalse(FileManager.default.fileExists(atPath: orphanCopy.path))
  }

  func testALaunchKeepsTheCopiesOfSignedInAccountsOnly() async {
    _ = await saved()
    newStore().sweep(keeping: [session()])
    let again = makeLibrary()
    await begin(again)
    XCTAssertNotNil(again.copy("art_1", origin: origin))
    newStore().sweep(keeping: [session(email: "b@example.com")])
    XCTAssertTrue(accountFiles().isEmpty)
  }

  private final class KeychainThatDoesNotAnswer: AccountStoring {
    var loaded: AccountsLoad
    var answered: Bool
    init(_ loaded: AccountsLoad, answered: Bool) {
      self.loaded = loaded
      self.answered = answered
    }
    func load() -> AccountsLoad { loaded }
    func save(_ account: Account) -> Bool { true }
    func remove(origin: String) {}
    func select(_ origin: String?) {}
  }

  func testALockedOrUnreadableKeychainAtLaunchRemovesNothingWhileAnAnsweredEmptyOneDoes() async {
    _ = await saved()
    let kept = accountFiles().count
    let launches: [(AccountsLoad, Bool, Bool)] = [
      (.unavailable, false, true), (.accounts([], selected: nil), false, true), (.accounts([], selected: nil), true, false),
    ]
    for (loaded, answered, keeps) in launches {
      let push = PushRegistrar(
        system: FakePushSystem(status: .denied), makeBackend: { _ in FakePushBackend() }, store: FakePushStore(),
        environment: "sandbox", defaults: UserDefaults(suiteName: "OfflineArtifactTests-\(UUID().uuidString)")!)
      _ = AppModel(
        push: push, reconciler: NotificationReconciler(tray: FakeTray()),
        accounts: KeychainThatDoesNotAnswer(loaded, answered: answered), pendingUnregisters: FakePendingStore(),
        offline: makeLibrary())
      XCTAssertEqual(accountFiles().count, keeps ? kept : 0)
    }
  }

  func testSignOutAndAnExpiredSignInRemoveTheCopiesAndTheSamePersonSigningInAgainKeepsThem() async {
    for leave in [0, 1, 2] {
      let library = makeLibrary()
      let push = PushRegistrar(
        system: FakePushSystem(status: .denied), makeBackend: { _ in FakePushBackend() }, store: FakePushStore(),
        environment: "sandbox", defaults: UserDefaults(suiteName: "OfflineArtifactTests-\(UUID().uuidString)")!)
      let model = AppModel(
        push: push, reconciler: NotificationReconciler(tray: FakeTray()), accounts: FakeAccountStore(session: session()),
        teardown: { _, _ in TeardownResult(confirmed: true) }, pendingUnregisters: FakePendingStore(), offline: library)
      await library.ready(origin)
      await library.heard(true, library.ask(origin))
      library.save("art_1", origin: origin)
      await library.waitForCaptures()
      XCTAssertNotNil(library.copy("art_1", origin: origin))
      model.adopt(session(tokenID: "tok-9"))
      await library.ready(origin)
      XCTAssertNotNil(library.copy("art_1", origin: origin))
      switch leave {
      case 0: await model.signOut()
      case 1: model.expire(rejecting: model.api!)
      default: model.adopt(session(email: "b@example.com", tokenID: "tok-5"))
      }
      XCTAssertNil(library.copy("art_1", origin: origin))
      XCTAssertTrue(accountFiles().filter { $0.lastPathComponent != "clock.json" }.isEmpty)
      library.end(origin: origin)
    }
  }

  func testTheHandlerServesOnlyTheOpenDocumentOfItsOwnCopy() async throws {
    backend.setPages([("pg_1", 1)])
    servePage("pg_1", version: 1)
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let base = OfflineScheme.origin(content.manifest.copyID)
    let main = base + content.document.html.path
    func ask(_ raw: String, method: String = "GET", from document: String? = nil) -> OfflineAnswer {
      var request = URLRequest(url: URL(string: raw)!)
      request.httpMethod = method
      request.mainDocumentURL = URL(string: document ?? main)
      return OfflineAnswer.of(request, content: content)
    }
    XCTAssertEqual(ask(main), .document(content.document.html))
    XCTAssertEqual(ask(main + "#x"), .document(content.document.html))
    guard case .resource = ask(base + "/_static/chart.umd.min.js?v=2") else { return XCTFail("library") }
    for refused in [
      "agnes-saved://\(OfflineStore.newCopyID())\(content.document.html.path)", "https://reader.example.com/_static/x.js",
      main + "?c=1", base + ":80" + content.document.html.path,
    ] {
      XCTAssertEqual(ask(refused), .refused, refused)
    }
    XCTAssertEqual(ask(main, method: "POST"), .refused)
    XCTAssertEqual(ask(main, from: base + "/p/share1/pages/pg_1/v/1/embed"), .refused)
    for missing in [
      base + "/p/share1/pages/pg_1/v/1/embed", base + "/_static/../copies/manifest.json",
      base + "/_static/%2e%2e/manifest.json", base + "/blobs/\(imageHash)", base + "/p/share1/assets/\(imageHash)?x=1", base + "/_static/CHART.umd.min.js",
    ] {
      XCTAssertEqual(ask(missing), .missing, missing)
    }
  }

  func testACopyLocksAfterFourteenDaysAtItsExpiryAndWhenTheClockGoesBackAndGoesAfterThirty() async throws {
    let library = await saved()
    func access() -> OfflineAccess? { library.copy("art_1", origin: origin)?.access }
    clock.advance(13 * 24 * 3600)
    library.tick(origin)
    XCTAssertEqual(access(), .open)
    clock.advance(-2 * 3600)
    XCTAssertEqual(access(), .clock)
    XCTAssertNil(library.content("art_1", pageID: nil, origin: origin))
    XCTAssertNil(library.route(for: ArtifactLink(ref: .id("art_1")), origin: origin))
    let relaunched = makeLibrary()
    stores.forEach { $0.flush() }
    await begin(relaunched)
    XCTAssertEqual(relaunched.copy("art_1", origin: origin)?.access, .clock)
    let check = await library.verify("art_1", origin: origin)
    XCTAssertEqual(check, .current)
    XCTAssertEqual(access(), .open)
    clock.advance(14 * 24 * 3600 - 1)
    XCTAssertEqual(access(), .open)
    clock.advance(1)
    XCTAssertEqual(access(), .unchecked)
    clock.advance(17 * 24 * 3600)
    library.tick(origin)
    XCTAssertNil(access())

    backend.set("expires_at", .string(ISO8601DateFormatter().string(from: clock.now.addingTimeInterval(3600))))
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertEqual(access(), .open)
    clock.advance(3601)
    XCTAssertEqual(access(), .expired)
  }

  func testOnlyAnAnswerOfTheServerIsACheckAndOnlyADenialRemovesTheCopy() async throws {
    let library = await saved()
    let saved = try XCTUnwrap(library.copy("art_1", origin: origin))
    clock.advance(2 * 3600)
    let silent: [(Error, OfflineCheck)] = [
      (OfflineFailure.unavailable, .unavailable), (APIError.transport("offline"), .unavailable),
      (APIError.invalidResponse, .unreadable),
      (APIError.rateLimited(retryAfterSeconds: 120), .rateLimited),
    ]
    for (error, expected) in silent {
      backend.fail(error)
      clock.advance(3601)
      let check = await library.verify("art_1", origin: origin)
      XCTAssertEqual(check, expected)
      XCTAssertEqual(library.copy("art_1", origin: origin), saved)
    }
    backend.fail(nil)
    let reads = backend.reads
    let backedOff = await library.verify("art_1", origin: origin)
    XCTAssertEqual(backedOff, .rateLimited)
    XCTAssertEqual(backend.reads, reads)
    library.save("art_1", origin: origin)
    XCTAssertEqual(library.activity("art_1", origin: origin), .refused(.busy))
    clock.advance(121)
    backend.set("data_mode", .string("team"))
    let unknown = await library.verify("art_1", origin: origin)
    XCTAssertEqual(unknown, .unreadable)
    XCTAssertEqual(library.copy("art_1", origin: origin), saved)
    backend.set("data_mode", .string("none"))
    let resting = await library.verify("art_1", origin: origin)
    XCTAssertEqual(resting, .unreadable)
    XCTAssertEqual(backend.reads, reads + 1)
    clock.advance(3601)
    let current = await library.verify("art_1", origin: origin)
    XCTAssertEqual(current, .current)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.checkedAt, clock.now)
    await library.verifyDue()
    XCTAssertEqual(backend.reads, reads + 2)
  }

  func testEveryDenialAndEveryPolicyThatNoLongerAllowsSavingRemovesTheCopy() async {
    let denials: [(FakeOfflineBackend) -> Void] = [
      { $0.fail(OfflineFailure.denied) },
      { $0.set("password_active", .bool(true)) }, { $0.set("data_mode", .string("viewer")) },
      { $0.set("status", .string("trashed")) }, { $0.set("content_kind", .string("sheet")) },
    ]
    for deny in denials {
      backend = FakeOfflineBackend()
      let library = await saved()
      XCTAssertNotNil(library.copy("art_1", origin: origin))
      deny(backend)
      let check = await library.verify("art_1", origin: origin)
      XCTAssertEqual(check, .removed)
      XCTAssertNil(library.copy("art_1", origin: origin))
      XCTAssertTrue(files().filter { $0.pathComponents.contains("blobs") }.isEmpty)
    }
  }

  func testOnlyAnExplicitYesOffersSavingAndAMissingAnswerIsNoCheck() async throws {
    var row = FakeOfflineBackend.row()
    let answers: [(JSONValue?, Bool)] = [(nil, false), (.null, false), (.string("true"), false), (.bool(true), true)]
    for (answer, offered) in answers {
      row["offline_copies"] = answer
      XCTAssertEqual(try OfflineTerms.decode(.object(row), requested: "art_1").offered, offered)
    }
    row["offline_copies"] = .bool(false)
    row["data_mode"] = .string("new")
    XCTAssertThrowsError(try OfflineTerms.decode(.object(row), requested: "art_1")) {
      XCTAssertEqual($0 as? OfflineFailure, .refused(.turnedOff))
    }
    let library = makeLibrary()
    library.begin(account())
    await library.ready(origin)
    for answer in [nil, false] as [Bool?] {
      await library.heard(answer, library.ask(origin))
      XCTAssertFalse(library.offersSaving("art_1", origin: origin))
      XCTAssertFalse(library.listsSaved(origin))
      library.save("art_1", origin: origin)
      await library.waitForCaptures()
      XCTAssertEqual(backend.reads, 0)
    }
    await library.heard(true, library.ask(origin))
    XCTAssertTrue(library.offersSaving("art_1", origin: origin))
    XCTAssertTrue(library.listsSaved(origin))
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    let saved = try XCTUnwrap(library.copy("art_1", origin: origin))
    backend.set("offline_copies", nil)
    backend.set("head_version", .number(4))
    clock.advance(3601)
    let check = await library.verify("art_1", origin: origin)
    XCTAssertEqual(check, .unreadable)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.checkedAt, saved.manifest.checkedAt)
    XCTAssertNil(library.offered(origin))
    library.save("art_1", origin: origin)
    XCTAssertNil(library.activity("art_1", origin: origin))
    clock.advance(OfflineAccess.lockAfter)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .unchecked)
  }

  func testTurningItOffRemovesEveryCopyOfThatServerAndNothingComesBack() async throws {
    fetcher.answer("/p/share1/v/3/embed", Data("<p>Plan</p>".utf8), type: "text/html")
    let library = await saved()
    let other = "https://other.example.com"
    for id in ["art_2", "art_3"] {
      library.save(id, origin: origin)
      await library.waitForCaptures()
    }
    await begin(library, account(session(other, tokenID: "tok-3")))
    library.save("art_1", origin: other)
    await library.waitForCaptures()
    XCTAssertEqual(library.copies(origin: origin).count, 3)
    let early = library.ask(origin)
    backend.fail(OfflineFailure.unavailable)
    let failed = await library.verify("art_1", origin: origin)
    XCTAssertEqual(failed, .unavailable)
    XCTAssertEqual(library.copies(origin: origin).count, 3)
    XCTAssertEqual(library.offered(origin), true)
    backend.fail(nil)
    let latch = Latch()
    defer { latch.open() }
    let reads = backend.reads
    backend.onRead { if $0 == reads + 1 { await latch.wait() } }
    library.save("art_4", origin: origin)
    try await until { backend.reads > reads }
    backend.set("offline_copies", .bool(false))
    let off = await library.verify("art_2", origin: origin)
    XCTAssertEqual(off, .turnedOff)
    backend.set("offline_copies", .bool(true))
    latch.open()
    await library.waitForCaptures()
    XCTAssertTrue(library.copies(origin: origin).isEmpty)
    XCTAssertFalse(library.offersSaving("art_4", origin: origin))
    await library.heard(true, early)
    XCTAssertEqual(library.offered(origin), false)
    XCTAssertEqual(library.copy("art_1", origin: other)?.access, .open)
    XCTAssertEqual(library.offered(other), true)
    await library.heard(true, library.ask(origin))
    XCTAssertTrue(library.copies(origin: origin).isEmpty)
    let relaunched = makeLibrary()
    await begin(relaunched)
    XCTAssertTrue(relaunched.copies(origin: origin).isEmpty)
    XCTAssertEqual(accountFiles().filter { $0.lastPathComponent == "manifest.json" }.count, 1)
  }

  func testTurningItOffBetweenTheReadAndTheCommitStoresNothing() async {
    for answer in [.bool(false), nil] as [JSONValue?] {
      backend = FakeOfflineBackend()
      let backend = backend
      backend.onRead { if $0 == 2 { backend.set("offline_copies", answer) } }
      let library = await saved()
      XCTAssertNil(library.copy("art_1", origin: origin))
      XCTAssertEqual(library.activity("art_1", origin: origin), .refused(answer == nil ? .notOffered : .turnedOff))
      XCTAssertNotEqual(library.offered(origin), true)
      XCTAssertTrue(accountFiles().filter { $0.lastPathComponent != "clock.json" }.isEmpty)
      library.end(origin: origin)
    }
  }

  func testACheckRemovesATrashedPageRefreshesAChangedOneAndKeepsTheRest() async throws {
    backend.setPages([("pg_1", 1), ("pg_2", 1)])
    servePage("pg_1", version: 1)
    servePage("pg_2", version: 1)
    let library = await saved()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.documents.map(\.pageID), [nil, "pg_1", "pg_2"])
    backend.setPages([("pg_2", 2)])
    servePage("pg_2", version: 2)
    let before = fetcher.requests.count
    let check = await library.verify("art_1", origin: origin)
    XCTAssertEqual(check, .outdated)
    XCTAssertNil(library.copy("art_1", origin: origin)?.manifest.document(pageID: "pg_1"))
    await library.waitForCaptures()
    let manifest = try XCTUnwrap(library.copy("art_1", origin: origin)?.manifest)
    XCTAssertEqual(manifest.documents.map(\.version), [3, 2])
    XCTAssertEqual(
      fetcher.requests.dropFirst(before).map(\.path), ["/p/share1/pages/pg_2/v/2/embed"])

    backend.set("head_version", .number(2))
    serveHome(version: 2)
    let lowered = await library.verify("art_1", origin: origin)
    XCTAssertEqual(lowered, .suspended)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .suspended)
    XCTAssertNil(library.content("art_1", pageID: nil, origin: origin))
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.document(pageID: nil)?.version, 2)

    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)

    backend.set("share_generation", .number(9))
    lowPower.value = true
    let shared = await library.verify("art_1", origin: origin)
    XCTAssertEqual(shared, .suspended)
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .suspended)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.outdated, true)
    let relaunched = makeLibrary()
    await begin(relaunched)
    XCTAssertEqual(relaunched.copy("art_1", origin: origin)?.access, .suspended)
    backend.fail(OfflineFailure.denied)
    let denied = await library.verify("art_1", origin: origin)
    XCTAssertEqual(denied, .removed)
    XCTAssertNil(library.copy("art_1", origin: origin))
  }

  func testAnOpenOldCopyKeepsItsBytesUntilItIsClosed() async throws {
    let library = await saved()
    var open = library.content("art_1", pageID: nil, origin: origin)
    let entry = try XCTUnwrap(open?.document.html)
    backend.set("head_version", .number(4))
    serveHome(version: 4)
    _ = await library.verify("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.document(pageID: nil)?.version, 4)
    XCTAssertNotNil(open?.data(entry))
    open = nil
    XCTAssertTrue(files().filter { $0.lastPathComponent == entry.sha256 }.isEmpty)
  }

  func testALockedCopyIsNeverShownAsTheFallback() async throws {
    let library = await saved()
    let copy = try XCTUnwrap(library.copy("art_1", origin: origin))
    for access in [OfflineAccess.unchecked, .expired, .clock, .suspended] {
      let opening = OfflineOpening()
      let attempt = opening.start()
      let locked = OfflineCopy(manifest: copy.manifest, access: access)
      opening.timedOut(attempt, copy: locked)
      XCTAssertEqual(opening.phase, .waiting)
      opening.unavailable(attempt, copy: locked)
      XCTAssertEqual(opening.phase, .locked(access))
    }
  }

  func testSavedLinksStayInTheCopy() async throws {
    let library = await saved()
    let manifest = try XCTUnwrap(library.copy("art_1", origin: origin)).manifest
    let policy = ReaderPolicy(readerURL: manifest.facts.readerURL, initial: nil, origin: URL(string: origin))
    func link(_ path: String) -> OfflineLink? {
      let saved = URL(string: OfflineScheme.origin(manifest.copyID) + path)!
      guard let url = OfflineLink.readerURL(saved, manifest: manifest) else { return nil }
      return OfflineLink.of(
        policy.decide(ReaderNavigationRequest(url: url, mainFrame: true, userActivated: true)), manifest: manifest)
    }
    XCTAssertEqual(link("/p/share1#costs"), .page(nil, fragment: "costs", version: nil))
    XCTAssertEqual(link("/p/share1/v/2"), .notSaved)
    XCTAssertEqual(link("/p/share1/pages/pg_9"), .notSaved)
    XCTAssertEqual(link("/p/share1/raw"), .notSaved)
    XCTAssertEqual(link("/p/share2"), .artifact(ArtifactLink(ref: .share("share2"))))
    XCTAssertEqual(
      OfflineLink.readerURL(URL(string: "agnes-saved://\(OfflineStore.newCopyID())/p/share1")!, manifest: manifest), nil)
    XCTAssertEqual(library.route(for: ArtifactLink(ref: .share("share1")), origin: origin)?.id, "art_1")
    XCTAssertNil(library.route(for: ArtifactLink(ref: .share("share2")), origin: origin))
  }

  func testAnExternalLinkAsksAfterATouchOrForAssistanceAndNeverTwice() {
    var uptime: TimeInterval = 100
    var gate = OfflineLinkGate(now: { uptime })
    XCTAssertFalse(gate.ask(assistive: false))
    gate.tapped()
    XCTAssertTrue(gate.ask(assistive: false))
    gate.tapped()
    XCTAssertFalse(gate.ask(assistive: false))
    XCTAssertFalse(gate.ask(assistive: true))
    gate.answered(opens: false)
    uptime += 1.9
    gate.tapped()
    XCTAssertFalse(gate.ask(assistive: false))
    XCTAssertFalse(gate.ask(assistive: true))
    uptime += 0.2
    XCTAssertFalse(gate.ask(assistive: false))
    XCTAssertTrue(gate.ask(assistive: true))
    gate.answered(opens: true)
    gate.held()
    uptime += 20
    XCTAssertTrue(gate.ask(assistive: false))
    gate.answered(opens: true)
    gate.tapped()
    uptime += 3
    XCTAssertFalse(gate.ask(assistive: false))
  }

  func testAssistanceFollowsSavedLinksAtOnceAndExternalOnesOnlyThroughTheQuestion() async throws {
    backend.setPages([("pg_1", 1)])
    servePage("pg_1", version: 1)
    serveHome(
      extra: "<a id=page href='/p/share1/pages/pg_1#x'>p</a><a id=out href='https://example.com/?d=1'>o</a>")
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    for assistive in [false, true] {
      var asked: [URL] = []
      var answer: ((Bool) -> Void)?
      let reader = OfflineReader(
        assistive: { assistive },
        ask: {
          asked.append($0)
          answer = $1
        })
      var links: [OfflineLink] = []
      reader.onLink = { links.append($0) }
      await reader.open(content, fragment: nil)
      try await until { reader.phase != .loading }
      func click(_ id: String) async throws {
        _ = try await reader.webView?.callAsyncJavaScript(
          "document.getElementById(id).click()", arguments: ["id": id], in: nil, contentWorld: .page)
        try await Task.sleep(for: .milliseconds(300))
      }
      try await click("page")
      XCTAssertEqual(links, [.page("pg_1", fragment: "x", version: nil)])
      try await click("out")
      try await click("out")
      XCTAssertEqual(asked.map(\.absoluteString), assistive ? ["https://example.com/?d=1"] : [])
      XCTAssertEqual(links.count, 1)
      answer?(true)
      XCTAssertEqual(links.count, assistive ? 2 : 1)
      reader.close()
    }
  }

  func testACheckThatClearsTheCopyBringsTheScreenBackByItself() async throws {
    let library = await saved()
    for shownFirst in [true, false] {
      let fallback = OfflineFallback(sleep: { _ in })
      var presented = 0
      fallback.onSaved = { presented += 1 }
      let attempt = await fallback.begin(
        library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: !shownFirst)
      if shownFirst { try await until { fallback.showsSaved } }
      XCTAssertFalse(fallback.readerAnswered(attempt, status: 403, signIn: false))
      XCTAssertFalse(fallback.showsSaved)
      fallback.reassess()
      XCTAssertFalse(fallback.showsSaved)
      await fallback.check?.value
      XCTAssertTrue(fallback.showsSaved)
      XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
      XCTAssertEqual(presented, shownFirst ? 2 : 1)
      fallback.close()
    }
    let fallback = OfflineFallback(sleep: { _ in })
    let attempt = await fallback.begin(
      library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: true)
    backend.fail(OfflineFailure.unavailable)
    XCTAssertFalse(fallback.readerAnswered(attempt, status: 403, signIn: false))
    await fallback.check?.value
    XCTAssertFalse(fallback.showsSaved)
    backend.fail(nil)
    _ = await library.verify("art_1", origin: origin)
    fallback.reassess()
    XCTAssertTrue(fallback.showsSaved)
  }

  func testAnArtifactOverTheTotalLimitIsRefusedWithItsReusedPages() async throws {
    backend.setPages([("pg_1", 1)])
    servePage("pg_1", version: 1)
    let measured = await saved()
    let size = try XCTUnwrap(measured.copy("art_1", origin: origin)?.manifest.size)
    let exact = makeLibrary(total: size)
    await begin(exact)
    exact.save("art_1", origin: origin)
    await exact.waitForCaptures()
    XCTAssertNil(exact.activity("art_1", origin: origin))
    let growing = makeLibrary(total: size + 10)
    await begin(growing)
    backend.setPages([("pg_1", 1), ("pg_2", 1)])
    servePage("pg_2", version: 1)
    _ = await growing.verify("art_1", origin: origin)
    await growing.waitForCaptures()
    XCTAssertEqual(growing.activity("art_1", origin: origin), .refused(.tooLarge))
    XCTAssertEqual(growing.copy("art_1", origin: origin)?.manifest.documents.count, 2)
  }

  func testOnlyTheDocumentItselfAndItsFragmentsEverNavigate() {
    let document = URL(string: "agnes-saved://abc/p/s1/v/1/embed")!
    func decide(_ raw: String, main: Bool? = true, link: Bool = false, download: Bool = false) -> OfflineNavigation {
      OfflineNavigation.decide(
        URL(string: raw)!, mainFrame: main, linkActivated: link, download: download, document: document)
    }
    XCTAssertEqual(decide(document.absoluteString), .allow)
    XCTAssertEqual(decide(document.absoluteString + "#far"), .allow)
    XCTAssertEqual(decide(document.absoluteString, download: true), .cancel)
    XCTAssertEqual(decide(document.absoluteString, main: false), .cancel)
    XCTAssertEqual(decide("about:srcdoc", main: false), .allow)
    for raw in ["https://evil.example.com/", "agnes-saved://abd/p/s1/v/1/embed", "about:blank", "data:text/html,x", "tel:1"] {
      XCTAssertEqual(decide(raw), .cancel, raw)
      XCTAssertEqual(decide(raw, main: nil, link: true), .consider(URL(string: raw)!), raw)
    }
  }

  func testTheReaderStaysClosedWhenALayerCannotBeSetUp() async throws {
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let system = OfflineLockdown.system
    let broken = [
      OfflineLockdown(compile: { throw URLError(.unknown) }, proxies: system.proxies),
      OfflineLockdown(compile: { nil }, proxies: system.proxies),
      OfflineLockdown(compile: system.compile, proxies: { _, _ in }),
    ]
    for lockdown in broken {
      let reader = OfflineReader(lockdown: lockdown)
      await reader.open(content, fragment: nil)
      XCTAssertEqual(reader.phase, .unsafe)
      XCTAssertNil(reader.webView)
      let replay = await OfflineReplayer.run(content, lockdown: lockdown, limit: .seconds(1), quiet: .zero)
      XCTAssertEqual(replay, .unsafe)
    }
  }

  func testTheRealReaderRunsTheDocumentWithoutAnyWayOutAndTheReplayReportsWhatIsMissing() async throws {
    serveHome(extra: "<script>document.title = String(window.Chart)</script>")
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let reader = OfflineReader()
    await reader.open(content, fragment: nil)
    try await until { reader.phase != .loading }
    XCTAssertEqual(reader.phase, .shown)
    let view = try XCTUnwrap(reader.webView)
    let seen = try await view.callAsyncJavaScript(
      """
      const tries = async (run) => { try { await run(); return 'open' } catch (error) { return 'closed' } };
      return [document.title, typeof RTCPeerConnection, typeof WebTransport, self.origin,
        await tries(() => fetch('https://evil.example.com/', { mode: 'no-cors' })),
        await tries(() => fetch(location.href)),
        await tries(() => { new WebSocket('wss://evil.example.com/') }),
        typeof (window.webkit && window.webkit.messageHandlers && Object.keys(window.webkit.messageHandlers)[0])];
      """, arguments: [:], in: nil, contentWorld: .page)
    XCTAssertEqual(
      seen as? [String], ["1", "undefined", "undefined", "null", "closed", "closed", "closed", "undefined"])
    XCTAssertEqual(reader.handler?.misses, [])
    reader.close()

    serveHome(version: 4, extra: "<script>setTimeout(() => { new Image().src = '/p/share1/' + 'assets/late' }, 10)</script>")
    backend.set("head_version", .number(4))
    _ = await library.verify("art_1", origin: origin)
    await library.waitForCaptures()
    let late = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let replay = await OfflineReplayer.run(late)
    XCTAssertEqual(replay, .missing(1))
    let endless = await OfflineReplayer.run(late, lockdown: .system, limit: .milliseconds(1), quiet: .seconds(9))
    XCTAssertNotEqual(endless, .complete)
  }

  func testOnlyTheServersOwnErrorShapeIsADenial() {
    let typed = #"{"detail":{"error":"artifact_not_found"}}"#
    let answers: [(Int, String, Bool, OfflineFailure)] = [
      (404, typed, true, .denied), (403, typed, true, .denied), (404, typed, false, .unreadable),
      (404, "<html>404</html>", true, .unreadable), (403, "", true, .unreadable),
      (404, #"{"detail":"Not Found"}"#, true, .unreadable), (403, #"{"detail":{"error":""}}"#, true, .unreadable),
      (401, "<html>", true, .unreadable), (401, #"{"detail":"Not authenticated"}"#, true, .unauthorized),
      (429, "", true, .rateLimited(90)), (503, typed, true, .unavailable), (302, "", true, .unreadable),
    ]
    for (status, body, sameOrigin, expected) in answers {
      XCTAssertEqual(
        OfflineFailure.of(status: status, body: Data(body.utf8), retryAfter: "90", sameOrigin: sameOrigin), expected,
        "\(status) \(body)")
    }
    XCTAssertThrowsError(
      try OfflinePageRef.decodeList(
        .object([
          "data": .array([
            .object([
              "id": .string("pg_1"), "kind": .string("page"), "title": .string("P"), "trashed_at": .null,
              "head_version": .number(2), "source_type": .string("new-live-kind"),
            ])
          ])
        ])))
  }

  func testATokenFoundInAStylesheetReachesItsImageAndStoredBytesAreReusedWhileFresh() async throws {
    let nested = Data([0x89, 0x50, 0x4E, 0x47, 9])
    let hash = OfflineStore.sha256(nested)
    fetcher.answer(
      "/_static/theme.css", Data("a{background:url(/p/share1/assets/\(hash)?t=\(Self.assetToken(hash)))}".utf8), type: "text/css")
    fetcher.answer("/p/share1/assets/\(hash)", nested, type: "image/png")
    serveHome(extra: "<link rel=stylesheet href='/_static/theme.css'>")
    let library = await saved()
    XCTAssertTrue(fetcher.requests.contains { $0.path.hasSuffix(hash) && $0.query == "t=\(Self.assetToken(hash))" })
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.isPartial, false)

    clock.advance(3600)
    var before = fetcher.requests.count
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertEqual(fetcher.requests.dropFirst(before).map(\.path), ["/p/share1/v/3/embed"])
    clock.advance(24 * 3600)
    before = fetcher.requests.count
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    let again = fetcher.requests.dropFirst(before).map(\.path)
    XCTAssertTrue(again.contains("/_static/theme.css"))
    XCTAssertFalse(again.contains { $0.contains("/assets/") })
  }

  func testADisplayedCopyClosesAtItsDeadlineAndOnAClockChange() async throws {
    let library = await saved()
    let fallback = OfflineFallback(sleep: { _ in })
    let attempt = await fallback.begin(
      library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: true)
    fallback.fallBack(attempt)
    XCTAssertTrue(fallback.showsSaved)
    let shown = fallback.reader
    let revision = library.revision
    clock.advance(14 * 24 * 3600)
    library.reassess()
    XCTAssertNotEqual(library.revision, revision)
    fallback.reassess()
    XCTAssertEqual(fallback.opening.phase, .locked(.unchecked))
    XCTAssertFalse(fallback.showsSaved)
    XCTAssertEqual(shown?.phase, .closed)
  }

  func testALateDenialOfTheRunningOpenRevokesTheShownCopyForGood() async throws {
    for late in [0, 1, 2] {
      backend = FakeOfflineBackend()
      let library = await saved()
      let fallback = OfflineFallback(sleep: { _ in })
      let attempt = await fallback.begin(
        library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: false)
      try await until { fallback.showsSaved }
      XCTAssertTrue(fallback.showsSaved)
      let shown = fallback.reader
      backend.fail(OfflineFailure.denied)
      switch late {
      case 0: XCTAssertFalse(fallback.readerAnswered(attempt, status: 403, signIn: false))
      case 1: XCTAssertFalse(fallback.failed(attempt, APIError.server(status: 404, code: "artifact_not_found", message: nil)))
      default:
        XCTAssertEqual(fallback.answered(attempt), .keepSaved)
        XCTAssertTrue(fallback.showsSaved)
        XCTAssertFalse(fallback.readerAnswered(attempt, status: 401, signIn: false))
      }
      XCTAssertFalse(fallback.showsSaved)
      XCTAssertEqual(shown?.phase, .closed)
      await fallback.check?.value
      XCTAssertNil(library.copy("art_1", origin: origin))
      XCTAssertFalse(fallback.showPage(nil))
      let stale = await fallback.begin(
        library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: true)
      XCTAssertEqual(fallback.answered(attempt), .stale)
      XCTAssertTrue(fallback.opening.isWaiting(stale))
    }
  }

  func testSwitchingSavedPagesKeepsTheRunningOpenUntilItIsAnswered() async throws {
    backend.setPages([("pg_1", 1)])
    servePage("pg_1", version: 1)
    for denies in [true, false] {
      let library = await saved()
      let fallback = OfflineFallback(sleep: { _ in })
      let attempt = await fallback.begin(
        library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: false)
      let url = URL(string: "https://reader.example.com/p/share1/v/3/embed?c=1")!
      fallback.ask(url, attempt: attempt)
      var finished = false
      let hold = Latch()
      defer { hold.open() }
      let work = fallback.run(attempt) {
        await hold.wait()
        finished = !Task.isCancelled
      }
      try await until { fallback.showsSaved }
      fallback.leave(attempt)
      XCTAssertTrue(fallback.showPage("pg_1"))
      XCTAssertEqual(fallback.online, OfflineFallback.Online(url: url, attempt: attempt))
      hold.open()
      await work.value
      XCTAssertTrue(finished)
      if denies {
        backend.fail(OfflineFailure.denied)
        XCTAssertFalse(fallback.readerAnswered(attempt, status: 403, signIn: false))
        await fallback.check?.value
        XCTAssertNil(library.copy("art_1", origin: origin))
        XCTAssertFalse(fallback.showsSaved)
        backend.fail(nil)
      } else {
        XCTAssertEqual(fallback.answered(attempt), .keepSaved)
        XCTAssertEqual(fallback.content?.document.pageID, "pg_1")
      }
      XCTAssertNil(fallback.online)
      fallback.close()
    }
  }

  func testLeavingTheScreenEndsItsReaderAndItsRunningOpen() async throws {
    let library = await saved()
    let system = OfflineLockdown.system
    let compiling = Latch()
    let slow = OfflineLockdown(
      compile: {
        await compiling.wait()
        return try await system.compile()
      }, proxies: system.proxies)
    let fallback = OfflineFallback(sleep: { _ in }, makeReader: { OfflineReader(lockdown: slow) })
    fallback.hold()
    let attempt = await fallback.begin(
      library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: true)
    fallback.fallBack(attempt)
    fallback.openReader(fragment: nil, instance: URL(string: origin)!, onLink: { _ in })
    let reader = try XCTUnwrap(fallback.reader)
    fallback.release()
    fallback.hold()
    await withCheckedContinuation { next in DispatchQueue.main.async { next.resume() } }
    XCTAssertTrue(fallback.showsSaved)
    fallback.release()
    try await until { !fallback.showsSaved }
    compiling.open()
    for _ in 0..<20 { await withCheckedContinuation { next in DispatchQueue.main.async { next.resume() } } }
    XCTAssertEqual(reader.phase, .closed)
    XCTAssertNil(reader.webView)
    XCTAssertEqual(reader.handler?.requests, 0)
    XCTAssertEqual(fallback.answered(attempt), .stale)
    XCTAssertFalse(fallback.readerAnswered(attempt, status: 403, signIn: false))
    fallback.reassess()
    XCTAssertFalse(fallback.showsSaved)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
  }

  func testAClosedReaderReleasesItsPage() async throws {
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let reader = OfflineReader()
    await reader.open(content, fragment: nil)
    try await until { reader.phase != .loading }
    weak let view = reader.webView
    XCTAssertNotNil(view)
    reader.close()
    try await until { view == nil }
    XCTAssertNil(view)
  }

  func testACancelledSetupNeverLoadsTheDocument() async throws {
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let reader = OfflineReader()
    let opening = Task { await reader.open(content, fragment: nil) }
    try await until { reader.webView != nil }
    opening.cancel()
    await opening.value
    XCTAssertEqual(reader.phase, .closed)
    XCTAssertEqual(reader.handler?.requests, 1)
  }

  private final class Latch: @unchecked Sendable {
    private let lock = NSLock()
    private var waiting: CheckedContinuation<Void, Never>?
    private var opened = false
    func wait() async {
      await withCheckedContinuation { continuation in
        let resume = lock.withLock { () -> Bool in
          if !opened { waiting = continuation }
          return opened
        }
        if resume { continuation.resume() }
      }
    }
    func open() {
      let continuation = lock.withLock { () -> CheckedContinuation<Void, Never>? in
        opened = true
        defer { waiting = nil }
        return waiting
      }
      continuation?.resume()
    }
  }

  func testAnOlderCheckOrCaptureNeverClearsANewerSuspension() async throws {
    let library = await saved()
    let latch = Latch()
    defer { latch.open() }
    let reads = backend.reads
    backend.onRead { if $0 == reads + 1 { await latch.wait() } }
    async let older = library.verify("art_1", origin: origin)
    try await until { backend.reads > reads }
    await library.suspend("art_1", origin: origin)
    backend.fail(OfflineFailure.unavailable)
    let confirming = await library.verify("art_1", origin: origin)
    XCTAssertEqual(confirming, .unavailable)
    backend.fail(nil)
    latch.open()
    let late = await older
    XCTAssertEqual(late, .none)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .suspended)
    let relaunched = makeLibrary()
    stores.forEach { $0.flush() }
    await begin(relaunched)
    XCTAssertEqual(relaunched.copy("art_1", origin: origin)?.access, .suspended)

    let cleared = await library.verify("art_1", origin: origin)
    XCTAssertEqual(cleared, .current)
    let hold = Latch()
    defer { hold.open() }
    let before = backend.reads
    backend.onRead { if $0 == before + 2 { await hold.wait() } }
    library.save("art_1", origin: origin)
    try await until { backend.reads >= before + 2 }
    await library.suspend("art_1", origin: origin)
    hold.open()
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .suspended)
    XCTAssertEqual(library.activity("art_1", origin: origin), .refused(.superseded))
  }

  func testTwoSuspensionsAtOnceBothReachTheDisk() async throws {
    _ = await saved()
    stores.forEach { $0.flush() }
    let blocked = Flag()
    let entered = Flag()
    let gate = DispatchSemaphore(value: 0)
    let store = OfflineStore(
      root: root,
      readData: {
        if blocked.value {
          entered.value = true
          gate.wait()
        }
        return try? Data(contentsOf: $0)
      })
    let library = makeLibrary(store: store)
    await begin(library)
    blocked.value = true
    let scope = store.scope(for: session())
    let held = expectation(description: "holder")
    DispatchQueue(label: "holder").async {
      _ = try? scope.load()
      held.fulfill()
    }
    defer { gate.signal() }
    try await until { entered.value }
    let first = Task { await library.suspend("art_1", origin: origin) }
    try await until { library.copy("art_1", origin: origin)?.access == .suspended }
    let second = Task { await library.suspend("art_1", origin: origin) }
    for _ in 0..<20 { await Task.yield() }
    blocked.value = false
    gate.signal()
    await fulfillment(of: [held], timeout: 30)
    await first.value
    await second.value
    let relaunched = makeLibrary()
    store.flush()
    await begin(relaunched)
    XCTAssertEqual(relaunched.copy("art_1", origin: origin)?.access, .suspended)
  }

  func testLeavingAnOldAttemptNeverCancelsTheNextOne() async {
    let library = makeLibrary()
    await begin(library)
    let fallback = OfflineFallback(sleep: { _ in })
    func open(_ pageID: String?) async -> Int {
      await fallback.begin(library, artifactID: "art_1", origin: origin, pageID: pageID, pinned: nil, patient: false)
    }
    let first = await open(nil)
    var cancelled: [Int] = []
    func work(_ attempt: Int) -> Task<Void, Never> {
      fallback.run(attempt) {
        try? await Task.sleep(for: .milliseconds(100))
        if Task.isCancelled { cancelled.append(attempt) }
      }
    }
    let old = work(first)
    let second = await open("pg_1")
    let next = work(second)
    fallback.leave(first)
    let stale = work(first)
    for task in [old, next, stale] { await task.value }
    XCTAssertEqual(cancelled, [first, first])
    XCTAssertTrue(fallback.opening.isWaiting(second))
    let last = work(second)
    fallback.leave(second)
    await last.value
    XCTAssertEqual(cancelled, [first, first, second])
  }

  func testAnUnchangedBlobIsNeverReplacedAndADamagedOneIsRepaired() async throws {
    let library = await saved()
    let entry = try XCTUnwrap(library.copy("art_1", origin: origin)).manifest.documents[0].html
    let blob = try XCTUnwrap(files().first { $0.lastPathComponent == entry.sha256 })
    func identity() throws -> Int {
      try XCTUnwrap(FileManager.default.attributesOfItem(atPath: blob.path)[.systemFileNumber] as? Int)
    }
    let first = try identity()
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertEqual(try identity(), first)
    try Data("damaged".utf8).write(to: blob)
    XCTAssertNil(library.content("art_1", pageID: nil, origin: origin)?.data(entry))
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertNotNil(library.content("art_1", pageID: nil, origin: origin)?.data(entry))
  }

  func testARefreshThatComesOutLessCompleteKeepsTheCompleteCopy() async throws {
    for asked in [false, true] {
      backend = FakeOfflineBackend()
      serveHome()
      let library = await saved()
      let first = try XCTUnwrap(library.copy("art_1", origin: origin)).manifest
      XCTAssertFalse(first.isPartial)
      backend.set("head_version", .number(4))
      serveHome(version: 4, extra: "<script src='/_static/gone.js'></script>")
      if asked { library.save("art_1", origin: origin) } else { _ = await library.verify("art_1", origin: origin) }
      await library.waitForCaptures()
      let kept = try XCTUnwrap(library.copy("art_1", origin: origin))
      XCTAssertEqual(kept.manifest.copyID, first.copyID)
      XCTAssertTrue(kept.outdated)
      XCTAssertEqual(library.activity("art_1", origin: origin), asked ? .refused(.lessComplete) : nil)
      let requests = fetcher.requests.count
      await library.verifyDue()
      await library.waitForCaptures()
      XCTAssertEqual(fetcher.requests.count, requests)
      serveHome(version: 4)
      clock.advance(3601)
      await library.verifyDue()
      await library.waitForCaptures()
      let next = try XCTUnwrap(library.copy("art_1", origin: origin))
      XCTAssertEqual(next.manifest.document(pageID: nil)?.version, 4)
      XCTAssertFalse(next.outdated)
      backend.set("share_generation", .number(7))
      serveHome(version: 4, extra: "<script src='/_static/gone.js'></script>")
      _ = await library.verify("art_1", origin: origin)
      await library.waitForCaptures()
      let replaced = try XCTUnwrap(library.copy("art_1", origin: origin))
      XCTAssertTrue(replaced.manifest.isPartial)
      XCTAssertEqual(replaced.access, .open)
      library.end(origin: origin)
      stores.forEach { $0.flush() }
    }
  }

  func testPageAliasesAndTheHomePageResolveFromTheManifest() async throws {
    backend.setPages([("pg_1", 1)])
    servePage("pg_1", version: 1)
    serveHome(
      extra: """
        <a href='/p/share1/pages/pg_moved'>a</a><a href='/p/share1/pages/pg_home'>b</a>
        <a href='/p/share1/pages/pg_elsewhere'>c</a><a href='/p/share1/pages/pg_gone'>d</a>
        """)
    let library = await saved()
    let manifest = try XCTUnwrap(library.copy("art_1", origin: origin)).manifest
    let pages: [(String?, String??)] = [
      (nil, .some(nil)), ("home", .some(nil)), ("ap_home", .some(nil)), ("pg_home", .some(nil)), ("pg_1", "pg_1"),
      ("pg_moved", "pg_1"), ("pg_elsewhere", nil), ("pg_gone", nil),
    ]
    for (ref, expected) in pages {
      let name = ref ?? "none"
      XCTAssertEqual(manifest.document(ref: ref).map(\.pageID), expected, name)
      let link = OfflineLink.of(.showPage(ref, fragment: nil, version: nil), manifest: manifest)
      XCTAssertEqual(link, expected.map { .page($0, fragment: nil, version: nil) } ?? .notSaved, name)
      let route = library.route(for: ArtifactLink(ref: .share("share1"), pageID: ref), origin: origin)
      XCTAssertEqual(route.map(\.pageID), expected, name)
    }
    backend.set("title", .string("Renamed"))
    _ = await library.verify("art_1", origin: origin)
    let renamed = try XCTUnwrap(library.copy("art_1", origin: origin)).manifest
    XCTAssertEqual(renamed.facts.title, "Renamed")
    XCTAssertEqual(renamed.aliases, manifest.aliases)
    XCTAssertEqual(renamed.homeID, manifest.homeID)
  }

  func testASignInPageAnsweringAPageLookupEndsNoSignInAndKeepsTheCopy() async throws {
    var ended = 0
    let library = await saved()
    library.onUnauthorized = { _ in ended += 1 }
    let copy = try XCTUnwrap(library.copy("art_1", origin: origin))
    serveHome(extra: "<a href='/p/share1/pages/pg_gateway'>a</a>")
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertEqual(ended, 0)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.copyID, copy.manifest.copyID)
    XCTAssertEqual(OfflineFailure.of(APIError.unauthorized), .unreadable)
  }

  func testPageReferencesAreDistinctAndLimitedWhileScanning() {
    let many = (0..<20_000).map { "/p/share1/pages/pg_\($0) /p/share1/pages/pg_\($0)" }.joined(separator: " ")
    let refs = OfflineBytes.pageRefs(Data(many.utf8), share: "share1", excluding: ["pg_0"], limit: 50)
    XCTAssertEqual(refs, (1...50).map { "pg_\($0)" })
  }

  func testALinkInAPinnedSavedPageUsesTheVersionOfItsTarget() async throws {
    backend.setPages([("pg_1", 1)])
    servePage("pg_1", version: 1)
    let library = await saved()
    let fallback = OfflineFallback(sleep: { _ in })
    let attempt = await fallback.begin(
      library, artifactID: "art_1", origin: origin, pageID: nil, pinned: 3, patient: true)
    fallback.fallBack(attempt)
    XCTAssertTrue(fallback.showsSaved)
    XCTAssertFalse(fallback.showPage("pg_1", pinned: 3))
    XCTAssertTrue(fallback.showPage("pg_1", pinned: 1))
    XCTAssertEqual(fallback.content?.document.pageID, "pg_1")
    XCTAssertTrue(fallback.showPage(nil))
    fallback.reassess()
    XCTAssertEqual(fallback.content?.document.pageID, nil)
    XCTAssertTrue(fallback.showsSaved)
    fallback.close()
  }

  func testAnEndedSignInLocksItsCopiesAtOnceWithoutRemovingThem() async throws {
    let ends = clock.now.addingTimeInterval(3600)
    let session = AuthSession(
      origin: origin, token: "pat-secret", tokenID: "tok-1", email: "a@example.com",
      expiresAt: ISO8601DateFormatter().string(from: ends))
    let library = makeLibrary()
    await begin(library, account(session))
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    clock.advance(3601)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .signIn)
    XCTAssertNil(library.content("art_1", pageID: nil, origin: origin))
    library.tick(origin)
    clock.advance(-7200)
    XCTAssertNotEqual(library.copy("art_1", origin: origin)?.access, .open)
    XCTAssertFalse(accountFiles().isEmpty)
  }

  func testTheListSwitchesOnADropKeepsTheChoiceAndComesBack() {
    var shelf = ArtifactShelf()
    shelf.choose(.list(.mine))
    shelf.dropped(hasCopies: false)
    XCTAssertEqual(shelf.scope, .list(.mine))
    shelf.dropped(hasCopies: true)
    XCTAssertEqual(shelf.scope, .saved)
    shelf.recovered()
    XCTAssertEqual(shelf.scope, .list(.mine))
    shelf.dropped(hasCopies: true)
    shelf.choose(.list(.all))
    shelf.dropped(hasCopies: true)
    XCTAssertEqual(shelf.scope, .list(.all))
    shelf.recovered()
    shelf.choose(.saved)
    shelf.dropped(hasCopies: true)
    shelf.recovered()
    XCTAssertEqual(shelf.scope, .saved)
  }

  func testAnAnsweredOpenNeverFallsBackAndASpentCodeRevokesNothing() async throws {
    let library = await saved()
    let fallback = OfflineFallback(sleep: { _ in await Task.yield() })
    let first = await fallback.begin(
      library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: false)
    XCTAssertEqual(fallback.answered(first), .show)
    for _ in 0..<50 { await Task.yield() }
    XCTAssertFalse(fallback.showsSaved)
    let second = await fallback.begin(
      library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: true)
    XCTAssertFalse(fallback.readerAnswered(second, status: 401, signIn: true))
    await fallback.check?.value
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
    let reads = backend.reads
    _ = await fallback.begin(library, artifactID: "art_1", origin: origin, pageID: nil, pinned: nil, patient: true)
    XCTAssertEqual(backend.reads, reads)
  }

  func testAReaderClosedDuringItsSetupNeverLoadsAnything() async throws {
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let system = OfflineLockdown.system
    for signsOut in [false, true] {
      let compiling = Latch()
      let reader = OfflineReader(
        lockdown: OfflineLockdown(
          compile: {
            await compiling.wait()
            return try await system.compile()
          }, proxies: system.proxies))
      let opening = Task { await reader.open(content, fragment: nil) }
      try await until { reader.handler != nil }
      if signsOut { library.end(origin: origin) } else { reader.close() }
      compiling.open()
      await opening.value
      XCTAssertNil(reader.webView)
      XCTAssertNotEqual(reader.phase, .shown)
      XCTAssertEqual(reader.handler?.requests, 0)
    }
  }

  func testACopyWhoseSetupIsNotSafeIsRefusedWhileATimeoutOnlyMakesItPartial() async {
    let refused = await saved(makeLibrary(replay: { _ in .unsafe }))
    XCTAssertEqual(refused.activity("art_1", origin: origin), .refused(.protection))
    XCTAssertNil(refused.copy("art_1", origin: origin))
    let partial = await saved(makeLibrary(replay: { _ in .unfinished }))
    XCTAssertEqual(partial.copy("art_1", origin: origin)?.manifest.allGaps, [.unchecked: 1])
  }

  func testFilesThatCannotBeReadYetAreNeitherEmptyNorOverwritten() async throws {
    let first = await saved()
    clock.advance(3600)
    first.enterBackground()
    let before = files().map { ($0, try? Data(contentsOf: $0)) }
    let locked = Flag()
    locked.value = true
    let store = OfflineStore(root: root, readData: { locked.value ? nil : try? Data(contentsOf: $0) })
    let library = makeLibrary(store: store)
    await begin(library)
    library.enterBackground()
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    store.sweep(keeping: [session()])
    store.flush()
    XCTAssertEqual(before.map(\.1), before.map { try? Data(contentsOf: $0.0) })
    locked.value = false
    library.reloadUnavailable()
    await library.ready(origin)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.access, .open)
  }

  private final class FakeSchemeTask: NSObject, WKURLSchemeTask {
    let request: URLRequest
    private(set) var response: URLResponse?
    private(set) var data = Data()
    private(set) var ended = 0
    private(set) var failure: Error?
    init(_ raw: String, main: String) {
      var request = URLRequest(url: URL(string: raw)!)
      request.mainDocumentURL = URL(string: main)
      self.request = request
    }
    func didReceive(_ response: URLResponse) { self.response = response }
    func didReceive(_ data: Data) { self.data += data }
    func didFinish() { ended += 1 }
    func didFailWithError(_ error: Error) {
      failure = error
      ended += 1
    }
  }

  func testTheHandlerReadsFewBlobsAtOnceSharesThemAndDropsStoppedWork() async throws {
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    final class Meter: @unchecked Sendable {
      let lock = NSLock()
      var now = 0, most = 0, total = 0
      let gate = DispatchSemaphore(value: 0)
    }
    let meter = Meter()
    let handler = OfflineSchemeHandler(content: content) { content, entry in
      meter.lock.withLock {
        meter.now += 1
        meter.total += 1
        meter.most = max(meter.most, meter.now)
      }
      meter.gate.wait()
      meter.lock.withLock { meter.now -= 1 }
      return content.data(entry)
    }
    let view = WKWebView()
    let base = OfflineScheme.origin(content.manifest.copyID)
    let main = base + content.document.html.path
    let same = (0..<20).map { FakeSchemeTask(base + "/_static/chart.umd.min.js?v=\($0)", main: main) }
    let others = [content.document.html.path, "/_static/fonts/fonts.css", "/p/share1/assets/\(imageHash)"]
      .map { FakeSchemeTask(base + $0, main: main) }
    for task in same + others { handler.webView(view, start: task) }
    XCTAssertEqual(handler.reading, OfflineSchemeHandler.reads)
    handler.webView(view, stop: others[2])
    handler.webView(view, stop: same[3])
    for _ in 0..<3 { meter.gate.signal() }
    try await until { others[1].ended > 0 && handler.outstanding == 0 }
    XCTAssertLessThanOrEqual(meter.most, OfflineSchemeHandler.reads)
    XCTAssertEqual(meter.total, 3)
    XCTAssertEqual(same.map(\.ended), (0..<20).map { $0 == 3 ? 0 : 1 })
    XCTAssertEqual(others.map(\.ended), [1, 1, 0])
    XCTAssertNotNil(others[0].response)
    let many = (0..<(OfflineSchemeHandler.waiting + 40)).map {
      FakeSchemeTask(base + "/_static/chart.umd.min.js?n=\($0)", main: main)
    }
    for task in many { handler.webView(view, start: task) }
    XCTAssertEqual(handler.outstanding, OfflineSchemeHandler.waiting)
    XCTAssertEqual(many.filter { $0.failure != nil }.count, 40)
    for task in many where task.failure == nil { handler.webView(view, stop: task) }
    XCTAssertEqual(handler.outstanding, 0)
    let late = FakeSchemeTask(base + "/_static/chart.umd.min.js", main: main)
    handler.webView(view, start: late)
    handler.close()
    XCTAssertEqual(late.ended, 1)
    XCTAssertNotNil(late.failure)
    for _ in 0..<2 { meter.gate.signal() }
    try await until { meter.lock.withLock { meter.now == 0 } }
    for _ in 0..<20 { await withCheckedContinuation { next in DispatchQueue.main.async { next.resume() } } }
    XCTAssertEqual(late.ended, 1)
    XCTAssertTrue(late.data.isEmpty)
  }

  func testThePageCannotNavigateOrReadAnotherPage() async throws {
    backend.setPages([("pg_1", 1)])
    servePage("pg_1", version: 1)
    serveHome(
      extra: """
        <script>
        window.errors = 0;
        const other = document.createElement('script');
        other.src = '/p/share1/pages/pg_1/v/1/embed';
        other.onerror = () => { window.errors += 1 };
        document.head.append(other);
        setTimeout(() => { location.href = 'https://evil.invalid/?d=1' }, 20);
        setTimeout(() => { const a = document.createElement('a'); a.href = 'https://evil.invalid/a'; document.body.append(a); a.click() }, 40);
        setTimeout(() => { window.open('https://evil.invalid/o'); window.tried = true }, 60);
        </script>
        """)
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let reader = OfflineReader()
    var links: [OfflineLink] = []
    reader.onLink = { links.append($0) }
    await reader.open(content, fragment: nil)
    try await until { reader.phase != .loading }
    let view = try XCTUnwrap(reader.webView)
    let seen = try await view.callAsyncJavaScript(
      """
      const end = Date.now() + 10000;
      while ((!window.tried || !window.errors) && Date.now() < end) await new Promise((next) => setTimeout(next, 20));
      await new Promise((next) => setTimeout(next, 100));
      return String(window.tried) + ' ' + String(window.errors);
      """, arguments: [:], in: nil, contentWorld: .page)
    XCTAssertEqual(seen as? String, "true 1")
    XCTAssertEqual(view.url.map(OfflineScheme.withoutFragment), OfflineScheme.url(content)?.absoluteString)
    XCTAssertEqual(links, [])
    reader.close()
  }

  func testAPageThatNeverFinishesIsShownOnceTheSandboxWasProved() async throws {
    serveHome(extra: "<script>const end = Date.now() + 20000; while (Date.now() < end) {}</script>")
    let library = await saved()
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    let reader = OfflineReader(loadLimit: .seconds(5))
    await reader.open(content, fragment: nil)
    try await until { reader.phase != .loading }
    XCTAssertEqual(reader.phase, .shown)
    XCTAssertEqual(reader.webView?.isLoading, true)
    reader.close()
  }

  func testTheRuleListStopsEveryRequestAndTheProxyStopsHostNames() async throws {
    let listener = try NWListener(using: .tcp, on: .any)
    final class Hits: @unchecked Sendable {
      private let lock = NSLock()
      private var lines: [String] = []
      func add(_ line: String) { lock.withLock { lines.append(line) } }
      func has(_ path: String) -> Bool { lock.withLock { lines.contains { $0.contains("/\(path) ") } } }
    }
    let hits = Hits()
    listener.newConnectionHandler = { connection in
      connection.start(queue: .main)
      connection.receive(minimumIncompleteLength: 1, maximumLength: 400) { data, _, _, _ in
        if let data { hits.add(String(decoding: data, as: UTF8.self)) }
        let answer = Data("HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".utf8)
        connection.send(content: answer, completion: .contentProcessed { _ in connection.cancel() })
      }
    }
    listener.start(queue: .main)
    defer { listener.cancel() }
    try await until { (listener.port?.rawValue ?? 0) != 0 }
    let port = try XCTUnwrap(listener.port?.rawValue)
    func arrives(
      _ name: String, host: String, _ prepare: (WKWebViewConfiguration) async throws -> Void
    ) async throws -> Bool {
      let configuration = WKWebViewConfiguration()
      configuration.websiteDataStore = .nonPersistent()
      try await prepare(configuration)
      let view = WKWebView(frame: .zero, configuration: configuration)
      view.loadHTMLString(
        "<script>function done(){document.title='done'}</script>"
          + "<img src='http://\(host):\(port)/\(name)' onerror='done()' onload='done()'>", baseURL: nil)
      try await until { view.title == "done" }
      return hits.has(name)
    }
    for host in ["127.0.0.1", "localhost"] {
      let open = try await arrives("open-\(host)", host: host) { _ in }
      XCTAssertTrue(open, host)
      let ruled = try await arrives("ruled-\(host)", host: host) {
        try await OfflineLockdown.system.useRules($0.userContentController)
      }
      XCTAssertFalse(ruled, host)
    }
    let proxied = try await arrives("proxied", host: "localhost") {
      try OfflineLockdown.system.useProxy($0.websiteDataStore)
    }
    XCTAssertFalse(proxied)
  }
}

final class OfflineFetcherTests: XCTestCase {
  final class Reader: URLProtocol {
    nonisolated(unsafe) static var seen: [URLRequest] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
      Self.seen.append(request)
      let url = request.url!
      func respond(_ status: Int, _ headers: [String: String], _ data: Data) {
        let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: headers)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
      }
      switch url.path {
      case "/redirect":
        let target = URL(string: "https://evil.example.com/stolen")!
        let response = HTTPURLResponse(
          url: url, statusCode: 302, httpVersion: nil, headerFields: ["Location": target.absoluteString])!
        client?.urlProtocol(self, wasRedirectedTo: URLRequest(url: target), redirectResponse: response)
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocolDidFinishLoading(self)
      case "/large":
        respond(200, ["Content-Type": "text/html"], Data(count: 2000))
      case "/script":
        respond(200, ["Content-Type": "text/javascript"], Data("x".utf8))
      default:
        respond(
          200, ["Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": "sandbox", "Set-Cookie": "a=1"],
          Data("<p>ok</p>".utf8))
      }
    }
  }

  func testTheReaderIsAskedWithoutCredentialsAndARedirectIsNeverFollowed() async throws {
    Reader.seen = []
    let fetcher = ReaderFetcher(protocols: [Reader.self])
    defer { fetcher.finish() }
    func ask(_ path: String) async throws -> OfflineResponse {
      try await fetcher.fetch(
        OfflineRequest(url: URL(string: "https://reader.example.com\(path)")!, limit: 1000, types: ["text/html"]))
    }
    let page = try await ask("/page?c=1")
    XCTAssertEqual(page.status, 200)
    XCTAssertEqual(page.policy, "sandbox")
    _ = try await ask("/page?c=2")
    let redirected = try await ask("/redirect")
    XCTAssertEqual(redirected.status, 302)
    XCTAssertTrue(redirected.data.isEmpty)
    XCTAssertEqual(Reader.seen.last?.url?.absoluteString, "https://reader.example.com/redirect")
    XCTAssertFalse(Reader.seen.contains { $0.url?.host == "evil.example.com" })
    for (path, expected) in [("/large", OfflineFetchError.tooLarge), ("/script", .type("text/javascript"))] {
      do {
        _ = try await ask(path)
        XCTFail(path)
      } catch {
        XCTAssertEqual(error as? OfflineFetchError, expected)
      }
    }
    XCTAssertTrue(Reader.seen.allSatisfy { $0.url?.host == "reader.example.com" })
    for request in Reader.seen {
      XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
      XCTAssertNil(request.value(forHTTPHeaderField: "Cookie"))
    }
  }
}
