import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class InstanceOriginTests: XCTestCase {
  func testCanonicalisesAcceptedOrigins() throws {
    let cases: [(String, String)] = [
      ("https://Agnes.Example.COM", "https://agnes.example.com"),
      ("https://agnes.example.com/", "https://agnes.example.com"),
      ("https://agnes.example.com:443", "https://agnes.example.com"),
      ("https://agnes.example.com:8443", "https://agnes.example.com:8443"),
      ("HTTP://LOCALHOST:8000", "http://localhost:8000"),
      ("http://127.0.0.1:80/", "http://127.0.0.1"),
      ("http://[::1]:8000", "http://[::1]:8000"),
    ]
    for (raw, expected) in cases {
      XCTAssertEqual(try InstanceOrigin.parse(raw).get().canonical, expected, raw)
    }
  }

  func testRejectsEveryUnsafeShape() {
    let rejected: [(String, InstanceOrigin.Failure)] = [
      ("", .empty),
      ("ftp://agnes.example.com", .unsupportedScheme),
      ("http://agnes.example.com", .insecureScheme),
      ("https://user@agnes.example.com", .hasCredentials),
      ("https://user:secret@agnes.example.com", .hasCredentials),
      ("https://agnes.example.com/path", .hasPathQueryOrFragment),
      ("https://agnes.example.com?x=1", .hasPathQueryOrFragment),
      ("https://agnes.example.com/?", .hasPathQueryOrFragment),
      ("https://agnes.example.com#frag", .hasPathQueryOrFragment),
      ("https://", .invalidHost),
      ("https://agn es.example.com", .malformed),
      (" https://agnes.example.com", .malformed),
      ("https://agnes_example.com", .invalidHost),
      ("https://agnes.example.com.", .invalidHost),
    ]
    for (raw, failure) in rejected {
      XCTAssertEqual(InstanceOrigin.parse(raw), .failure(failure), raw)
    }
  }

  func testTypedAddressWithoutSchemeIsHttps() throws {
    XCTAssertEqual(
      try InstanceOrigin.parseTyped("  agnes.example.com ").get().canonical,
      "https://agnes.example.com")
    XCTAssertEqual(
      InstanceOrigin.parseTyped("http://agnes.example.com"), .failure(.insecureScheme))
  }

  func testConnectLinkAcceptsOnlyTheExactShape() throws {
    let valid = try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2FAgnes.Example.com%3A443"))
    XCTAssertEqual(try ConnectLink.parse(valid).get().canonical, "https://agnes.example.com")

    let notALink = [
      "agnes://connect",
      "agnes://connect?server=https%3A%2F%2Fa.example.com&server=https%3A%2F%2Fb.example.com",
      "agnes://connect?server=https%3A%2F%2Fa.example.com&extra=1",
      "agnes://connect?other=https%3A%2F%2Fa.example.com",
      "agnes://connect/extra?server=https%3A%2F%2Fa.example.com",
      "agnes://connect/?server=https%3A%2F%2Fa.example.com",
      "agnes://connect?server=https%3A%2F%2Fa.example.com#fragment",
      "agnes://user@connect?server=https%3A%2F%2Fa.example.com",
      "agnes://connect:80?server=https%3A%2F%2Fa.example.com",
      "agnes://other?server=https%3A%2F%2Fa.example.com",
      "https://connect?server=https%3A%2F%2Fa.example.com",
    ]
    for text in notALink {
      let url = try XCTUnwrap(URL(string: text), text)
      XCTAssertEqual(ConnectLink.parse(url), .failure(.notAConnectLink), text)
    }
  }

  func testConnectLinkRejectsAnUnsafeOriginInsideAWellFormedLink() throws {
    let cases: [(String, InstanceOrigin.Failure)] = [
      ("agnes://connect?server=http%3A%2F%2Fagnes.example.com", .insecureScheme),
      ("agnes://connect?server=https%3A%2F%2Fuser%40agnes.example.com", .hasCredentials),
      ("agnes://connect?server=https%3A%2F%2Fagnes.example.com%2Fx%3Fa%3D1", .hasPathQueryOrFragment),
      ("agnes://connect?server=javascript%3Aalert(1)", .unsupportedScheme),
    ]
    for (text, failure) in cases {
      let url = try XCTUnwrap(URL(string: text), text)
      XCTAssertEqual(ConnectLink.parse(url), .failure(.origin(failure)), text)
    }
  }
}
