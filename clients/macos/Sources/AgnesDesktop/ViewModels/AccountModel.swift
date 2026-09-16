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

  /// Fired the instant `state` becomes `.signedOut`, however that happened
  /// (a typed authentication failure via `handle(_:)`, or an explicit
  /// `signOut(executable:)`). Fix round 2, N2: `RefreshCoordinator` stops
  /// its visible-while-active timer here, tied to the signed-in state
  /// itself — never only to a view's own appear/disappear lifecycle, which
  /// on this app's single window never fires for the sign-out state (it is
  /// swapped in inside `ContentView`'s own body, not a separate scene).
  public var onSignedOut: (@MainActor () -> Void)?

  /// Fired the instant `state` transitions INTO `.signedIn` FROM some other
  /// state (never on a refresh that was already signed in — that would
  /// fire on every successful sweep). Fix round 3, R2-D2: the counterpart
  /// to `onSignedOut` — nothing previously restarted `RefreshCoordinator`'s
  /// timer after an in-app sign-in that never cost the window focus (no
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
  /// `signIn(executable:)` share. Final review, M8: `signIn` used to clear
  /// `isBusy` before its own trailing `refresh(executable:)` call — a
  /// window in which a second `signIn`/`refresh`/`signOut` call could
  /// interleave, exactly what `guard !isBusy` exists to close on every
  /// other method. Factored out so `signIn` can keep `isBusy` set for its
  /// own whole duration, including this part, without `refresh`'s own
  /// guard turning that follow-through into a silent no-op.
  private func performRefresh(executable: URL) async {
    // Unconditional: a repointed or now-broken executable must not leave a
    // stale version from a previous binary published (Minor 3).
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
      // Residual round, N1: `me.workspaceKey` is the one guard now — it
      // already covers `isCachedTokenFallback` (that shape carries no real
      // `accountId`/`instance` at all) AND the more general case: ANY 200
      // body that decodes (I2's tolerant `init(from:)`) but is missing
      // `account_id`/`instance` for some other reason (truncated, a future
      // partial shape) — never announce it as a workspace change (I1's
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
      // non-auth reason (spec 5.5). Final review, I1: `status`'s own ids
      // are `""` (→ `workspaceKey == nil`) precisely when the server is
      // unreachable — the one case this fallback exists for. Announcing
      // `nil` here would read as "no workspace" and wipe every cache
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

  private func announceWorkspaceIfChanged(_ key: WorkspaceKey?) {
    guard key != lastWorkspaceKey else { return }
    lastWorkspaceKey = key
    onWorkspaceChanged?(key)
  }

  /// The one place `state` is ever set to `.signedOut` — so `onSignedOut`
  /// fires for every route into that state (Fix round 2, N2), never just
  /// some of them.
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
