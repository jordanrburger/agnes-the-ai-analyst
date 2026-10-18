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
  @Published public private(set) var statusReport: CLIStatusReport?
  private var statusReportWorkspace: WorkspaceKey?
  private var statusReportLoading: WorkspaceKey?
  private var statusRequestSequence = 0
  private var publishedStatusSequence = 0

  /// Called exactly once per observed change of `(account_id, instance_id)`,
  /// before anything refreshes, so caches can be dropped (spec 3.9).
  public var onWorkspaceChanged: (@MainActor (WorkspaceKey?) -> Void)?

  /// Fired the instant `state` becomes `.signedOut`, however that happened
  /// (a typed authentication failure via `handle(_:)`, or an explicit
  /// `signOut(executable:)`). `RefreshCoordinator` stops its
  /// visible-while-active timer here, tied to the signed-in state itself —
  /// never only to a view's own appear/disappear lifecycle, which on this
  /// app's single window never fires for the sign-out state (it is swapped
  /// in inside `ContentView`'s own body, not a separate scene).
  public var onSignedOut: (@MainActor () -> Void)?

  /// Fired the instant `state` transitions INTO `.signedIn` FROM some other
  /// state (never on a refresh that was already signed in — that would fire
  /// on every successful sweep). The counterpart to `onSignedOut` — nothing
  /// previously restarted `RefreshCoordinator`'s timer after an in-app
  /// sign-in that never cost the window focus (no
  /// `didBecomeActiveNotification` ever fires), so the 60 s cadence could
  /// stay off for the rest of the session after a token expired and the
  /// user signed back in from `SignedOutView`.
  public var onSignedIn: (@MainActor () -> Void)?

  public var identity: AccountIdentity? {
    guard case .signedIn(let me) = state else { return nil }
    return me
  }

  private var isSignedIn: Bool {
    if case .signedIn = state { return true }
    return false
  }

  public var workspaceKey: WorkspaceKey? { lastWorkspaceKey }

  public var webUrl: String? { identity?.instance.webUrl }

  public var instanceHost: String? {
    let candidates = [statusReport?.apiUrl, identity?.instance.webUrl]
    return candidates.lazy.compactMap { $0.flatMap(URL.init(string:))?.host }.first
  }

  private let cli: any AgnesCLIProviding
  private var lastWorkspaceKey: WorkspaceKey?

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  public func bootstrap(executable: URL?) async {
    guard let executable else {
      // Losing the executable is not a workspace change (there is no new
      // account/instance to key by), so `lastWorkspaceKey` is left as-is:
      // a later refresh against a re-found binary in the SAME workspace
      // does not spuriously re-announce (spec 3.9 fires only on a real
      // `(account_id, instance_id)` change).
      state = .unavailable(Vocabulary.cliNotFound)
      return
    }
    await refresh(executable: executable)
  }

  public func refresh(executable: URL) async {
    guard !isBusy else { return }
    isBusy = true
    defer { isBusy = false }
    await performRefresh(executable: executable)
  }

  /// The actual `whoami`/`status` work `refresh(executable:)` and
  /// `signIn(executable:)` share. `signIn` used to clear `isBusy` before
  /// its own trailing `refresh(executable:)` call — a window in which a
  /// second `signIn`/`refresh`/`signOut` call could interleave, exactly
  /// what `guard !isBusy` exists to close on every other method. Factored
  /// out so `signIn` can keep `isBusy` set for its own whole duration,
  /// including this part, without `refresh`'s own guard turning that
  /// follow-through into a silent no-op.
  private func performRefresh(executable: URL) async {
    // Unconditional: a repointed or now-broken executable must not leave a
    // stale version from a previous binary published.
    cliVersion = (try? await cli.version(executable: executable)).flatMap(AgnesCLIVersion.init)

    // Spec 8 / `CLIRequirements`: a too-old CLI renders the "Update the
    // Agnes CLI" state for this surface — never a raw Click usage error,
    // and never by attempting `whoami` against a binary that predates it.
    guard CLIRequirements.isSatisfied(.whoami, by: cliVersion) else {
      state = .unavailable(Vocabulary.desktopUpdateCLI)
      return
    }

    do {
      let me = try await cli.whoami(executable: executable)
      // `me.workspaceKey` is the one guard now — it already covers
      // `isCachedTokenFallback` (that shape carries no real
      // `accountId`/`instance` at all) AND the more general case: ANY 200
      // body that decodes (the tolerant `init(from:)`) but is missing
      // `account_id`/`instance` for some other reason (truncated, a future
      // partial shape) — never announce it as a workspace change (the
      // phantom-key failure mode) and never render it as a normal
      // signed-in identity (blank name, blank brand). The last known key
      // and `state` alone carry the story.
      guard let key = me.workspaceKey else {
        state = .unavailable(
          me.isCachedTokenFallback
            ? Vocabulary.desktopAccountOfflineCachedToken
            : Vocabulary.desktopAccountIdentityIncomplete)
        return
      }
      announceWorkspaceIfChanged(key)
      let wasSignedIn = isSignedIn
      state = .signedIn(me)
      if !wasSignedIn {
        onSignedIn?()
      }
      if statusReportWorkspace != key, statusReportLoading != key {
        loadStatusReport(for: key, executable: executable)
      }
    } catch {
      if handle(error) { return }
      if (error as? AgnesCLIError)?.isCommandUnavailable == true {
        // A version gate should already have caught this; a CLI that
        // still rejects the subcommand for its own reasons gets the same
        // "Update the Agnes CLI" copy, never the raw Click usage text.
        state = .unavailable(Vocabulary.desktopUpdateCLI)
        return
      }
      // `status --json` still keys the cache when `whoami` failed for a
      // non-auth reason (spec 5.5). `status`'s own ids are `""` (→
      // `workspaceKey == nil`) precisely when the server is unreachable —
      // the one case this fallback exists for. Announcing `nil` here would
      // read as "no workspace" and wipe every cache
      // (`RefreshCoordinator.invalidateCaches()`) for a workspace that has
      // not actually changed; the caller only lost its answer. Only a
      // KNOWN key is worth announcing — `lastWorkspaceKey` (and every
      // cache keyed on it) is left exactly as it was otherwise, and
      // `state` alone carries the offline signal.
      if let report = try? await cli.status(executable: executable), let key = report.workspaceKey {
        announceWorkspaceIfChanged(key)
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
    transitionToSignedOut()
    return true
  }

  public func signOut(executable: URL) async {
    guard !isBusy else { return }
    isBusy = true
    defer { isBusy = false }
    do {
      _ = try await cli.authLogout(executable: executable)
    } catch {
      // A logout that failed for a non-auth reason leaves the user informed
      // rather than silently "signed out" while the credential is still there.
      if !handle(error) {
        state = .unavailable(error.localizedDescription)
        return
      }
    }
    announceWorkspaceIfChanged(nil)
    transitionToSignedOut()
  }

  public func signIn(executable: URL) async {
    guard !isBusy else { return }
    isBusy = true
    defer { isBusy = false }
    do {
      try await cli.authLogin(executable: executable)
    } catch {
      state = .unavailable(error.localizedDescription)
      return
    }
    await performRefresh(executable: executable)
  }

  private func loadStatusReport(for key: WorkspaceKey, executable: URL) {
    statusReportLoading = key
    let request = nextStatusRequest()
    let cli = self.cli
    Task { [weak self] in
      let report = try? await cli.status(executable: executable)
      guard let self else { return }
      if self.statusReportLoading == key { self.statusReportLoading = nil }
      guard self.lastWorkspaceKey == key, let report, report.workspaceKey == key else { return }
      guard self.publishStatusReport(report, request: request) else { return }
      self.statusReportWorkspace = key
    }
  }

  private func nextStatusRequest() -> Int {
    statusRequestSequence += 1
    return statusRequestSequence
  }

  @discardableResult
  private func publishStatusReport(_ report: CLIStatusReport, request: Int) -> Bool {
    guard request > publishedStatusSequence else { return false }
    publishedStatusSequence = request
    statusReport = report
    return true
  }

  public func checkConnection(executable: URL) async -> ConnectionCheck {
    let clock = ContinuousClock()
    let workspace = lastWorkspaceKey
    var status: Result<Void, ConnectionCheckFailure> = .success(())
    var whoami: Result<Void, ConnectionCheckFailure> = .success(())
    let statusStart = clock.now
    let statusRequest = nextStatusRequest()
    do {
      let report = try await cli.status(executable: executable)
      if report.workspaceKey == nil {
        status = .failure(ConnectionCheckFailure(message: Vocabulary.desktopExpertServerUnreachable))
      } else if workspace != nil, report.workspaceKey != workspace {
        status = .failure(ConnectionCheckFailure(message: Vocabulary.desktopExpertWorkspaceChanged, isWorkspaceChange: true))
      } else if lastWorkspaceKey == workspace, report.workspaceKey == workspace {
        publishStatusReport(report, request: statusRequest)
      }
    } catch {
      status = .failure(ConnectionCheckFailure(message: error.localizedDescription))
    }
    let statusDuration = clock.now - statusStart
    let whoamiStart = clock.now
    do {
      let identity = try await cli.whoami(executable: executable)
      if identity.workspaceKey == nil || identity.isCachedTokenFallback {
        whoami = .failure(ConnectionCheckFailure(message: Vocabulary.desktopExpertServerUnreachable))
      } else if workspace != nil, identity.workspaceKey != workspace {
        whoami = .failure(ConnectionCheckFailure(message: Vocabulary.desktopExpertWorkspaceChanged, isWorkspaceChange: true))
      }
    } catch {
      whoami = .failure(ConnectionCheckFailure(message: error.localizedDescription))
    }
    let whoamiDuration = clock.now - whoamiStart
    if Self.isWorkspaceChange(status) || Self.isWorkspaceChange(whoami) {
      await refresh(executable: executable)
    }
    return ConnectionCheck(
      status: status, statusDuration: statusDuration, whoami: whoami,
      whoamiDuration: whoamiDuration)
  }

  private static func isWorkspaceChange(_ result: Result<Void, ConnectionCheckFailure>) -> Bool {
    guard case .failure(let failure) = result else { return false }
    return failure.isWorkspaceChange
  }

  private func announceWorkspaceIfChanged(_ key: WorkspaceKey?) {
    guard key != lastWorkspaceKey else { return }
    lastWorkspaceKey = key
    statusReport = nil
    statusReportWorkspace = nil
    statusReportLoading = nil
    onWorkspaceChanged?(key)
  }

  /// The one place `state` is ever set to `.signedOut` — so `onSignedOut`
  /// fires for every route into that state, never just some of them.
  private func transitionToSignedOut() {
    state = .signedOut
    onSignedOut?()
  }

  /// Test seam: fires `onWorkspaceChanged` exactly as a real `whoami`/`status`
  /// answer changing `(account_id, instance_id)` would, without needing a
  /// full CLI round trip.
  func onWorkspaceChangedForTesting(_ key: WorkspaceKey?) {
    announceWorkspaceIfChanged(key)
  }
}

public struct ConnectionCheck: Sendable {
  public let status: Result<Void, ConnectionCheckFailure>
  public let statusDuration: Duration
  public let whoami: Result<Void, ConnectionCheckFailure>
  public let whoamiDuration: Duration
}

public struct ConnectionCheckFailure: Error, Sendable {
  public let message: String
  public var isWorkspaceChange = false
}
