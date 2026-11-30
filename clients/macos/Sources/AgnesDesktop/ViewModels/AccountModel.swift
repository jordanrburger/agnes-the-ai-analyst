import AgnesCore
import Foundation

@MainActor
public final class AccountModel: ObservableObject {
  public enum State: Equatable {
    case unknown
    case signedOut
    case signedIn(AccountIdentity)
    case unavailable(AccountUnavailability)
    case rejected(String)
    case cliBroken(String, canSignIn: Bool)
  }

  public static let unavailableRetryDelays: [TimeInterval] = [5, 15, 30]

  @Published public private(set) var state: State = .unknown
  @Published public private(set) var cliVersion: AgnesCLIVersion?
  @Published public private(set) var isBusy = false
  @Published public private(set) var statusReport: CLIStatusReport?
  @Published public private(set) var signInFailure: String?
  @Published public private(set) var authStatus: AuthStatus?
  private var statusReportWorkspace: WorkspaceKey?
  private var statusReportLoading: WorkspaceKey?
  private var statusRequestSequence = 0
  private var publishedStatusSequence = 0

  /// Called exactly once per observed change of `(account_id, instance_id)`,
  /// before anything refreshes, so caches can be dropped (spec 3.9).
  public var onWorkspaceChanged: (@MainActor (WorkspaceKey?) -> Void)?

  public var onSignedIn: (@MainActor () -> Void)?

  @Published public private(set) var lastConfirmedIdentity: AccountIdentity?

  public var identity: AccountIdentity? {
    switch state {
    case .signedIn(let me): me
    case .unavailable, .cliBroken: lastConfirmedIdentity
    case .unknown, .signedOut, .rejected: nil
    }
  }

  private var isSignedIn: Bool {
    if case .signedIn = state { return true }
    return false
  }

  public var allowsContentRefresh: Bool {
    switch state {
    case .signedIn, .cliBroken, .unknown: true
    case .signedOut, .rejected, .unavailable: false
    }
  }

  public var workspaceKey: WorkspaceKey? { lastWorkspaceKey }

  public var needsInstanceAddress: Bool {
    guard case .signedOut = state, let authStatus else { return false }
    return authStatus.server == .notConfigured
  }

  public var webUrl: String? { identity?.instance.webUrl }

  public var instanceHost: String? {
    let candidates = [statusReport?.apiUrl, identity?.instance.webUrl]
    return candidates.lazy.compactMap { $0.flatMap(URL.init(string:))?.host }.first
  }

  @Published public internal(set) var profiles: [CLIProfileRow] = []
  @Published public internal(set) var activeProfile: String?
  @Published public internal(set) var serverBadges: [String: Int] = [:]
  @Published public internal(set) var rejectedProfiles: Set<String> = []
  @Published public internal(set) var signingInProfile: String?

  let cli: any AgnesCLIProviding
  private let scheduler: any RefreshScheduling
  let profileSelection: CLIProfileSelection
  let defaults: any AppDefaultsProviding
  let tokens: AgnesProfileTokenReader
  let restSession: URLSession
  var profilesUnsupported = false
  var badgeGeneration = 0
  private var lastWorkspaceKey: WorkspaceKey?
  private var lastExecutable: URL?
  private var knownHost: String?
  private var confirmedProfile: ConfirmedProfile?
  private var recheckPending = false
  private var retryAttempt = 0
  private var retryTask: Task<Void, Never>?

  init(
    cli: any AgnesCLIProviding = AgnesCLIClient(),
    scheduler: any RefreshScheduling = SystemRefreshScheduler(),
    profileSelection: CLIProfileSelection = .shared,
    defaults: any AppDefaultsProviding = UserDefaults.standard,
    tokens: AgnesProfileTokenReader = .standard(),
    restSession: URLSession = AgnesRESTClient.defaultSession
  ) {
    self.cli = cli
    self.scheduler = scheduler
    self.profileSelection = profileSelection
    self.defaults = defaults
    self.tokens = tokens
    self.restSession = restSession
  }

  public func bootstrap(executable: URL?, unavailableMessage: String? = nil) async {
    guard let executable else {
      // Losing the executable is not a workspace change (there is no new
      // account/instance to key by), so `lastWorkspaceKey` is left as-is:
      // a later refresh against a re-found binary in the SAME workspace
      // does not spuriously re-announce (spec 3.9 fires only on a real
      // `(account_id, instance_id)` change).
      apply(.cliBroken(unavailableMessage ?? Vocabulary.cliNotFound, canSignIn: false), executable: nil)
      return
    }
    await refresh(executable: executable)
  }

