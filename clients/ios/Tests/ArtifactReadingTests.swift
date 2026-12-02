import XCTest

@testable import AgnesPhone

final class ArtifactReadingTests: XCTestCase {
  func testSnippetMarksBecomeBoldRunsAndEscapesAreDecodedNeverRendered() {
    let runs = SearchSnippet.runs("Q3 &lt;b&gt;plan&lt;/b&gt; for <mark>revenue</mark> &amp; <mark>cost</mark>&#39;s")
    XCTAssertEqual(
      runs,
      [
        SnippetRun(text: "Q3 <b>plan</b> for ", marked: false),
        SnippetRun(text: "revenue", marked: true),
        SnippetRun(text: " & ", marked: false),
        SnippetRun(text: "cost", marked: true),
        SnippetRun(text: "'s", marked: false),
      ])
    XCTAssertEqual(SearchSnippet.runs("<mark>open"), [SnippetRun(text: "open", marked: true)])
    XCTAssertEqual(SearchSnippet.plain("a <script>x</script> b &bogus; c"), "a x b &bogus; c")
  }

  func testEmbedURLFollowsTheReaderLinkForTheHomePageAndForAPage() {
    let view = EmbedCode(code: "c/1+2", purpose: .view)
    XCTAssertEqual(
      ArtifactReading.embedURL(readerURL: "https://artifacts.example.com/p/s1/", version: 3, pageID: nil, code: view)?
        .absoluteString,
      "https://artifacts.example.com/p/s1/v/3/embed?c=c%2F1%2B2&view=1")
    let embed = EmbedCode(code: "abc", purpose: .embed)
    XCTAssertEqual(
      ArtifactReading.embedURL(readerURL: "https://artifacts.example.com/p/s1", version: 2, pageID: "pg_1", code: embed)?
        .absoluteString,
      "https://artifacts.example.com/p/s1/pages/pg_1/v/2/embed?c=abc")
    XCTAssertEqual(
      ArtifactReading.embedURL(
        readerURL: "https://artifacts.example.com/p/s1", version: 2, pageID: nil, code: embed, fragment: "q3-costs"
      )?.absoluteString,
      "https://artifacts.example.com/p/s1/v/2/embed?c=abc#q3-costs")
    XCTAssertNil(ArtifactReading.embedURL(readerURL: "http://artifacts.example.com/p/s1", version: 1, pageID: nil, code: embed))
    XCTAssertNil(ArtifactReading.embedURL(readerURL: "https://artifacts.example.com/p/s1", version: 0, pageID: nil, code: embed))
  }

  func testTheSharedReaderLinkNamesThePinnedVersion() {
    let home = URL(string: "https://artifacts.example.com/p/s1/")!
    XCTAssertEqual(ArtifactReading.pinned(home, version: 4).absoluteString, "https://artifacts.example.com/p/s1/v/4")
    let page = URL(string: "https://artifacts.example.com/p/s1/pages/pg_2")!
    XCTAssertEqual(
      ArtifactReading.pinned(page, version: 7).absoluteString, "https://artifacts.example.com/p/s1/pages/pg_2/v/7")
    XCTAssertEqual(ArtifactReading.pinned(page, version: nil), page)
  }

  func testOnlyTheReaderHostStaysInTheWebView() {
    let host = ArtifactReading.readerHost("https://Artifacts.example.com/p/s1")
    XCTAssertEqual(host, "artifacts.example.com")
    XCTAssertTrue(ArtifactReading.stays(URL(string: "https://artifacts.example.com/p/s1/v/2")!, onReaderHost: host!))
    XCTAssertFalse(ArtifactReading.stays(URL(string: "https://evil.example.com/p/s1")!, onReaderHost: host!))
    XCTAssertFalse(ArtifactReading.stays(URL(string: "http://artifacts.example.com/p/s1")!, onReaderHost: host!))
  }

