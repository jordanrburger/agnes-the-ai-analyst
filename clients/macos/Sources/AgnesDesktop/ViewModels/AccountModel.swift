import Foundation

/// Who the CLI is signed in as, and the one place a typed authentication
/// failure from any command turns into the signed-out state (spec 3.8).
@MainActor
public final class AccountModel: ObservableObject {
  public enum State: Equatable {
    case unknown
    case signedOut
    case signedIn(AccountIdentity)
    /// The CLI could not answer for a reason that is not authentication
    /// (no executable, invalid JSON, a crash) — never rendered as "signed
    /// out", because the user has not been signed out.
    case unavailable(String)
  }

  @Published public private(set) var state: State = .unknown
  @Published public private(set) var cliVersion: AgnesCLIVersion?
  @Published public private(set) var isBusy = false

  /// Called exactly once per observed change of `(account_id, instance_id)`,
  /// before anything refreshes, so caches can be dropped (spec 3.9).
  public var onWorkspaceChanged: (@MainActor (WorkspaceKey?) -> Void)?

  public var identity: AccountIdentity? {
    guard case .signedIn(let me) = state else { return nil }
    return me
  }

  public var workspaceKey: WorkspaceKey? { lastWorkspaceKey }

  public var webUrl: String? { identity?.instance.webUrl }

  private let cli: any AgnesCLIProviding
  private var lastWorkspaceKey: WorkspaceKey?

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  public func bootstrap(executable: URL?) async {
    guard let executable else {
      state = .unavailable(Vocabulary.cliNotFound)
      return
    }
    await refresh(executable: executable)
  }

  public func refresh(executable: URL) async {
    guard !isBusy else { return }
    isBusy = true
    defer { isBusy = false }

    if let version = try? await cli.version(executable: executable) {
      cliVersion = AgnesCLIVersion(version)
    }

    do {
      let me = try await cli.whoami(executable: executable)
      announceWorkspaceIfChanged(me.workspaceKey)
      state = .signedIn(me)
    } catch {
      if handle(error) { return }
      // `status --json` still keys the cache when `whoami` failed for a
      // non-auth reason (spec 5.5).
      if let report = try? await cli.status(executable: executable) {
        announceWorkspaceIfChanged(report.workspaceKey)
      }
      state = .unavailable(error.localizedDescription)
    }
  }

  /// Maps a typed authentication failure from ANY command to the one
  /// signed-out state. Returns `true` when it did, so a caller can stop
  /// rendering its own error.
  @discardableResult
  public func handle(_ error: Error) -> Bool {
    guard let cliError = error as? AgnesCLIError, cliError.isAuthenticationFailure else {
      return false
    }
    announceWorkspaceIfChanged(nil)
    state = .signedOut
    return true
  }

  public func signOut(executable: URL) async {
    guard !isBusy else { return }
    isBusy = true
    do {
      _ = try await cli.authLogout(executable: executable)
    } catch {
      // A logout that failed for a non-auth reason leaves the user informed
      // rather than silently "signed out" while the credential is still there.
      if !handle(error) {
        isBusy = false
        state = .unavailable(error.localizedDescription)
        return
      }
    }
    isBusy = false
    announceWorkspaceIfChanged(nil)
    state = .signedOut
  }

  public func signIn(executable: URL) async {
    guard !isBusy else { return }
    isBusy = true
    do {
      try await cli.authLogin(executable: executable)
    } catch {
      isBusy = false
      state = .unavailable(error.localizedDescription)
      return
    }
    isBusy = false
    await refresh(executable: executable)
  }

  private func announceWorkspaceIfChanged(_ key: WorkspaceKey?) {
    guard key != lastWorkspaceKey else { return }
    lastWorkspaceKey = key
    onWorkspaceChanged?(key)
  }
}
