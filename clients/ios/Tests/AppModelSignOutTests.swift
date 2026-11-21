import XCTest

@testable import AgnesPhone

final class FakeSessionStore: SessionStoring {
  var session: AuthSession?
  private(set) var wipes = 0

  init(session: AuthSession?) {
    self.session = session
  }

  func load() -> AuthSession? { session }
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

  private func makeModel(teardown: HangingTeardown, store: FakeSessionStore) -> AppModel {
    let push = PushRegistrar(
      system: FakePushSystem(status: .authorized), makeBackend: { _ in FakePushBackend() },
      store: FakePushStore(), environment: "sandbox",
      defaults: UserDefaults(suiteName: "AppModelSignOutTests-\(UUID().uuidString)")!)
    return AppModel(
      push: push, reconciler: NotificationReconciler(tray: FakeTray()), sessions: store,
      teardown: { _, _ in await teardown.run() })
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

  func testAnExpiredLoginDoesNotCallTheServer() {
    let hang = HangingTeardown()
    let model = makeModel(teardown: hang, store: FakeSessionStore(session: session))

    model.expire()

    XCTAssertEqual(model.phase, .signedOut(notice: PhoneText.sessionExpired))
    XCTAssertEqual(hang.calls, 0)
    XCTAssertNil(model.teardownTask)
  }
}