  func testOnlyTheEmbedLoadStaysAndUserLinksToPagesSwitchInApp() {
    let initial = URL(string: "https://artifacts.example.com/p/s1/v/3/embed?c=abc&view=1")!
    let policy = ReaderPolicy(readerURL: "https://artifacts.example.com/p/s1", initial: initial)
    func decide(_ raw: String, main: Bool = true, user: Bool = true) -> ReaderNavigation {
      policy.decide(ReaderNavigationRequest(url: URL(string: raw)!, mainFrame: main, userActivated: user))
    }
    XCTAssertEqual(decide(initial.absoluteString, user: false), .allow)
    XCTAssertEqual(decide(initial.absoluteString + "#intro"), .allow)
    XCTAssertEqual(
      decide("https://artifacts.example.com/p/s1/pages/pg_2#costs"), .showPage("pg_2", fragment: "costs", version: nil))
    XCTAssertEqual(decide("https://artifacts.example.com/p/s1"), .showPage(nil, fragment: nil, version: nil))
    XCTAssertEqual(
      decide("https://artifacts.example.com/p/s1/pages/pg_2/v/3"), .showPage("pg_2", fragment: nil, version: 3))
    XCTAssertEqual(decide("https://artifacts.example.com/p/s1/v/2#top"), .showPage(nil, fragment: "top", version: 2))
    let versions = URL(string: "https://artifacts.example.com/p/s1/versions")!
    XCTAssertEqual(decide(versions.absoluteString), .openOutside(versions))
    XCTAssertEqual(decide("https://artifacts.example.com/p/other"), .openArtifact(ArtifactLink(ref: .share("other"))))
    XCTAssertEqual(decide("https://elsewhere.example.com/p/other"), .openOutside(URL(string: "https://elsewhere.example.com/p/other")!))
    XCTAssertEqual(decide("https://evil.example.com/x", user: false), .cancel)
    XCTAssertEqual(decide("tel:123", user: false), .cancel)
    XCTAssertEqual(decide("https://cdn.example.com/chart", main: false, user: false), .allow)
    XCTAssertEqual(decide("https://evil.example.com/x", main: false), .openOutside(URL(string: "https://evil.example.com/x")!))
    XCTAssertEqual(
      decide("https://artifacts.example.com/p/other#costs", main: false),
      .openArtifact(ArtifactLink(ref: .share("other"), fragment: "costs")))
    XCTAssertEqual(decide("https://artifacts.example.com/p/other", main: false, user: false), .allow)
    XCTAssertEqual(decide("https://artifacts.example.com/p/s1/pages/pg_2", main: false), .allow)
  }

