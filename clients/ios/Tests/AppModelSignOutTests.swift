import Security
import XCTest

@testable import AgnesPhone

final class FakeAccountStore: AccountStoring {
  var accounts: [Account]
  var selected: String?
  var locked = false
  private(set) var removals: [String] = []

  init(sessions: [AuthSession] = [], selected: String? = nil) {
    accounts = sessions.map { Account(session: $0, credential: "stored-\($0.tokenID)") }
    self.selected = selected
  }

  convenience init(session: AuthSession?) {
    self.init(sessions: session.map { [$0] } ?? [])
  }

  var session: AuthSession? { accounts.first?.session }

  func load() -> AccountsLoad {
    if locked { return .unavailable }
    return .accounts(accounts, selected: selected)
  }
  func save(_ account: Account) -> Bool {
    accounts.removeAll { $0.origin == account.origin }
    accounts.append(account)
    return true
  }
  func remove(origin: String) {
    removals.append(origin)
    accounts.removeAll { $0.origin == origin }
  }
  func select(_ origin: String?) {
    selected = origin
  }
}

final class FakePendingStore: PendingUnregisterStoring {
  var records: [String: PendingUnregister] = [:]
  var failsSaves = false

  func loadAll() -> [PendingUnregister] { records.values.sorted { $0.key < $1.key } }
  func save(_ pending: PendingUnregister) -> Bool {
    guard !failsSaves else { return false }
    records[pending.key] = pending
    return true
  }
  func remove(_ pending: PendingUnregister) { records[pending.key] = nil }
}

final class HangingTeardown: @unchecked Sendable {
  private let lock = NSLock()
  private var started = 0
  private var continuation: CheckedContinuation<Bool, Never>?
  private var early: Bool?

  var calls: Int { lock.withLock { started } }

  func run() async -> Bool {
    await withCheckedContinuation { waiting in
      let answer = lock.withLock { () -> Bool? in
        started += 1
        defer { early = nil }
        if early == nil { continuation = waiting }
        return early
      }
      if let answer { waiting.resume(returning: answer) }
    }
  }

  func finish(_ confirmed: Bool) {
    let waiting = lock.withLock { () -> CheckedContinuation<Bool, Never>? in
      if continuation == nil { early = confirmed }
      defer { continuation = nil }
      return continuation
    }
    waiting?.resume(returning: confirmed)
  }
}

@MainActor
final class AppModelSignOutTests: XCTestCase {
  private let session = AuthSession(
    origin: "https://agnes.example.com", token: "secret", tokenID: "tok-1", email: "a@example.com",
    expiresAt: nil)

