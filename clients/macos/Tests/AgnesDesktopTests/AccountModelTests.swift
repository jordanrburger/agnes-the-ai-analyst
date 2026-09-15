import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class AccountModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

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
    XCTAssertEqual(me.firstName, "Petr")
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
}
