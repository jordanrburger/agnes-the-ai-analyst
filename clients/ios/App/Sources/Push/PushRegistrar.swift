import Foundation
import Observation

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
    let revision: Int
  }

  static let maxRetries = 3
  static let backoffSeconds: [UInt64] = [2, 10, 30]
  static let maxRetryAfterSeconds: UInt64 = 3600
  static let defaultRetryAfterSeconds: UInt64 = 60
  static let explainedKey = "pushExplained"
  static let reassertInterval: TimeInterval = 3600

  private(set) var explainerVisible = false
  private(set) var authorization: PushAuthorization = .notDetermined
  private(set) var unavailable = false
  private(set) var remoteRegistrationFailed = false
  private(set) var binding: PushBinding?

  @ObservationIgnored var onUnauthorized: (Int) -> Void = { _ in }

  @ObservationIgnored private let system: PushSystem
  @ObservationIgnored private let makeBackend: (AuthSession) -> PushBackend?
  @ObservationIgnored private let store: PushBindingStoring
  @ObservationIgnored private let environment: String?
  @ObservationIgnored private let defaults: UserDefaults
  @ObservationIgnored private let sleep: @Sendable (UInt64) async -> Void
  @ObservationIgnored private let now: () -> Date
  @ObservationIgnored private var assertedAt: Date?
  @ObservationIgnored private var context: Context?
  @ObservationIgnored private var deviceToken: String?
  @ObservationIgnored private var registeredToken: String?
  @ObservationIgnored private var inFlightToken: String?
  @ObservationIgnored private var registerTask: Task<Void, Never>?

  init(
    system: PushSystem,
    makeBackend: @escaping (AuthSession) -> PushBackend?,
    store: PushBindingStoring,
    environment: String?,
    defaults: UserDefaults = .standard,
    sleep: @escaping @Sendable (UInt64) async -> Void = { seconds in
      try? await Task.sleep(nanoseconds: seconds * 1_000_000_000)
    },
    now: @escaping () -> Date = Date.init
  ) {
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

  func begin(session: AuthSession, revision: Int) {
    registerTask?.cancel()
    registerTask = nil
    context = Context(session: session, revision: revision)
    registeredToken = nil
    assertedAt = nil
    inFlightToken = nil
    unavailable = false
    explainerVisible = false
    remoteRegistrationFailed = false
    if let stored = store.load(), stored.belongs(to: session) {
      binding = stored
    } else {
      binding = nil
      store.wipe()
    }
    scheduleRegistration()
  }

  func endLocally() -> PushBinding? {
    let removed = binding
    registerTask?.cancel()
    registerTask = nil
    context = nil
    binding = nil
    registeredToken = nil
    inFlightToken = nil
    deviceToken = nil
    assertedAt = nil
    unavailable = false
    explainerVisible = false
    store.wipe()
    system.unregisterForRemoteNotifications()
    system.clearDelivered()
    return removed
  }

  func refresh() async {
    guard let context else { return }
    let status = await system.authorizationStatus()
    guard self.context == context else { return }
    authorization = status
    switch status {
    case .authorized:
      system.registerForRemoteNotifications()
      reassertRegistration()
    case .notDetermined:
      explainerVisible = !explained
    case .denied:
      explainerVisible = false
    }
  }

  var canEnable: Bool {
    context != nil && !unavailable && authorization != .authorized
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
    guard let context else { return }
    let status = await system.authorizationStatus()
    guard self.context == context else { return }
    authorization = status
    switch status {
    case .notDetermined:
      let granted = await system.requestAuthorization()
      guard self.context == context else { return }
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
    guard token != registeredToken, token != inFlightToken else { return }
    scheduleRegistration()
  }

  private func reassertRegistration() {
    guard let token = deviceToken, inFlightToken == nil else { return }
    if token == registeredToken, let assertedAt, now().timeIntervalSince(assertedAt) < Self.reassertInterval {
      return
    }
    registeredToken = nil
    scheduleRegistration()
  }

  func receiveRegistrationFailure() {
    remoteRegistrationFailed = true
  }

  func waitForRegistration() async {
    await registerTask?.value
  }

  func accepts(_ payload: PushPayload, session: AuthSession) -> Bool {
    guard let binding, let context, context.session.tokenID == session.tokenID else { return false }
    return payload.matches(binding, session: session)
  }

  private func scheduleRegistration() {
    guard let context, !unavailable, let environment, let token = deviceToken,
      let backend = makeBackend(context.session)
    else { return }
    registerTask?.cancel()
    inFlightToken = token
    registerTask = Task { [weak self] in
      await self?.register(token: token, environment: environment, backend: backend, context: context)
    }
  }

  private func isCurrent(_ context: Context) -> Bool {
    self.context == context && !Task.isCancelled
  }

  private func register(
    token: String, environment: String, backend: PushBackend, context: Context
  ) async {
    defer { if isCurrent(context) { inFlightToken = nil } }
    var attempt = 0
    while isCurrent(context) {
      let delay: UInt64
      do {
        let result = try await backend.registerPushDevice(token: token, environment: environment)
        guard isCurrent(context) else { return }
        let bound = PushBinding(
          id: result.id, generation: result.generation, origin: context.session.origin,
          tokenID: context.session.tokenID, environment: environment)
        binding = bound
        registeredToken = token
        assertedAt = now()
        _ = store.save(bound)
        return
      } catch APIError.pushNotEnabled {
        guard isCurrent(context) else { return }
        unavailable = true
        return
      } catch APIError.unauthorized {
        guard isCurrent(context) else { return }
        onUnauthorized(context.revision)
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
