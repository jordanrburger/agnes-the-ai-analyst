import AgnesCore
import Foundation
import Observation
import SwiftUI
import UIKit

struct AgentRoute: Hashable, Sendable {
  let slug: String
  let name: String
  var threadID: String? = nil
  var nonce: Int = 0
}

enum MainTab: Hashable {
  case needsYou
  case agents
  case artifacts
  case apps
  case more
}

enum NoticeKind: Equatable, Sendable {
  case signOutFailed(origin: String)
  case info
}

enum ReaderOriginOutcome: Sendable {
  case found(URL?)
  case unauthorized
  case failed
}

@MainActor
@Observable
final class AppModel {
  enum Phase: Equatable {
    case locked
    case signedOut(notice: String?)
    case signedIn(AuthSession)
  }

  private static let lastInstanceKey = "lastInstance"
  static let countConcurrency = 3

  private(set) var phase: Phase
  private(set) var accounts: [Account] = []
  private(set) var counts: [String: Int] = [:]
  @ObservationIgnored private var readings: [String: NeedsYouCountReading] = [:]
  private(set) var signingIn = false
  private(set) var signInError: String?
  private(set) var notice: String?
  private(set) var noticeKind: NoticeKind?
  private(set) var visibleSessionID: String?
  private(set) var restored = false
  private(set) var loginRevision = 0
  private(set) var needsYou = NeedsYouModel()
  private(set) var needsYouListShowing = false
  var sceneActive = false
  var path: [ScreenRoute] = []
  @ObservationIgnored private(set) var drafts = DraftStore()
  var tab: MainTab = .needsYou
  var typedInstance: String
  var addingServer = false

  let push: PushRegistrar
  let reconciler: NotificationReconciler

  typealias Teardown = @Sendable (AuthSession, PushBinding?) async -> TeardownResult

  @ObservationIgnored private let webSignIn = WebSignIn()
  @ObservationIgnored private let store: AccountStoring
  @ObservationIgnored private let teardown: Teardown
  @ObservationIgnored private let openExternal: @MainActor (URL) -> Void
  @ObservationIgnored private let needsYouBackend: (AgnesAPI) -> any NeedsYouBackend
  @ObservationIgnored private var needsYouRefresh: (revision: Int, model: NeedsYouModel, task: Task<Void, Never>)?
  @ObservationIgnored private var needsYouFollowUp: Bool?
  @ObservationIgnored private var needsYouRunSerial = 0
  @ObservationIgnored private(set) var teardownTask: Task<Void, Never>?
  @ObservationIgnored private(set) var cleanupTask: Task<Void, Never>?
  @ObservationIgnored private let pendingStore: PendingUnregisterStoring
  @ObservationIgnored private var unregistering: Set<String> = []
  @ObservationIgnored private var retryRun: Task<Void, Never>?
  @ObservationIgnored private var sweeps: [String: Task<Void, Never>] = [:]
  @ObservationIgnored private var cardSweeps: [String: Task<Void, Never>] = [:]
  @ObservationIgnored private let now: () -> Date
  @ObservationIgnored private var pendingTap: PushPayload?
  @ObservationIgnored private var routeSerial = 0
  @ObservationIgnored private var readerHosts: [String: Set<String>] = [:]
  @ObservationIgnored private var readerOrigins: [String: URL] = [:]
  @ObservationIgnored private var readerOriginSerial: [String: Int] = [:]
  @ObservationIgnored private let fetchReaderOrigin: (AgnesAPI) async -> ReaderOriginOutcome

  nonisolated static let teardownTimeout: TimeInterval = 10

