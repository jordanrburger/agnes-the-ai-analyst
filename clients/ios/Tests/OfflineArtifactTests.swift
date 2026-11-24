import AgnesCore
import WebKit
import XCTest

@testable import AgnesPhone

final class FakeOfflineBackend: OfflineBackend, @unchecked Sendable {
  private let lock = NSLock()
  private var storedFacts: [String: JSONValue] = [:]
  private var storedPages: [(id: String, version: Int)] = []
  private var failure: Error?
  private var storedReads = 0
  private var hook: (@Sendable (Int) async -> Void)?

  init(id: String = "art_1", share: String = "share1") {
    storedFacts = FakeOfflineBackend.row(id: id, share: share)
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

  func set(_ key: String, _ value: JSONValue) { lock.withLock { storedFacts[key] = value } }

  func setPages(_ pages: [(id: String, version: Int)]) { lock.withLock { storedPages = pages } }

  func fail(_ error: Error?) { lock.withLock { failure = error } }

  func onRead(_ hook: (@Sendable (Int) async -> Void)?) { lock.withLock { self.hook = hook } }

  func offlineFacts(id: String) async throws -> OfflineFacts {
    let (count, hook) = lock.withLock { () -> (Int, (@Sendable (Int) async -> Void)?) in
      storedReads += 1
      return (storedReads, self.hook)
    }
    await hook?(count)
    let row = try lock.withLock { () throws -> [String: JSONValue] in
      if let failure { throw failure }
      return storedFacts
    }
    return try OfflineFacts.decode(.object(row), requested: id)
  }

  func offlinePages(id: String) async throws -> [OfflinePageRef] {
    let pages = lock.withLock { storedPages }
    return pages.map { OfflinePageRef(id: $0.id, title: $0.id, version: $0.version, savable: true) }
  }

  func spaceHomeIsIndex(id: String) async throws -> Bool { false }

  func plainEmbedCode(artifactID: String, version: Int, pageID: String?) async throws -> String {
    "code-\(pageID ?? "home")-\(version)"
  }
}

final class FakeFetcher: OfflineFetching, @unchecked Sendable {
  private let lock = NSLock()
  private var answers: [String: OfflineResponse] = [:]
  private var failures: [String: Error] = [:]
  private var storedRequests: [URL] = []

  var requests: [URL] { lock.withLock { storedRequests } }

  func answer(_ path: String, _ data: Data, type: String, status: Int = 200, policy: String = "sandbox allow-scripts") {
    lock.withLock { answers[path] = OfflineResponse(status: status, type: type, policy: policy, data: data) }
  }

  func fail(_ path: String, _ error: Error?) { lock.withLock { failures[path] = error } }