  public func retry(executable: URL?) async {
    cancelRetry()
    await bootstrap(executable: executable)
  }

  public func refresh(executable: URL) async {
    guard !isBusy else { return }
    isBusy = true
    defer { isBusy = false }
    await performRefresh(executable: executable)
    await drainPendingRecheck(executable: executable)
    if servers.count > 1 { Task { await self.loadServerBadges() } }
  }

  private func drainPendingRecheck(executable: URL) async {
    while recheckPending {
      recheckPending = false
      await performRefresh(executable: lastExecutable ?? executable)
    }
  }

  nonisolated public static func classify(
    whoami result: Result<AccountIdentity, Error>, host: String?
  ) -> State? {
    switch result {
    case .success(let me):
      if me.isCachedTokenFallback {
        return .unavailable(
          AccountUnavailability(
            kind: .unverified, host: hostName(me.server) ?? host,
            detail: Vocabulary.desktopAccountOfflineCachedToken))
      }
      guard me.workspaceKey != nil else {
        return .unavailable(
          AccountUnavailability(
            kind: .unverified, host: host, detail: Vocabulary.desktopAccountIdentityIncomplete))
      }
      return .signedIn(me)
    case .failure(let error):
      if error is CancellationError { return nil }
      guard let cliError = error as? AgnesCLIError else {
        return .cliBroken(error.localizedDescription, canSignIn: false)
      }
      if cliError.isAuthenticationFailure { return .signedOut }
      if cliError.isCredentialRejected { return .rejected(cliError.localizedDescription) }
      if cliError.isCommandUnavailable {
        return .cliBroken(Vocabulary.desktopUpdateCLI, canSignIn: false)
      }
      if case .typed(_, let message) = cliError {
        return .unavailable(AccountUnavailability(kind: .offline, host: host, detail: message))
      }
      return .cliBroken(cliError.localizedDescription, canSignIn: true)
    }
  }

  nonisolated static func hostName(_ url: String?) -> String? {
    guard let url, let host = URL(string: url)?.host, !host.isEmpty else { return nil }
    return host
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
    lastExecutable = executable
    // Unconditional: a repointed or now-broken executable must not leave a
    // stale version from a previous binary published.
    cliVersion = (try? await cli.version(executable: executable)).flatMap(AgnesCLIVersion.init)

    // Spec 8 / `CLIRequirements`: a too-old CLI renders the "Update the
    // Agnes CLI" state for this surface — never a raw Click usage error,
    // and never by attempting `whoami` against a binary that predates it.
    guard CLIRequirements.isSatisfied(.whoami, by: cliVersion) else {
      apply(.cliBroken(Vocabulary.desktopUpdateCLI, canSignIn: false), executable: executable)
      return
    }
    if needsProfileReconcile { await reconcileProfiles(executable: executable) }

    let result: Result<AccountIdentity, Error>
    do {
      result = .success(try await cli.whoami(executable: executable))
    } catch {
      result = .failure(error)
    }
    var host = knownHost ?? instanceHost
    guard let provisional = Self.classify(whoami: result, host: host) else { return }
    var report: CLIStatusReport?
    if Self.wantsStatusFallback(provisional) {
      report = try? await cli.status(executable: executable)
      if let key = report?.workspaceKey { announceWorkspaceIfChanged(key) }
      host = Self.hostName(report?.apiUrl) ?? host
    }
    guard let next = Self.classify(whoami: result, host: host) else { return }
    if Self.wantsStatusFallback(next), !confirmsLastWorkspace(whoami: result, report: report) {
      dropUnconfirmedWorkspace(report: report)
    }
    if next == .signedOut {
      authStatus = try? await cli.authStatus(executable: executable)
    } else {
      authStatus = nil
    }
    apply(next, executable: executable)
  }

  public func loadAuthStatus(executable: URL) async -> AuthStatus? {
    let status = try? await cli.authStatus(executable: executable)
    authStatus = status
    return status
  }