  init(
    push: PushRegistrar? = nil, reconciler: NotificationReconciler? = nil, accounts: AccountStoring? = nil,
    teardown: Teardown? = nil, openExternal: (@MainActor (URL) -> Void)? = nil,
    needsYouBackend: ((AgnesAPI) -> any NeedsYouBackend)? = nil,
    readerOrigin: ((AgnesAPI) async -> ReaderOriginOutcome)? = nil,
    pendingUnregisters: PendingUnregisterStoring? = nil, now: (() -> Date)? = nil
  ) {
    let push = push ?? PushRegistrar.live()
    self.push = push
    self.reconciler = reconciler ?? NotificationReconciler(tray: SystemPushCenter())
    self.store = accounts ?? AccountStore()
    self.teardown = teardown ?? Self.networkTeardown
    self.openExternal = openExternal ?? { UIApplication.shared.open($0) }
    self.needsYouBackend = needsYouBackend ?? { $0 }
    self.fetchReaderOrigin = readerOrigin ?? Self.networkReaderOrigin
    self.pendingStore = pendingUnregisters ?? PendingUnregisterKeychain()
    self.now = now ?? Date.init
    typedInstance = UserDefaults.standard.string(forKey: Self.lastInstanceKey) ?? ""
    phase = .locked
    push.badgeSeed = { [weak self] origin in
      self?.readings[origin].map { BadgeSeed(count: $0.count, asOf: $0.asOf) }
    }
    start(store.load())
    push.onUnauthorized = { [weak self] origin, credential in self?.expire(origin: origin, credential: credential) }
  }

  private func start(_ loaded: AccountsLoad) {
    guard case .accounts(let stored, let selected) = loaded else {
      phase = .locked
      return
    }
    var live: [Account] = []
    var expiredBindings: [PushBinding] = []
    for account in stored {
      if Self.isExpired(account.session) {
        store.remove(origin: account.origin)
        if let binding = push.forget(origin: account.origin) { expiredBindings.append(binding) }
      } else {
        live.append(account)
      }
    }
    accounts = live
    for account in live { push.begin(account) }
    push.retainCurrentBadges()
    if !live.isEmpty, !expiredBindings.isEmpty {
      let reconciler = reconciler
      cleanupTask = Task {
        for binding in expiredBindings { await reconciler.removeAll(issuedUnder: binding) }
      }
    }
    if let chosen = live.first(where: { $0.origin == selected }) ?? live.first {
      show(chosen)
    } else {
      store.select(nil)
      phase = .signedOut(notice: nil)
      push.endAll()
    }
  }

  @discardableResult
  func resumeIfLocked() -> Bool {
    guard phase == .locked else { return true }
    start(store.load())
    return phase != .locked
  }

  var session: AuthSession? {
    if case .signedIn(let session) = phase { return session }
    return nil
  }

  var selectedAccount: Account? {
    guard let session else { return nil }
    return accounts.first { $0.session == session }
  }

  var api: AgnesAPI? {
    selectedAccount.flatMap(Self.api(for:))
  }

  static func api(for account: Account) -> AgnesAPI? {
    account.session.originURL.map { AgnesAPI(origin: $0, token: account.session.token) }
  }

  var badgeTotal: Int {
    BadgeTotal.sum(counts, accounts: accounts.map(\.origin))
  }

  var iconBadge: Int {
    let origins = accounts.map(\.origin)
    var keys: [String: BadgeKey] = [:]
    for origin in origins { keys[origin] = push.activeBadgeKey(origin: origin) }
    return BadgeTotal.icon(stored: push.badges?.activeRows(), keys: keys, counts: counts, accounts: origins)
  }

  func isCurrent(_ account: Account) -> Bool {
    accounts.contains(account)
  }

  func beginAddingServer() {
    signInError = nil
    typedInstance = ""
    addingServer = true
  }

