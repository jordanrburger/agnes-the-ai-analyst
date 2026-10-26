import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

@MainActor
final class AccountModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")
  private let confirmedStatus =
    #"{"api_url": "https://agnes.example.com", "profile": "default", "account_id": "u_1", "instance_id": "i_1"}"#
  private let offlineStatus =
    #"{"api_url": "https://agnes.example.com", "profile": "default", "account_id": "", "instance_id": ""}"#

  private func signInConfirmed(_ model: AccountModel, _ cli: ChatTestCLI) async throws {
    cli.statusResult = .success(try AgnesCLIOutputParser.parseStatus(confirmedStatus))
    await model.refresh(executable: executable)
    await waitUntil({ model.statusReport != nil }, "the status read confirms the workspace")
  }

  private func identity(accountId: String = "u_1", instanceId: String = "i_1") throws
    -> AccountIdentity
  {
    var text = try CLIFixture.text("handauthored_whoami")
    text = text.replacingOccurrences(of: "\"u_1\"", with: "\"\(accountId)\"")
    text = text.replacingOccurrences(of: "\"i_1\"", with: "\"\(instanceId)\"")
    return try AgnesCLIOutputParser.parseWhoami(text)
  }

  func testSignedInAfterWhoami() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    cli.versionResult = "agnes, version 0.102.0"
    let model = AccountModel(cli: cli)

    await model.refresh(executable: executable)

    guard case .signedIn(let me) = model.state else {
      return XCTFail("expected signedIn, got \(model.state)")
    }
    XCTAssertEqual(me.firstName, "Ada")
    XCTAssertEqual(model.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"))
    XCTAssertEqual(model.cliVersion, AgnesCLIVersion(0, 102, 0))
  }

  /// Spec 3.8: "When the CLI reports an expired or missing credential (typed
  /// error from any command), every screen shows the same "Sign in to Agnes"
  /// state instead of empty lists."
  func testTypedAuthErrorFromAnyCommandBecomesTheSignedOutState() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    let model = AccountModel(cli: cli)

    await model.refresh(executable: executable)
    XCTAssertEqual(model.state, .signedOut)

    // The same mapping from an unrelated command's failure.
    let other = AccountModel(cli: ChatTestCLI())
    XCTAssertTrue(
      other.handle(AgnesCLIError.typed(code: "credential_expired", message: "Expired.")))
    XCTAssertEqual(other.state, .signedOut)
    XCTAssertFalse(other.handle(AgnesCLIError.invalidJSON("nope")))
  }

  /// Spec 3.9: "a change of either drops the cache before any refresh".
  func testWorkspaceChangeIsAnnouncedOnceForAChangedAccountOrInstance() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)
    var announced: [WorkspaceKey?] = []
    model.onWorkspaceChanged = { announced.append($0) }

    await model.refresh(executable: executable)
    await model.refresh(executable: executable)
    XCTAssertEqual(announced, [WorkspaceKey(accountId: "u_1", instanceId: "i_1")])

    cli.whoamiResult = .success(try identity(instanceId: "i_2"))
    await model.refresh(executable: executable)
    XCTAssertEqual(
      announced,
      [
        WorkspaceKey(accountId: "u_1", instanceId: "i_1"),
        WorkspaceKey(accountId: "u_1", instanceId: "i_2"),
      ])
  }

  /// `cli/commands/status.py` deliberately returns `account_id: ""` /
  /// `instance_id: ""` when it cannot reach the server — an empty id must
  /// never become a real workspace key, and must never be announced as "the
  /// workspace changed to nothing" (which would wipe every cache for a
  /// workspace that has not actually changed). The last KNOWN key survives;
  /// only `state` carries the offline signal.
  func testOfflineStatusWithEmptyIdsNeverFormsAPhantomWorkspaceKeyAndKeepsTheLastKnownOne()
    async throws
  {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)
    var announced: [WorkspaceKey?] = []
    model.onWorkspaceChanged = { announced.append($0) }

    try await signInConfirmed(model, cli)
    XCTAssertEqual(model.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"))
    XCTAssertEqual(announced, [WorkspaceKey(accountId: "u_1", instanceId: "i_1")])

    // The server goes unreachable: whoami fails non-auth, and status falls
    // back to its offline shape (empty ids).
    cli.whoamiResult = .failure(AgnesCLIError.typed(code: "request_failed", message: "offline"))
    cli.statusResult = .success(try AgnesCLIOutputParser.parseStatus(offlineStatus))

    await model.refresh(executable: executable)

    guard case .unavailable = model.state else {
      return XCTFail("expected .unavailable while offline, got \(model.state)")
    }
    XCTAssertEqual(
      model.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"),
      "the last known key must survive an offline status with empty ids")
    XCTAssertEqual(
      announced, [WorkspaceKey(accountId: "u_1", instanceId: "i_1")],
      "an empty-id status must never announce a workspace change")
  }

  /// `whoami`'s offline cached-token shape must render as the unavailable
  /// state, not a blank-named "signed in" identity, and must never touch
  /// the last known workspace key (the shape carries no real
  /// `account_id`/`instance`, so announcing it would wipe every cache — the
  /// same failure mode already fixed for `status`).
  func testOfflineCachedTokenWhoamiRendersUnavailableAndKeepsTheLastKnownWorkspaceKey()
    async throws
  {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)
    var announced: [WorkspaceKey?] = []
    model.onWorkspaceChanged = { announced.append($0) }
    try await signInConfirmed(model, cli)
    XCTAssertEqual(model.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"))

    cli.whoamiResult = .success(
      try AgnesCLIOutputParser.parseWhoami(
        CLIFixture.text("handauthored_whoami_cached_token")))
    await model.refresh(executable: executable)

    guard case .unavailable(let unavailability) = model.state else {
      return XCTFail("expected .unavailable, got \(model.state)")
    }
    XCTAssertEqual(unavailability.detail, Vocabulary.desktopAccountOfflineCachedToken)
    XCTAssertEqual(
      model.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"),
      "the cached-token fallback must never overwrite the last known workspace key")
    XCTAssertEqual(
      announced, [WorkspaceKey(accountId: "u_1", instanceId: "i_1")],
      "the cached-token fallback must never announce a workspace change")
  }

  /// `AccountIdentity.workspaceKey` is the one guard — it must also catch a
  /// 200 body that decodes (the tolerant `init(from:)`) but is missing
  /// `account_id`/`instance` for some reason OTHER than the labelled
  /// `cached_token` fallback (a truncated or malformed body, say), not only
  /// the cached-token shape `testOfflineCachedTokenWhoami…` covers. Before
  /// this guard such a body announced `WorkspaceKey("", "")` — the
  /// phantom-key cache wipe — and rendered a blank-named "signed in"
  /// identity.
  func testDegenerateNonCachedTokenWhoamiAlsoKeepsTheLastKnownWorkspaceKey() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)
    var announced: [WorkspaceKey?] = []
    model.onWorkspaceChanged = { announced.append($0) }
    try await signInConfirmed(model, cli)
    XCTAssertEqual(model.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"))

    // A 200 body with no account_id/instance and no source: "cached_token"
    // label either — degenerate, not the documented offline fallback.
    cli.whoamiResult = .success(
      try AgnesCLIOutputParser.parseWhoami(#"{"name": "Ada Lovelace", "email": "user@example.com"}"#))
    await model.refresh(executable: executable)

    guard case .unavailable(let unavailability) = model.state else {
      return XCTFail("expected .unavailable, got \(model.state)")
    }
    XCTAssertEqual(unavailability.detail, Vocabulary.desktopAccountIdentityIncomplete)
    XCTAssertEqual(
      model.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"),
      "a degenerate body must never overwrite the last known workspace key")
    XCTAssertEqual(
      announced, [WorkspaceKey(accountId: "u_1", instanceId: "i_1")],
      "a degenerate body must never announce a workspace change")
  }

  func testConnectionCheckDuringAnOutageReportsBothCommandsAsFailed() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(
      try AgnesCLIOutputParser.parseWhoami(
        CLIFixture.text("handauthored_whoami_cached_token")))
    cli.statusResult = .success(
      try AgnesCLIOutputParser.parseStatus(
        #"{"api_url": "https://agnes.example.com", "account_id": "", "instance_id": ""}"#))
    let model = AccountModel(cli: cli)

    let check = await model.checkConnection(executable: executable)

    guard case .failure = check.status, case .failure = check.whoami else {
      return XCTFail("an unreachable server must not read as a passing connection check")
    }
    XCTAssertNil(model.statusReport)
  }

  func testConnectionCheckFailsForAnIdentityWithoutAWorkspaceKey() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity(accountId: ""))
    cli.statusResult = .success(
      try AgnesCLIOutputParser.parseStatus(
        #"{"api_url": "https://agnes.example.com", "account_id": "u_1", "instance_id": "i_1"}"#))
    let model = AccountModel(cli: cli)

    let check = await model.checkConnection(executable: executable)

    guard case .failure = check.whoami else {
      return XCTFail("an identity with no account or instance id must not pass the check")
    }
  }

  func testConnectionCheckReportsACLIProfileSwitchedOutsideTheAppAndSwitches() async throws {
    let cli = ChatTestCLI()
    cli.versionResult = "agnes, version 0.102.0"
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertEqual(model.workspaceKey, WorkspaceKey(accountId: "u_1", instanceId: "i_1"))

    cli.whoamiResult = .success(try identity(accountId: "u_2"))
    cli.statusResult = .success(
      try AgnesCLIOutputParser.parseStatus(
        #"{"api_url": "https://agnes.example.com", "account_id": "u_2", "instance_id": "i_1"}"#))
    let check = await model.checkConnection(executable: executable)

    guard case .failure(let statusFailure) = check.status,
      case .failure(let whoamiFailure) = check.whoami
    else {
      return XCTFail("a different workspace must not read as two passing checks")
    }
    XCTAssertTrue(statusFailure.isWorkspaceChange)
    XCTAssertTrue(whoamiFailure.isWorkspaceChange)
    XCTAssertEqual(model.workspaceKey, WorkspaceKey(accountId: "u_2", instanceId: "i_1"))
  }

  func testATransientStatusFailureIsRetriedOnTheNextRefresh() async throws {
    let cli = ChatTestCLI()
    cli.versionResult = "agnes, version 0.102.0"
    cli.whoamiResult = .success(try identity())
    cli.statusResult = .failure(AgnesCLIError.commandFailed(exitCode: 1, standardError: "blip"))
    let model = AccountModel(cli: cli)
    await model.refresh(executable: executable)
    await waitUntil({ cli.statusCallCount == 1 }, "the first status read must run")
    for _ in 0..<20 { await Task.yield() }
    XCTAssertNil(model.statusReport)

    cli.statusResult = .success(
      try AgnesCLIOutputParser.parseStatus(
        #"{"api_url": "https://agnes.example.com", "account_id": "u_1", "instance_id": "i_1"}"#))
    await model.refresh(executable: executable)

    await waitUntil({ model.statusReport != nil }, "a failed status read must be retried")
    XCTAssertEqual(model.instanceHost, "agnes.example.com")
  }

  func testALateBackgroundStatusNeverOverwritesAFresherConnectionCheck() async throws {
    let cli = ChatTestCLI()
    cli.versionResult = "agnes, version 0.102.0"
    cli.whoamiResult = .success(try identity())
    cli.blockNext("status")
    let model = AccountModel(cli: cli)
    await model.refresh(executable: executable)
    await cli.waitUntilBlocked("status")

    cli.statusResult = .success(
      try AgnesCLIOutputParser.parseStatus(
        #"{"api_url": "https://fresh.example.com", "account_id": "u_1", "instance_id": "i_1"}"#))
    _ = await model.checkConnection(executable: executable)
    XCTAssertEqual(model.statusReport?.apiUrl, "https://fresh.example.com")

    cli.statusResult = .success(
      try AgnesCLIOutputParser.parseStatus(
        #"{"api_url": "https://stale.example.com", "account_id": "u_1", "instance_id": "i_1"}"#))
    cli.resume("status")
    await waitUntil({ cli.statusCallCount == 2 }, "both status reads ran")
    for _ in 0..<20 { await Task.yield() }

    XCTAssertEqual(model.statusReport?.apiUrl, "https://fresh.example.com")
  }

  func testSignOutRunsLogoutAndLandsInTheSignedOutState() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)
    await model.refresh(executable: executable)

    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    await model.signOut(executable: executable)

    XCTAssertEqual(cli.authLogoutCallCount, 1)
    XCTAssertEqual(model.state, .signedOut)
    XCTAssertNil(model.identity)
    XCTAssertNil(model.workspaceKey)
  }

  func testSignInRunsLoginThenRefreshes() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    let model = AccountModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertEqual(model.state, .signedOut)

    cli.whoamiResult = .success(try identity())
    await model.signIn(executable: executable)

    XCTAssertEqual(cli.authLoginCallCount, 1)
    guard case .signedIn = model.state else {
      return XCTFail("expected signedIn, got \(model.state)")
    }
  }

  /// The sign-out confirmation copy is the spec's, verbatim, through the
  /// vocabulary catalog — not a sentence a view writes itself.
  func testSignOutConfirmationCopyIsTheSpecCopy() {
    XCTAssertEqual(
      Vocabulary.accountSignOutConfirmation,
      "This signs the Agnes CLI out on this Mac, including your terminal. "
        + "Your token is removed from this machine, not revoked on the server.")
  }

  /// A CLI older than `CLIRequirements.step1Release` never even attempts
  /// `whoami` — it renders "Update the Agnes CLI", never a raw Click usage
  /// error.
  func testTooOldCLIRendersUpdateCLIState() async throws {
    let cli = ChatTestCLI()
    cli.versionResult = "agnes, version 0.101.0"
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertEqual(model.state, .cliBroken(Vocabulary.desktopUpdateCLI, canSignIn: false))
    XCTAssertEqual(model.cliVersion, AgnesCLIVersion(0, 101, 0))
  }

  /// Even if the version gate is somehow satisfied, a
  /// `command_unavailable` typed error from `whoami` itself still
  /// renders the same "Update the Agnes CLI" copy — never the raw Click
  /// usage text carried in the error's message, and never the signed-out
  /// state.
  func testCommandUnavailableFromWhoamiRendersUpdateCLIState() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .failure(
      AgnesCLIError.typed(
        code: "command_unavailable",
        message: "Usage: agnes [OPTIONS] COMMAND [ARGS]...\nError: No such command 'whoami'."))
    let model = AccountModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertEqual(model.state, .cliBroken(Vocabulary.desktopUpdateCLI, canSignIn: false))
  }

  ///
  func testBootstrapWithNilExecutableIsUnavailable() async {
    let model = AccountModel(cli: ChatTestCLI())

    await model.bootstrap(executable: nil)

    XCTAssertEqual(model.state, .cliBroken(Vocabulary.cliNotFound, canSignIn: false))
  }

  func testSignOutFailingForNonAuthReasonIsCLIBroken() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)
    await model.refresh(executable: executable)

    cli.authLogoutError = AgnesCLIError.commandFailed(exitCode: 1, standardError: "boom")
    await model.signOut(executable: executable)

    guard case .cliBroken = model.state else {
      return XCTFail("expected cliBroken, got \(model.state)")
    }
    XCTAssertNotNil(model.workspaceKey)
  }

  func testWhoamiOutcomesClassifyPerTheAccountStateTable() throws {
    let signedIn = try identity()
    let cachedToken = try AgnesCLIOutputParser.parseWhoami(
      CLIFixture.text("handauthored_whoami_cached_token"))
    let degenerate = try AgnesCLIOutputParser.parseWhoami(#"{"email": "user@example.com"}"#)
    let host = "agnes.example.com"
    let offline = { (detail: String) in
      AccountModel.State.unavailable(AccountUnavailability(kind: .offline, host: host, detail: detail))
    }
    let untyped = AgnesCLIError.commandFailed(exitCode: 1, standardError: "")
    let cases: [(String, Result<AccountIdentity, Error>, AccountModel.State?)] = [
      ("signed in", .success(signedIn), .signedIn(signedIn)),
      ("not_signed_in", .failure(AgnesCLIError.typed(code: "not_signed_in", message: "No.")), .signedOut),
      (
        "credential_expired",
        .failure(AgnesCLIError.typed(code: "credential_expired", message: "Expired.")), .signedOut
      ),
      (
        "credential_rejected",
        .failure(AgnesCLIError.typed(code: "credential_rejected", message: "Account deactivated.")),
        .rejected("Account deactivated.")
      ),
      (
        "5xx", .failure(AgnesCLIError.typed(code: "request_failed", message: "503 Service Unavailable")),
        offline("503 Service Unavailable")
      ),
      (
        "cached token", .success(cachedToken),
        .unavailable(
          AccountUnavailability(
            kind: .unverified, host: AccountModel.hostName(cachedToken.server) ?? host,
            detail: Vocabulary.desktopAccountOfflineCachedToken))
      ),
      (
        "degenerate body", .success(degenerate),
        .unavailable(
          AccountUnavailability(
            kind: .unverified, host: host, detail: Vocabulary.desktopAccountIdentityIncomplete))
      ),
      (
        "invalid JSON", .failure(AgnesCLIError.invalidJSON("x")),
        .cliBroken(AgnesCLIError.invalidJSON("x").localizedDescription, canSignIn: true)
      ),
      (
        "malformed stored token", .failure(untyped),
        .cliBroken(untyped.localizedDescription, canSignIn: true)
      ),
      (
        "missing executable", .failure(CocoaError(.fileNoSuchFile)),
        .cliBroken(CocoaError(.fileNoSuchFile).localizedDescription, canSignIn: false)
      ),
      (
        "command unavailable",
        .failure(AgnesCLIError.typed(code: "command_unavailable", message: "Usage: agnes")),
        .cliBroken(Vocabulary.desktopUpdateCLI, canSignIn: false)
      ),
      ("cancellation", .failure(CancellationError()), nil),
    ]
    for (name, input, expected) in cases {
      XCTAssertEqual(AccountModel.classify(whoami: input, host: host), expected, name)
    }

    XCTAssertTrue(AccountModel.State.signedOut.actions.contains(.signIn))
    XCTAssertFalse(AccountModel.State.signedOut.actions.contains(.signOut))
    XCTAssertTrue(offline("503").actions.contains(.retry))
    XCTAssertTrue(AccountModel.State.rejected("No.").actions.contains(.signIn))
    XCTAssertTrue(AccountModel.State.cliBroken("x", canSignIn: true).actions.contains(.signIn))
  }

  func testATransient503OrTimeoutNeverSignsOutAndRetriesWithBackoffUntilItRecovers() async throws {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    let scheduler = TestRefreshScheduler()
    let model = AccountModel(cli: cli, scheduler: scheduler)
    try await signInConfirmed(model, cli)
    let key = model.workspaceKey
    XCTAssertNotNil(key)

    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "request_failed", message: "503 Service Unavailable"))
    await model.refresh(executable: executable)

    guard case .unavailable(let outage) = model.state else {
      return XCTFail("a 503 must read as unavailable, got \(model.state)")
    }
    XCTAssertEqual(outage.kind, .offline)
    XCTAssertEqual(model.workspaceKey, key)
    XCTAssertFalse(model.state.actions.contains(.signIn))
    XCTAssertTrue(model.state.actions.contains(.retry))
    await scheduler.waitUntilSleeping()
    XCTAssertEqual(scheduler.lastRequestedSeconds, AccountModel.unavailableRetryDelays[0])

    cli.whoamiResult = .success(
      try AgnesCLIOutputParser.parseWhoami(CLIFixture.text("handauthored_whoami_cached_token")))
    scheduler.tick()
    await waitUntil({ cli.whoamiCallCount == 3 }, "the first backoff retry must probe")
    await scheduler.waitUntilSleeping()
    guard case .unavailable(let timeout) = model.state else {
      return XCTFail("a timeout must read as unavailable, got \(model.state)")
    }
    XCTAssertEqual(timeout.kind, .unverified)
    XCTAssertEqual(scheduler.lastRequestedSeconds, AccountModel.unavailableRetryDelays[1])

    cli.whoamiResult = .success(try identity())
    scheduler.tick()
    await waitUntil({ model.identity != nil }, "the next backoff retry must recover")
    XCTAssertEqual(model.workspaceKey, key)
  }

  func testAnAuthenticationErrorFromAnotherCommandRechecksIdentityInsteadOfSigningOut()
    async throws
  {
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(try identity())
    let model = AccountModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertEqual(cli.whoamiCallCount, 1)

    XCTAssertTrue(
      model.handle(AgnesCLIError.typed(code: "credential_expired", message: "Expired.")))
    await waitUntil({ cli.whoamiCallCount == 2 }, "a late auth error must re-check identity")
    for _ in 0..<20 { await Task.yield() }
    guard case .signedIn = model.state else {
      return XCTFail("a stale auth error must not sign out a valid login, got \(model.state)")
    }

    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    model.handle(AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    await waitUntil({ model.state == .signedOut }, "a confirmed sign-out must land")
  }

  func testATransientFailureKeepsTheLastConfirmedCapabilitiesOnlyForTheSameWorkspace()
    async throws
  {
    let text = try CLIFixture.text("handauthored_whoami").replacingOccurrences(
      of: #""can_news": false"#,
      with: #""can_news": false, "can_agent_conversations": true, "can_chat_channels": true, "can_notifications": true"#)
    let me = try AgnesCLIOutputParser.parseWhoami(text)
    let cli = ChatTestCLI()
    cli.whoamiResult = .success(me)
    let model = AccountModel(cli: cli, scheduler: TestRefreshScheduler())
    try await signInConfirmed(model, cli)
    let sections = RailLayout.sections(for: model.identity)
    let destinations = AppModel.Destination.allCases.filter { $0.isVisible(for: model.identity) }
    XCTAssertEqual(sections, [.agents, .channels, .chats])
    XCTAssertTrue(destinations.contains(.inbox))

    cli.whoamiResult = .failure(
      AgnesCLIError.typed(code: "request_failed", message: "503 Service Unavailable"))
    cli.statusResult = .success(try AgnesCLIOutputParser.parseStatus(offlineStatus))
    await model.refresh(executable: executable)
    guard case .unavailable = model.state else {
      return XCTFail("expected unavailable, got \(model.state)")
    }
    XCTAssertEqual(model.identity, me)
    XCTAssertEqual(RailLayout.sections(for: model.identity), sections)
    XCTAssertEqual(
      AppModel.Destination.allCases.filter { $0.isVisible(for: model.identity) }, destinations)

    cli.whoamiResult = .success(
      try AgnesCLIOutputParser.parseWhoami(
        CLIFixture.text("handauthored_whoami_cached_token").replacingOccurrences(
          of: #""source""#, with: #""profile": "other", "source""#)))
    cli.statusResult = .failure(AgnesCLIError.commandFailed(exitCode: 1, standardError: ""))
    await model.refresh(executable: executable)
    XCTAssertNil(model.identity, "an unconfirmed workspace drops the kept identity")
    XCTAssertNil(model.workspaceKey, "an unconfirmed workspace purges its data")
  }
}
