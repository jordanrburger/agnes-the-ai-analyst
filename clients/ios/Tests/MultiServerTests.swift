import AgnesCore
import XCTest

@testable import AgnesPhone

final class FakeSecureItems: SecureItems {
  var stored: [String: [String: Data]] = [:]
  var locked = false
  var failsWrites = false

  func read(service: String, account: String) -> KeychainRead {
    if locked { return .unavailable }
    return stored[service]?[account].map(KeychainRead.data) ?? .none
  }

  func readAll(service: String) -> KeychainList {
    if locked { return .unavailable }
    return .items(stored[service] ?? [:])
  }

  func write(service: String, account: String, data: Data) -> Bool {
    guard !failsWrites else { return false }
    stored[service, default: [:]][account] = data
    return true
  }

  func delete(service: String, account: String) {
    stored[service]?[account] = nil
  }
}

final class AccountStoreMigrationTests: XCTestCase {
  private let session = AuthSession(
    origin: "https://agnes.example.com", token: "secret", tokenID: "tok-1", email: "a@example.com", expiresAt: nil)
  private var defaults: UserDefaults!

  override func setUp() {
    super.setUp()
    defaults = UserDefaults(suiteName: "AccountStoreMigrationTests-\(UUID().uuidString)")
  }

  private func legacy(_ items: FakeSecureItems, binding: PushBinding?) {
    items.stored[KeychainLayout.legacyService] = [KeychainLayout.legacySession: try! JSONEncoder().encode(session)]
    if let binding {
      items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacyBinding] = try! JSONEncoder().encode(binding)
    }
  }

  private let binding = PushBinding(
    id: "dev-1", generation: 2, origin: "https://agnes.example.com", tokenID: "tok-1", environment: "production")

  func testTheSingleSignInMovesOverWithoutSigningOutOrLosingItsPushBinding() {
    let items = FakeSecureItems()
    legacy(items, binding: binding)
    let store = AccountStore(items: items, defaults: defaults)

    guard case .accounts(let accounts, let selected) = store.load() else { return XCTFail("expected accounts") }

    XCTAssertEqual(accounts.map(\.session), [session])
    XCTAssertFalse(accounts[0].credential.isEmpty)
    XCTAssertEqual(selected, session.origin)
    XCTAssertEqual(PushBindingKeychain(items: items).load(origin: session.origin), binding)
    XCTAssertNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacySession])
    XCTAssertNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacyBinding])

    guard case .accounts(let again, let selectedAgain) = store.load() else { return XCTFail("expected accounts") }
    XCTAssertEqual(again, accounts)
    XCTAssertEqual(selectedAgain, session.origin)
  }

  func testALockedKeychainStaysDistinctFromNoAccount() {
    let items = FakeSecureItems()
    legacy(items, binding: binding)
    items.locked = true
    XCTAssertEqual(AccountStore(items: items, defaults: defaults).load(), .unavailable)
    items.locked = false
    guard case .accounts(let accounts, _) = AccountStore(items: items, defaults: defaults).load() else {
      return XCTFail("expected accounts")
    }
    XCTAssertEqual(accounts.map(\.session), [session])

    let empty = FakeSecureItems()
    let fresh = UserDefaults(suiteName: "AccountStoreMigrationTests-\(UUID().uuidString)")!
    XCTAssertEqual(AccountStore(items: empty, defaults: fresh).load(), .accounts([], selected: nil))
  }

  func testAFailedWriteKeepsTheOldItemsForTheNextLaunch() {
    let items = FakeSecureItems()
    legacy(items, binding: binding)
    items.failsWrites = true

    guard case .accounts(let accounts, _) = AccountStore(items: items, defaults: defaults).load() else {
      return XCTFail("expected accounts")
    }

    XCTAssertEqual(accounts.map(\.session), [session])
    XCTAssertNotNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacySession])
    XCTAssertNotNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacyBinding])
  }

  func testABindingOfAnotherServerIsNotCarriedOver() {
    let items = FakeSecureItems()
    let foreign = PushBinding(
      id: "dev-9", generation: 1, origin: "https://other.example.com", tokenID: "tok-1", environment: "sandbox")
    legacy(items, binding: foreign)

    _ = AccountStore(items: items, defaults: defaults).load()

    XCTAssertNil(PushBindingKeychain(items: items).load(origin: session.origin))
    XCTAssertNil(PushBindingKeychain(items: items).load(origin: foreign.origin))
    XCTAssertNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacyBinding])
  }

  func testRemovingOneAccountKeepsTheOthers() {
    let items = FakeSecureItems()
    let store = AccountStore(items: items, defaults: defaults)
    let first = Account.signedIn(session)
    let second = Account.signedIn(
      AuthSession(origin: "https://b.example.com", token: "t2", tokenID: "tok-2", email: "a@example.com", expiresAt: nil))
    XCTAssertTrue(store.save(first))
    XCTAssertTrue(store.save(second))
    store.select(first.origin)

    store.remove(origin: first.origin)

    XCTAssertEqual(store.load(), .accounts([second], selected: nil))
  }
}