  func signIn() async {
    guard !signingIn else { return }
    signInError = nil
    let origin: InstanceOrigin
    switch InstanceInput.origin(from: typedInstance) {
    case .success(let parsed): origin = parsed
    case .failure(.insecure):
      signInError = PhoneText.insecureInstance
      return
    case .failure:
      signInError = PhoneText.invalidInstance
      return
    }
    let attempt = SignInAttempt.start(origin: origin)
    guard let url = attempt.authorizeURL, let originURL = URL(string: origin.canonical) else {
      signInError = PhoneText.invalidInstance
      return
    }
    signingIn = true
    defer { signingIn = false }
    do {
      let callback = try await webSignIn.run(url: url, callbackScheme: SignInCallback.scheme)
      let code: String
      switch SignInCallback.code(from: callback, attempt: attempt) {
      case .success(let value): code = value
      case .failure:
        signInError = PhoneText.signInFailed
        return
      }
      let result = try await AgnesAPI(origin: originURL, token: nil)
        .exchange(code: code, verifier: attempt.pkce.verifier)
      let session = AuthSession(
        origin: origin.canonical, token: result.token, tokenID: result.tokenID,
        email: result.email, expiresAt: result.expiresAt)
      guard adopt(session) != nil else {
        signInError = PhoneText.signInFailed
        return
      }
      UserDefaults.standard.set(origin.canonical, forKey: Self.lastInstanceKey)
      Task { await push.refresh() }
      Task { await refreshReaderOrigins() }
    } catch WebSignIn.Failure.cancelled {
      return
    } catch let error as APIError {
      signInError = error.userMessage
    } catch {
      signInError = PhoneText.signInFailed
    }
  }

  @discardableResult
  func adopt(_ session: AuthSession) -> Account? {
    let account = Account.signedIn(session)
    guard store.save(account) else { return nil }
    adopt(account)
    return account
  }

  func adopt(_ account: Account) {
    let replaced = accounts.first { $0.origin == account.origin }
    let replacedBinding = push.bindings[account.origin]
    accounts.removeAll { $0.origin == account.origin }
    counts[account.origin] = nil
    readings[account.origin] = nil
    readerHosts[account.origin] = nil
    readerOrigins[account.origin] = nil
    accounts = AccountStore.ordered(accounts + [account])
    addingServer = false
    push.begin(account)
    show(account)
    if let replaced, replaced.session.tokenID != account.session.tokenID {
      let pending = PendingUnregister(session: replaced.session, binding: replacedBinding)
      let saved = pendingStore.save(pending)
      if saved { unregistering.insert(pending.key) }
      Task { [weak self, teardown] in
        if saved {
          _ = await self?.attempt(pending)
        } else {
          _ = await teardown(replaced.session, replacedBinding)
        }
        if let replacedBinding { await self?.retireCards(of: replacedBinding) }
      }
    }
  }

  func select(_ origin: String) {
    guard origin != session?.origin, let account = accounts.first(where: { $0.origin == origin }) else { return }
    show(account)
  }

  private func resetSelectedState() {
    MessageImageCache.shared.reset()
    loginRevision += 1
    notice = nil
    noticeKind = nil
    visibleSessionID = nil
    needsYouListShowing = false
    path = []
    drafts = DraftStore()
    tab = .needsYou
    needsYou = NeedsYouModel()
  }

  private func show(_ account: Account) {
    resetSelectedState()
    needsYou = NeedsYouModel(knownCount: counts[account.origin] ?? 0)
    phase = .signedIn(account.session)
    store.select(account.origin)
  }

  private func showSignedOut(notice: String?) {
    resetSelectedState()
    pendingTap = nil
    store.select(nil)
    phase = .signedOut(notice: notice)
  }

  private func removeLocally(_ account: Account) -> PushBinding? {
    MessageImageCache.shared.reset()
    let binding = push.end(origin: account.origin)
    counts[account.origin] = nil
    readings[account.origin] = nil
    readerHosts[account.origin] = nil
    readerOrigins[account.origin] = nil
    accounts.removeAll { $0.origin == account.origin }
    store.remove(origin: account.origin)
    if !accounts.isEmpty { reconciler.tray.setBadge(iconBadge) }
    return binding
  }

  func signOut() async {
    guard let account = selectedAccount else { return }
    let pending = PendingUnregister(session: account.session, binding: push.bindings[account.origin])
    guard pendingStore.save(pending) else {
      say(PhoneText.signOutFailed(account.session.displayHost), kind: .signOutFailed(origin: account.origin))
      return
    }
    unregistering.insert(pending.key)
    let binding = removeLocally(account)
    let others = !accounts.isEmpty
    if let next = accounts.first {
      show(next)
    } else {
      showSignedOut(notice: nil)
    }
    let revision = loginRevision
    teardownTask = Task { [weak self] in
      guard let self else { return }
      let result = await self.attempt(pending)
      if others, let binding { await self.retireCards(of: binding) }
      guard !result.revoked, self.loginRevision == revision else { return }
      if case .signedOut = self.phase {
        self.phase = .signedOut(notice: PhoneText.signOutNotConfirmed)
      } else {
        self.say(PhoneText.signOutNotConfirmed)
      }
    }
  }

