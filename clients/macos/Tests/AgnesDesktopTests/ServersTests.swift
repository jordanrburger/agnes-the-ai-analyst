import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class ServersTests: XCTestCase {
  private func origin(_ text: String) throws -> InstanceOrigin {
    try InstanceOrigin.parse(text).get()
  }

  private func row(_ name: String, _ server: String?, signedIn: Bool = true) -> CLIProfileRow {
    CLIProfileRow(name: name, server: server, email: nil, signedIn: signedIn)
  }

  func testAProfileNameIsDerivedFromTheHostAndNeverTakesAnotherServersName() throws {
    let host = try origin("https://agnes.keboola.dev")
    XCTAssertEqual(AgnesProfileName.derive(for: host, taken: ["default"]), "agnes-keboola-dev")
    XCTAssertEqual(
      AgnesProfileName.derive(for: host, taken: ["default", "agnes-keboola-dev"]), "agnes-keboola-dev-2")
    XCTAssertEqual(AgnesProfileName.derive(for: try origin("http://localhost:8000"), taken: []), "localhost-8000")
    let long = AgnesProfileName.derive(
      for: try origin("https://a-very-long-instance-name-for-testing.example.com"),
      taken: ["a-very-long-instance-name-for-te"])
    XCTAssertTrue(AgnesProfileName.isValid(long), long)
    XCTAssertTrue(long.hasSuffix("-2"))
  }

  func testTheStoredProfileWinsAndARemovedOneFallsBackToTheCLIsOwn() {
    let list = CLIProfileList(
      active: "default", profiles: [row("default", "https://a.example.com"), row("b", "https://b.example.com")])
    XCTAssertEqual(AccountModel.chooseProfile(stored: "b", list: list), "b")
    XCTAssertEqual(AccountModel.chooseProfile(stored: "gone", list: list), "default")
    XCTAssertEqual(AccountModel.chooseProfile(stored: nil, list: list), "default")
  }

  func testSigningInToAKnownServerReusesItsProfile() throws {
    let profiles = [row("default", "https://a.example.com"), row("b", "https://b.example.com")]
    XCTAssertEqual(
      AccountModel.signInProfile(for: try origin("https://B.example.com"), profiles: profiles, active: "default"),
      "b")
    XCTAssertEqual(
      AccountModel.signInProfile(for: try origin("https://c.example.com"), profiles: profiles, active: "default"),
      "c-example-com")
    XCTAssertEqual(
      AccountModel.signInProfile(
        for: try origin("https://c.example.com"), profiles: [row("default", nil, signedIn: false)],
        active: "default"),
      "default")
  }

  func testALinkToAnotherServerAddsOrSwitchesInsteadOfReplacingTheSignIn() throws {
    let status = try AgnesCLIOutputParser.parseAuthStatus(
      #"{"signed_in": true, "server": "https://a.example.com", "profile": "default"}"#)
    let profiles = [
      row("default", "https://a.example.com"), row("b", "https://b.example.com"),
      row("c", "https://c.example.com", signedIn: false),
    ]
    func decide(_ text: String) throws -> ConnectProposal? {
      ConnectLinkModel.decide(
        origin: try origin(text), status: status, accountLabel: "", profiles: profiles, activeProfile: "default")
    }
    XCTAssertNil(try decide("https://a.example.com"))
    XCTAssertEqual(try decide("https://b.example.com"), .switchToServer(try origin("https://b.example.com"), profile: "b"))
    XCTAssertEqual(try decide("https://c.example.com"), .signInServer(try origin("https://c.example.com"), profile: "c"))
    XCTAssertEqual(
      try decide("https://d.example.com"), .addServer(try origin("https://d.example.com"), profile: "d-example-com"))
  }

  func testTheProfileListDecodesLenientlyAndDropsInvalidNames() throws {
    let list = try AgnesCLIOutputParser.decode(
      CLIProfileList.self,
      from: #"""
        {"active": "default", "profiles": [
          {"name": "default", "server": "https://a.example.com", "email": "", "signed_in": true},
          {"name": "Bad Name", "server": "https://b.example.com"},
          {"name": "c", "server": null, "signed_in": false},
          {"server": "https://d.example.com"}
        ]}
        """#)
    XCTAssertEqual(list.profiles.map(\.name), ["default", "c"])
    XCTAssertNil(list.profiles[0].email)
    XCTAssertEqual(list.profiles[0].origin, try origin("https://a.example.com"))
  }

  func testEveryCommandCarriesTheActiveProfileExceptTheUnboundOnes() async throws {
    let runner = ProfileRecordingRunner()
    let profiles = CLIProfileSelection()
    profiles.set("work")
    let client = AgnesCLIClient(runner: runner, profiles: profiles)
    let executable = URL(fileURLWithPath: "/tmp/agnes")
    _ = try? await client.whoami(executable: executable)
    _ = try? await client.version(executable: executable)
    _ = try? await client.profileList(executable: executable)
    try? await client.authLogin(
      executable: executable,
      target: SignInTarget(server: try origin("https://b.example.com"), profile: "b", replace: false))
    XCTAssertEqual(
      runner.calls,
      [
        ["--profile", "work", "whoami", "--json"], ["--version"], ["profile", "list", "--json"],
        ["--profile", "b", "auth", "login", "--server", "https://b.example.com"],
      ])
  }

  func testTheTokenIsReadOnlyForTheServerItWasIssuedFor() throws {
    let base = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
    defer { try? FileManager.default.removeItem(at: base) }
    let reader = AgnesProfileTokenReader(configBase: base)
    let directory = try XCTUnwrap(reader.directory(for: "b"))
    XCTAssertEqual(directory.path, base.appendingPathComponent("profiles/b").path)
    XCTAssertEqual(reader.directory(for: "default")?.path, base.path)
    XCTAssertNil(reader.directory(for: "../x"))
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    try Data(#"{"access_token": "t1", "email": "a@b.c", "server": "https://b.example.com/"}"#.utf8)
      .write(to: directory.appendingPathComponent("token.json"))
    let right = AgnesAccount(profile: "b", origin: try origin("https://b.example.com"), email: nil)
    let wrong = AgnesAccount(profile: "b", origin: try origin("https://c.example.com"), email: nil)
    XCTAssertEqual(try reader.token(for: right), "t1")
    XCTAssertEqual(reader.state(for: wrong), .otherServer)
    XCTAssertThrowsError(try reader.token(for: wrong)) { XCTAssertEqual($0 as? AgnesRESTError, .notSignedIn) }
    XCTAssertEqual(
      reader.state(for: AgnesAccount(profile: "z", origin: try origin("https://b.example.com"), email: nil)), .missing)
  }

  func testRedirectsKeepTheTokenOnlyOnTheSameOrigin() throws {
    let source = try XCTUnwrap(URL(string: "https://a.example.com/api/x"))
    var request = URLRequest(url: try XCTUnwrap(URL(string: "https://a.example.com/api/y")))
    request.setValue("Bearer t", forHTTPHeaderField: "Authorization")
    XCTAssertEqual(AgnesRedirectGuard.redirected(request, from: source)?.value(forHTTPHeaderField: "Authorization"), "Bearer t")
    request.url = URL(string: "https://cdn.example.com/y")
    let stripped = AgnesRedirectGuard.redirected(request, from: source)
    XCTAssertNotNil(stripped)
    XCTAssertNil(stripped?.value(forHTTPHeaderField: "Authorization"))
    request.url = URL(string: "http://cdn.example.com/y")
    XCTAssertNil(AgnesRedirectGuard.redirected(request, from: source))
  }

  func testServerErrorsMapToTypedCases() {
    XCTAssertEqual(AgnesRESTError.from(status: 401, body: Data()), .unauthorized)
    XCTAssertEqual(
      AgnesRESTError.from(status: 409, body: Data(#"{"detail": {"code": "artifact_viewer_disabled"}}"#.utf8)),
      .conflict(code: "artifact_viewer_disabled"))
    XCTAssertEqual(AgnesRESTError.from(status: 404, body: Data(#"{"detail": "no such Space"}"#.utf8)), .notFound(code: "no such Space"))
    XCTAssertTrue(AgnesRESTClient.viewPurposeRefused(.server(status: 422, code: nil, message: nil)))
  }
}

private final class ProfileRecordingRunner: AgnesCLIProcessRunning, @unchecked Sendable {
  private let lock = NSLock()
  private var recorded: [[String]] = []

  var calls: [[String]] { lock.withLock { recorded } }

  func run(requestID: UUID, executable: URL, arguments: [String], environment: [String: String]) async throws
    -> AgnesCLIProcessOutput
  {
    lock.withLock { recorded.append(arguments) }
    throw AgnesCLIError.invalidJSON("not used")
  }

  func cancel(requestID: UUID) {}
  func cancelAll() {}
}
