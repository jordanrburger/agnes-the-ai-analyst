import AgnesCore
import XCTest

@testable import AgnesPhone

final class ArtifactHomeTests: XCTestCase {
  private func artifact(_ id: String) -> ScreenRoute { .artifact(ArtifactRoute(id: id, title: id)) }
  private func space(_ id: String) -> ScreenRoute { .space(ArtifactRoute(id: id, title: id)) }
  private func json(_ text: String) -> JSONValue { try! JSONDecoder().decode(JSONValue.self, from: Data(text.utf8)) }

  private func entry(_ id: String, _ seconds: TimeInterval, changed: Bool = false) -> RecentEntry {
    RecentEntry(id: id, title: id, openedAt: Date(timeIntervalSince1970: seconds), changed: changed)
  }

  func testFoldingNeverChangesWhatTheReaderIsUnder() {
    var browse = BrowsePath()
    browse.open(.spaces)
    browse.open(space("s"))
    browse.open(artifact("a"))
    let path = browse.path
    browse.fold(wide: true)
    XCTAssertEqual(browse.path, path)
    XCTAssertEqual(browse.list, [.spaces, space("s")])
    XCTAssertEqual(browse.spaceBeside, "s")
    browse.open(artifact("b"))
    XCTAssertEqual(browse.path, [.spaces, space("s"), artifact("b")])
    browse.fold(wide: false)
    XCTAssertEqual(browse.path, [.spaces, space("s"), artifact("b")])
    XCTAssertNil(browse.spaceBeside)
    browse.setPath([.spaces, space("s")])
    XCTAssertEqual(browse.list, [.spaces, space("s")])
  }

  func testAListLeftWhileReadingComesBackOnlyAfterTheReaderIsClosed() {
    var browse = BrowsePath()
    browse.fold(wide: true)
    browse.open(artifact("a"))
    browse.open(.recent)
    XCTAssertEqual(browse.path, [artifact("a")])
    browse.fold(wide: false)
    XCTAssertEqual(browse.path, [artifact("a")])
    browse.setPath([artifact("a"), artifact("linked")])
    browse.setPath([artifact("a")])
    browse.setPath([])
    XCTAssertEqual(browse.path, [.recent])

    var empty = BrowsePath()
    empty.fold(wide: true)
    empty.open(.spaces)
    empty.fold(wide: false)
    XCTAssertEqual(empty.path, [.spaces])

    var back = BrowsePath()
    back.open(space("s"))
    back.fold(wide: true)
    back.setList([])
    XCTAssertEqual(back.path, [space("s")])
    back.fold(wide: true)
    back.fold(wide: false)
    back.fold(wide: true)
    XCTAssertEqual(back.list, [])
  }

  func testTheServersDateWinsATieAndALaterLocalOpeningMovesUpWithoutTheChangedMark() {
    let merged = ContinueList.merge(
      server: [entry("a", 1000, changed: true), entry("b", 900)],
      local: [entry("a", 1030), entry("b", 2000), entry("c", 950), entry("gone", 5000)], closed: ["gone"])
    XCTAssertEqual(merged.map(\.id), ["b", "a", "c"])
    XCTAssertEqual(merged[1].openedAt, Date(timeIntervalSince1970: 1000))
    XCTAssertTrue(merged[1].changed)
    XCTAssertFalse(ContinueList.merge(server: [entry("a", 1, changed: true)], local: [entry("a", 500)])[0].changed)
  }

  @MainActor
  func testAReportedOpeningMissingFromALaterAnswerIsForgottenAndAnUnreportedOneStays() {
    func at(_ seconds: TimeInterval) -> Date { Date(timeIntervalSince1970: seconds) }
    let openings = OpenedHere()
    for id in ["kept", "cleared", "older", "offline", "sending", "late"] {
      openings.note(id, title: id, isSpace: false, online: id != "offline", origin: "o", at: at(id == "older" ? 50 : 100))
    }
    for id in ["kept", "cleared", "older"] { openings.reported(id, origin: "o", at: at(101)) }
    openings.reported("late", origin: "o", at: at(205))
    func ids(_ asked: Date?) -> Set<String> { Set(openings.list("o", asOf: asked).map(\.id)) }
    XCTAssertEqual(ids(nil).count, 6)
    XCTAssertEqual(ids(at(200)), ["offline", "sending", "late"])
    openings.reconcile("o", with: RecentAnswer(asked: at(200), listed: ["kept"], reaches: at(80)))
    XCTAssertEqual(ids(nil), ["kept", "older", "offline", "sending", "late"])
    openings.reconcile("o", with: RecentAnswer(asked: at(200), listed: ["kept"], reaches: nil))
    XCTAssertEqual(ids(nil), ["kept", "offline", "sending", "late"])
    openings.note("kept", title: "kept", isSpace: false, online: true, origin: "o", at: at(300))
    XCTAssertTrue(ids(at(200)).contains("kept"))
    XCTAssertFalse(ids(at(400)).contains("kept"))
  }

