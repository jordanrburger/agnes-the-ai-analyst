import AgnesCore
import XCTest

@testable import AgnesPhone

@MainActor
final class FakePushSystem: PushSystem {
  var status: PushAuthorization
  var grants = true
  private(set) var requests = 0
  private(set) var remoteRegistrations = 0
  private(set) var unregistrations = 0
  private(set) var clearedDelivered = 0
  private(set) var settingsOpened = 0

  init(status: PushAuthorization) {
    self.status = status
  }

  func authorizationStatus() async -> PushAuthorization { status }

  func requestAuthorization() async -> Bool {
    requests += 1
    status = grants ? .authorized : .denied
    return grants
  }

  func registerForRemoteNotifications() { remoteRegistrations += 1 }
  func unregisterForRemoteNotifications() { unregistrations += 1 }
  func clearDelivered() { clearedDelivered += 1 }
  func openSettings() { settingsOpened += 1 }
}

final class FakePushStore: PushBindingStoring {
  var saved: [String: PushBinding] = [:]
  private(set) var wipes = 0

  var binding: PushBinding? { saved.values.first }

  func load(origin: String) -> PushBinding? { saved[origin] }
  func save(_ binding: PushBinding) -> Bool {
    saved[binding.origin] = binding
    return true
  }
  func wipe(origin: String) {
    wipes += 1
    saved[origin] = nil
  }
}

final class FakePushBackend: PushBackend, @unchecked Sendable {
  var results: [Result<PushRegistration, APIError>] = []
  var gated = false
  private(set) var calls = 0
  private(set) var entered = false
  private var gate: CheckedContinuation<Void, Never>?

  private(set) var levels: [AlertLevel] = []

  func registerPushDevice(token: String, environment: String, alertLevel: AlertLevel) async throws -> PushRegistration {
    calls += 1
    levels.append(alertLevel)
    entered = true
    if gated {
      await withCheckedContinuation { gate = $0 }
    }
    switch results.isEmpty ? .success(PushRegistration(id: "dev-1", generation: 1)) : results.removeFirst() {
    case .success(let value): return value
    case .failure(let error): throw error
    }
  }

  func deletePushDevice(id: String) async throws {}

  func release() {
    gate?.resume()
    gate = nil
  }
}

@MainActor
final class PushRegistrarTests: XCTestCase {
  private var defaults: UserDefaults!

  override func setUp() {
    super.setUp()
    defaults = UserDefaults(suiteName: "PushRegistrarTests-\(UUID().uuidString)")
  }

  private func session(token: String = "tok-1", origin: String = "https://agnes.example.com") -> AuthSession {
    AuthSession(origin: origin, token: "secret", tokenID: token, email: "a@example.com", expiresAt: nil)
  }

  private func makeRegistrar(
    system: FakePushSystem? = nil,
    backend: FakePushBackend = FakePushBackend(),
    store: FakePushStore = FakePushStore(),
    sleeps: SleepLog = SleepLog(),
    clock: TestClock = TestClock()
  ) -> PushRegistrar {
    PushRegistrar(
      system: system ?? FakePushSystem(status: .authorized), makeBackend: { _ in backend }, store: store, environment: "sandbox",
      defaults: defaults, sleep: { sleeps.record($0) }, now: { clock.date })
  }

  func testForegroundReassertsTheRegistrationAtMostHourlyButAtOnceForANewToken() async {
    let backend = FakePushBackend()
    let clock = TestClock()
    let registrar = makeRegistrar(backend: backend, clock: clock)
    registrar.begin(Account(session: session(), credential: "c1"))
    registrar.receive(deviceToken: token)
    await registrar.waitForRegistration()
    XCTAssertEqual(backend.calls, 1)

    await registrar.refresh()
    await registrar.waitForRegistration()
    XCTAssertEqual(backend.calls, 1)

    clock.date += PushRegistrar.reassertInterval + 1
    await registrar.refresh()
    await registrar.waitForRegistration()
    XCTAssertEqual(backend.calls, 2)

    registrar.receive(deviceToken: Data(repeating: 0xCD, count: 32))
    await registrar.waitForRegistration()
    XCTAssertEqual(backend.calls, 3)

    registrar.begin(Account(session: session(token: "tok-2"), credential: "c2"))
    await registrar.waitForRegistration()
    XCTAssertEqual(backend.calls, 4)
  }