  func testArtifactLinksAreRecognisedByShapeAndOnlyOnTheInstanceForMainOriginLinks() {
    let origin = URL(string: "https://agnes.example.com")!
    func classify(_ raw: String) -> ArtifactLink? { ArtifactLink.classify(URL(string: raw)!, origin: origin) }
    XCTAssertEqual(classify("https://artifacts.example.com/p/s1"), ArtifactLink(ref: .share("s1")))
    XCTAssertEqual(
      classify("https://artifacts.example.com/p/s1/pages/pg_2/v/3#costs"),
      ArtifactLink(ref: .share("s1"), pageID: "pg_2", fragment: "costs", version: 3))
    XCTAssertEqual(classify("https://artifacts.example.com/p/s1/v/4"), ArtifactLink(ref: .share("s1"), version: 4))
    XCTAssertEqual(
      classify("https://artifacts.example.com/p/s1/pages/pg_2/v/7"),
      ArtifactLink(ref: .share("s1"), pageID: "pg_2", version: 7))
    XCTAssertNil(classify("https://artifacts.example.com/p/s1/v/0"))
    XCTAssertNil(classify("https://artifacts.example.com/p/s1/v/latest"))
    XCTAssertEqual(
      classify("https://agnes.example.com/artifacts/art_1?version=5&page_version=9"),
      ArtifactLink(ref: .id("art_1"), version: 5))
    XCTAssertEqual(
      classify("https://agnes.example.com/artifacts/art_1?page=pg_9&version=5&page_version=3"),
      ArtifactLink(ref: .id("art_1"), pageID: "pg_9", version: 3))
    XCTAssertEqual(
      classify("https://agnes.example.com/artifacts/open?share=s2&version=2"), ArtifactLink(ref: .share("s2"), version: 2))
    XCTAssertNil(classify("https://artifacts.example.com/p/s1/versions"))
    XCTAssertEqual(classify("https://agnes.example.com/a/Red-Fox-Blue-Sky"), ArtifactLink(ref: .words("red-fox-blue-sky")))
    XCTAssertNil(classify("https://other.example.com/a/red-fox-blue-sky"))
    XCTAssertEqual(
      classify("https://agnes.example.com/artifacts/art_1?page=pg_9#top"),
      ArtifactLink(ref: .id("art_1"), pageID: "pg_9", fragment: "top"))
    XCTAssertEqual(classify("https://agnes.example.com/artifacts/open?share=s2"), ArtifactLink(ref: .share("s2")))
    XCTAssertNil(classify("https://agnes.example.com/artifacts/handoff"))
    XCTAssertNil(classify("https://other.example.com/artifacts/art_1"))
    XCTAssertNil(classify("http://artifacts.example.com/p/s1"))
    XCTAssertNil(classify("https://agnes.example.com/agents"))
  }

  func testAPageAliasOpensItsPageAtTheRequestedVersionAndOnlyAMissingPageFallsBack() async throws {
    let link = ArtifactLink(ref: .share("s1"), pageID: "ap_old", version: 1, comment: .list)
    let alias = try await LinkedPage.resolve("ap_old", listed: ["ap_new"]) { .page("ap_new") }
    XCTAssertEqual(
      try link.landing(on: alias), ArtifactLink(ref: .share("s1"), pageID: "ap_new", version: 1, comment: .list))
    let home = try await LinkedPage.resolve("ap_home", listed: ["ap_new"]) { .home }
    XCTAssertEqual(try link.landing(on: home), ArtifactLink(ref: .share("s1"), version: 1, comment: .list))
    let named = try await LinkedPage.resolve("home", listed: []) { throw APIError.invalidResponse }
    XCTAssertEqual(named, .home)
    let listed = try await LinkedPage.resolve("ap_new", listed: ["ap_new"]) { throw APIError.invalidResponse }
    XCTAssertEqual(listed, .page("ap_new"))
    let gone = try await LinkedPage.resolve("ap_old", listed: []) {
      throw APIError.server(status: 404, code: "not_found", message: nil)
    }
    XCTAssertEqual(try link.landing(on: gone), ArtifactLink(ref: .share("s1"), comment: .list))
    XCTAssertThrowsError(try ArtifactLink(ref: .share("s1"), pageID: "ap_old").landing(on: gone))
    let failures: [APIError] = [
      .transport("offline"), .unauthorized,
      .server(status: 404, code: "artifact_knowledge_spaces_disabled", message: nil),
    ]
    for failure in failures {
      do {
        _ = try await LinkedPage.resolve("ap_old", listed: []) { throw failure }
        XCTFail("swallowed")
      } catch {
        XCTAssertEqual(error as? APIError, failure)
      }
    }
    do {
      _ = try await LinkedPage.resolve("ap_old", listed: []) { .page("ap_unlisted") }
      XCTFail("unlisted")
    } catch APIError.invalidResponse {
      return
    }
  }

  func testACommentLinkToAVersionThatIsGoneOpensTheLatestButAnotherFailureIsKept() async throws {
    let live = try await ArtifactLinkResolver.liveVersion(3) {}
    XCTAssertEqual(live, 3)
    for error in [APIError.invalidResponse, .server(status: 404, code: "not_found", message: nil)] {
      let gone = try await ArtifactLinkResolver.liveVersion(3) { throw error }
      XCTAssertNil(gone)
    }
    do {
      _ = try await ArtifactLinkResolver.liveVersion(3) { throw APIError.unauthorized }
      XCTFail("swallowed")
    } catch APIError.unauthorized {
      return
    }
  }

