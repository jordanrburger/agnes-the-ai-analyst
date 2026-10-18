import XCTest

@testable import AgnesDesktop

final class ConnectLinkModelTests: XCTestCase {
  private func status(_ json: String) throws -> AuthStatus {
    try AgnesCLIOutputParser.parseAuthStatus(json)
  }

  private func origin(_ text: String) throws -> InstanceOrigin {
    try InstanceOrigin.parse(text).get()
  }

  func testTheLinkNeverActsWithoutAConfirmationAndNamesWhatItWouldReplace() throws {
    let proposed = try origin("https://b.example.com")

    XCTAssertEqual(
      ConnectLinkModel.decide(
        origin: proposed, status: try status(#"{"signed_in": false, "server": null}"#),
        accountLabel: ""),
      .connect(proposed))
    XCTAssertEqual(
      ConnectLinkModel.decide(
        origin: proposed,
        status: try status(#"{"signed_in": false, "server": "https://b.example.com"}"#),
        accountLabel: ""),
      .signIn(proposed))
    XCTAssertNil(
      ConnectLinkModel.decide(
        origin: proposed,
        status: try status(#"{"signed_in": true, "server": "https://B.example.com:443/"}"#),
        accountLabel: "ana@example.com"))
    XCTAssertEqual(
      ConnectLinkModel.decide(
        origin: proposed,
        status: try status(
          #"{"signed_in": true, "server": "https://a.example.com", "profile": "work"}"#),
        accountLabel: "ana@example.com"),
      .switchServer(
        SwitchDetails(
          origin: proposed, profile: "work", currentServer: "https://a.example.com",
          account: "ana@example.com")))
    XCTAssertEqual(
      ConnectLinkModel.decide(
        origin: proposed, status: try status(#"{"signed_in": false}"#), accountLabel: ""),
      .cliTooOld)
  }
}
