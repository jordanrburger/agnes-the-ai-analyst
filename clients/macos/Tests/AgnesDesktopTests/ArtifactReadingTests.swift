import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class ArtifactReadingTests: XCTestCase {
  private let origin = URL(string: "https://agnes.example.com")!
  private let reader = "https://read.example.com/p/share1"

  private func url(_ text: String) -> URL { URL(string: text)! }

  func testArtifactLinksAreClassifiedByShapeAndOnlyOnTheirOwnServer() {
    XCTAssertEqual(
      RemoteArtifactLink.classify(url("https://agnes.example.com/artifacts/abc?page=p1&page_version=3"), origin: origin),
      RemoteArtifactLink(ref: .id("abc"), pageID: "p1", version: 3))
    XCTAssertEqual(
      RemoteArtifactLink.classify(url("https://agnes.example.com/a/blue-fox"), origin: origin)?.ref, .words("blue-fox"))
    XCTAssertEqual(
      RemoteArtifactLink.classify(url("https://read.example.com/p/s2/pages/x/v/4#intro"), origin: origin),
      RemoteArtifactLink(ref: .share("s2"), pageID: "x", fragment: "intro", version: 4))
    XCTAssertEqual(
      RemoteArtifactLink.classify(url("https://agnes.example.com/artifacts/abc#rv-thread-t1"), origin: origin)?.comment,
      .thread("t1"))
    XCTAssertNil(RemoteArtifactLink.classify(url("https://other.example.com/artifacts/abc"), origin: origin))
    XCTAssertNil(RemoteArtifactLink.classify(url("https://agnes.example.com/artifacts/open"), origin: origin))
    XCTAssertNil(RemoteArtifactLink.classify(url("http://agnes.example.com/artifacts/abc"), origin: origin))
  }

  func testAShareLinkBelongsToTheActiveServerOnlyOnItsReaderHostOrOrigin() {
    let share = url("https://read.example.com/p/s2")
    XCTAssertNotNil(ArtifactLinkScope.belongs(share, origin: origin, readerHost: "read.example.com"))
    XCTAssertNil(ArtifactLinkScope.belongs(share, origin: origin, readerHost: nil))
    XCTAssertNil(ArtifactLinkScope.belongs(url("https://elsewhere.example.com/p/s2"), origin: origin, readerHost: "read.example.com"))
  }

  func testTheEmbedURLPinsTheVersionCarriesTheCodeAndAsksForTheViewer() {
    let code = RemoteEmbedCode(code: "a b+c", purpose: .view)
    let built = RemoteArtifactReading.embedURL(readerURL: reader + "/", version: 7, pageID: "pg", code: code, fragment: "h2")
    XCTAssertEqual(built?.absoluteString, "https://read.example.com/p/share1/pages/pg/v/7/embed?c=a%20b%2Bc&view=1#h2")
    let embed = RemoteEmbedCode(code: "k", purpose: .embed)
    XCTAssertEqual(
      RemoteArtifactReading.embedURL(readerURL: reader, version: 2, pageID: nil, code: embed)?.absoluteString,
      "https://read.example.com/p/share1/v/2/embed?c=k")
    XCTAssertNil(RemoteArtifactReading.embedURL(readerURL: "http://read.example.com/p/x", version: 1, pageID: nil, code: embed))
    XCTAssertNil(RemoteArtifactReading.embedURL(readerURL: reader, version: 0, pageID: nil, code: embed))
  }

  func testTheReaderShowsOwnPagesNativelyOpensOtherArtifactsAndSendsTheRestOut() {
    let initial = url("https://read.example.com/p/share1/v/7/embed?c=k")
    let policy = RemoteReaderPolicy(readerURL: reader, initial: initial, origin: origin)
    func decide(_ text: String, main: Bool = true, user: Bool = true) -> RemoteReaderNavigation {
      policy.decide(RemoteReaderNavigationRequest(url: url(text), mainFrame: main, userActivated: user))
    }
    XCTAssertEqual(decide(initial.absoluteString, user: false), .allow)
    XCTAssertEqual(
      decide("https://read.example.com/p/share1/pages/two"), .showPage("two", fragment: nil, version: nil))
    XCTAssertEqual(decide("https://read.example.com/p/other"), .openArtifact(RemoteArtifactLink(ref: .share("other"))))
    XCTAssertEqual(decide("https://agnes.example.com/artifacts/zz"), .openArtifact(RemoteArtifactLink(ref: .id("zz"))))
    XCTAssertEqual(decide("https://news.example.org/x"), .openOutside(url("https://news.example.org/x")))
    XCTAssertEqual(decide("mailto:a@example.com"), .openOutside(url("mailto:a@example.com")))
    XCTAssertEqual(decide("file:///etc/passwd"), .cancel)
    XCTAssertEqual(decide("https://news.example.org/x", user: false), .cancel)
    XCTAssertEqual(decide("about:blank", main: false, user: false), .allow)
  }

  func testTheListQueryNarrowsByScopeFiltersAndSpaces() {
    var filters = RemoteArtifactFilters()
    filters[.label] = RemoteFilterValue(id: "mine", title: "mine")
    let browsing = RemoteArtifactQuery(scope: .watching, filters: filters)
    let items = Dictionary(uniqueKeysWithValues: browsing.listItems(offset: 48, limit: 24).map { ($0.name, $0.value ?? "") })
    XCTAssertEqual(items["view"], "all")
    XCTAssertEqual(items["watching"], "true")
    XCTAssertEqual(items["is_space"], "false")
    XCTAssertEqual(items["tag"], "mine")
    XCTAssertEqual(items["offset"], "48")
    let searching = RemoteArtifactQuery(term: "  q3  ", sort: .relevance)
    let found = Dictionary(uniqueKeysWithValues: searching.listItems(offset: 0, limit: 10).map { ($0.name, $0.value ?? "") })
    XCTAssertEqual(found["q"], "q3")
    XCTAssertNil(found["is_space"])
    XCTAssertEqual(found["sort"], "relevance")
    XCTAssertEqual(RemoteArtifactQuery(sort: .relevance).effectiveSort, .updated)
  }

  func testCommentActionsFollowWhoMayModerate() throws {
    let raw: JSONValue = .object(["id": .string("t"), "status": .string("open"), "mine": .bool(true)])
    let thread = try XCTUnwrap(RemoteCommentThread.decode(raw))
    XCTAssertEqual(RemoteCommentAction.available(thread, mayModerate: true), [.markAddressed, .dismiss])
    XCTAssertEqual(RemoteCommentAction.available(thread, mayModerate: false), [.withdraw])
    let closed = try XCTUnwrap(
      RemoteCommentThread.decode(.object(["id": .string("u"), "status": .string("addressed")])))
    XCTAssertEqual(RemoteCommentAction.available(closed, mayModerate: true), [.reopen])
    XCTAssertEqual(RemoteCommentAction.available(closed, mayModerate: false), [])
  }

  func testFailuresReadAsSignInNoAccessOrAgnesUpdating() {
    XCTAssertEqual(RemoteFailure.of(AgnesRESTError.unauthorized), .signIn)
    XCTAssertEqual(RemoteFailure.of(AgnesRESTError.notFound(code: nil)), .noAccess)
    XCTAssertEqual(
      RemoteFailure.of(AgnesRESTError.server(status: 503, code: "server_upgrading", message: nil)), .updating)
    XCTAssertEqual(RemoteFailure.of(AgnesRESTError.server(status: 502, code: nil, message: nil)), .restarting)
    XCTAssertEqual(RemoteFailure.of(AgnesRESTError.offline("x")), .offline)
  }

  func testOnlyHTTPSAndMailLinksLeaveTheApp() {
    XCTAssertNotNil(WebLinkOpener.externalURL(url("https://example.com/a")))
    XCTAssertNotNil(WebLinkOpener.externalURL(url("mailto:a@example.com")))
    XCTAssertNil(WebLinkOpener.externalURL(url("http://example.com")))
    XCTAssertNil(WebLinkOpener.externalURL(url("file:///tmp/x")))
    XCTAssertNil(WebLinkOpener.externalURL(url("https://user:pw@example.com")))
  }

  func testACommentLinkRevealsItsThreadMovesToItsPageOrSaysItIsMissing() throws {
    func thread(_ id: String, page: String?, reply: String? = nil) throws -> RemoteCommentThread {
      var fields: [String: JSONValue] = ["id": .string(id)]
      if let page { fields["page_id"] = .string(page) }
      if let reply { fields["replies"] = .array([.object(["id": .string(reply), "body": .string("r")])]) }
      return try XCTUnwrap(RemoteCommentThread.decode(.object(fields)))
    }
    let here = try thread("t1", page: nil, reply: "r1")
    let there = try thread("t2", page: "p2")
    XCTAssertEqual(
      RemoteCommentReveal.find(.reply("r1"), shown: [here], everywhere: nil, currentPage: nil, knownPages: []),
      .thread(here))
    XCTAssertEqual(
      RemoteCommentReveal.find(
        .thread("t2"), shown: [here], everywhere: [here, there], currentPage: nil, knownPages: ["p2"]),
      .onPage("p2"))
    XCTAssertEqual(
      RemoteCommentReveal.find(
        .thread("t2"), shown: [here], everywhere: [here, there], currentPage: nil, knownPages: []),
      .missing)
    XCTAssertEqual(
      RemoteCommentReveal.find(
        .thread("t1"), shown: [], everywhere: [here], currentPage: "p2", knownPages: ["p2"]),
      .onPage(nil))
    XCTAssertEqual(
      RemoteCommentReveal.find(.thread("gone"), shown: [here], everywhere: [here], currentPage: nil, knownPages: []),
      .missing)
    XCTAssertEqual(RemoteCommentReveal.find(.list, shown: [], everywhere: nil, currentPage: nil, knownPages: []), .list)
  }

  @MainActor
  func testCommentDraftsBelongToOneDocumentAndPageNotToAVersion() throws {
    let account = AgnesAccount(
      profile: "default", origin: try InstanceOrigin.parse("https://agnes.example.com").get(), email: nil)
    let other = AgnesAccount(
      profile: "b", origin: try InstanceOrigin.parse("https://b.example.com").get(), email: nil)
    let first = ReaderCommentsTarget(account: account, artifactID: "a", pageID: nil, version: 1)
    XCTAssertTrue(
      ReaderCommentsModel.sameDocument(
        first, ReaderCommentsTarget(account: account, artifactID: "a", pageID: nil, version: 2)))
    XCTAssertFalse(
      ReaderCommentsModel.sameDocument(
        first, ReaderCommentsTarget(account: account, artifactID: "a", pageID: "p", version: 1)))
    XCTAssertFalse(
      ReaderCommentsModel.sameDocument(
        first, ReaderCommentsTarget(account: other, artifactID: "a", pageID: nil, version: 1)))
    XCTAssertFalse(ReaderCommentsModel.sameDocument(first, nil))
  }

  func testAPassageThreadKeepsItsWholeAnchor() throws {
    let raw: JSONValue = .object([
      "id": .string("t"), "kind": .string("passage"),
      "selector": .object(["exact": .string("Costs fall"), "prefix": .string("In spring "), "suffix": .string(".")]),
    ])
    let thread = try XCTUnwrap(RemoteCommentThread.decode(raw))
    XCTAssertEqual(thread.anchor, PassageAnchor(exact: "Costs fall", prefix: "In spring ", suffix: "."))
    XCTAssertNil(try XCTUnwrap(RemoteCommentThread.decode(.object(["id": .string("d")]))).anchor)
  }

  func testAPassageCommentFitsOnlyTheDocumentPageAndVersionItWasSelectedIn() throws {
    let account = AgnesAccount(
      profile: "default", origin: try InstanceOrigin.parse("https://agnes.example.com").get(), email: nil)
    let selected = ReaderCommentsTarget(account: account, artifactID: "a", pageID: "p", version: 3)
    let passage = ReaderPassageComment(anchor: PassageAnchor(exact: "Costs fall"), target: selected)
    XCTAssertTrue(passage.fits(selected))
    XCTAssertFalse(passage.fits(ReaderCommentsTarget(account: account, artifactID: "a", pageID: "p", version: 4)))
    XCTAssertFalse(passage.fits(ReaderCommentsTarget(account: account, artifactID: "a", pageID: nil, version: 3)))
    XCTAssertFalse(passage.fits(ReaderCommentsTarget(account: account, artifactID: "b", pageID: "p", version: 3)))
    XCTAssertFalse(passage.fits(nil))
  }
}
