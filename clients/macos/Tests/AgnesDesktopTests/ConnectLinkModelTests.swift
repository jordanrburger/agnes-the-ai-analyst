import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

@MainActor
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

  func testALinkArrivingDuringAnAccountRefreshIsKeptAndShownOnceItEnds() async throws {
    let executable = URL(fileURLWithPath: "/tmp/agnes")
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    cli.authStatusResult = .success(try status(#"{"signed_in": false, "server": null}"#))
    let account = AccountModel(cli: cli)
    let connect = ConnectLinkModel(account: account)
    cli.blockNext("whoami")

    let refresh = Task { await account.refresh(executable: executable) }
    await cli.waitUntilBlocked("whoami")
    XCTAssertTrue(account.isBusy)

    let first = try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2Fa.example.com"))
    let second = try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2Fb.example.com"))
    await connect.receive(first, executable: executable)
    await connect.receive(second, executable: executable)
    XCTAssertNil(connect.proposal)

    cli.resume("whoami")
    await refresh.value
    await waitUntil({ connect.proposal != nil }, "the pending link is evaluated after the refresh")
    XCTAssertEqual(connect.proposal, .connect(try origin("https://b.example.com")))
  }

  func testCancelDropsAPendingLink() async throws {
    let executable = URL(fileURLWithPath: "/tmp/agnes")
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    cli.authStatusResult = .success(try status(#"{"signed_in": false, "server": null}"#))
    let account = AccountModel(cli: cli)
    let connect = ConnectLinkModel(account: account)
    cli.blockNext("whoami")

    let refresh = Task { await account.refresh(executable: executable) }
    await cli.waitUntilBlocked("whoami")
    await connect.receive(
      try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2Fa.example.com")),
      executable: executable)
    connect.cancel()

    cli.resume("whoami")
    await refresh.value
    for _ in 0..<50 { await Task.yield() }
    XCTAssertNil(connect.proposal)
  }

  func testAConfirmedSignInWaitsForABusyAccountInsteadOfClosingAsIfItRan() async throws {
    let executable = URL(fileURLWithPath: "/tmp/agnes")
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    cli.authStatusResult = .success(try status(#"{"signed_in": false, "server": null}"#))
    let account = AccountModel(cli: cli)
    let connect = ConnectLinkModel(account: account)
    await connect.receive(
      try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2Fa.example.com")),
      executable: executable)
    XCTAssertEqual(connect.proposal, .connect(try origin("https://a.example.com")))

    cli.blockNext("authStatus")
    connect.confirm(executable: executable)
    await cli.waitUntilBlocked("authStatus")
    cli.blockNext("whoami")
    let refresh = Task { await account.refresh(executable: executable) }
    await cli.waitUntilBlocked("whoami")
    XCTAssertTrue(account.isBusy)

    cli.resume("authStatus")
    for _ in 0..<50 { await Task.yield() }
    XCTAssertEqual(cli.authLoginCallCount, 0)
    XCTAssertNotNil(connect.proposal)

    cli.resume("whoami")
    await refresh.value
    await waitUntil({ cli.authLoginCallCount == 1 }, "the confirmed sign-in runs once the account is idle")
    await waitUntil({ connect.proposal == nil }, "the sheet closes after the sign-in ran")
  }

  func testASwitchConfirmedDuringARefreshRechecksTheServerBeforeReplacingIt() async throws {
    let executable = URL(fileURLWithPath: "/tmp/agnes")
    let cli = ChatTestCLI()
    cli.authStatusResult = .success(
      try status(#"{"signed_in": true, "server": "https://a.example.com", "profile": "work"}"#))
    let account = AccountModel(cli: cli)
    let connect = ConnectLinkModel(account: account)
    await connect.receive(
      try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2Fb.example.com")),
      executable: executable)
    guard case .switchServer = connect.proposal else {
      return XCTFail("expected a switch proposal, got \(String(describing: connect.proposal))")
    }

    cli.blockNext("whoami")
    let refresh = Task { await account.refresh(executable: executable) }
    await cli.waitUntilBlocked("whoami")
    XCTAssertTrue(account.isBusy)

    connect.confirm(executable: executable)
    for _ in 0..<50 { await Task.yield() }
    cli.authStatusResult = .success(
      try status(#"{"signed_in": true, "server": "https://c.example.com", "profile": "work"}"#))
    cli.resume("whoami")
    await refresh.value

    await waitUntil({ connect.proposalChanged }, "the changed server is shown again instead of acted on")
    XCTAssertEqual(cli.authLoginCallCount, 0)
    guard case .switchServer(let details) = connect.proposal else {
      return XCTFail("expected a switch proposal naming the new server")
    }
    XCTAssertEqual(details.currentServer, "https://c.example.com")
  }

  func testADismissedLinkIsNotReopenedByAnEvaluationThatWasStillRunning() async throws {
    let executable = URL(fileURLWithPath: "/tmp/agnes")
    let cli = ChatTestCLI()
    cli.authStatusResult = .success(try status(#"{"signed_in": false, "server": null}"#))
    let account = AccountModel(cli: cli)
    let connect = ConnectLinkModel(account: account)
    cli.blockNext("authStatus")

    let link = try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2Fa.example.com"))
    let receive = Task { await connect.receive(link, executable: executable) }
    await cli.waitUntilBlocked("authStatus")
    connect.cancel()
    cli.resume("authStatus")
    await receive.value

    XCTAssertNil(connect.proposal)
  }

  func testTheNewestLinkWinsOverAQueuedOneThatResumesAfterIt() async throws {
    let executable = URL(fileURLWithPath: "/tmp/agnes")
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    cli.authStatusResult = .success(try status(#"{"signed_in": false, "server": null}"#))
    let account = AccountModel(cli: cli)
    let connect = ConnectLinkModel(account: account)
    cli.blockNext("whoami")

    let refresh = Task { await account.refresh(executable: executable) }
    await cli.waitUntilBlocked("whoami")
    let older = try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2Fa.example.com"))
    let newer = try XCTUnwrap(URL(string: "agnes://connect?server=https%3A%2F%2Fb.example.com"))
    await connect.receive(older, executable: executable)

    cli.resume("whoami")
    await refresh.value
    await connect.receive(newer, executable: executable)
    for _ in 0..<50 { await Task.yield() }

    XCTAssertEqual(connect.proposal, .connect(try origin("https://b.example.com")))
  }
}