  private func confirmsLastWorkspace(
    whoami result: Result<AccountIdentity, Error>, report: CLIStatusReport?
  ) -> Bool {
    guard let last = lastConfirmedIdentity, let lastKey = last.workspaceKey,
      let local = confirmedProfile
    else { return false }
    if let key = report?.workspaceKey { return key == lastKey }
    if case .success(let me) = result, me.isCachedTokenFallback {
      return me.profile == local.profile && me.email == last.email
        && Self.hostName(me.server) == local.apiHost
    }
    guard let report, let profile = report.profile else { return false }
    return profile == local.profile && Self.hostName(report.apiUrl) == local.apiHost
  }

  private func dropUnconfirmedWorkspace(report: CLIStatusReport?) {
    lastConfirmedIdentity = nil
    confirmedProfile = nil
    if report?.workspaceKey == nil { announceWorkspaceIfChanged(nil) }
  }

  nonisolated private static func wantsStatusFallback(_ state: State) -> Bool {
    switch state {
    case .unavailable: true
    case .cliBroken(let message, _):
      message != Vocabulary.desktopUpdateCLI && message != Vocabulary.cliNotFound
    case .unknown, .signedOut, .signedIn, .rejected: false
    }
  }

  private func apply(_ next: State, executable: URL?) {
    switch next {
    case .signedOut:
      cancelRetry()
      announceWorkspaceIfChanged(nil)
      transitionToSignedOut()
    case .signedIn(let me):
      cancelRetry()
      guard let key = me.workspaceKey else { return }
      if let profile = activeProfile { rejectedProfiles.remove(profile) }
      announceWorkspaceIfChanged(key)
      knownHost = Self.hostName(me.instance.webUrl) ?? knownHost
      lastConfirmedIdentity = me
      let wasSignedIn = isSignedIn
      state = next
      if !wasSignedIn {
        onSignedIn?()
      }
      if let executable, statusReportWorkspace != key, statusReportLoading != key {
        loadStatusReport(for: key, executable: executable)
      }
    case .unavailable:
      state = next
      if let executable { scheduleRetry(executable: executable) }
    case .rejected:
      cancelRetry()
      lastConfirmedIdentity = nil
      confirmedProfile = nil
      announceWorkspaceIfChanged(nil)
      state = next
    case .cliBroken:
      cancelRetry()
      if !Self.wantsStatusFallback(next) { dropUnconfirmedWorkspace(report: nil) }
      state = next
    case .unknown:
      cancelRetry()
      state = next
    }
  }

  private func scheduleRetry(executable: URL) {
    guard retryTask == nil, retryAttempt < Self.unavailableRetryDelays.count else { return }
    let delay = Self.unavailableRetryDelays[retryAttempt]
    retryAttempt += 1
    let scheduler = self.scheduler
    retryTask = Task { [weak self] in
      await scheduler.sleep(delay)
      guard !Task.isCancelled, let self else { return }
      self.retryTask = nil
      await self.refresh(executable: executable)
    }
  }

  private func cancelRetry() {
    retryTask?.cancel()
    retryTask = nil
    retryAttempt = 0
  }

  private func requestRecheck() {
    guard let executable = lastExecutable else {
      apply(.signedOut, executable: nil)
      return
    }
    if isBusy {
      recheckPending = true
      return
    }
    Task { [weak self] in
      guard let self else { return }
      if self.isBusy {
        self.recheckPending = true
      } else {
        await self.refresh(executable: executable)
      }
    }
  }

  @discardableResult
  public func handle(_ error: Error) -> Bool {
    guard let cliError = error as? AgnesCLIError,
      cliError.isAuthenticationFailure || cliError.isCredentialRejected
    else {
      return false
    }
    requestRecheck()
    return cliError.isAuthenticationFailure
  }

  public func signOut(executable: URL) async {
    guard !isBusy else { return }
    isBusy = true
    defer { isBusy = false }
    recheckPending = false
    do {
      _ = try await cli.authLogout(executable: executable)
    } catch {
      if error is CancellationError { return }
      if (error as? AgnesCLIError)?.isAuthenticationFailure != true {
        apply(
          .cliBroken(error.localizedDescription, canSignIn: error is AgnesCLIError),
          executable: executable)
        return
      }
    }
    apply(.signedOut, executable: executable)
  }

  @discardableResult
  public func signIn(executable: URL, target: SignInTarget? = nil) async -> Bool {
    guard !isBusy else { return false }
    isBusy = true
    defer { isBusy = false }
    signInFailure = nil
    do {
      try await cli.authLogin(executable: executable, target: target)
    } catch {
      if !(error is CancellationError) { signInFailure = error.localizedDescription }
    }
    await performRefresh(executable: executable)
    await drainPendingRecheck(executable: executable)
    return true
  }

