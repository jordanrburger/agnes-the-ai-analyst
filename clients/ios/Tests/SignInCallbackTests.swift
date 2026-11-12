import AgnesCore
import XCTest

@testable import AgnesPhone

final class SignInCallbackTests: XCTestCase {
  private let attempt = SignInAttempt(
    origin: try! InstanceOrigin.parse("https://agnes.example.com").get(),
    state: "state-0123456789abcdef",
    pkce: PKCE.make())

  private func callback(_ query: String) -> URL {
    URL(string: "com.keboola.agnes.ios:/auth/callback?\(query)")!
  }

  func testAcceptsTheCallbackOfTheActiveAttempt() {
    let url = callback("code=abc&state=state-0123456789abcdef&iss=https%3A%2F%2FAgnes.Example.com%3A443")
    XCTAssertEqual(SignInCallback.code(from: url, attempt: attempt), .success("abc"))
  }

  func testRefusesAStateFromAnotherAttempt() {
    let url = callback("code=abc&state=state-someone-else-000&iss=https://agnes.example.com")
    XCTAssertEqual(SignInCallback.code(from: url, attempt: attempt), .failure(.stateMismatch))
  }

  func testRefusesAnIssuerOtherThanTheChosenInstance() {
    let url = callback("code=abc&state=state-0123456789abcdef&iss=https://evil.example.com")
    XCTAssertEqual(SignInCallback.code(from: url, attempt: attempt), .failure(.issuerMismatch))
  }

  func testRefusesDuplicatedAndMissingParameters() {
    let duplicated = callback("code=abc&code=def&state=state-0123456789abcdef&iss=https://agnes.example.com")
    XCTAssertEqual(SignInCallback.code(from: duplicated, attempt: attempt), .failure(.duplicate("code")))
    let missing = callback("code=abc&state=state-0123456789abcdef")
    XCTAssertEqual(SignInCallback.code(from: missing, attempt: attempt), .failure(.missing("iss")))
    let otherPath = URL(string: "com.keboola.agnes.ios:/other?code=abc&state=state-0123456789abcdef&iss=https://agnes.example.com")!
    XCTAssertEqual(SignInCallback.code(from: otherPath, attempt: attempt), .failure(.notACallback))
  }

  func testTheTypedInstanceMustBeHttps() {
    XCTAssertEqual(try InstanceInput.origin(from: "agnes.example.com").get().canonical, "https://agnes.example.com")
    XCTAssertEqual(InstanceInput.origin(from: "http://localhost:8000"), .failure(.insecure))
    XCTAssertEqual(InstanceInput.origin(from: "http://agnes.example.com"), .failure(.insecure))
  }
}