  @MainActor
  func testAnAnswerThatListsAnOpeningStandsForItsLostReportButNotForALaterOpening() {
    func at(_ seconds: TimeInterval) -> Date { Date(timeIntervalSince1970: seconds) }
    let openings = OpenedHere()
    openings.note("lost", title: "lost", isSpace: false, online: true, origin: "o", at: at(100))
    openings.note("later", title: "later", isSpace: false, online: true, origin: "o", at: at(1000))
    openings.reconcile(
      "o",
      with: RecentAnswer(
        asked: at(1100), listed: ["lost", "later"], reaches: nil, dates: ["lost": at(98), "later": at(500)]))
    openings.reconcile("o", with: RecentAnswer(asked: at(1200), listed: [], reaches: nil))
    XCTAssertEqual(openings.list("o").map(\.id), ["later"])
  }

  func testAnEntryReachableOnlyThroughAPublicLinkKeepsItsReaderAddress() throws {
    func page(_ extra: String) throws -> RecentEntry? {
      try RecentPage.decode(
        json(#"{"items":[{"artifact_id":"a","accessible":true,"last_opened_at":"2026-11-20T10:00:00Z"\#(extra)}]}"#)
      ).entries.first
    }
    let link = "https://reader.example.com/p/s1"
    XCTAssertEqual(try page(#","reader_url":"\#(link)""#)?.publicLink?.absoluteString, link)
    XCTAssertNil(try page(#","reader_url":"\#(link)","web_url":"/artifacts/a""#)?.publicLink)
    for bad in ["http://reader.example.com/p/s1", "https://u:p@reader.example.com/p/s1", "javascript:1"] {
      XCTAssertNil(try page(#","reader_url":"\#(bad)""#)?.publicLink)
    }
    let listed = try XCTUnwrap(page(#","reader_url":"\#(link)""#))
    let later = RecentEntry(id: "a", title: "a", openedAt: listed.openedAt.addingTimeInterval(600))
    XCTAssertEqual(ContinueList.merge(server: [listed], local: [later]).first?.publicLink, listed.publicLink)
  }

  func testATagThatIsNotListedCanBeTypedExactly() {
    let all = ["Pricing", "Prices"].map { FacetChoice(value: FilterValue(id: $0, title: $0), count: 1) }
    func ids(_ term: String, _ kind: ArtifactFilterKind = .tag) -> [String] {
      FacetChoice.shown(all, term: term, of: kind).map(\.id)
    }
    XCTAssertEqual(ids(""), ["Pricing", "Prices"])
    XCTAssertEqual(ids(" renewal "), ["renewal"])
    XCTAssertEqual(ids("pric"), ["Pricing", "Prices", "pric"])
    XCTAssertEqual(ids("pricing"), ["Pricing"])
    XCTAssertEqual(ids("renewal", .owner), [])
    XCTAssertEqual(ids("Two   Words"), ["two words"])
    let longest = String(repeating: "a", count: 40)
    XCTAssertEqual(ids(longest), [longest])
    XCTAssertEqual(ids(longest + "a"), [])
  }

  func testTheReaderHidesASavedListOnlyWhenTheSidebarShowsIt() {
    XCTAssertTrue(SpaceBeside.shows("s", beside: "s", listed: true, needsList: true))
    XCTAssertFalse(SpaceBeside.shows("s", beside: "s", listed: false, needsList: true))
    XCTAssertTrue(SpaceBeside.shows("s", beside: "s", listed: false, needsList: false))
    XCTAssertFalse(SpaceBeside.shows("s", beside: nil, listed: true, needsList: false))
  }

  func testSpacesAreOrderedByLastOpenedThenEdited() {
    func row(_ id: String, _ updated: String) -> ArtifactSummary {
      ArtifactSummary(
        id: id, title: id, ownerName: nil, updatedAt: updated, coverURL: nil, isSpace: true, snippet: nil, section: nil)
    }
    let rows = [row("old", "2026-01-01T00:00:00Z"), row("new", "2026-02-01T00:00:00Z"), row("read", "2025-01-01T00:00:00Z")]
    XCTAssertEqual(SpaceOrder.sorted(rows, opened: ["read": Date()]).map(\.id), ["read", "new", "old"])
  }

  func testFiltersTravelUnderTheServersNamesAndAlsoWithASearch() {
    var filters = ArtifactFilters()
    filters[.label] = FilterValue(id: "later", title: "later")
    filters[.tag] = FilterValue(id: "finance", title: "finance")
    filters[.data] = ArtifactFilters.data[0]
    let query = ArtifactQuery(view: .watching, term: " plan ", sort: .relevance, filters: filters)
    let items = Dictionary(
      query.listItems(offset: 50, limit: 50).map { ($0.name, $0.value ?? "") }, uniquingKeysWith: { first, _ in first })
    XCTAssertEqual(
      items,
      [
        "view": "all", "watching": "true", "include_trashed": "false", "q": "plan", "tag": "later",
        "keyword": "finance", "has_live_data": "true", "sort": "relevance", "limit": "50", "offset": "50",
      ])
    XCTAssertTrue(ArtifactQuery().facetItems.contains(URLQueryItem(name: "is_space", value: "false")))
  }

  func testASearchHitOpensItsPageAndSharedLeavesOutWhatEveryoneSees() throws {
    let hit = try XCTUnwrap(
      ArtifactSummary.decode(
        json(
          """
          {"id": "a", "title": "A", "status": "final", "my_tags": ["later"], "all_topics": ["Later", "x", "y"],
           "via_group_ids": ["everyone"], "best_section": {"heading": "", "page_id": "pg", "page_title": null}}
          """)))
    XCTAssertEqual(hit.route.reader?.pageID, "pg")
    XCTAssertEqual(hit.labels, ["later", "x"])
    XCTAssertFalse(ArtifactQuery(view: .shared).keeps(hit))
    XCTAssertTrue(ArtifactQuery(view: .all).keeps(hit))
  }

  @MainActor
  func testSharedLoadsPagesUntilItHasRowsAndNeverStopsEarly() async {
    let model = ArtifactListModel()
    let backend = SharedPages()
    await model.reload(api: backend, query: ArtifactQuery(view: .shared)) {}
    XCTAssertEqual(model.rows.map(\.id), ["a399", "a599"])
    XCTAssertFalse(model.hasMore)
    let asked = await backend.offsets
    XCTAssertEqual(asked, [0, 200, 400])
  }

  @MainActor
  func testAPageBeingLoadedSurvivesTheRowThatAskedForItAndKeepsTheWarnings() async {
    let model = ArtifactListModel()
    let backend = HeldPages()
    let query = ArtifactQuery(term: "plan")
    await model.reload(api: backend, query: query) {}
    XCTAssertFalse(model.degraded)
    let first = Task { await model.loadMore(api: backend) {} }
    while await backend.waiting == 0 { await Task.yield() }
    first.cancel()
    let second = Task { await model.loadMore(api: backend) {} }
    await Task.yield()
    await backend.release()
    await first.value
    await second.value
    XCTAssertEqual(model.rows.count, 100)
    XCTAssertFalse(model.loadingMore)
    XCTAssertTrue(model.degraded)
    XCTAssertTrue(model.partial)
    let asked = await backend.asked
    XCTAssertEqual(asked, 2)
  }

  @MainActor
  func testEverySpaceIsReadAndOnlyWhenTheServerSaysItHasThem() async {
    let home = ArtifactHomeModel()
    let backend = HomeBackend(spaces: 1001, offered: true)
    await home.loadSpaces(api: backend) {}
    XCTAssertEqual(home.spaces.count, 1001)
    XCTAssertTrue(home.spacesComplete)

    let silent = ArtifactHomeModel()
    await silent.loadSpaces(api: HomeBackend(spaces: 3, offered: nil)) {}
    XCTAssertEqual(silent.spaces, [])
    XCTAssertNil(silent.spacesFailure)

    let broken = ArtifactHomeModel()
    await broken.loadSpaces(api: HomeBackend(spaces: 3, offered: nil, fails: true)) {}
    XCTAssertEqual(broken.spaces, [])
    XCTAssertNotNil(broken.spacesFailure)
  }

  @MainActor
  func testAFailedRecentListIsNotAnEmptyOneAndALaterPageCanBeTriedAgain() async {
    let home = ArtifactHomeModel()
    await home.loadRecent(api: HomeBackend(recent: [.failure(.transport(""))])) {}
    XCTAssertNotNil(home.recentFailure)
    let off = ArtifactHomeModel()
    await off.loadRecent(api: HomeBackend(recent: [.failure(.server(status: 404, code: nil, message: nil))])) {}
    XCTAssertNil(off.recentFailure)

    let pages = HomeBackend(recent: [
      .success(RecentPage(entries: [entry("a", 2)], closed: [], cursor: "c")), .failure(.transport("")),
      .success(RecentPage(entries: [entry("b", 1)], closed: [], cursor: nil)),
    ])
    await home.loadRecent(api: pages) {}
    XCTAssertNil(home.recentFailure)
    await home.loadMoreRecent(api: pages) {}
    XCTAssertNotNil(home.recentMoreFailure)
    XCTAssertEqual(home.recentCursor, "c")
    await home.loadMoreRecent(api: pages) {}
    XCTAssertNil(home.recentMoreFailure)
    XCTAssertEqual(home.recent.map(\.id), ["a", "b"])
  }

  func testTheRecentClientOfTheSyncAnswersTheHome() {
    XCTAssertEqual(RecentPage.error(OfflineFailure.unauthorized), .unauthorized)
    XCTAssertEqual(RecentPage.error(OfflineFailure.denied), .server(status: 404, code: nil, message: nil))
    XCTAssertEqual(RecentPage.error(OfflineFailure.unreadable), .invalidResponse)
    XCTAssertEqual(RecentPage.error(OfflineFailure.refused(.tooLarge)), .invalidResponse)
    XCTAssertEqual(RecentPage.error(URLError(.notConnectedToInternet)), .transport(""))
  }

  @MainActor
  func testAPageAskedForBeforeAReloadNeverRunsWithWhatTheReloadBrought() async {
    let backend = HeldPages(holds: false)
    let model = ArtifactListModel()
    await model.reload(api: backend, query: ArtifactQuery(term: "old")) {}
    let more = Task { await model.loadMore(api: backend) {} }
    let reload = Task { await model.reload(api: backend, query: ArtifactQuery(term: "new")) {} }
    await more.value
    await reload.value
    let later = await backend.pages.filter { $0.1 > 0 }.map(\.0)
    XCTAssertFalse(later.contains("new"))
    XCTAssertEqual(model.query.term, "new")
    XCTAssertEqual(model.rows.count, 50)
    XCTAssertFalse(model.loadingMore)
    XCTAssertNil(model.moreFailure)

    let recents = HeldRecents()
    let home = ArtifactHomeModel()
    await home.loadRecent(api: recents) {}
    let next = Task { await home.loadMoreRecent(api: recents) {} }
    let again = Task { await home.loadRecent(api: recents) {} }
    await next.value
    await again.value
    XCTAssertFalse(home.recentLoadingMore)
    XCTAssertNil(home.recentMoreFailure)
    XCTAssertEqual(home.recent.map(\.id), ["first2"])
    XCTAssertEqual(home.recentCursor, "c")
  }

  @MainActor
  func testOnlyTheServersOwnRefusalEndsTheRecentListAndABrokenAnswerKeepsIt() async {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [RecentAnswers.self]
    let api = AgnesAPI(
      origin: URL(string: "https://agnes.example.com")!, token: "pat", session: URLSession(configuration: configuration))
    let home = ArtifactHomeModel()
    let good = #"{"items": [{"artifact_id": "a", "accessible": true, "last_opened_at": "2026-11-20T10:00:00Z"}]}"#
    RecentAnswers.answer = (200, Data(good.utf8))
    await home.loadRecent(api: api) {}
    XCTAssertEqual(home.recent.map(\.id), ["a"])
    let broken = [
      (200, Data("<html>".utf8)), (200, Data("{}".utf8)), (200, Data(repeating: 32, count: OfflineRecentList.bytes + 1)),
      (404, Data("<html>".utf8)),
    ]
    for answer in broken {
      RecentAnswers.answer = answer
      await home.loadRecent(api: api) {}
      XCTAssertEqual(home.recent.map(\.id), ["a"])
      XCTAssertNotNil(home.recentFailure)
    }
    let refusals = [(404, #"{"error": "recent_artifacts_disabled"}"#), (404, #""Not Found""#), (403, #"{"error": "x"}"#)]
    for (status, detail) in refusals {
      RecentAnswers.answer = (200, Data(good.utf8))
      await home.loadRecent(api: api) {}
      XCTAssertNil(home.recentFailure)
      RecentAnswers.answer = (status, Data(#"{"detail": \#(detail)}"#.utf8))
      await home.loadRecent(api: api) {}
      XCTAssertEqual(home.recent, [])
      XCTAssertNil(home.recentFailure)
    }
  }

  func testPhoneMatchesComeFirstOnlyWhereTheServerWouldNotNarrowThem() {
    var filters = ArtifactFilters()
    filters[.status] = ArtifactFilters.statuses[1]
    XCTAssertTrue(ArtifactQuery(term: "plan").showsPhoneFirst)
    XCTAssertFalse(ArtifactQuery(view: .mine, term: "plan").showsPhoneFirst)
    XCTAssertFalse(ArtifactQuery(term: "plan", filters: filters).showsPhoneFirst)
  }

  @MainActor
  func testBeingOfflineDoesNotDependOnWhatIsSaved() {
    XCTAssertTrue(ArtifactHomeModel.isOffline(OfflineNetwork(reachable: false), unreachable: false))
    XCTAssertTrue(ArtifactHomeModel.isOffline(OfflineNetwork(), unreachable: true))
    XCTAssertFalse(ArtifactHomeModel.isOffline(OfflineNetwork(), unreachable: false))
  }

  func testACountIsShownOnlyForTheFiltersItWasCountedFor() {
    let facets = ArtifactFacets.decode(json(#"{"total": 100}"#))
    var filters = ArtifactFilters()
    filters[.owner] = FilterValue(id: "u", title: "U")
    let counted = ArtifactQuery()
    XCTAssertEqual(ArtifactFacets.showTitle(facets, of: counted, draft: counted), PhoneText.showCount(100))
    XCTAssertEqual(
      ArtifactFacets.showTitle(facets, of: counted, draft: ArtifactQuery(filters: filters)), PhoneText.showResults)
  }

  func testALockedSpaceKeepsItsSavedListClosed() {
    let index = OfflineSpaceIndex(title: "S", groups: [], more: false)
    let manifest = OfflineManifest(
      copyID: "c", kind: .manual,
      facts: OfflineFacts(
        artifactID: "s", title: "S", readerURL: "https://r.example.com/p/x", shareID: "x", shareGeneration: 1,
        passwordActive: false, passwordEpoch: 0, dataMode: "none", contentKind: "document", status: "final",
        expiresAt: nil, headVersion: nil),
      readerOrigin: "https://r.example.com", savedAt: Date(), checkedAt: Date(), documents: [], gaps: [:], index: index)
    XCTAssertEqual(OfflineCopy(manifest: manifest, access: .open, outdated: false, commentBytes: 0).openIndex, index)
    for access in [OfflineAccess.unchecked, .signIn, .suspended, .clock] {
      XCTAssertNil(OfflineCopy(manifest: manifest, access: access, outdated: false, commentBytes: 0).openIndex)
    }
  }
}

private final class RecentAnswers: URLProtocol {
  nonisolated(unsafe) static var answer = (200, Data())
  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
  override func startLoading() {
    let head = HTTPURLResponse(url: request.url!, statusCode: Self.answer.0, httpVersion: nil, headerFields: nil)!
    client?.urlProtocol(self, didReceive: head, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: Self.answer.1)
    client?.urlProtocolDidFinishLoading(self)
  }
  override func stopLoading() {}
}

private actor HeldRecents: ArtifactsBackend {
  private var firsts = 0

  func artifacts(_ query: ArtifactQuery, offset: Int, limit: Int) async throws -> ArtifactListPage {
    throw APIError.invalidResponse
  }
  func artifactFacets(_ query: ArtifactQuery) async throws -> ArtifactFacets { throw APIError.invalidResponse }
  func spacesOffered() async throws -> Bool? { nil }

  func recentArtifacts(cursor: String?) async throws -> RecentPage {
    if cursor == nil { firsts += 1 }
    let id = cursor == nil ? "first\(firsts)" : "old"
    return RecentPage(
      entries: [RecentEntry(id: id, title: id, openedAt: Date())], closed: [], cursor: cursor == nil ? "c" : nil)
  }
}

private actor HeldPages: ArtifactsBackend {
  private(set) var pages: [(String, Int)] = []
  private let holds: Bool

  init(holds: Bool = true) { self.holds = holds }

  private(set) var asked = 0
  private(set) var waiting = 0
  private var held: CheckedContinuation<Void, Never>?

  func release() { held?.resume() }

  func artifacts(_ query: ArtifactQuery, offset: Int, limit: Int) async throws -> ArtifactListPage {
    asked += 1
    pages.append((query.term, offset))
    if offset > 0, holds {
      waiting += 1
      await withCheckedContinuation { held = $0 }
    }
    let rows = (offset..<offset + 50).map {
      ArtifactSummary(
        id: "a\($0)", title: "", ownerName: nil, updatedAt: nil, coverURL: nil, isSpace: false, snippet: nil, section: nil)
    }
    return ArtifactListPage(rows: rows, total: 100, received: 50, degraded: offset > 0, partial: offset > 0)
  }

  func artifactFacets(_ query: ArtifactQuery) async throws -> ArtifactFacets { throw APIError.invalidResponse }
  func recentArtifacts(cursor: String?) async throws -> RecentPage { throw APIError.invalidResponse }
  func spacesOffered() async throws -> Bool? { nil }
}

private actor HomeBackend: ArtifactsBackend {
  private let spaces: Int
  private let offered: Bool?
  private let fails: Bool
  private var recent: [Result<RecentPage, APIError>]

  init(spaces: Int = 0, offered: Bool? = nil, fails: Bool = false, recent: [Result<RecentPage, APIError>] = []) {
    self.spaces = spaces
    self.offered = offered
    self.fails = fails
    self.recent = recent
  }

  func artifacts(_ query: ArtifactQuery, offset: Int, limit: Int) async throws -> ArtifactListPage {
    let rows = (offset..<min(offset + limit, spaces)).map {
      ArtifactSummary(
        id: "s\($0)", title: "", ownerName: nil, updatedAt: nil, coverURL: nil, isSpace: true, snippet: nil, section: nil)
    }
    return ArtifactListPage(rows: rows, total: spaces, received: rows.count)
  }

  func artifactFacets(_ query: ArtifactQuery) async throws -> ArtifactFacets { throw APIError.invalidResponse }
  func recentArtifacts(cursor: String?) async throws -> RecentPage { try recent.removeFirst().get() }

  func spacesOffered() async throws -> Bool? {
    if fails { throw APIError.transport("") }
    return offered
  }
}

private actor SharedPages: ArtifactsBackend {
  private(set) var offsets: [Int] = []

  func artifacts(_ query: ArtifactQuery, offset: Int, limit: Int) async throws -> ArtifactListPage {
    offsets.append(offset)
    let rows = (offset..<min(offset + limit, 600)).map { index in
      ArtifactSummary(
        id: "a\(index)", title: "", ownerName: nil, updatedAt: nil, coverURL: nil, isSpace: false, snippet: nil,
        section: nil, sentToMe: index == 399 || index == 599)
    }
    return ArtifactListPage(rows: rows, total: 600, received: rows.count)
  }

  func artifactFacets(_ query: ArtifactQuery) async throws -> ArtifactFacets { throw APIError.invalidResponse }
  func recentArtifacts(cursor: String?) async throws -> RecentPage { throw APIError.invalidResponse }
  func spacesOffered() async throws -> Bool? { nil }
}