  func fetch(_ request: OfflineRequest) async throws -> OfflineResponse {
    try lock.withLock {
      storedRequests.append(request.url)
      if let failure = failures[request.url.path] { throw failure }
      guard let answer = answers[request.url.path] else {
        return OfflineResponse(status: 404, type: "application/json", policy: "", data: Data())
      }
      if answer.status == 200, !request.types.contains(answer.type) { throw OfflineFetchError.type(answer.type) }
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

  private func serveHome(version: Int = 3, extra: String = "") {
    let html = """
      <!doctype html><link rel="stylesheet" href="/_static/fonts/fonts.css"><script src="/_static/chart.umd.min.js"></script>
      <h1>Version \(version)</h1><img src="/p/share1/assets/\(imageHash)?t=asset.token">\(extra)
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
    hasPasscode: Bool = true, freeBytes: Int64? = nil, replay: OfflineReplay? = nil, store: OfflineStore? = nil
  ) -> OfflineLibrary {
    let clock = clock
    let backend = backend
    let fetcher = fetcher
    return OfflineLibrary(
      store: store ?? OfflineStore(root: root),
      device: OfflineDevice(now: { clock.now }, hasPasscode: { hasPasscode }, freeBytes: { freeBytes }),
      backend: { _ in backend }, fetcher: { fetcher }, replay: replay ?? { _ in .complete })
  }

  private func saved(_ library: OfflineLibrary? = nil) async -> OfflineLibrary {
    let library = library ?? makeLibrary()
    library.begin(account())
    library.save("art_1", origin: origin)
    await library.waitForCaptures()
    return library
  }

  private func files() -> [URL] {
    (FileManager.default.enumerator(at: root, includingPropertiesForKeys: [.isRegularFileKey])?.allObjects as? [URL] ?? [])
      .filter { (try? $0.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true }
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
    let source = "<img src='/p/s1/assets/\(sha)?t=eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl'> caf\u{E9}"
    let cleaned = try OfflineBytes.cleaned(Data(source.utf8), code: "one-time")
    XCTAssertEqual(String(decoding: cleaned.data, as: UTF8.self), "<img src='/p/s1/assets/\(sha)'> caf\u{E9}")
    XCTAssertEqual(cleaned.tokens, [sha: "eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl"])
    for refused in [
      "<script data-token=\"eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl\"></script>", "<a href='?c=one-time'>x</a>",
      "<img src='/p/s1/assets/\(sha)?x=1&t=eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl'>",
    ] {
      XCTAssertThrowsError(try OfflineBytes.cleaned(Data(refused.utf8), code: "one-time"), refused)
    }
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
    XCTAssertEqual(scan.unsupported, 2)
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
      Set(fetcher.requests.compactMap(\.query)), ["c=code-home-3", "t=asset.token"])
    for url in fetcher.requests { XCTAssertEqual(url.host, "reader.example.com") }
    for file in files() {
      let bytes = try Data(contentsOf: file)
      for secret in ["asset.token", "code-home-3", "pat-secret"] {
        XCTAssertNil(bytes.range(of: Data(secret.utf8)), secret)
      }
    }
    XCTAssertEqual(try root.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    let content = try XCTUnwrap(library.content("art_1", pageID: nil, origin: origin))
    XCTAssertTrue(String(decoding: content.data(content.document.html)!, as: UTF8.self).contains("Version 3"))
    XCTAssertTrue(files().filter { $0.pathComponents.contains("tmp") }.isEmpty)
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
    library.begin(account())
    XCTAssertTrue(library.copies(origin: origin).isEmpty)
  }

  private var signOutNow: ((String) -> Void)?

  func testAccountsAndServersShareNoBytesAndOnePurgeLeavesTheOthers() async throws {
    let store = OfflineStore(root: root)
    let sessions = [
      session(), session(email: "b@example.com", tokenID: "tok-2"),
      session("https://other.example.com", tokenID: "tok-3"),
    ]
    var contents: [OfflineContent] = []
    for session in sessions {
      let library = makeLibrary(store: store)
      library.begin(account(session))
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
    let store = OfflineStore(root: root)
    let scope = store.scope(for: session())
    let sha = try scope.stage(Data("<p>half</p>".utf8), capture: "c1")
    let folder = root.appendingPathComponent(CommentDraftStore.path(origin, CommentDraftStore.owner(of: session())))
    let blobs = folder.appendingPathComponent("blobs")
    let orphanCopy = folder.appendingPathComponent("copies/\(OfflineStore.newCopyID())")
    try FileManager.default.createDirectory(at: blobs, withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: orphanCopy, withIntermediateDirectories: true)
    try Data("orphan".utf8).write(to: blobs.appendingPathComponent(OfflineStore.sha256(Data("orphan".utf8))))
    XCTAssertNotNil(scope.read(sha, capture: "c1"))
    XCTAssertTrue(scope.load().isEmpty)

    let relaunched = OfflineStore(root: root)
    relaunched.sweep(keeping: [session()])
    XCTAssertTrue(files().isEmpty)
    XCTAssertFalse(FileManager.default.fileExists(atPath: orphanCopy.path))
  }

  func testALaunchKeepsTheCopiesOfSignedInAccountsOnly() async {
    _ = await saved()
    OfflineStore(root: root).sweep(keeping: [session()])
    let again = makeLibrary()
    again.begin(account())
    XCTAssertNotNil(again.copy("art_1", origin: origin))
    OfflineStore(root: root).sweep(keeping: [session(email: "b@example.com")])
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
      library.save("art_1", origin: origin)
      await library.waitForCaptures()
      XCTAssertNotNil(library.copy("art_1", origin: origin))
      model.adopt(session(tokenID: "tok-9"))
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
      base + "/_static/%2e%2e/manifest.json", base + "/blobs/\(imageHash)", base + "/_static/CHART.umd.min.js",
    ] {
      XCTAssertEqual(ask(missing), .missing, missing)
    }
  }

  func testACopyLocksAfterSevenDaysAtItsExpiryAndWhenTheClockGoesBackAndGoesAfterThirty() async throws {
    let library = await saved()
    func access() -> OfflineAccess? { library.copy("art_1", origin: origin)?.access }
    clock.advance(6 * 24 * 3600)
    library.tick(origin)
    XCTAssertEqual(access(), .open)
    clock.advance(-2 * 3600)
    XCTAssertEqual(access(), .clock)
    XCTAssertNil(library.content("art_1", pageID: nil, origin: origin))
    XCTAssertNil(library.route(for: ArtifactLink(ref: .id("art_1")), origin: origin))
    let relaunched = makeLibrary()
    relaunched.begin(account())
    XCTAssertEqual(relaunched.copy("art_1", origin: origin)?.access, .clock)
    let check = await library.verify("art_1", origin: origin)
    XCTAssertEqual(check, .current)
    XCTAssertEqual(access(), .open)
    clock.advance(7 * 24 * 3600)
    XCTAssertEqual(access(), .unchecked)
    clock.advance(24 * 24 * 3600)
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
      (APIError.server(status: 503, code: nil, message: nil), .unavailable), (APIError.transport("offline"), .unavailable),
      (APIError.invalidResponse, .unreadable), (OfflineFailure.unreadable, .unreadable),
      (APIError.rateLimited(retryAfterSeconds: 120), .rateLimited),
    ]
    for (error, expected) in silent {
      backend.fail(error)
      let check = await library.verify("art_1", origin: origin)
      XCTAssertEqual(check, expected)
      XCTAssertEqual(library.copy("art_1", origin: origin), saved)
    }
    backend.fail(nil)
    let reads = backend.reads
    let backedOff = await library.verify("art_1", origin: origin)
    XCTAssertEqual(backedOff, .rateLimited)
    XCTAssertEqual(backend.reads, reads)
    clock.advance(121)
    backend.set("data_mode", .string("team"))
    let unknown = await library.verify("art_1", origin: origin)
    XCTAssertEqual(unknown, .unreadable)
    XCTAssertEqual(library.copy("art_1", origin: origin), saved)
    backend.set("data_mode", .string("none"))
    let current = await library.verify("art_1", origin: origin)
    XCTAssertEqual(current, .current)
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.checkedAt, clock.now)
    await library.verifyDue()
    XCTAssertEqual(backend.reads, reads + 2)
  }

  func testEveryDenialAndEveryPolicyThatNoLongerAllowsSavingRemovesTheCopy() async {
    let denials: [(FakeOfflineBackend) -> Void] = [
      { $0.fail(APIError.server(status: 404, code: "artifact_not_found", message: nil)) },
      { $0.fail(APIError.server(status: 403, code: "insufficient_level", message: nil)) },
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
    XCTAssertEqual(lowered, .removed)
    XCTAssertNil(library.copy("art_1", origin: origin))
    await library.waitForCaptures()
    XCTAssertEqual(library.copy("art_1", origin: origin)?.manifest.document(pageID: nil)?.version, 2)

    backend.set("share_generation", .number(9))
    let shared = await library.verify("art_1", origin: origin)
    XCTAssertEqual(shared, .removed)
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

  func testALateDenialClosesTheSavedCopyAndALateSuccessOnlyOffersTheUpdate() async throws {
    let library = await saved()
    let copy = try XCTUnwrap(library.copy("art_1", origin: origin))
    let opening = OfflineOpening()
    let first = opening.start()
    opening.timedOut(first, copy: copy)
    XCTAssertEqual(opening.phase, .saved(copy.manifest.copyID))
    opening.loaded(first)
    XCTAssertEqual(opening.phase, .saved(copy.manifest.copyID))
    XCTAssertTrue(opening.updateOffered)
    opening.checked(first, .unavailable)
    XCTAssertEqual(opening.phase, .saved(copy.manifest.copyID))
    opening.checked(first, .removed)
    XCTAssertEqual(opening.phase, .closed)

    let second = opening.start()
    opening.denied(first)
    opening.timedOut(first, copy: copy)
    XCTAssertEqual(opening.phase, .waiting)
    opening.loaded(second)
    opening.timedOut(second, copy: copy)
    XCTAssertEqual(opening.phase, .online)

    let third = opening.start()
    opening.denied(third)
    opening.timedOut(third, copy: copy)
    opening.unavailable(third, copy: copy)
    XCTAssertEqual(opening.phase, .closed)

    let fourth = opening.start()
    opening.unavailable(fourth, copy: OfflineCopy(manifest: copy.manifest, access: .unchecked))
    XCTAssertEqual(opening.phase, .locked(.unchecked))

    let fifth = opening.start()
    opening.unavailable(fifth, copy: copy)
    opening.copyChanged(to: nil, showing: nil)
    XCTAssertEqual(opening.phase, .closed)
  }

  func testAnExternalLinkAlwaysAsksAndSavedLinksStayInTheCopy() async throws {
    var uptime: TimeInterval = 100
    var gate = OfflineLinkGate(now: { uptime })
    let library = await saved()
    let manifest = try XCTUnwrap(library.copy("art_1", origin: origin)).manifest
    let policy = ReaderPolicy(readerURL: manifest.facts.readerURL, initial: nil, origin: URL(string: origin))
    let outside = URL(string: "https://evil.example.com/?d=secret")!
    XCTAssertEqual(gate.decide(url: outside, mainFrame: true, assistive: false, policy: policy), .proceed(.cancel))
    gate.tapped(at: .zero)
    XCTAssertEqual(gate.decide(url: outside, mainFrame: true, assistive: false, policy: policy), .confirm(.openOutside(outside)))
    gate.tapped(at: .zero)
    XCTAssertEqual(gate.decide(url: outside, mainFrame: true, assistive: false, policy: policy), .proceed(.cancel))
    gate.confirmationEnded(declined: true)
    uptime += 1
    XCTAssertEqual(gate.decide(url: outside, mainFrame: true, assistive: true, policy: policy), .proceed(.cancel))

    func link(_ path: String) -> OfflineLink? {
      let saved = URL(string: OfflineScheme.origin(manifest.copyID) + path)!
      guard let url = OfflineLink.readerURL(saved, manifest: manifest) else { return nil }
      return OfflineLink.of(
        policy.decide(ReaderNavigationRequest(url: url, mainFrame: true, userActivated: true)), manifest: manifest)
    }
    XCTAssertEqual(link("/p/share1#costs"), .page(nil, fragment: "costs"))
    XCTAssertEqual(link("/p/share1/v/2"), .notSaved)
    XCTAssertEqual(link("/p/share1/pages/pg_9"), .notSaved)
    XCTAssertEqual(link("/p/share1/raw"), .notSaved)
    XCTAssertEqual(link("/p/share2"), .artifact(ArtifactLink(ref: .share("share2"))))
    XCTAssertEqual(
      OfflineLink.readerURL(URL(string: "agnes-saved://\(OfflineStore.newCopyID())/p/share1")!, manifest: manifest), nil)
    XCTAssertEqual(library.route(for: ArtifactLink(ref: .share("share1")), origin: origin)?.id, "art_1")
    XCTAssertNil(library.route(for: ArtifactLink(ref: .share("share2")), origin: origin))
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
      XCTAssertEqual(reader.phase, .failed)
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
    for _ in 0..<200 where reader.phase == .loading { try await Task.sleep(for: .milliseconds(50)) }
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
    let redirected = try? await ask("/redirect")
    XCTAssertNotEqual(redirected?.status, 200)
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
