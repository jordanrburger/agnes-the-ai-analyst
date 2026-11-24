import Foundation
import Observation
import os

@MainActor
protocol PushSystem: AnyObject {
  func authorizationStatus() async -> PushAuthorization
  func requestAuthorization() async -> Bool
  func registerForRemoteNotifications()
  func unregisterForRemoteNotifications()
  func clearDelivered()
  func openSettings()
}

@MainActor
@Observable
final class PushRegistrar {
  struct Context: Equatable {
    let session: AuthSession
    let credential: String

    var origin: String { session.origin }
  }

  struct Target: Equatable {
    let origin: String
    let credential: String
    let binding: PushBinding
  }

  static let maxRetries = 3
  static let backoffSeconds: [UInt64] = [2, 10, 30]
  static let maxRetryAfterSeconds: UInt64 = 3600
  static let defaultRetryAfterSeconds: UInt64 = 60
  static let explainedKey = "pushExplained"
  static let alertLevelPrefix = "pushAlertLevel."
  static let alertOwnerPrefix = "pushAlertOwner."
  static let reassertInterval: TimeInterval = 3600

  private(set) var explainerVisible = false
  private(set) var authorization: PushAuthorization = .notDetermined
  private(set) var unavailableOrigins: Set<String> = []
  private(set) var remoteRegistrationFailed = false
  private(set) var bindings: [String: PushBinding] = [:]
  private(set) var alertLevels: [String: AlertLevel] = [:]
  private(set) var alertLevelOrigins: Set<String> = []

  @ObservationIgnored var onUnauthorized: (String, String) -> Void = { _, _ in }
  @ObservationIgnored let badges: BadgeStoring?
  @ObservationIgnored var badgeSeed: (String) -> BadgeSeed? = { _ in nil }
  @ObservationIgnored private var pendingReactivation: [String: BadgeKey] = [:]
  private static let badgeLog = Logger(subsystem: "com.keboola.agnes.ios", category: "badges")

  @ObservationIgnored private let system: PushSystem
  @ObservationIgnored private let makeBackend: (AuthSession) -> PushBackend?
  @ObservationIgnored private let store: PushBindingStoring
  @ObservationIgnored private let environment: String?
  @ObservationIgnored private let defaults: UserDefaults
  @ObservationIgnored private let sleep: @Sendable (UInt64) async -> Void
  @ObservationIgnored private let now: () -> Date
  @ObservationIgnored private var contexts: [String: Context] = [:]
  @ObservationIgnored private var epoch = 0
  @ObservationIgnored private var deviceToken: String?
  @ObservationIgnored private var assertedAt: [String: Date] = [:]
  @ObservationIgnored private var registeredToken: [String: String] = [:]
  @ObservationIgnored private var registeredLevel: [String: AlertLevel] = [:]
  @ObservationIgnored private var inFlightToken: [String: String] = [:]
  @ObservationIgnored private var registerTasks: [String: Task<Void, Never>] = [:]

  init(
    system: PushSystem,
    makeBackend: @escaping (AuthSession) -> PushBackend?,
    store: PushBindingStoring,
    environment: String?,
    defaults: UserDefaults = .standard,
    sleep: @escaping @Sendable (UInt64) async -> Void = { seconds in
      try? await Task.sleep(nanoseconds: seconds * 1_000_000_000)
    },
    now: @escaping () -> Date = Date.init,
    badges: BadgeStoring? = nil
  ) {
    self.badges = badges
    self.system = system
    self.makeBackend = makeBackend
    self.store = store
    self.environment = environment
    self.defaults = defaults
    self.sleep = sleep
    self.now = now
  }

  private var explained: Bool {
    get { defaults.bool(forKey: Self.explainedKey) }
    set { defaults.set(newValue, forKey: Self.explainedKey) }
  }

  var active: Bool { !contexts.isEmpty }