  func expire(origin: String, credential: String) {
    guard let account = accounts.first(where: { $0.origin == origin && $0.credential == credential }) else { return }
    expire(account)
  }

  func expire(rejecting api: AgnesAPI) {
    guard let token = api.token,
      let account = accounts.first(where: { account in
        account.session.token == token
          && account.session.originURL.map { RedirectGuard.sameOrigin($0, api.origin) } == true
      })
    else { return }
    expire(account)
  }

  private func expire(_ account: Account) {
    guard isCurrent(account) else { return }
    let wasSelected = session?.origin == account.origin
    let binding = removeLocally(account)
    if let binding, !accounts.isEmpty {
      Task { [weak self] in await self?.retireCards(of: binding) }
    }
    guard wasSelected else {
      if session != nil { say(PhoneText.serverSessionExpired(account.session.displayHost)) }
      return
    }
    if let next = accounts.first {
      show(next)
      say(PhoneText.serverSessionExpired(account.session.displayHost))
    } else {
      showSignedOut(notice: PhoneText.sessionExpired)
    }
  }

  private func attempt(_ pending: PendingUnregister) async -> TeardownResult {
    unregistering.insert(pending.key)
    defer { unregistering.remove(pending.key) }
    guard sweeps[pending.key] == nil, pendingStore.loadAll().contains(where: { $0.key == pending.key }) else {
      return TeardownResult(confirmed: true)
    }
    let result = await teardown(pending.session, pending.liveBinding)
    if !result.revoked {
      _ = pendingStore.save(pending.retried(after: result, at: now()))
    }
    if result.stopsPushes {
      sweep(pending, finished: result.revoked)
    }
    return result
  }

  private func sweep(_ pending: PendingUnregister, finished: Bool) {
    sweeps[pending.key] = Task { [weak self] in
      guard let self else { return }
      if let binding = pending.binding { await self.retireCards(of: binding) }
      if finished { self.pendingStore.remove(pending) }
      self.sweeps[pending.key] = nil
    }
  }

  func retryPendingUnregisters() async {
    if let running = retryRun {
      await running.value
      return
    }
    let run = Task { await self.runPendingUnregisters() }
    retryRun = run
    await run.value
    retryRun = nil
  }

  private func runPendingUnregisters() async {
    for listed in pendingStore.loadAll() {
      guard let pending = pendingStore.loadAll().first(where: { $0.key == listed.key }), pending.due(at: now()),
        !unregistering.contains(pending.key), sweeps[pending.key] == nil
      else { continue }
      if Self.isExpired(pending.session, now: now()) || pending.abandoned(at: now()) {
        sweep(pending, finished: true)
      } else {
        _ = await attempt(pending)
      }
    }
    for pending in pendingStore.loadAll() where sweeps[pending.key] == nil && cardSweeps[pending.key] == nil {
      guard let binding = pending.binding else { continue }
      cardSweeps[pending.key] = Task { [weak self] in
        await self?.retireCards(of: binding)
        self?.cardSweeps[pending.key] = nil
      }
    }
  }

  func waitForSweeps() async {
    for sweep in Array(sweeps.values) + Array(cardSweeps.values) { await sweep.value }
  }

  func retireCards(of old: PushBinding) async {
    await push.waitForRegistration(origin: old.origin)
    if let current = push.bindings[old.origin], current.id == old.id, current.generation <= old.generation {
      await reconciler.removeAll(predating: old)
    } else {
      await reconciler.removeAll(issuedUnder: old)
    }
  }

  private static let networkTeardown: Teardown = { session, binding in
    guard let origin = session.originURL else { return TeardownResult(confirmed: false) }
    let api = AgnesAPI(origin: origin, token: session.token, timeout: teardownTimeout)
    return await PushTeardown.run(
      deviceID: binding?.id,
      deleteDevice: { try await api.deletePushDevice(id: $0) },
      revoke: { try await api.revokeToken(id: session.tokenID) })
  }