  private let token = Data(repeating: 0xAB, count: 32)
  private let origin = "https://agnes.example.com"

  func testAPayloadWithAStaleGenerationOrAnotherRegistrationIsIgnored() async {
    let backend = FakePushBackend()
    backend.results = [.success(PushRegistration(id: "dev-1", generation: 3))]
    let registrar = makeRegistrar(backend: backend)
    let signedIn = session()
    registrar.begin(Account(session: signedIn, credential: "c1"))
    registrar.receive(deviceToken: token)
    await registrar.waitForRegistration()

    XCTAssertEqual(registrar.bindings[origin]?.generation, 3)
    XCTAssertEqual(
      registrar.target(for: PushPayload(sessionID: "s", registrationID: "dev-1", generation: 3))?.origin, origin)
    XCTAssertNil(registrar.target(for: PushPayload(sessionID: "s", registrationID: "dev-1", generation: 2)))
    XCTAssertNil(registrar.target(for: PushPayload(sessionID: "s", registrationID: "dev-9", generation: 3)))
  }

  func testNotEnabledMarksPushUnavailableUntilANewLogin() async {
    let backend = FakePushBackend()
    backend.results = [.failure(.pushNotEnabled)]
    let registrar = makeRegistrar(backend: backend)
    registrar.begin(Account(session: session(), credential: "c1"))
    registrar.receive(deviceToken: token)
    await registrar.waitForRegistration()
    XCTAssertTrue(registrar.unavailableOrigins.contains(origin))
    XCTAssertNil(registrar.bindings[origin])

    registrar.receive(deviceToken: Data(repeating: 0xCD, count: 32))
    await registrar.waitForRegistration()
    XCTAssertEqual(backend.calls, 1)

    registrar.begin(Account(session: session(token: "tok-2"), credential: "c2"))
    XCTAssertFalse(registrar.unavailableOrigins.contains(origin))
    await registrar.waitForRegistration()
    XCTAssertEqual(backend.calls, 2)
    XCTAssertEqual(registrar.bindings[origin]?.tokenID, "tok-2")
  }

  func testAResultThatArrivesAfterTheLoginChangedIsDiscarded() async {
    let backend = FakePushBackend()
    backend.gated = true
    let store = FakePushStore()
    let registrar = makeRegistrar(backend: backend, store: store)
    registrar.begin(Account(session: session(), credential: "c1"))
    registrar.receive(deviceToken: token)
    while !backend.entered { await Task.yield() }

    _ = registrar.end(origin: origin)
    backend.release()
    await registrar.waitForRegistration()

    XCTAssertNil(registrar.bindings[origin])
    XCTAssertNil(store.binding)
  }

  func testRateLimitedRegistrationWaitsForRetryAfterAndThenSucceeds() async {
    let backend = FakePushBackend()
    backend.results = [.failure(.rateLimited(retryAfterSeconds: 7)), .success(PushRegistration(id: "dev-1", generation: 1))]
    let sleeps = SleepLog()
    let registrar = makeRegistrar(backend: backend, sleeps: sleeps)
    registrar.begin(Account(session: session(), credential: "c1"))
    registrar.receive(deviceToken: token)
    await registrar.waitForRegistration()

    XCTAssertEqual(sleeps.seconds, [7])
    XCTAssertEqual(registrar.bindings[origin]?.id, "dev-1")
  }