  func testACommentLinkNamesItsThreadAndNeverReachesThePageAsAFragment() {
    let origin = URL(string: "https://agnes.example.com")!
    func classify(_ raw: String) -> ArtifactLink? { ArtifactLink.classify(URL(string: raw)!, origin: origin) }
    let reader = "https://artifacts.example.com/p/s1"
    let own = "https://agnes.example.com/artifacts/a1"
    let thread = ArtifactLink(ref: .share("s1"), comment: .thread("t1"))
    XCTAssertEqual(classify(reader + "/review#rv-thread-t1"), thread)
    XCTAssertEqual(
      classify(reader + "/pages/pg_2/review#rv-reply-r1"),
      ArtifactLink(ref: .share("s1"), pageID: "pg_2", comment: .reply("r1")))
    XCTAssertEqual(classify(reader + "/review"), ArtifactLink(ref: .share("s1"), comment: .list))
    XCTAssertEqual(classify(reader + "/review#rv-thread-%22x"), ArtifactLink(ref: .share("s1"), comment: .list))
    XCTAssertNil(classify(reader + "/review/x"))
    XCTAssertEqual(classify(own + "?comments=1#rv-thread-t1"), ArtifactLink(ref: .id("a1"), comment: .thread("t1")))
    XCTAssertEqual(classify(own + "?comments=1"), ArtifactLink(ref: .id("a1"), comment: .list))
    XCTAssertEqual(classify(own + "#intro"), ArtifactLink(ref: .id("a1"), fragment: "intro"))
    XCTAssertEqual(classify(reader + "#rv-thread-t1"), thread)
    XCTAssertEqual(
      classify(reader + "/pages/pg_2/v/3/review#rv-thread-t1"),
      ArtifactLink(ref: .share("s1"), pageID: "pg_2", version: 3, comment: .thread("t1")))
    XCTAssertEqual(
      classify(reader + "/pages/pg_2/v/3/review"),
      ArtifactLink(ref: .share("s1"), pageID: "pg_2", version: 3, comment: .list))
    XCTAssertEqual(
      classify(reader + "/pages/pg_2/review?v=9"), ArtifactLink(ref: .share("s1"), pageID: "pg_2", comment: .list))
    XCTAssertEqual(
      classify(reader + "/review?v=4#rv-reply-r1"), ArtifactLink(ref: .share("s1"), version: 4, comment: .reply("r1")))
    XCTAssertEqual(
      classify(reader + "/v/4/review"), ArtifactLink(ref: .share("s1"), version: 4, comment: .list))
    XCTAssertNil(classify(reader + "/pages/pg_2/v/0/review"))
    XCTAssertNil(classify(reader + "/v/4/review/frame"))
    XCTAssertEqual(
      classify("https://agnes.example.com/artifacts/open?share=s1&page=pg_2&page_version=3&comments=1#rv-thread-t1"),
      ArtifactLink(ref: .share("s1"), pageID: "pg_2", version: 3, comment: .thread("t1")))
    XCTAssertEqual(
      classify("https://agnes.example.com/a/red-fox#rv-thread-t1"),
      ArtifactLink(ref: .words("red-fox"), comment: .thread("t1")))
    let policy = ReaderPolicy(readerURL: reader, initial: URL(string: reader + "/v/1/embed"))
    let link = URL(string: reader + "/review#rv-thread-t1")!
    XCTAssertEqual(
      policy.decide(ReaderNavigationRequest(url: link, mainFrame: true, userActivated: true)), .openArtifact(thread))
    XCTAssertEqual(policy.decide(ReaderNavigationRequest(url: link, mainFrame: true, userActivated: false)), .cancel)
  }
}