  func noteReaderURL(_ readerURL: String?, from api: AgnesAPI) {
    guard let host = ArtifactReading.readerHost(readerURL), let token = api.token,
      let account = accounts.first(where: { $0.session.token == token })
    else { return }
    readerHosts[account.origin, default: []].insert(host)
  }

  func linkTarget(for url: URL) -> (link: ArtifactLink, account: Account)? {
    guard
      let origin = LinkAccounts.origin(
        for: url, accounts: accounts.map(\.origin), readerOrigins: readerOrigins, readerHosts: readerHosts),
      let account = accounts.first(where: { $0.origin == origin }),
      let link = ArtifactLink.classify(url, origin: account.session.originURL)
    else { return nil }
    return (link, account)
  }

  func refreshReaderOrigins() async {
    await withTaskGroup(of: Void.self) { group in
      for account in accounts {
        group.addTask { await self.refreshReaderOrigin(of: account) }
      }
    }
  }

  func refreshReaderOrigin(of account: Account) async {
    guard let api = Self.api(for: account) else { return }
    readerOriginSerial[account.origin, default: 0] += 1
    let serial = readerOriginSerial[account.origin]
    let outcome = await fetchReaderOrigin(api)
    guard isCurrent(account) else { return }
    if case .unauthorized = outcome {
      expire(account)
      return
    }
    guard readerOriginSerial[account.origin] == serial, case .found(let origin) = outcome else { return }
    readerOrigins[account.origin] = origin
  }

  nonisolated private static let networkReaderOrigin: (AgnesAPI) async -> ReaderOriginOutcome = { api in
    do {
      return .found(try await api.artifactsReaderOrigin())
    } catch APIError.unauthorized {
      return .unauthorized
    } catch {
      return .failed
    }
  }

  func readerOrigin(of origin: String) -> URL? {
    readerOrigins[origin]
  }

  func showArtifact(_ route: ArtifactRoute, in account: Account) {
    guard isCurrent(account) else { return }
    if session?.origin != account.origin { show(account) }
    path = [.artifact(route)]
    tab = .agents
  }

  func open(_ route: AgentRoute) {
    guard session != nil else { return }
    path = [.agent(route)]
    tab = .agents
  }

  func restore() async {
    resumeIfLocked()
    await push.refresh()
    restored = true
    if let tap = pendingTap {
      pendingTap = nil
      await handleTap(tap)
    }
    await reconcileDelivered()
    await refreshOtherCounts()
    await refreshReaderOrigins()
    await retryPendingUnregisters()
  }

  func didBecomeActive() async {
    guard restored else { return }
    if phase == .locked {
      guard resumeIfLocked() else { return }
      if let tap = pendingTap {
        pendingTap = nil
        await handleTap(tap)
      }
    }
    push.retainCurrentBadges()
    await push.refresh()
    await reconcileDelivered()
    await refreshNeedsYou()
    await refreshOtherCounts()
    await refreshReaderOrigins()
    await retryPendingUnregisters()
  }

  func loadMoreNeedsYou() async {
    guard let account = selectedAccount, let api else { return }
    await needsYou.loadMore(
      api: needsYouBackend(api), onUnauthorized: { [weak self] in self?.expire(account) })
  }

  func refreshNeedsYou() async {
    await startNeedsYouRefresh(reload: true)
  }

  func refreshNeedsYou(for account: Account) async {
    guard selectedAccount == account else {
      await refreshCounts(of: [account])
      return
    }
    await startNeedsYouRefresh(reload: true)
  }

  func needsYouListShownAgain(afterSheet: Bool) async {
    guard needsYouOnScreen, needsYou.phase == .loaded else { return }
    await startNeedsYouRefresh(reload: afterSheet)
  }

