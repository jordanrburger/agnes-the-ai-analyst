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
    XCTAssertNil(ArtifactReading.embedURL(readerURL: "http://artifacts.example.com/p/s1", version: 1, pageID: nil, code: embed))
    XCTAssertNil(ArtifactReading.embedURL(readerURL: "https://artifacts.example.com/p/s1", version: 0, pageID: nil, code: embed))
  }

  func testOnlyTheReaderHostStaysInTheWebView() {
    let host = ArtifactReading.readerHost("https://Artifacts.example.com/p/s1")
    XCTAssertEqual(host, "artifacts.example.com")
    XCTAssertTrue(ArtifactReading.stays(URL(string: "https://artifacts.example.com/p/s1/v/2")!, onReaderHost: host!))
    XCTAssertFalse(ArtifactReading.stays(URL(string: "https://evil.example.com/p/s1")!, onReaderHost: host!))
    XCTAssertFalse(ArtifactReading.stays(URL(string: "http://artifacts.example.com/p/s1")!, onReaderHost: host!))
  }
}