@MainActor
final class MultiServerTests: XCTestCase {
  private let originA = "https://a.example.com"
  private let originB = "https://b.example.com"
  private let token = Data(repeating: 0xAB, count: 32)

  private func session(_ origin: String, tokenID: String) -> AuthSession {
    AuthSession(origin: origin, token: "secret-\(tokenID)", tokenID: tokenID, email: "a@example.com", expiresAt: nil)
  }

  private struct Harness {
    let model: AppModel
    let system: FakePushSystem
    let tray: FakeTray
    let backends: [String: FakePushBackend]
    let store: FakeAccountStore
  }

  private func makeHarness(
    teardown: HangingTeardown = HangingTeardown(),
    counts: [String: FakeNeedsYouBackend] = [:]
  ) async -> Harness {
    let backendA = FakePushBackend()
    backendA.results = [.success(PushRegistration(id: "dev-a", generation: 1))]
    let backendB = FakePushBackend()
    backendB.results = [.success(PushRegistration(id: "dev-b", generation: 5))]
    let backends = [originA: backendA, originB: backendB]
    let system = FakePushSystem(status: .authorized)
    let tray = FakeTray()
    let push = PushRegistrar(
      system: system, makeBackend: { backends[$0.origin] }, store: FakePushStore(), environment: "sandbox",
      defaults: UserDefaults(suiteName: "MultiServerTests-\(UUID().uuidString)")!, sleep: { _ in })
    let store = FakeAccountStore(
      sessions: [session(originA, tokenID: "tok-a"), session(originB, tokenID: "tok-b")], selected: originA)
    let fallback = FakeNeedsYouBackend(newCount: 0)
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray), accounts: store,
      teardown: { _, _ in await teardown.run() },
      needsYouBackend: { api in counts[api.origin.absoluteString] ?? fallback })
    push.receive(deviceToken: token)
    await push.waitForRegistration()
    return Harness(model: model, system: system, tray: tray, backends: backends, store: store)
  }

  func testEveryAccountRegistersAndAPushIsRoutedOnlyByAnExactActiveBinding() async {
    let harness = await makeHarness()
    let push = harness.model.push

    XCTAssertEqual(push.bindings[originA]?.id, "dev-a")
    XCTAssertEqual(push.bindings[originB]?.id, "dev-b")
    XCTAssertEqual(push.target(registrationID: "dev-b", generation: 5)?.origin, originB)
    XCTAssertEqual(push.target(registrationID: "dev-a", generation: 1)?.origin, originA)
    XCTAssertNil(push.target(registrationID: "dev-b", generation: 4))
    XCTAssertNil(push.target(registrationID: "dev-unknown", generation: 1))

    XCTAssertFalse(harness.model.presentAlert(PushPayload(sessionID: "s", registrationID: "dev-b", generation: 4)))
    harness.model.setSessionVisible("s-a", true)
    XCTAssertFalse(harness.model.presentAlert(PushPayload(sessionID: "s-a", registrationID: "dev-a", generation: 1)))
    XCTAssertTrue(harness.model.presentAlert(PushPayload(sessionID: "s-a", registrationID: "dev-b", generation: 5)))
    XCTAssertEqual(harness.model.session?.origin, originA)
  }

  func testANewDeviceTokenReRegistersWithEveryServerIndependently() async {
    let harness = await makeHarness()
    harness.backends[originB]?.results = [.failure(.transport("offline")), .success(PushRegistration(id: "dev-b", generation: 6))]
    harness.backends[originA]?.results = [.success(PushRegistration(id: "dev-a", generation: 2))]

    harness.model.push.receive(deviceToken: Data(repeating: 0xCD, count: 32))
    await harness.model.push.waitForRegistration()

    XCTAssertEqual(harness.model.push.bindings[originA]?.generation, 2)
    XCTAssertEqual(harness.model.push.bindings[originB]?.generation, 6)
  }

  func testSigningOutOneServerKeepsPushForTheOthers() async {
    let hang = HangingTeardown()
    let harness = await makeHarness(teardown: hang)
    harness.tray.cards = [
      DeliveredCard(identifier: "a1", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-a", generation: 1),
      DeliveredCard(identifier: "b1", sessionID: "s2", requestID: "r2", kind: "approval", registrationID: "dev-b", generation: 5),
    ]

    await harness.model.signOut()

    XCTAssertEqual(harness.model.session?.origin, originB)
    XCTAssertEqual(harness.model.accounts.map(\.origin), [originB])
    XCTAssertNil(harness.model.push.target(registrationID: "dev-a", generation: 1))
    XCTAssertNotNil(harness.model.push.target(registrationID: "dev-b", generation: 5))
    XCTAssertEqual(harness.system.unregistrations, 0)
    XCTAssertEqual(harness.system.clearedDelivered, 0)

    while hang.calls == 0 { await Task.yield() }
    hang.finish(true)
    await harness.model.teardownTask?.value
    XCTAssertEqual(harness.tray.cards.map(\.identifier), ["b1"])
  }

  func testAnOldTeardownOrUnauthorizedAnswerNeverTouchesTheNextSignInOfTheSameServer() async {
    let hang = HangingTeardown()
    let harness = await makeHarness(teardown: hang)
    let old = harness.model.selectedAccount!
    await harness.model.signOut()
    harness.backends[originA]?.results = [.success(PushRegistration(id: "dev-a", generation: 2))]
    harness.model.adopt(session(originA, tokenID: "tok-a2"))
    await harness.model.push.waitForRegistration()
    harness.tray.cards = [
      DeliveredCard(identifier: "a-old", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-a", generation: 1),
      DeliveredCard(identifier: "a-new", sessionID: "s1", requestID: "r2", kind: "approval", registrationID: "dev-a", generation: 2),
    ]

    harness.model.expire(origin: old.origin, credential: old.credential)
    harness.model.expire(rejecting: AgnesAPI(origin: URL(string: originA)!, token: old.session.token))
    while hang.calls == 0 { await Task.yield() }
    hang.finish(true)
    await harness.model.teardownTask?.value

    XCTAssertEqual(harness.model.session?.tokenID, "tok-a2")
    XCTAssertEqual(harness.model.push.bindings[originA]?.generation, 2)
    XCTAssertEqual(harness.tray.cards.map(\.identifier), ["a-new"])
  }

  func testABackgroundUnauthorizedAnswerExpiresOnlyThatServer() async {
    let harness = await makeHarness()
    let selectedRevision = harness.model.loginRevision
    harness.backends[originB]?.results = [.failure(.unauthorized)]

    harness.model.push.receive(deviceToken: Data(repeating: 0xEF, count: 32))
    await harness.model.push.waitForRegistration()

    XCTAssertEqual(harness.model.accounts.map(\.origin), [originA])
    XCTAssertEqual(harness.model.session?.origin, originA)
    XCTAssertEqual(harness.model.loginRevision, selectedRevision)
    XCTAssertEqual(harness.store.removals, [originB])
  }

  func testTheIconBadgeIsTheSumOfEveryServersLatestKnownCount() async {
    let countA = FakeNeedsYouBackend(newCount: 4)
    let countB = FakeNeedsYouBackend(newCount: 2)
    let harness = await makeHarness(counts: [originA: countA, originB: countB])
    harness.model.tab = .agents

    await harness.model.refreshNeedsYou()
    XCTAssertEqual(harness.tray.badge, 4)
    await harness.model.refreshOtherCounts()
    XCTAssertEqual(harness.tray.badge, 6)
    XCTAssertEqual(harness.model.counts, [originA: 4, originB: 2])
    XCTAssertEqual(harness.model.needsYou.count, 4)
    let callsB = await countB.calls
    XCTAssertEqual(callsB, ["count"])

    harness.model.select(originB)
    XCTAssertEqual(harness.model.session?.origin, originB)
    XCTAssertEqual(harness.model.needsYou.count, 0)

    harness.model.expire(rejecting: AgnesAPI(origin: URL(string: originA)!, token: "secret-tok-a"))
    XCTAssertEqual(harness.tray.badge, 2)
  }

  func testBadgeTotalIgnoresServersThatAreNoLongerSignedIn() {
    XCTAssertEqual(BadgeTotal.sum([originA: 3, originB: 4, "https://gone.example.com": 9], accounts: [originA, originB]), 7)
    XCTAssertEqual(BadgeTotal.sum([originA: -2], accounts: [originA, originB]), 0)
    XCTAssertEqual(BadgeTotal.sum([:], accounts: []), 0)
  }

  func testSwitchingDropsTheOldAccountsViewCallbacks() async {
    let harness = await makeHarness()
    let model = harness.model
    let report = model.visibilityReporter()
    model.setNeedsYouListShowing(true, revision: model.loginRevision)
    let oldRevision = model.loginRevision

    model.select(originB)
    report("s-old", true)
    model.setNeedsYouListShowing(true, revision: model.loginRevision)
    model.setNeedsYouListShowing(false, revision: oldRevision)

    XCTAssertNil(model.visibleSessionID)
    XCTAssertTrue(model.needsYouListShowing)
  }

  func testALinkOpensInTheAccountOfItsServer() async {
    let harness = await makeHarness()
    let model = harness.model
    let apiB = AgnesAPI(origin: URL(string: originB)!, token: "secret-tok-b")
    model.noteReaderURL("https://reader.b.example.com/p/s1", from: apiB)

    let onB = model.linkTarget(for: URL(string: "https://b.example.com/artifacts/art_1")!)
    XCTAssertEqual(onB?.account.origin, originB)
    XCTAssertEqual(onB?.link, ArtifactLink(ref: .id("art_1")))
    let reader = model.linkTarget(for: URL(string: "https://reader.b.example.com/p/s2")!)
    XCTAssertEqual(reader?.account.origin, originB)
    XCTAssertEqual(reader?.link, ArtifactLink(ref: .share("s2")))
    XCTAssertNil(model.linkTarget(for: URL(string: "https://unknown.example.com/p/s3")!))
  }

  func testLinkAccountResolution() {
    let accounts = [originA, originB]
    XCTAssertEqual(LinkAccounts.origin(for: URL(string: "https://a.example.com/a/red-fox")!, accounts: accounts, readerHosts: [:]), originA)
    XCTAssertEqual(LinkAccounts.origin(for: URL(string: "https://B.example.com:443/p/s1")!, accounts: accounts, readerHosts: [:]), originB)
    XCTAssertNil(LinkAccounts.origin(for: URL(string: "https://a.example.com:8443/artifacts/x")!, accounts: accounts, readerHosts: [:]))
    XCTAssertNil(LinkAccounts.origin(for: URL(string: "http://a.example.com/artifacts/x")!, accounts: accounts, readerHosts: [:]))
    XCTAssertNil(LinkAccounts.origin(for: URL(string: "https://reader.example.com/p/s1")!, accounts: accounts, readerHosts: [:]))
    XCTAssertEqual(
      LinkAccounts.origin(
        for: URL(string: "https://reader.example.com/p/s1")!, accounts: accounts,
        readerHosts: [originB: ["reader.example.com"]]),
      originB)
    XCTAssertNil(
      LinkAccounts.origin(
        for: URL(string: "https://reader.example.com/p/s1")!, accounts: accounts,
        readerHosts: [originA: ["reader.example.com"], originB: ["reader.example.com"]]))
    XCTAssertNil(
      LinkAccounts.origin(
        for: URL(string: "https://reader.example.com/artifacts/x")!, accounts: accounts,
        readerHosts: [originB: ["reader.example.com"]]))
    XCTAssertEqual(
      LinkAccounts.origin(for: URL(string: "https://reader.example.com/p/s1")!, accounts: [originA], readerHosts: [:]),
      originA)
  }
}