  private func startNeedsYouRefresh(reload: Bool) async {
    let revision = loginRevision
    let model = needsYou
    if let running = needsYouRefresh, running.revision == revision, running.model === model {
      needsYouFollowUp = (needsYouFollowUp ?? false) || reload
      await running.task.value
      return
    }
    needsYouRunSerial += 1
    let serial = needsYouRunSerial
    needsYouFollowUp = nil
    let task = Task {
      var next = reload
      while true {
        await self.runNeedsYouRefresh(revision: revision, model: model, reload: next)
        guard serial == self.needsYouRunSerial, revision == self.loginRevision, model === self.needsYou,
          let followUp = self.needsYouFollowUp
        else { break }
        self.needsYouFollowUp = nil
        next = followUp
      }
      if serial == self.needsYouRunSerial { self.needsYouRefresh = nil }
    }
    needsYouRefresh = (revision, model, task)
    await task.value
  }

  private func runNeedsYouRefresh(revision: Int, model: NeedsYouModel, reload: Bool) async {
    guard let account = selectedAccount, let api, revision == loginRevision, model === needsYou else { return }
    let backend = needsYouBackend(api)
    let expire: () -> Void = { [weak self] in self?.expire(account) }
    let count =
      reload
      ? await model.reload(api: backend, onUnauthorized: expire)
      : await model.refreshCount(api: backend, onUnauthorized: expire)
    guard let count, revision == loginRevision, model === needsYou else { return }
    setCount(count, for: account)
    guard reload, count.count > 0, needsYouOnScreen else { return }
    let seen = await model.markSeen(api: backend, onUnauthorized: expire)
    guard seen, revision == loginRevision, model === needsYou else { return }
    let after = await model.refreshCount(api: backend, onUnauthorized: expire)
    guard let after, revision == loginRevision, model === needsYou else { return }
    setCount(after, for: account)
  }

  private func setCount(_ reading: NeedsYouCountReading, for account: Account) {
    guard isCurrent(account) else { return }
    counts[account.origin] = max(0, reading.count)
    readings[account.origin] = reading
    let bound = push.activeBadgeKey(origin: account.origin).flatMap { key in
      push.badges?.apply(key, count: reading.count, asOf: reading.asOf)
    }
    if bound == nil || bound == .unknown {
      push.applyAccountBadge(origin: account.origin, reading: BadgeSeed(count: reading.count, asOf: reading.asOf))
    }
    reconciler.tray.setBadge(iconBadge)
  }

  func refreshOtherCounts() async {
    let selected = session?.origin
    await refreshCounts(of: accounts.filter { $0.origin != selected })
  }

  private enum CountOutcome: Sendable {
    case count(NeedsYouCountReading)
    case unauthorized
    case unknown
  }

  private func refreshCounts(of targets: [Account]) async {
    var pending = targets.compactMap { account in
      Self.api(for: account).map { (account, needsYouBackend($0)) }
    }[...]
    guard !pending.isEmpty else { return }
    await withTaskGroup(of: (Account, CountOutcome).self) { group in
      func launch() {
        guard let (account, backend) = pending.popFirst() else { return }
        group.addTask {
          do {
            guard let count = try await backend.needsYouNewCountReading() else { return (account, .unknown) }
            return (account, .count(count))
          } catch APIError.unauthorized {
            return (account, .unauthorized)
          } catch {
            return (account, .unknown)
          }
        }
      }
      for _ in 0..<Self.countConcurrency { launch() }
      while let (account, outcome) = await group.next() {
        switch outcome {
        case .count(let count) where account.origin != session?.origin:
          setCount(count, for: account)
        case .unauthorized:
          expire(account)
        default:
          break
        }
        launch()
      }
    }
  }

  var needsYouOnScreen: Bool {
    session != nil && sceneActive && tab == .needsYou && needsYouListShowing && !push.explainerVisible
  }

  func setNeedsYouListShowing(_ showing: Bool, revision: Int? = nil) {
    guard revision == nil || revision == loginRevision else { return }
    needsYouListShowing = showing
  }

  private func account(for target: PushRegistrar.Target) -> Account? {
    accounts.first { $0.origin == target.origin && $0.credential == target.credential }
  }

  func retract(_ payload: RetractPayload) async {
    if phase == .locked {
      await reconciler.retractDirectly(payload)
      return
    }
    guard let target = push.target(for: payload), let account = account(for: target) else { return }
    await reconciler.retract(payload, binding: target.binding, settled: settledCheck(account))
  }