  func testRetriesAreBounded() async {
    let backend = FakePushBackend()
    backend.results = Array(repeating: .failure(.transport("offline")), count: 10)
    let registrar = makeRegistrar(backend: backend)
    registrar.begin(Account(session: session(), credential: "c1"))
    registrar.receive(deviceToken: token)
    await registrar.waitForRegistration()
    XCTAssertEqual(backend.calls, PushRegistrar.maxRetries + 1)
    XCTAssertNil(registrar.bindings[origin])
  }

  func testEndingTheLoginInvalidatesRoutingBeforeAnyNetworkCall() async {
    let system = FakePushSystem(status: .authorized)
    let store = FakePushStore()
    let registrar = makeRegistrar(system: system, store: store)
    let signedIn = session()
    registrar.begin(Account(session: signedIn, credential: "c1"))
    registrar.receive(deviceToken: token)
    await registrar.waitForRegistration()
    XCTAssertNotNil(store.binding)

    let removed = registrar.end(origin: origin)

    XCTAssertEqual(removed?.id, "dev-1")
    XCTAssertNil(registrar.bindings[origin])
    XCTAssertNil(store.binding)
    XCTAssertEqual(system.clearedDelivered, 1)
    XCTAssertEqual(system.unregistrations, 1)
    XCTAssertNil(registrar.target(for: PushPayload(sessionID: "s", registrationID: "dev-1", generation: 1)))
  }

  func testRevocationStillRunsWhenDeletingTheRegistrationFails() async {
    var order: [String] = []
    let revoked = await PushTeardown.run(
      deviceID: "dev-1",
      deleteDevice: { _ in
        order.append("delete")
        throw APIError.transport("offline")
      },
      revoke: { order.append("revoke") })
    XCTAssertTrue(revoked.revoked)
    XCTAssertFalse(revoked.deviceRemoved)
    XCTAssertEqual(order, ["delete", "revoke"])
  }

