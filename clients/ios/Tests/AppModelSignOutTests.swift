import Security
import XCTest

@testable import AgnesPhone

final class FakeSessionStore: SessionStoring {
  var session: AuthSession?
  var locked = false
  private(set) var wipes = 0

  init(session: AuthSession?) {
    self.session = session
  }

  func load() -> SessionLoad {
    if locked { return .unavailable }
    return session.map(SessionLoad.session) ?? .none
  }
  func save(_ session: AuthSession) -> Bool {
    self.session = session
    return true
  }
  func wipe() {
    wipes += 1
    session = nil
  }
}

final class HangingTeardown: @unchecked Sendable {
  private(set) var calls = 0
  private var continuation: CheckedContinuation<Bool, Never>?

  func run() async -> Bool {
    calls += 1
    return await withCheckedContinuation { continuation = $0 }
  }

  func finish(_ confirmed: Bool) {
    continuation?.resume(returning: confirmed)
    continuation = nil
  }
}

@MainActor
final class AppModelSignOutTests: XCTestCase {
  private let session = AuthSession(
    origin: "https://agnes.example.com", token: "secret", tokenID: "tok-1", email: "a@example.com",
    expiresAt: nil)

  private func makeModel(
    teardown: HangingTeardown, store: FakeSessionStore, system: FakePushSystem? = nil, tray: FakeTray? = nil
  ) -> AppModel {
    let push = PushRegistrar(
      system: system ?? FakePushSystem(status: .authorized), makeBackend: { _ in FakePushBackend() },
      store: FakePushStore(), environment: "sandbox",
      defaults: UserDefaults(suiteName: "AppModelSignOutTests-\(UUID().uuidString)")!)
    return AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray ?? FakeTray()), sessions: store,
      teardown: { _, _ in await teardown.run() })
  }

  func testALockedKeychainAtLaunchNeitherSignsOutNorClearsNotifications() async {
    let store = FakeSessionStore(session: session)
    store.locked = true
    let system = FakePushSystem(status: .authorized)
    let tray = FakeTray()
    tray.cards = [
      DeliveredCard(identifier: "n1", sessionID: "s1", requestID: "r1", kind: "approval"),
      DeliveredCard(identifier: "n2", sessionID: "s2", requestID: "r2", kind: "answer"),
    ]
    let model = makeModel(teardown: HangingTeardown(), store: store, system: system, tray: tray)

    XCTAssertEqual(model.phase, .locked)
    XCTAssertEqual(store.wipes, 0)
    XCTAssertEqual(system.clearedDelivered, 0)
    XCTAssertEqual(system.unregistrations, 0)

    await model.retract(RetractPayload(requestID: "r1", chatID: "s1"))
    XCTAssertEqual(tray.removed, ["n1"])
    XCTAssertFalse(model.resumeIfLocked())
    XCTAssertEqual(model.phase, .locked)

    store.locked = false
    XCTAssertTrue(model.resumeIfLocked())
    XCTAssertEqual(model.session, session)
    XCTAssertEqual(store.wipes, 0)
    XCTAssertEqual(system.clearedDelivered, 0)
  }

  func testOnlyALockedKeychainReadsAsUnavailable() {
    XCTAssertEqual(SessionKeychain.outcome(status: errSecInteractionNotAllowed, data: nil), .unavailable)
    XCTAssertEqual(SessionKeychain.outcome(status: errSecItemNotFound, data: nil), .none)
    XCTAssertEqual(SessionKeychain.outcome(status: errSecSuccess, data: Data("junk".utf8)), .none)
    let data = try! JSONEncoder().encode(session)
    XCTAssertEqual(SessionKeychain.outcome(status: errSecSuccess, data: data), .session(session))
  }

  func testSigningOutUnregistersTheDeviceFromApnsAtOnce() async {
    let hang = HangingTeardown()
    let system = FakePushSystem(status: .authorized)
    let model = makeModel(teardown: hang, store: FakeSessionStore(session: session), system: system)
    XCTAssertEqual(system.unregistrations, 0)

    await model.signOut()

    XCTAssertEqual(system.unregistrations, 1)
    XCTAssertNil(model.session)
    while hang.calls == 0 { await Task.yield() }
    hang.finish(false)
    await model.teardownTask?.value
  }

  func testSigningOutCompletesLocallyWhileTheServerHangs() async {
    let hang = HangingTeardown()
    let store = FakeSessionStore(session: session)
    let model = makeModel(teardown: hang, store: store)
    XCTAssertNotNil(model.session)

    await model.signOut()

    XCTAssertNil(model.session)
    XCTAssertEqual(model.phase, .signedOut(notice: nil))
    XCTAssertNil(store.session)
    XCTAssertNil(model.push.binding)

    while hang.calls == 0 { await Task.yield() }
    hang.finish(false)
    await model.teardownTask?.value
    XCTAssertEqual(model.phase, .signedOut(notice: PhoneText.signOutNotConfirmed))
  }

  func testAStaleUnauthorizedAnswerDoesNotSignOutTheNextAccount() async {
    let hang = HangingTeardown()
    let model = makeModel(teardown: hang, store: FakeSessionStore(session: session))
    let first = model.loginRevision
    await model.signOut()
    let next = AuthSession(
      origin: "https://agnes.example.com", token: "other", tokenID: "tok-2", email: "b@example.com",
      expiresAt: nil)
    model.adopt(next)

    model.expireIfCurrent(first)
    XCTAssertEqual(model.session, next)

    model.expireIfCurrent(model.loginRevision)
    XCTAssertEqual(model.phase, .signedOut(notice: PhoneText.sessionExpired))
    while hang.calls == 0 { await Task.yield() }
    hang.finish(true)
    await model.teardownTask?.value
  }

  func testALateUnauthorizedAnswerForTheOldTokenKeepsTheNewAccount() async {
    let hang = HangingTeardown()
    let model = makeModel(teardown: hang, store: FakeSessionStore(session: session))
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
    let model = makeModel(teardown: hang, store: FakeSessionStore(session: session))

    model.expire(rejecting: model.api!)

    XCTAssertEqual(model.phase, .signedOut(notice: PhoneText.sessionExpired))
    XCTAssertEqual(hang.calls, 0)
    XCTAssertNil(model.teardownTask)
  }
}