  public func signIn(executable: URL, typedAddress: String) async {
    switch InstanceOrigin.parseTyped(typedAddress) {
    case .failure:
      signInFailure = Vocabulary.desktopInstanceAddressInvalid
    case .success(let origin):
      await signIn(
        executable: executable,
        target: SignInTarget(server: origin, profile: authStatus?.profile, replace: false))
    }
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
      self.confirmProfile(from: report, for: key)
    }
  }

  private func confirmProfile(from report: CLIStatusReport, for key: WorkspaceKey) {
    guard let me = lastConfirmedIdentity, me.workspaceKey == key,
      let profile = report.profile, me.profile.isEmpty || me.profile == profile,
      let apiHost = Self.hostName(report.apiUrl)
    else { return }
    confirmedProfile = ConfirmedProfile(profile: profile, apiHost: apiHost)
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
    if lastConfirmedIdentity?.workspaceKey != key {
      lastConfirmedIdentity = nil
      confirmedProfile = nil
    }
    statusReport = nil
    statusReportWorkspace = nil
    statusReportLoading = nil
    onWorkspaceChanged?(key)
  }

  func resetForProfileChange() {
    cancelRetry()
    recheckPending = false
    knownHost = nil
    authStatus = nil
    signInFailure = nil
    lastConfirmedIdentity = nil
    confirmedProfile = nil
    publishedStatusSequence = statusRequestSequence
    statusReport = nil
    statusReportWorkspace = nil
    statusReportLoading = nil
    lastWorkspaceKey = nil
    state = .unknown
    onWorkspaceChanged?(nil)
  }

  func performSignedInRefresh(executable: URL) async {
    await performRefresh(executable: executable)
    await drainPendingRecheck(executable: executable)
  }

  func beginBusy() -> Bool {
    guard !isBusy else { return false }
    isBusy = true
    return true
  }

  func endBusy() {
    isBusy = false
  }

  func setSignInFailure(_ message: String?) {
    signInFailure = message
  }

  private func transitionToSignedOut() {
    lastConfirmedIdentity = nil
    confirmedProfile = nil
    state = .signedOut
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

public struct AccountUnavailability: Equatable, Sendable {
  public enum Kind: Equatable, Sendable {
    case offline
    case unverified
  }

  public let kind: Kind
  public let host: String?
  public let detail: String

  public init(kind: Kind, host: String?, detail: String) {
    self.kind = kind
    self.host = host
    self.detail = detail
  }

  public var title: String {
    host.map { Vocabulary.desktopAccountCantReachHost(host: $0) }
      ?? Vocabulary.desktopAccountCantReachServer
  }
}

public enum AccountAction: Equatable, Sendable {
  case signIn
  case signOut
  case retry
}

extension AccountModel.State {
  public var actions: [AccountAction] {
    switch self {
    case .signedIn: [.signOut]
    case .signedOut: [.signIn]
    case .unavailable: [.retry, .signOut]
    case .rejected: [.signIn, .retry, .signOut]
    case .cliBroken(_, let canSignIn): canSignIn ? [.signIn, .retry] : [.retry]
    case .unknown: []
    }
  }

  public var label: String {
    switch self {
    case .signedIn(let me): me.name.isEmpty ? me.email : me.name
    case .signedOut: Vocabulary.desktopSignedOutShort
    case .unavailable: Vocabulary.desktopAccountOfflineShort
    case .rejected: Vocabulary.desktopAccountRejectedTitle
    case .cliBroken: Vocabulary.desktopAccountCliUnavailable
    case .unknown: Vocabulary.desktopAccountChecking
    }
  }

  public var title: String? {
    switch self {
    case .signedIn, .signedOut, .unknown: nil
    case .unavailable(let unavailability): unavailability.title
    case .rejected: Vocabulary.desktopAccountRejectedTitle
    case .cliBroken: Vocabulary.desktopAccountCliUnavailable
    }
  }

  public var detail: String? {
    switch self {
    case .signedIn, .signedOut, .unknown: nil
    case .unavailable(let unavailability): unavailability.detail
    case .rejected(let reason): reason
    case .cliBroken(let message, _): message
    }
  }
}

struct ConfirmedProfile: Equatable, Sendable {
  let profile: String
  let apiHost: String
}