  func testOnlyConfirmationOrAnUnusableTokenEndsTheRevocation() async {
    func revoked(_ error: APIError) async -> Bool {
      await PushTeardown.run(deviceID: nil, deleteDevice: { _ in }, revoke: { throw error }).revoked
    }
    let refused = await revoked(.unauthorized)
    let body = Data(#"{"detail":"Token not found"}"#.utf8)
    let gone = await revoked(APIError.normalize(status: 404, body: body, retryAfter: nil))
    let missing = await revoked(.server(status: 404, code: "Not Found", message: nil))
    let offline = await revoked(.transport("offline"))
    XCTAssertTrue(refused)
    XCTAssertTrue(gone)
    XCTAssertFalse(missing)
    XCTAssertFalse(offline)
  }

  func testAuthorizationIsRequestedOnlyWhenNotDetermined() async {
    let fresh = FakePushSystem(status: .notDetermined)
    let registrar = makeRegistrar(system: fresh)
    registrar.begin(Account(session: session(), credential: "c1"))
    await registrar.refresh()
    XCTAssertTrue(registrar.explainerVisible)
    XCTAssertEqual(fresh.requests, 0)
    await registrar.answerExplainer(allow: true)
    XCTAssertEqual(fresh.requests, 1)
    XCTAssertEqual(fresh.remoteRegistrations, 1)
    XCTAssertFalse(registrar.explainerVisible)

    let denied = FakePushSystem(status: .denied)
    let other = makeRegistrar(system: denied)
    other.begin(Account(session: session(), credential: "c1"))
    await other.refresh()
    XCTAssertFalse(other.explainerVisible)
    await other.answerExplainer(allow: true)
    XCTAssertEqual(denied.requests, 0)
    XCTAssertEqual(denied.remoteRegistrations, 0)
  }

  func testNotNowStillLeavesAWayToTurnNotificationsOn() async {
    let system = FakePushSystem(status: .notDetermined)
    let registrar = makeRegistrar(system: system)
    registrar.begin(Account(session: session(), credential: "c1"))
    await registrar.refresh()
    await registrar.answerExplainer(allow: false)
    XCTAssertEqual(system.requests, 0)
    XCTAssertFalse(registrar.explainerVisible)
    XCTAssertTrue(registrar.canEnable)

    await registrar.enableNotifications()
    XCTAssertEqual(system.requests, 1)
    XCTAssertEqual(system.remoteRegistrations, 1)
    XCTAssertFalse(registrar.canEnable)
  }

  func testEnablingAfterARefusalOpensTheAppSettings() async {
    let system = FakePushSystem(status: .denied)
    let registrar = makeRegistrar(system: system)
    registrar.begin(Account(session: session(), credential: "c1"))
    await registrar.refresh()
    XCTAssertTrue(registrar.canEnable)

    await registrar.enableNotifications()
    XCTAssertEqual(system.requests, 0)
    XCTAssertEqual(system.settingsOpened, 1)
  }

  func testATapResolvesToTheTopicInsideItsAgent() {
    let rows = [
      AgentConversationRow(
        agentID: "a1", sessionID: "main-1", agentSlug: "ana", agentName: "Ana",
        topics: [AgentTopicRow(sessionID: "topic-1", title: "Plan")]),
      AgentConversationRow(agentID: "a2", sessionID: "main-2", agentSlug: "bob", agentName: "Bob"),
    ]
    XCTAssertEqual(
      PushRouting.route(for: "topic-1", in: rows, nonce: 4),
      AgentRoute(slug: "ana", name: "Ana", threadID: "topic-1", nonce: 4))
    XCTAssertEqual(
      PushRouting.route(for: "main-2", in: rows, nonce: 5),
      AgentRoute(slug: "bob", name: "Bob", threadID: nil, nonce: 5))
    XCTAssertNil(PushRouting.route(for: "closed-topic", in: rows, nonce: 6))
  }

  func testAnUnavailableConversationLookupFallsBackToTheWebButASignOutDoesNot() {
    XCTAssertTrue(PushRouting.lookupUnavailable(.conversationsDisabled))
    XCTAssertTrue(PushRouting.lookupUnavailable(.agentsDisabled))
    XCTAssertTrue(PushRouting.lookupUnavailable(.requiresPostgres))
    XCTAssertTrue(PushRouting.lookupUnavailable(.server(status: 404, code: nil, message: nil)))
    XCTAssertTrue(PushRouting.lookupUnavailable(.server(status: 403, code: "forbidden", message: nil)))
    XCTAssertTrue(
      PushRouting.lookupUnavailable(
        APIError.normalize(
          status: 409, body: Data(#"{"detail":{"code":"agent_conversations_disabled"}}"#.utf8), retryAfter: nil)))
    XCTAssertFalse(PushRouting.lookupUnavailable(.unauthorized))
    XCTAssertFalse(PushRouting.lookupUnavailable(.server(status: 500, code: nil, message: nil)))
    XCTAssertFalse(PushRouting.lookupUnavailable(.transport("offline")))
  }

  func testAPlainWebChatOpensItsExactSessionOnTheWeb() {
    let origin = URL(string: "https://agnes.example.com")!
    XCTAssertEqual(
      PushRouting.webChatURL(sessionID: "chat-1", origin: origin)?.absoluteString,
      "https://agnes.example.com/chat?session=chat-1")
    XCTAssertEqual(
      PushRouting.webChatURL(sessionID: "a&b=c#d/e", origin: origin)?.absoluteString,
      "https://agnes.example.com/chat?session=a%26b%3Dc%23d%2Fe")
    XCTAssertNil(PushRouting.webChatURL(sessionID: "", origin: origin))
  }
}

final class TestClock: @unchecked Sendable {
  var date = Date(timeIntervalSince1970: 1_800_000_000)
}

final class SleepLog: @unchecked Sendable {
  private(set) var seconds: [UInt64] = []
  func record(_ value: UInt64) { seconds.append(value) }
}
