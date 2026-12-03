import AgnesCore
import Foundation
import Observation
import SwiftUI
import UIKit
import UserNotifications

struct AgentRoute: Hashable, Sendable {
  let slug: String
  let name: String
  var threadID: String? = nil
  var nonce: Int = 0
  var requestID: String? = nil
}

@MainActor
struct TapRoute {
  let valid: () -> Bool
  let opened: () -> Void
}

protocol ConversationLookup: Sendable {
  func agentConversations() async throws -> [AgentConversationRow]
  func turnState(sessionID: String) async throws -> String?
}

extension AgnesAPI: ConversationLookup {}

enum MainTab: Hashable {
  case home
  case team
  case artifacts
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
  private(set) var signingIn = false {
    didSet { if oldValue, !signingIn { links.wake() } }
  }
  private(set) var signInError: String?
  private(set) var notice: String?
  private(set) var noticeKind: NoticeKind?
  private(set) var needsYouRequests = 0
  private(set) var visibleSessionID: String?
  private(set) var restored = false
  private(set) var loginRevision = 0
  private(set) var needsYou = NeedsYouModel()
  private(set) var needsYouListShowing = false
  var sceneActive = false {
    didSet {
      servers.active = sceneActive
      if sceneActive {
        outbox.wake()
        links.wake()
      }
    }
  }
  var path: [ScreenRoute] = []
  @ObservationIgnored private(set) var drafts = DraftStore()
  var tab: MainTab = .home {
    didSet { if oldValue == .home, tab != .home { needsYou.clearSeenMarks() } }
  }
  var needsYouOpen = false {
    didSet { if oldValue, !needsYouOpen { needsYou.clearSeenMarks() } }
  }
  @ObservationIgnored private var openingMessages: [String: String] = [:]
  private(set) var shownCounts: [String: Int] = [:]
  var typedInstance: String
  var addingServer = false {
    didSet { if oldValue, !addingServer { links.signInClosed() } }
  }

  let push: PushRegistrar
  let commentDrafts: CommentDraftStore
  let openings = OpenedHere()
  let servers: ServerWatch
  let outbox: CommentOutbox
  let offline: OfflineLibrary
  let reconciler: NotificationReconciler
  let links: UniversalLinks
  let homeCache: HomeCache

  typealias Teardown = @Sendable (AuthSession, PushBinding?) async -> TeardownResult