  private func makeModel(
    teardown: HangingTeardown, store: FakeAccountStore, system: FakePushSystem? = nil, tray: FakeTray? = nil
  ) -> AppModel {
    let push = PushRegistrar(
      system: system ?? FakePushSystem(status: .authorized), makeBackend: { _ in FakePushBackend() },
      store: FakePushStore(), environment: "sandbox",
      defaults: UserDefaults(suiteName: "AppModelSignOutTests-\(UUID().uuidString)")!)
    return AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray ?? FakeTray()), accounts: store,
      teardown: { _, _ in TeardownResult(confirmed: await teardown.run()) }, pendingUnregisters: FakePendingStore())
  }

  func testALockedKeychainAtLaunchNeitherSignsOutNorClearsNotifications() async {
    let store = FakeAccountStore(session: session)
    store.locked = true
    let system = FakePushSystem(status: .authorized)
    let tray = FakeTray()
    tray.cards = [
      DeliveredCard(
        identifier: "n1", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-1", generation: 1),
      DeliveredCard(
        identifier: "n2", sessionID: "s2", requestID: "r2", kind: "answer", registrationID: "dev-1", generation: 1),
      DeliveredCard(
        identifier: "n3", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-9", generation: 1),
      DeliveredCard(
        identifier: "n4", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-1", generation: 2),
      DeliveredCard(
        identifier: "n5", sessionID: nil, requestID: "r1", kind: "approval", registrationID: "dev-1", generation: 1),
    ]
    let model = makeModel(teardown: HangingTeardown(), store: store, system: system, tray: tray)

    XCTAssertEqual(model.phase, .locked)
    XCTAssertEqual(store.removals, [])
    XCTAssertEqual(system.clearedDelivered, 0)
    XCTAssertEqual(system.unregistrations, 0)

    await model.retract(RetractPayload(requestID: "r1", chatID: "s1", registrationID: "dev-1", generation: 1))
    XCTAssertEqual(tray.removed, ["n1"])
    XCTAssertFalse(model.resumeIfLocked())
    XCTAssertEqual(model.phase, .locked)

    store.locked = false
    XCTAssertTrue(model.resumeIfLocked())
    XCTAssertEqual(model.session, session)
    XCTAssertEqual(store.removals, [])
    XCTAssertEqual(system.clearedDelivered, 0)
  }

  func testOnlyALockedKeychainReadsAsUnavailable() {
    XCTAssertEqual(KeychainItems.outcome(status: errSecInteractionNotAllowed, data: nil), .unavailable)
    XCTAssertEqual(KeychainItems.outcome(status: errSecItemNotFound, data: nil), .none)
    let data = Data("x".utf8)
    XCTAssertEqual(KeychainItems.outcome(status: errSecSuccess, data: data), .data(data))
  }

  func testSigningOutTheLastServerUnregistersTheDeviceFromApnsAtOnce() async {
    let hang = HangingTeardown()
    let system = FakePushSystem(status: .authorized)
    let model = makeModel(teardown: hang, store: FakeAccountStore(session: session), system: system)
    XCTAssertEqual(system.unregistrations, 0)

    await model.signOut()

    XCTAssertEqual(system.unregistrations, 1)
    XCTAssertEqual(system.clearedDelivered, 1)
    XCTAssertNil(model.session)
    while hang.calls == 0 { await Task.yield() }
    hang.finish(false)
    await model.teardownTask?.value
  }

  func testSigningOutCompletesLocallyWhileTheServerHangs() async {
    let hang = HangingTeardown()
    let store = FakeAccountStore(session: session)
    let model = makeModel(teardown: hang, store: store)
    XCTAssertNotNil(model.session)

    await model.signOut()

    XCTAssertNil(model.session)
    XCTAssertEqual(model.phase, .signedOut(notice: nil))
    XCTAssertNil(store.session)
    XCTAssertTrue(model.push.bindings.isEmpty)

    while hang.calls == 0 { await Task.yield() }
    hang.finish(false)
    await model.teardownTask?.value
    XCTAssertEqual(model.phase, .signedOut(notice: PhoneText.signOutNotConfirmed))
  }

  func testAStaleUnauthorizedAnswerDoesNotSignOutTheNextLoginOfTheSameServer() async {
    let hang = HangingTeardown()
    let model = makeModel(teardown: hang, store: FakeAccountStore(session: session))
    let first = model.selectedAccount!
    await model.signOut()
    let next = AuthSession(
      origin: "https://agnes.example.com", token: "other", tokenID: "tok-2", email: "b@example.com",
      expiresAt: nil)
    model.adopt(next)

    model.expire(origin: first.origin, credential: first.credential)
    XCTAssertEqual(model.session, next)

    let current = model.selectedAccount!
    model.expire(origin: current.origin, credential: current.credential)
    XCTAssertEqual(model.phase, .signedOut(notice: PhoneText.sessionExpired))
    while hang.calls == 0 { await Task.yield() }
    hang.finish(true)
    await model.teardownTask?.value
  }

  func testALateUnauthorizedAnswerForTheOldTokenKeepsTheNewAccount() async {
    let hang = HangingTeardown()
    let model = makeModel(teardown: hang, store: FakeAccountStore(session: session))
    let oldAPI = model.api!
    await model.signOut()
    let next = AuthSession(
      origin: "https://agnes.example.com", token: "other", tokenID: "tok-2", email: "b@example.com",
      expiresAt: nil)
    model.adopt(next)

    model.expire(rejecting: oldAPI)
    XCTAssertEqual(model.session, next)

    model.expire(rejecting: model.api!)
    XCTAssertEqual(model.phase, .signedOut(notice: PhoneText.sessionExpired))
    while hang.calls == 0 { await Task.yield() }
    hang.finish(true)
    await model.teardownTask?.value
  }

  func testAnExpiredLoginDoesNotCallTheServer() {
    let hang = HangingTeardown()
    let model = makeModel(teardown: hang, store: FakeAccountStore(session: session))

    model.expire(rejecting: model.api!)

    XCTAssertEqual(model.phase, .signedOut(notice: PhoneText.sessionExpired))
    XCTAssertEqual(hang.calls, 0)
    XCTAssertNil(model.teardownTask)
  }
}