  func begin(_ account: Account) {
    let origin = account.origin
    if let earlier = contexts[origin], earlier.session.tokenID != account.session.tokenID {
      tombstoneAccountBadge(origin)
    }
    stop(origin)
    epoch += 1
    contexts[origin] = Context(session: account.session, credential: account.credential)
    let owner = Self.alertOwner(account.session)
    if defaults.string(forKey: Self.alertOwnerPrefix + origin) != owner { forgetAlertLevel(origin) }
    defaults.set(owner, forKey: Self.alertOwnerPrefix + origin)
    alertLevels[origin] = storedAlertLevel(origin)
    alertLevelOrigins.remove(origin)
    unavailableOrigins.remove(origin)
    explainerVisible = false
    remoteRegistrationFailed = false
    let previous = bindings[origin]
    let stored = store.load(origin: origin)
    if let stored, stored.belongs(to: account.session) {
      activateBadge(stored, reactivate: false)
      bindings[origin] = stored
    } else {
      for old in [previous, stored].compactMap({ $0 }) where !old.belongs(to: account.session) {
        tombstoneBadge(old)
      }
      bindings[origin] = nil
      store.wipe(origin: origin)
    }
    scheduleRegistration(origin)
  }

  private static func alertOwner(_ session: AuthSession) -> String {
    session.email.isEmpty ? session.tokenID : session.email.lowercased()
  }

  private func storedAlertLevel(_ origin: String) -> AlertLevel {
    defaults.string(forKey: Self.alertLevelPrefix + origin).flatMap(AlertLevel.init(rawValue:)) ?? .everything
  }

  private func forgetAlertLevel(_ origin: String) {
    alertLevels[origin] = nil
    alertLevelOrigins.remove(origin)
    defaults.removeObject(forKey: Self.alertLevelPrefix + origin)
    defaults.removeObject(forKey: Self.alertOwnerPrefix + origin)
  }

  func alertLevel(origin: String) -> AlertLevel {
    alertLevels[origin] ?? .everything
  }

  func showsAlertLevel(origin: String) -> Bool {
    authorization == .authorized && bindings[origin] != nil && alertLevelOrigins.contains(origin)
  }

  func setAlertLevel(_ level: AlertLevel, origin: String) {
    guard contexts[origin] != nil, alertLevel(origin: origin) != level else { return }
    alertLevels[origin] = level
    defaults.set(level.rawValue, forKey: Self.alertLevelPrefix + origin)
    guard inFlightToken[origin] == nil else { return }
    scheduleRegistration(origin)
  }

  func activeBadgeKey(origin: String) -> BadgeKey? {
    bindings[origin]?.badgeKey
  }

  func retainCurrentBadges() {
    guard let badges else { return }
    let current = Set(bindings.values.map(\.badgeKey) + contexts.keys.map(BadgeKey.account))
    persistBadge("retain") { badges.tombstoneAll(except: current) }
    for binding in bindings.values {
      activateBadge(binding, reactivate: pendingReactivation[binding.origin] == binding.badgeKey)
    }
  }

  private func activateBadge(_ binding: PushBinding, reactivate: Bool) {
    guard let badges else { return }
    let seed = badgeSeed(binding.origin)
    let written = persistBadge("activate") {
      badges.activate(binding.badgeKey, account: binding.origin, seed: seed, reactivate: reactivate)
    }
    if written {
      if reactivate || pendingReactivation[binding.origin] != binding.badgeKey {
        pendingReactivation[binding.origin] = nil
      }
    } else if reactivate {
      pendingReactivation[binding.origin] = binding.badgeKey
    } else if pendingReactivation[binding.origin] != binding.badgeKey {
      pendingReactivation[binding.origin] = nil
    }
  }

  func applyAccountBadge(origin: String, reading: BadgeSeed) {
    guard let badges, contexts[origin] != nil else { return }
    persistBadge("account") {
      badges.applyAccount(origin, count: reading.count, asOf: reading.asOf) != .failed
    }
  }

  private func tombstoneAccountBadge(_ origin: String) {
    guard let badges else { return }
    persistBadge("tombstone") { badges.tombstone(BadgeKey.account(origin), account: origin) }
  }