  @ObservationIgnored private let webSignIn: @MainActor (URL, String) async throws -> URL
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
  @ObservationIgnored private(set) var pendingTap: PendingTap?
  @ObservationIgnored private var tapSerial = 0
  @ObservationIgnored private var reportedDeliveries: Set<String> = []
  @ObservationIgnored private var decidable: Set<String> = []
  @ObservationIgnored private let deviceCheck: any DeviceOwnerChecking
  @ObservationIgnored private let pushInbox: (AgnesAPI) -> any PushInboxBackend
  @ObservationIgnored private let seenStore: NeedsYouSeenStore
  @ObservationIgnored private var countStarted = 0
  @ObservationIgnored private var countApplied: [String: Int] = [:]
  @ObservationIgnored private let dismissSheets: @MainActor () -> Void
  @ObservationIgnored private let conversationLookup: (AgnesAPI) -> any ConversationLookup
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
    pendingUnregisters: PendingUnregisterStoring? = nil, now: (() -> Date)? = nil,
    deviceCheck: (any DeviceOwnerChecking)? = nil, pushInbox: ((AgnesAPI) -> any PushInboxBackend)? = nil,
    dismissSheets: (@MainActor () -> Void)? = nil, conversationLookup: ((AgnesAPI) -> any ConversationLookup)? = nil,
    commentDrafts: CommentDraftStore? = nil, offline: OfflineLibrary? = nil, defaults: UserDefaults = .standard,
    servers: ServerWatch? = nil, links: UniversalLinks? = nil, homeCache: HomeCache? = nil,
    webSignIn: (@MainActor (URL, String) async throws -> URL)? = nil
  ) {
    if let webSignIn {
      self.webSignIn = webSignIn
    } else {
      let session = WebSignIn()
      self.webSignIn = { try await session.run(url: $0, callbackScheme: $1) }
    }
    self.links = links ?? UniversalLinks()
    self.homeCache = homeCache ?? HomeCache()
    self.servers = servers ?? ServerWatch()
    let push = push ?? PushRegistrar.live()
    self.push = push
    let commentDrafts = commentDrafts ?? CommentDraftStore()
    self.commentDrafts = commentDrafts
    outbox = CommentOutbox(drafts: commentDrafts, backend: Self.api(for:))
    self.offline = offline ?? OfflineLibrary()
    self.reconciler = reconciler ?? NotificationReconciler(tray: SystemPushCenter())
    self.store = accounts ?? AccountStore()
    self.teardown = teardown ?? Self.networkTeardown
    self.openExternal = openExternal ?? { HandOffs.shared.open($0) }
    self.needsYouBackend = needsYouBackend ?? { $0 }
    self.fetchReaderOrigin = readerOrigin ?? Self.networkReaderOrigin
    self.pendingStore = pendingUnregisters ?? PendingUnregisterKeychain()
    self.now = now ?? Date.init
    seenStore = NeedsYouSeenStore(defaults: defaults)
    self.deviceCheck = deviceCheck ?? SystemDeviceOwnerCheck()
    self.pushInbox = pushInbox ?? { $0 }
    self.dismissSheets = dismissSheets ?? Self.dismissPresented
    self.conversationLookup = conversationLookup ?? { $0 }
    typedInstance = UserDefaults.standard.string(forKey: Self.lastInstanceKey) ?? ""
    phase = .locked
    self.links.app = self
    push.badgeSeed = { [weak self] origin in
      self?.readings[origin].map { BadgeSeed(count: $0.count, asOf: $0.asOf) }
    }
    self.offline.onUnauthorized = { [weak self] account in self?.expire(account) }
    self.offline.onReconnect = { [weak self] in
      guard let self else { return }
      Task { await self.offline.verifyDue() }
      self.outbox.reconnected()
    }
    self.offline.onEligible = { [weak self] in
      guard let self else { return }
      Task { await self.offline.verifyDue() }
    }
    setUpOutbox()
    start(store.load())
    push.onUnauthorized = { [weak self] origin, credential in self?.expire(origin: origin, credential: credential) }
  }

  private func setUpOutbox() {
    outbox.accounts = { [weak self] in self?.accounts ?? [] }
    outbox.mayRun = { [weak self] in
      guard let self else { return false }
      return self.sceneActive && self.phase != .locked && self.offline.network.reachable
    }
    outbox.onUnauthorized = { [weak self] account in self?.expire(account) }
    outbox.onPosted = { [weak self] account, artifactID in
      self?.offline.refreshComments(artifactID, origin: account.origin)
    }
    outbox.onFinished = { [weak self] posted, refused in
      let text = [
        posted > 0 ? CommentText.sentByItself(posted) : nil, refused > 0 ? CommentText.refusedByItself(refused) : nil,
      ].compactMap { $0 }.joined(separator: " ")
      self?.say(text)
      UIAccessibility.post(notification: .announcement, argument: text)
    }
  }

  private static func dismissPresented() {
    for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
      guard let root = scene.keyWindow?.rootViewController, root.presentedViewController != nil else { continue }
      root.dismiss(animated: false)
    }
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
    if store.answered {
      offline.sweep(keeping: live)
      self.homeCache.sweep(keeping: live)
    }
    for account in live {
      push.begin(account)
      beginOffline(account)
    }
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
      links.wake()
    }
    outbox.wake()
  }

  private func beginOffline(_ account: Account) {
    offline.onLoaded = { [weak self] account in
      guard let self, self.isCurrent(account) else { return }
      let hosts = self.offline.readerHosts(origin: account.origin)
      if !hosts.isEmpty { self.readerHosts[account.origin, default: []].formUnion(hosts) }
      self.links.wake()
    }
    offline.begin(account)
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
    guard let account = selectedAccount, var api = Self.api(for: account) else { return nil }
    api.onSignal = { [weak self] signal, started in
      Task { @MainActor in self?.heard(signal, from: account, started: started) }
    }
    return api
  }

  func heard(_ signal: ServerSignal, from account: Account, started: ContinuousClock.Instant) {
    guard isCurrent(account) else { return }
    servers.heard(signal, origin: account.origin, started: started)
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
    var adopted = false
    defer {
      if !adopted { links.signInFailed() }
      signingIn = false
    }
    do {
      let callback = try await webSignIn(url, SignInCallback.scheme)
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
      adopted = true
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
    if replaced?.session.tokenID != account.session.tokenID, let replacedBinding { leave(replacedBinding) }
    servers.end(account.origin)
    accounts.removeAll { $0.origin == account.origin }
    counts[account.origin] = nil
    readings[account.origin] = nil
    readerHosts[account.origin] = nil
    readerOrigins[account.origin] = nil
    accounts = AccountStore.ordered(accounts + [account])
    homeCache.sweep(keeping: accounts)
    links.signedIn()
    addingServer = false
    commentDrafts.purge(origin: account.origin, keeping: account.session)
    offline.end(origin: account.origin, keeping: account.session)
    beginOffline(account)
    push.begin(account)
    countApplied[account.origin] = nil
    refreshShownCounts()
    show(account)
    outbox.wake()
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
    openings.clear()
    openingMessages = [:]
    tab = .home
    needsYouOpen = false
    needsYou = NeedsYouModel()
  }

  private func show(_ account: Account) {
    resetSelectedState()
    needsYou = NeedsYouModel(knownCount: counts[account.origin] ?? 0)
    phase = .signedIn(account.session)
    store.select(account.origin)
    links.wake()
  }

  private func showSignedOut(notice: String?) {
    resetSelectedState()
    pendingTap = nil
    tapSerial += 1
    store.select(nil)
    phase = .signedOut(notice: notice)
    links.wake()
  }

  private func removeLocally(_ account: Account) -> PushBinding? {
    offline.end(origin: account.origin)
    servers.end(account.origin)
    MessageImageCache.shared.reset()
    let binding = push.end(origin: account.origin)
    counts[account.origin] = nil
    readings[account.origin] = nil
    readerHosts[account.origin] = nil
    readerOrigins[account.origin] = nil
    accounts.removeAll { $0.origin == account.origin }
    homeCache.sweep(keeping: accounts)
    store.remove(origin: account.origin)
    if !accounts.isEmpty { reconciler.tray.setBadge(iconBadge) }
    countApplied[account.origin] = nil
    refreshShownCounts()
    if let binding { leave(binding) }
    return binding
  }

  private func leave(_ binding: PushBinding) {
    if pendingTap?.payload.registrationID == binding.id { pendingTap = nil }
    Task { [reconciler] in await reconciler.dropReminders(where: { $0.issued(under: binding) }) }
  }

  func signOut() async {
    guard let account = selectedAccount else { return }
    let pending = PendingUnregister(session: account.session, binding: push.bindings[account.origin])
    guard pendingStore.save(pending) else {
      say(PhoneText.signOutFailed(account.session.displayHost), kind: .signOutFailed(origin: account.origin))
      return
    }
    links.signedOut()
    unregistering.insert(pending.key)
    commentDrafts.purge(origin: account.origin)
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
    if let account = account(of: api) { expire(account) }
  }

  func rejection(of api: AgnesAPI) -> @MainActor () -> Void {
    { [weak self] in self?.expire(rejecting: api) }
  }

  func commentDrafts(for api: AgnesAPI) -> CommentDraftScope? {
    account(of: api).map { commentDrafts.scope(for: $0.session) }
  }

  func offlineOrigin(for api: AgnesAPI) -> String? {
    account(of: api)?.origin
  }

  private func account(of api: AgnesAPI) -> Account? {
    guard let token = api.token else { return nil }
    return accounts.first { account in
      account.session.token == token
        && account.session.originURL.map { RedirectGuard.sameOrigin($0, api.origin) } == true
    }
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

  func linkMatch(for url: URL) -> LinkMatch {
    LinkAccounts.match(
      for: url, accounts: accounts.map(\.origin), readerOrigins: readerOrigins, readerHosts: readerHosts)
  }

  func linkTarget(for url: URL) -> (link: ArtifactLink, account: Account)? {
    guard case .match(let origin) = linkMatch(for: url),
      let account = accounts.first(where: { $0.origin == origin }),
      let link = ArtifactLink.classify(url, origin: account.session.originURL)
    else { return nil }
    return (link, account)
  }

  @discardableResult
  func refreshReaderOrigins(timeout: TimeInterval? = nil) async -> Bool {
    await withTaskGroup(of: Bool.self) { group in
      for account in accounts {
        group.addTask { await self.refreshReaderOrigin(of: account, timeout: timeout) }
      }
      return await group.reduce(true) { $0 && $1 }
    }
  }

  func discoverReaderOrigins(within limit: TimeInterval) async -> Bool {
    let refresh = Task { await refreshReaderOrigins(timeout: limit) }
    let deadline = Task {
      try await Task.sleep(for: .seconds(limit))
      refresh.cancel()
    }
    let answered = await withTaskCancellationHandler {
      await refresh.value
    } onCancel: {
      refresh.cancel()
    }
    deadline.cancel()
    return answered
  }

  @discardableResult
  func refreshReaderOrigin(of account: Account, timeout: TimeInterval? = nil) async -> Bool {
    guard let origin = account.session.originURL else { return true }
    let api = AgnesAPI(origin: origin, token: account.session.token, timeout: timeout ?? AgnesAPI.defaultTimeout)
    readerOriginSerial[account.origin, default: 0] += 1
    let serial = readerOriginSerial[account.origin]
    let outcome = await fetchReaderOrigin(api)
    guard isCurrent(account) else { return true }
    switch outcome {
    case .failed: return false
    case .unauthorized:
      expire(account)
    case .found(let origin):
      guard readerOriginSerial[account.origin] == serial else { return true }
      readerOrigins[account.origin] = origin
      links.wake()
    }
    return true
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
    tab = .team
  }

  func showLinkedArtifact(_ route: ArtifactRoute, in account: Account) {
    guard session?.origin == account.origin else { return showArtifact(route, in: account) }
    path.append(.artifact(route))
    tab = .team
  }

  var switchLosesText: Bool {
    drafts.hasUnsent || path.contains { $0.agentSlug != nil }
  }

  func signInForLink(to origin: String?) {
    if session != nil { beginAddingServer() }
    if let origin { typedInstance = ServerDisplay.host(origin) }
  }

  func forgetPendingTap() {
    tapSerial += 1
    pendingTap = nil
  }

  func open(_ route: AgentRoute) {
    guard session != nil else { return }
    path = [.agent(route)]
    tab = .team
  }

  func open(_ route: AgentRoute, firstMessage: String) {
    guard session != nil, let sessionID = route.threadID else { return }
    openingMessages[sessionID] = firstMessage
    open(route)
  }

  func takeFirstMessage(for sessionID: String) -> String? {
    openingMessages.removeValue(forKey: sessionID)
  }

  func restore() async {
    resumeIfLocked()
    offline.startMonitoring()
    Task { await offline.verifyDue() }
    await push.refresh()
    restored = true
    refreshShownCounts()
    await resumePendingTap()
    await reconcileDelivered()
    await refreshOtherCounts()
    await refreshReaderOrigins()
    await retryPendingUnregisters()
  }

  func didBecomeActive() async {
    guard restored else { return }
    if phase == .locked {
      guard resumeIfLocked() else { return }
    }
    offline.reassess()
    Task { await offline.verifyDue() }
    await resumePendingTap()
    push.retainCurrentBadges()
    refreshShownCounts()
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
    let started = nextCountStart()
    let count =
      reload
      ? await model.reload(api: backend, onUnauthorized: expire)
      : await model.refreshCount(api: backend, onUnauthorized: expire)
    guard let count else { return }
    let current = setCount(count, for: account, started: started)
    guard current, revision == loginRevision, model === needsYou else { return }
    if reload { model.mark(count, lastSeen: seenStore.load(account.session)) }
    guard reload, needsYouOnScreen else { return }
    let listed = count.asOf.map { Date(timeIntervalSince1970: TimeInterval($0) / 1000) } ?? now()
    guard count.hasUnseen else {
      seenStore.save(listed, for: account.session)
      return
    }
    let seen = await model.markSeen(api: backend, onUnauthorized: expire)
    guard seen, isCurrent(account) else { return }
    seenStore.save(listed, for: account.session)
    model.marksWereSeen()
    let startedAfter = nextCountStart()
    let after = await model.refreshCount(api: backend, onUnauthorized: expire)
    guard let after else { return }
    setCount(after, for: account, started: startedAfter)
  }

  private func nextCountStart() -> Int {
    countStarted += 1
    return countStarted
  }

  private func refreshShownCounts() {
    let stored = push.badges?.activeRows()
    var next: [String: Int] = [:]
    for account in accounts {
      var keys: [String: BadgeKey] = [:]
      keys[account.origin] = push.activeBadgeKey(origin: account.origin)
      next[account.origin] = BadgeTotal.icon(stored: stored, keys: keys, counts: counts, accounts: [account.origin])
    }
    shownCounts = next
  }

  var otherServersWithNew: [(account: Account, count: Int)] {
    let selected = session?.origin
    return accounts.compactMap { account in
      guard account.origin != selected, let count = shownCounts[account.origin], count > 0 else { return nil }
      return (account, count)
    }
  }

  private func supersedes(_ reading: NeedsYouCountReading, origin: String, started: Int) -> Bool {
    if let mine = reading.asOf, let known = readings[origin]?.asOf { return mine >= known }
    return started >= (countApplied[origin] ?? 0)
  }

  @discardableResult
  private func setCount(_ reading: NeedsYouCountReading, for account: Account, started: Int) -> Bool {
    guard isCurrent(account), supersedes(reading, origin: account.origin, started: started) else { return false }
    defer { refreshShownCounts() }
    countApplied[account.origin] = started
    counts[account.origin] = max(0, reading.count)
    readings[account.origin] = reading
    if selectedAccount == account { needsYou.accept(reading) }
    let bound = push.activeBadgeKey(origin: account.origin).flatMap { key in
      push.badges?.apply(key, count: reading.count, asOf: reading.asOf)
    }
    if bound == nil || bound == .unknown {
      push.applyAccountBadge(origin: account.origin, reading: BadgeSeed(count: reading.count, asOf: reading.asOf))
    }
    reconciler.tray.setBadge(iconBadge)
    return true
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
      Self.api(for: account).map { (account, nextCountStart(), needsYouBackend($0)) }
    }[...]
    guard !pending.isEmpty else { return }
    await withTaskGroup(of: (Account, Int, CountOutcome).self) { group in
      func launch() {
        guard let (account, started, backend) = pending.popFirst() else { return }
        group.addTask {
          do {
            guard let count = try await backend.needsYouNewCountReading() else { return (account, started, .unknown) }
            return (account, started, .count(count))
          } catch APIError.unauthorized {
            return (account, started, .unauthorized)
          } catch {
            return (account, started, .unknown)
          }
        }
      }
      for _ in 0..<Self.countConcurrency { launch() }
      while let (account, started, outcome) = await group.next() {
        switch outcome {
        case .count(let count) where account.origin != session?.origin:
          setCount(count, for: account, started: started)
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
    session != nil && sceneActive && tab == .home && needsYouListShowing && !push.explainerVisible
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
    if phase != .locked {
      let time = now()
      await reconciler.dropReminders { [push] card in
        if let deadline = card.deadline, deadline <= time { return true }
        guard let id = card.registrationID, let generation = card.generation else { return true }
        return push.target(registrationID: id, generation: generation) == nil
      }
    }
    for account in accounts {
      guard let binding = push.bindings[account.origin], isCurrent(account) else { continue }
      await reconciler.reconcile(
        binding: binding, settled: settledCheck(account), notificationSettled: notificationSettledCheck(account))
    }
  }

  private func notificationSettledCheck(_ account: Account) -> NotificationReconciler.SettledCheck {
    guard let api = Self.api(for: account) else { return { _ in false } }
    let backend = pushInbox(api)
    return { [weak self] id in
      do {
        let item = try await backend.notification(id: id)
        return item.resolved || item.read
      } catch APIError.server(404, let code, _) {
        return code == Self.notificationGone
      } catch APIError.unauthorized {
        self?.expire(account)
        return false
      } catch {
        return false
      }
    }
  }

  nonisolated static let notificationGone = "notification_not_found"

  func remind(_ payload: PushPayload, content: UNNotificationContent, deliveredAt: Date) async {
    await reconciler.remind(payload, content: content, deliveredAt: deliveredAt) { [weak self] in
      self?.mayRemind(payload) ?? false
    }
  }

  private func mayRemind(_ payload: PushPayload) -> Bool {
    guard phase == .locked else { return push.target(for: payload).flatMap(account(for:)) != nil }
    let key = BadgeKey(registrationID: payload.registrationID, generation: payload.generation)
    return push.badges?.row(key)?.tombstoned != true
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
    noteDecidable(payload, target: target)
    if account.origin == session?.origin {
      Task { await refreshNeedsYou(for: account) }
      return payload.sessionID == nil || payload.sessionID != visibleSessionID
    }
    Task { await refreshCounts(of: [account]) }
    return true
  }

  func handleTap(_ payload: PushPayload, action: PushAction = .open) async {
    links.drop()
    let credential = phase == .locked ? nil : push.target(for: payload)?.credential
    await handleTap(PendingTap(payload: payload, action: action, credential: credential))
  }

  private func resumePendingTap() async {
    guard let tap = pendingTap else { return }
    pendingTap = nil
    await handleTap(tap)
  }

  private func handleTap(_ tap: PendingTap) async {
    tapSerial += 1
    let serial = tapSerial
    let payload = tap.payload
    guard restored, resumeIfLocked(), sceneActive || !payload.needsYou else {
      pendingTap = tap
      return
    }
    pendingTap = nil
    guard let target = push.target(for: payload), let account = account(for: target),
      tap.credential == nil || tap.credential == target.credential
    else { return }
    noteDecidable(payload, target: target)
    addingServer = false
    dismissSheets()
    if account.origin != session?.origin { show(account) }
    if let sessionID = payload.sessionID {
      await openConversation(
        sessionID: sessionID, requestID: payload.requestID,
        tap: TapRoute(
          valid: { [weak self] in
            guard let self else { return false }
            return serial == self.tapSerial && self.isCurrent(account) && self.holds(target, for: payload)
          },
          opened: { [weak self] in self?.reportOpened(payload, account: account) }))
    } else if payload.isSummary {
      openNeedsYou()
      reportOpened(payload, account: account)
    } else if let notificationID = payload.notificationID {
      await openNotification(notificationID, payload: payload, account: account, target: target, serial: serial)
    }
  }

  func approvalDestination(for payload: PushPayload) -> ApprovalDestination? {
    guard resumeIfLocked(), let target = push.target(for: payload), let account = account(for: target) else {
      return nil
    }
    noteDecidable(payload, target: target)
    return ApprovalDestination(origin: account.origin, account: account.credential, token: account.session.token)
  }

  private func noteDecidable(_ payload: PushPayload, target: PushRegistrar.Target) {
    guard payload.decidable, let sessionID = payload.sessionID, let requestID = payload.requestID else { return }
    decidable.insert(
      Self.decidableKey(origin: target.origin, account: target.credential, sessionID: sessionID, requestID: requestID))
  }

  private static func decidableKey(origin: String, account: String, sessionID: String, requestID: String) -> String {
    [origin, account, sessionID, requestID].joined(separator: "\n")
  }

  func approvalGate(for api: AgnesAPI, sessionID: String) -> ApprovalGate {
    let account = account(of: api)
    func key(_ requestID: String) -> String? {
      account.map {
        Self.decidableKey(origin: $0.origin, account: $0.credential, sessionID: sessionID, requestID: requestID)
      }
    }
    return ApprovalGate(
      check: { [weak self] requestID in
        guard let self else { return .refused }
        if let key = key(requestID), self.decidable.contains(key) { return .allowed }
        return await self.deviceCheck.check(reason: PhoneText.approveCheckReason)
      },
      settled: { [weak self] requestID in
        if let key = key(requestID) { self?.decidable.remove(key) }
      })
  }

  private func holds(_ target: PushRegistrar.Target, for payload: PushPayload) -> Bool {
    guard let current = push.target(for: payload) else { return false }
    return current.origin == target.origin && current.credential == target.credential
  }

  private func reportOpened(_ payload: PushPayload, account: Account) {
    guard let deliveryID = payload.deliveryID, let api = Self.api(for: account),
      reportedDeliveries.insert("\(payload.registrationID):\(deliveryID)").inserted
    else { return }
    let backend = pushInbox(api)
    Task { try? await backend.reportPushOpened(deliveryID: deliveryID) }
  }

  private func openNotification(
    _ id: String, payload: PushPayload, account: Account, target: PushRegistrar.Target, serial: Int
  ) async {
    guard let api = Self.api(for: account) else { return }
    let revision = loginRevision
    let backend = pushInbox(api)
    func opened(_ item: NeedsYouItem) {
      reportOpened(payload, account: account)
      guard !payload.needsYou, !item.waiting, !item.read else { return }
      Task { try? await backend.markNotificationRead(id: id) }
    }
    func stillCurrent() -> Bool {
      serial == tapSerial && revision == loginRevision && isCurrent(account) && holds(target, for: payload)
    }
    let outcome: Result<NeedsYouItem, Error>
    do {
      outcome = .success(try await backend.notification(id: id))
    } catch {
      outcome = .failure(error)
    }
    if case .failure(APIError.unauthorized) = outcome {
      expire(account)
      return
    }
    guard stillCurrent() else { return }
    let item: NeedsYouItem
    switch outcome {
    case .success(let found): item = found
    case .failure(let error):
      showNeedsYou(Self.lookupMessage(error))
      return
    }
    if payload.needsYou, item.resolved {
      showNeedsYou(PhoneText.itemHandled)
      return
    }
    switch NeedsYouAction.of(item, api: api, classify: { self.linkTarget(for: $0)?.link }) {
    case .artifact(let link, let url):
      let linked = linkTarget(for: url)?.account ?? account
      guard let linkAPI = Self.api(for: linked) else { return }
      do {
        let route = try await ArtifactLinkResolver.route(for: link, api: linkAPI)
        guard stillCurrent() else { return }
        clearNotice()
        showArtifact(route, in: linked)
        opened(item)
      } catch APIError.unauthorized {
        expire(linked)
      } catch {
        guard stillCurrent() else { return }
        clearNotice()
        openExternal(url)
        opened(item)
      }
    case .web(let url):
      clearNotice()
      openExternal(url)
      opened(item)
    case .conversation(let sessionID, let requestID):
      await openConversation(
        sessionID: sessionID, requestID: requestID, webURL: item.url.flatMap(api.resolve),
        tap: TapRoute(valid: stillCurrent, opened: { opened(item) }))
    case .unavailable:
      showNeedsYou(PhoneText.itemUnavailable)
    }
  }

  nonisolated static func lookupMessage(_ error: Error) -> String {
    switch error {
    case APIError.transport, APIError.rateLimited: (error as? APIError)?.userMessage ?? PhoneText.itemUnavailable
    case let away as APIError where away.isServerAway: away.userMessage
    case APIError.server(let status, _, _) where status >= 500: APIError.server(status: status, code: nil, message: nil).userMessage
    default: PhoneText.itemUnavailable
    }
  }

  private func showNeedsYou(_ message: String) {
    openNeedsYou()
    say(message)
  }

  func sayCardUnavailable() {
    say(PhoneText.cardUnavailable)
  }

  private func openNeedsYou() {
    tab = .home
    needsYouOpen = true
    needsYouRequests += 1
    Task { await refreshNeedsYou() }
  }

  private func clearNotice() {
    notice = nil
    noticeKind = nil
  }

  func openConversation(
    sessionID: String, requestID: String? = nil, webURL: URL? = nil, tap: TapRoute? = nil
  ) async {
    guard let api else { return }
    let lookup = conversationLookup(api)
    let login = loginRevision
    func stillCurrent() -> Bool { login == loginRevision && tap?.valid() != false }
    func fail(_ message: String) {
      if tap == nil { say(message) } else { showNeedsYou(message) }
    }
    do {
      let rows: [AgentConversationRow]
      do {
        rows = try await lookup.agentConversations()
      } catch let apiError as APIError where PushRouting.lookupUnavailable(apiError) {
        rows = []
      }
      guard stillCurrent() else { return }
      routeSerial += 1
      if var route = PushRouting.route(for: sessionID, in: rows, nonce: routeSerial) {
        route.requestID = requestID
        notice = nil
        noticeKind = nil
        open(route)
        tap?.opened()
        return
      }
      _ = try await lookup.turnState(sessionID: sessionID)
      guard stillCurrent() else { return }
      if let url = webURL ?? PushRouting.webChatURL(sessionID: sessionID, origin: api.origin) {
        notice = nil
        noticeKind = nil
        openExternal(url)
        tap?.opened()
      } else {
        fail(PhoneText.notificationUnavailable)
      }
    } catch APIError.server(let status, _, _) where status == 403 || status == 404 {
      guard stillCurrent() else { return }
      fail(PhoneText.notificationUnavailable)
    } catch APIError.unauthorized {
      expire(rejecting: api)
    } catch let apiError as APIError {
      guard stillCurrent() else { return }
      fail(apiError.userMessage)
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
    expiry(session).map { $0 <= now } ?? false
  }

  static func expiry(_ session: AuthSession) -> Date? {
    guard let raw = session.expiresAt else { return nil }
    let normalized = raw.replacingOccurrences(of: " ", with: "T")
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    let plain = ISO8601DateFormatter()
    return formatter.date(from: normalized) ?? plain.date(from: normalized)
  }
}
