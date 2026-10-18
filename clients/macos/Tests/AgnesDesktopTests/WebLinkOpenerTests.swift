import Foundation
import XCTest

@testable import AgnesDesktop

/// `WebLinkOpener.url` is the entire desktop-side enforcement of spec 5.6
/// ("never hardcodes a host and never appends credentials"). Every guard
/// gets its own pinned case so a later relaxation of any one of them fails a
/// test instead of only a review.
final class WebLinkOpenerTests: XCTestCase {
  func testNilWebURLYieldsNoLink() {
    XCTAssertNil(WebLinkOpener.url(webUrl: nil, path: "/library"))
  }

  func testNonAbsoluteWebURLIsRejected() {
    // No scheme at all: `URL(string:)` parses this, but it is not a base
    // the desktop may treat as `instance.web_url`.
    XCTAssertNil(WebLinkOpener.url(webUrl: "agnes.example.com", path: "/library"))
  }

  func testNonHTTPSchemeIsRejected() {
    XCTAssertNil(
      WebLinkOpener.url(webUrl: "file:///etc/passwd", path: "/library"))
  }

  func testHTTPSchemeIsAccepted() {
    // Not every deployment is TLS-terminated at the desktop's view; the
    // guard is an allow-list of http/https, not an https-only requirement.
    XCTAssertEqual(
      WebLinkOpener.url(webUrl: "http://agnes.internal", path: "/library")?.absoluteString,
      "http://agnes.internal/library")
  }

  func testPathWithoutLeadingSlashIsRejected() {
    XCTAssertNil(
      WebLinkOpener.url(webUrl: "https://agnes.example.com", path: "library"))
  }

  func testPathWithEmptyStringIsRejected() {
    XCTAssertNil(WebLinkOpener.url(webUrl: "https://agnes.example.com", path: ""))
  }

  func testProtocolRelativePathIsRejected() {
    // `//evil.com` is a scheme-relative URL: resolved against any base it
    // silently jumps host. This is the guard that keeps a server-supplied
    // path from ever redirecting off `instance.web_url`.
    XCTAssertNil(
      WebLinkOpener.url(webUrl: "https://agnes.example.com", path: "//evil.com"))
  }

  func testHostilePathsNeverLeaveTheInstance() {
    let hostile = [
      "//evil.com/x", "/\\evil.com", "/\\\\evil.com", "/%2F%2Fevil.com", "/%2f%2fevil.com",
      "/%5Cevil.com", "/a\\b", "/x\u{0000}y", "/x\ny", "/x y", "/\tevil", "/@evil.com",
      "/x%40evil.com", "javascript:alert(1)", "https:evil.com", "/%E0%A4%A",
    ]
    for path in hostile {
      XCTAssertNil(WebLinkOpener.url(webUrl: "https://agnes.example.com", path: path), path)
      XCTAssertEqual(
        InboxRoute.resolve(NotificationItem(id: "n", kind: "k", title: "t", url: path)), .none, path)
    }
    XCTAssertEqual(
      WebLinkOpener.url(webUrl: "https://agnes.example.com:8443", path: "/inbox?x=a@b")?
        .absoluteString,
      "https://agnes.example.com:8443/inbox?x=a@b")
  }

  func testAbsoluteURLAsPathIsRejected() {
    XCTAssertNil(
      WebLinkOpener.url(webUrl: "https://agnes.example.com", path: "https://evil.com"))
  }

  func testValidPathIsJoinedWithoutDoubleSlashes() {
    XCTAssertEqual(
      WebLinkOpener.url(webUrl: "https://agnes.example.com", path: "/library/crm")?
        .absoluteString,
      "https://agnes.example.com/library/crm")
  }

  func testWebURLWithTrailingSlashDoesNotProduceADoubleSlash() {
    XCTAssertEqual(
      WebLinkOpener.url(webUrl: "https://agnes.example.com/", path: "/library/crm")?
        .absoluteString,
      "https://agnes.example.com/library/crm")
  }

  func testNoCredentialsAreAppended() {
    // Even if a caller passed a base carrying userinfo, the resulting URL
    // is built from the base's host, not smuggled query/userinfo the path
    // itself could carry — `path` is asserted to reach the result verbatim.
    let url = WebLinkOpener.url(
      webUrl: "https://agnes.example.com", path: "/library/crm?x=1")
    XCTAssertEqual(url?.absoluteString, "https://agnes.example.com/library/crm?x=1")
    XCTAssertNil(url?.user)
    XCTAssertNil(url?.password)
  }

  func testBaseWithAPathPrefixKeepsItsOwnPathReplacedByTheAbsolutePathGiven() {
    // `instance.web_url` is documented as a base URL; a caller-supplied
    // absolute path (leading `/`) replaces any path component the base
    // itself carried, matching `URL(string:relativeTo:)` semantics for an
    // absolute reference — asserted explicitly so a future switch to
    // `appendingPathComponent` (which would NOT replace it) is caught.
    XCTAssertEqual(
      WebLinkOpener.url(webUrl: "https://agnes.example.com/app", path: "/library/crm")?
        .absoluteString,
      "https://agnes.example.com/library/crm")
  }

  func testArtifactLinksOpenOnlyOnTheReaderOriginOrTheInstanceOrigin() {
    let reader = "https://artifacts.example.com/p/s_1"
    func opens(
      _ candidate: String?, readerURL: String? = reader, web: String = "https://agnes.example.com"
    ) -> Bool {
      var opened: [URL] = []
      let result = WebLinkOpener.openArtifact(
        candidate, readerURL: readerURL, webUrl: web, opener: { opened.append($0); return true })
      XCTAssertEqual(result, !opened.isEmpty)
      return result
    }
    XCTAssertTrue(opens("https://artifacts.example.com/p/s_1"))
    XCTAssertTrue(opens("https://ARTIFACTS.example.com:443/p/s_2"))
    XCTAssertTrue(opens("https://agnes.example.com/artifacts/a_1"))
    XCTAssertFalse(opens("https://artifacts.example.com:8443/p/s_1"))
    XCTAssertFalse(opens("https://agnes.example.com:8443/artifacts/a_1"))
    XCTAssertTrue(
      opens("https://artifacts.example.com:8443/p/s_1", readerURL: "https://artifacts.example.com:8443/p/x"))
    XCTAssertFalse(
      opens("https://artifacts.example.com/p/s_1", readerURL: "https://artifacts.example.com:8443/p/x"))
    XCTAssertFalse(opens("https://evil.example.org/p/s_1"))
    XCTAssertFalse(opens("https://artifacts.example.com.evil.org/p/s_1"))
    XCTAssertFalse(opens("http://artifacts.example.com/p/s_1"))
    XCTAssertFalse(opens("https://user:pw@artifacts.example.com/p/s_1"))
    XCTAssertFalse(opens("https://user@artifacts.example.com/p/s_1"))
    XCTAssertFalse(opens("https://artifacts.example.com/p/s_1", readerURL: "https://u@artifacts.example.com/p/x"))
    XCTAssertFalse(opens("http://agnes.internal/artifacts", web: "http://agnes.internal"))
    XCTAssertFalse(opens("javascript:alert(1)"))
    XCTAssertFalse(opens("file:///etc/passwd"))
    XCTAssertFalse(opens("/p/s_1"))
    XCTAssertFalse(opens(nil))
    XCTAssertFalse(opens("https://artifacts.example.com/p/s_1", readerURL: nil))
  }
}