  private func tombstoneBadge(_ binding: PushBinding) {
    if pendingReactivation[binding.origin] == binding.badgeKey { pendingReactivation[binding.origin] = nil }
    guard let badges else { return }
    persistBadge("tombstone") { badges.tombstone(binding.badgeKey, account: binding.origin) }
  }

  @discardableResult
  private func persistBadge(_ operation: String, _ write: () -> Bool) -> Bool {
    guard !write(), !write() else { return true }
    Self.badgeLog.error("Badge store \(operation, privacy: .public) failed twice")
    return false
  }

  func end(origin: String) -> PushBinding? {
    for binding in [bindings[origin], store.load(origin: origin)].compactMap({ $0 }) { tombstoneBadge(binding) }
    tombstoneAccountBadge(origin)
    let removed = bindings.removeValue(forKey: origin)
    stop(origin)
    epoch += 1
    contexts[origin] = nil
    unavailableOrigins.remove(origin)
    forgetAlertLevel(origin)
    store.wipe(origin: origin)
    if contexts.isEmpty { endAll() }
    return removed
  }

  func forget(origin: String) -> PushBinding? {
    guard contexts[origin] == nil else { return nil }
    let stored = store.load(origin: origin)
    if let stored { tombstoneBadge(stored) }
    tombstoneAccountBadge(origin)
    forgetAlertLevel(origin)
    store.wipe(origin: origin)
    return stored
  }

  func endAll() {
    for binding in bindings.values { tombstoneBadge(binding) }
    pendingReactivation = [:]
    if let badges { persistBadge("retain") { badges.tombstoneAll(except: []) } }
    for origin in Array(contexts.keys) {
      stop(origin)
      forgetAlertLevel(origin)
    }
    for origin in Array(bindings.keys) { store.wipe(origin: origin) }
    epoch += 1
    contexts = [:]
    bindings = [:]
    unavailableOrigins = []
    deviceToken = nil
    explainerVisible = false
    system.unregisterForRemoteNotifications()
    system.clearDelivered()
  }

  private func stop(_ origin: String) {
    registerTasks[origin]?.cancel()
    registerTasks[origin] = nil
    registeredToken[origin] = nil
    registeredLevel[origin] = nil
    inFlightToken[origin] = nil
    assertedAt[origin] = nil
  }

  func refresh() async {
    guard active else { return }
    let current = epoch
    let status = await system.authorizationStatus()
    guard epoch == current, active else { return }
    authorization = status
    switch status {
    case .authorized:
      system.registerForRemoteNotifications()
      for origin in contexts.keys { reassertRegistration(origin) }
    case .notDetermined:
      explainerVisible = !explained
    case .denied:
      explainerVisible = false
    }
  }

  var canEnable: Bool {
    contexts.keys.contains { !unavailableOrigins.contains($0) } && authorization != .authorized
  }

  func answerExplainer(allow: Bool) async {
    explained = true
    explainerVisible = false
    guard allow else { return }
    await requestAuthorizationIfNeeded(openingSettings: false)
  }

  func enableNotifications() async {
    explained = true
    explainerVisible = false
    await requestAuthorizationIfNeeded(openingSettings: true)
  }

  private func requestAuthorizationIfNeeded(openingSettings: Bool) async {
    guard active else { return }
    let current = epoch
    let status = await system.authorizationStatus()
    guard epoch == current, active else { return }
    authorization = status
    switch status {
    case .notDetermined:
      let granted = await system.requestAuthorization()
      guard active else { return }
      authorization = granted ? .authorized : .denied
      if granted { system.registerForRemoteNotifications() }
    case .authorized:
      system.registerForRemoteNotifications()
    case .denied:
      if openingSettings { system.openSettings() }
    }
  }

  func receive(deviceToken data: Data) {
    let token = data.map { String(format: "%02x", $0) }.joined()
    deviceToken = token
    remoteRegistrationFailed = false
    for origin in contexts.keys where token != registeredToken[origin] && token != inFlightToken[origin] {
      scheduleRegistration(origin)
    }
  }