  private func reconcileDelivered() async {
    for account in accounts {
      guard let binding = push.bindings[account.origin], isCurrent(account) else { continue }
      await reconciler.reconcile(binding: binding, settled: settledCheck(account))
    }
  }

  private func settledCheck(_ account: Account) -> NotificationReconciler.SettledCheck {
    guard let api = Self.api(for: account) else { return { _ in false } }
    return { [weak self] sessionID in
      do {
        return try await api.turnState(sessionID: sessionID) == "idle"
      } catch APIError.server(404, _, _) {
        return true
      } catch APIError.unauthorized {
        self?.expire(account)
        return false
      } catch {
        return false
      }
    }
  }

  func drafts(for api: AgnesAPI) -> DraftStore? {
    guard let current = self.api, current.credentialIdentity == api.credentialIdentity else { return nil }
    return drafts
  }

  func visibilityReporter() -> (String, Bool) -> Void {
    let revision = loginRevision
    return { [weak self] sessionID, visible in
      guard let self, self.loginRevision == revision else { return }
      self.setSessionVisible(sessionID, visible)
    }
  }

  func setSessionVisible(_ sessionID: String, _ visible: Bool) {
    if visible {
      visibleSessionID = sessionID
    } else if visibleSessionID == sessionID {
      visibleSessionID = nil
    }
  }

  func presentAlert(_ payload: PushPayload) -> Bool {
    guard let target = push.target(for: payload), let account = account(for: target) else { return false }
    if account.origin == session?.origin {
      Task { await refreshNeedsYou(for: account) }
      return payload.sessionID != visibleSessionID
    }
    Task { await refreshCounts(of: [account]) }
    return true
  }

  func handleTap(_ payload: PushPayload) async {
    guard restored, resumeIfLocked() else {
      pendingTap = payload
      return
    }
    guard let target = push.target(for: payload), let account = account(for: target) else { return }
    if account.origin != session?.origin { show(account) }
    await openConversation(sessionID: payload.sessionID)
  }

  func openConversation(sessionID: String, webURL: URL? = nil) async {
    guard let api else { return }
    let revision = loginRevision
    do {
      let rows: [AgentConversationRow]
      do {
        rows = try await api.agentConversations()
      } catch let apiError as APIError where PushRouting.lookupUnavailable(apiError) {
        rows = []
      }
      guard revision == loginRevision else { return }
      routeSerial += 1
      if let route = PushRouting.route(for: sessionID, in: rows, nonce: routeSerial) {
        notice = nil
        noticeKind = nil
        open(route)
        return
      }
      _ = try await api.turnState(sessionID: sessionID)
      guard revision == loginRevision else { return }
      if let url = webURL ?? PushRouting.webChatURL(sessionID: sessionID, origin: api.origin) {
        notice = nil
        noticeKind = nil
        openExternal(url)
      } else {
        say(PhoneText.notificationUnavailable)
      }
    } catch APIError.server(let status, _, _) where status == 403 || status == 404 {
      guard revision == loginRevision else { return }
      say(PhoneText.notificationUnavailable)
    } catch APIError.unauthorized {
      expire(rejecting: api)
    } catch let apiError as APIError {
      guard revision == loginRevision else { return }
      say(apiError.userMessage)
    } catch {
      return
    }
  }

  func dismissNotice() {
    notice = nil
    noticeKind = nil
  }

  private func say(_ text: String, kind: NoticeKind = .info) {
    notice = text
    noticeKind = kind
    Task {
      try? await Task.sleep(nanoseconds: 6_000_000_000)
      if notice == text {
        notice = nil
        noticeKind = nil
      }
    }
  }

  static func isExpired(_ session: AuthSession, now: Date = Date()) -> Bool {
    guard let raw = session.expiresAt else { return false }
    let normalized = raw.replacingOccurrences(of: " ", with: "T")
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    let plain = ISO8601DateFormatter()
    guard let date = formatter.date(from: normalized) ?? plain.date(from: normalized) else { return false }
    return date <= now
  }
}