  private func reassertRegistration(_ origin: String) {
    guard let token = deviceToken, inFlightToken[origin] == nil else { return }
    if token == registeredToken[origin], registeredLevel[origin] == alertLevel(origin: origin),
      let asserted = assertedAt[origin],
      now().timeIntervalSince(asserted) < Self.reassertInterval
    {
      return
    }
    registeredToken[origin] = nil
    scheduleRegistration(origin)
  }

  func receiveRegistrationFailure() {
    remoteRegistrationFailed = true
  }

  func waitForRegistration() async {
    for task in Array(registerTasks.values) { await task.value }
  }

  func waitForRegistration(origin: String) async {
    await registerTasks[origin]?.value
  }

  func target(registrationID: String, generation: Int) -> Target? {
    let matches = bindings.filter { origin, binding in
      guard binding.id == registrationID, binding.generation == generation, let context = contexts[origin] else {
        return false
      }
      return binding.belongs(to: context.session)
    }
    guard matches.count == 1, let (origin, binding) = matches.first, let context = contexts[origin] else { return nil }
    return Target(origin: origin, credential: context.credential, binding: binding)
  }

  func target(for payload: PushPayload) -> Target? {
    target(registrationID: payload.registrationID, generation: payload.generation)
  }

  func target(for payload: RetractPayload) -> Target? {
    target(registrationID: payload.registrationID, generation: payload.generation)
  }

  private func scheduleRegistration(_ origin: String) {
    guard let context = contexts[origin], !unavailableOrigins.contains(origin), let environment,
      let token = deviceToken, let backend = makeBackend(context.session)
    else { return }
    registerTasks[origin]?.cancel()
    inFlightToken[origin] = token
    registerTasks[origin] = Task { [weak self] in
      await self?.register(token: token, environment: environment, backend: backend, context: context)
    }
  }

  private func isCurrent(_ context: Context) -> Bool {
    contexts[context.origin] == context && !Task.isCancelled
  }

  private func register(
    token: String, environment: String, backend: PushBackend, context: Context
  ) async {
    defer { if isCurrent(context) { inFlightToken[context.origin] = nil } }
    var attempt = 0
    while isCurrent(context) {
      let delay: UInt64
      do {
        let level = alertLevel(origin: context.origin)
        let result = try await backend.registerPushDevice(token: token, environment: environment, alertLevel: level)
        guard isCurrent(context) else { return }
        let bound = PushBinding(
          id: result.id, generation: result.generation, origin: context.origin,
          tokenID: context.session.tokenID, environment: environment)
        activateBadge(bound, reactivate: true)
        bindings[context.origin] = bound
        registeredToken[context.origin] = token
        assertedAt[context.origin] = now()
        registeredLevel[context.origin] = level
        if result.alertLevelSupported {
          alertLevelOrigins.insert(context.origin)
        } else {
          alertLevelOrigins.remove(context.origin)
        }
        _ = store.save(bound)
        guard level != alertLevel(origin: context.origin) else { return }
        attempt = 0
        continue
      } catch APIError.pushNotEnabled {
        guard isCurrent(context) else { return }
        unavailableOrigins.insert(context.origin)
        return
      } catch APIError.unauthorized {
        guard isCurrent(context) else { return }
        onUnauthorized(context.origin, context.credential)
        return
      } catch let error as APIError {
        guard let wait = Self.retryDelay(for: error, attempt: attempt) else { return }
        delay = wait
      } catch {
        return
      }
      attempt += 1
      guard attempt <= Self.maxRetries else { return }
      await sleep(delay)
    }
  }

  static func retryDelay(for error: APIError, attempt: Int) -> UInt64? {
    let backoff = backoffSeconds[min(attempt, backoffSeconds.count - 1)]
    switch error {
    case .rateLimited(let seconds):
      return min(seconds.map { UInt64($0) } ?? defaultRetryAfterSeconds, maxRetryAfterSeconds)
    case .transport:
      return backoff
    case .server(let status, _, _) where status >= 500:
      return backoff
    default:
      return nil
    }
  }
}
