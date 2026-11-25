import AgnesCore
import XCTest

@testable import AgnesPhone

final class FakeSecureItems: SecureItems {
  var stored: [String: [String: Data]] = [:]
  var locked = false
  var failingService: String?
  var lockedService: String?

  func read(service: String, account: String) -> KeychainRead {
    if locked || service == lockedService { return .unavailable }
    return stored[service]?[account].map(KeychainRead.data) ?? .none
  }

  func readAll(service: String) -> KeychainList {
    if locked { return .unavailable }
    return .items(stored[service] ?? [:])
  }

  func write(service: String, account: String, data: Data) -> Bool {
    guard service != failingService else { return false }
    stored[service, default: [:]][account] = data
    return true
  }

  func delete(service: String, account: String) {
    guard service != lockedService else { return }
    stored[service]?[account] = nil
  }
}

final class AccountStoreMigrationTests: XCTestCase {
  private let session = AuthSession(
    origin: "https://agnes.example.com", token: "secret", tokenID: "tok-1", email: "a@example.com", expiresAt: nil)
  private let binding = PushBinding(
    id: "dev-1", generation: 2, origin: "https://agnes.example.com", tokenID: "tok-1", environment: "production")

  private func legacyItems() -> FakeSecureItems {
    let items = FakeSecureItems()
    items.stored[KeychainLayout.legacyService] = [
      KeychainLayout.legacySession: try! JSONEncoder().encode(session),
      KeychainLayout.legacyBinding: try! JSONEncoder().encode(binding),
    ]
    return items
  }

  private func defaults() -> UserDefaults {
    UserDefaults(suiteName: "AccountStoreMigrationTests-\(UUID().uuidString)")!
  }

  func testTheSingleSignInMovesOverWithoutSigningOutOrLosingItsPushBinding() {
    let items = legacyItems()
    let store = AccountStore(items: items, defaults: defaults())

    guard case .accounts(let accounts, let selected) = store.load() else { return XCTFail("expected accounts") }

    XCTAssertEqual(accounts.map(\.session), [session])
    XCTAssertEqual(selected, session.origin)
    XCTAssertEqual(PushBindingKeychain(items: items).load(origin: session.origin), binding)
    XCTAssertNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacySession])
    XCTAssertNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacyBinding])
    XCTAssertEqual(store.load(), .accounts(accounts, selected: session.origin))
  }

  func testAFailedMigrationKeepsTheOldItemsInUseAndSignOutRemovesThemForGood() {
    let items = legacyItems()
    items.failingService = KeychainLayout.bindingService
    let store = AccountStore(items: items, defaults: defaults())

    guard case .accounts(let accounts, _) = store.load() else { return XCTFail("expected accounts") }

    XCTAssertEqual(accounts, [AccountStore.legacyAccount(session)])
    XCTAssertNil(items.stored[KeychainLayout.accountService]?[session.origin])
    XCTAssertEqual(PushBindingKeychain(items: items).load(origin: session.origin), binding)
    XCTAssertEqual(store.load(), .accounts(accounts, selected: session.origin))

    store.remove(origin: session.origin)
    PushBindingKeychain(items: items).wipe(origin: session.origin)

    XCTAssertEqual(store.load(), .accounts([], selected: nil))
    XCTAssertNil(PushBindingKeychain(items: items).load(origin: session.origin))
  }

  func testASignOutWhileTheOldItemIsLockedDoesNotBringTheAccountBack() {
    let items = legacyItems()
    items.failingService = KeychainLayout.bindingService
    let store = AccountStore(items: items, defaults: defaults())
    guard case .accounts(let accounts, _) = store.load() else { return XCTFail("expected accounts") }
    XCTAssertEqual(accounts.map(\.origin), [session.origin])

    items.lockedService = KeychainLayout.legacyService
    store.remove(origin: session.origin)
    XCTAssertNotNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacySession])
    items.lockedService = nil

    XCTAssertEqual(store.load(), .accounts([], selected: nil))
    XCTAssertNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacySession])
    XCTAssertNil(items.stored[KeychainLayout.legacyService]?[KeychainLayout.legacyBinding])
  }
}

@MainActor
final class MultiServerTests: XCTestCase {
  private let originA = "https://a.invalid"
  private let originB = "https://b.invalid"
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
    let pending: FakePendingStore
  }

  private func makeHarness(
    teardown: HangingTeardown = HangingTeardown(), counts: [String: FakeNeedsYouBackend] = [:],
    bindings: FakePushStore = FakePushStore(), locked: Bool = false, register: Bool = true,
    readerOrigin: @escaping (AgnesAPI) async -> ReaderOriginOutcome = { _ in .found(nil) },
    scripted: AppModel.Teardown? = nil, clock: TestClock = TestClock()
  ) async -> Harness {
    let backendA = FakePushBackend()
    backendA.results = [.success(PushRegistration(id: "dev-a", generation: 1))]
    let backendB = FakePushBackend()
    backendB.results = [.success(PushRegistration(id: "dev-b", generation: 5))]
    let backends = [originA: backendA, originB: backendB]
    let system = FakePushSystem(status: .authorized)
    let tray = FakeTray()
    let push = PushRegistrar(
      system: system, makeBackend: { backends[$0.origin] }, store: bindings, environment: "sandbox",
      defaults: UserDefaults(suiteName: "MultiServerTests-\(UUID().uuidString)")!, sleep: { _ in })
    let store = FakeAccountStore(
      sessions: [session(originA, tokenID: "tok-a"), session(originB, tokenID: "tok-b")], selected: originA)
    store.locked = locked
    let fallback = FakeNeedsYouBackend(newCount: 0)
    let pending = FakePendingStore()
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray), accounts: store,
      teardown: scripted ?? { _, _ in TeardownResult(confirmed: await teardown.run()) },
      needsYouBackend: { api in counts[api.origin.absoluteString] ?? fallback },
      readerOrigin: readerOrigin, pendingUnregisters: pending, now: { clock.date })
    if register {
      push.receive(deviceToken: token)
      await push.waitForRegistration()
    }
    return Harness(model: model, system: system, tray: tray, backends: backends, store: store, pending: pending)
  }

  func testAPushIsRoutedOnlyByAnExactActiveBinding() async {
    let push = await makeHarness().model.push

    XCTAssertEqual(push.target(registrationID: "dev-b", generation: 5)?.origin, originB)
    XCTAssertEqual(push.target(registrationID: "dev-a", generation: 1)?.origin, originA)
    XCTAssertNil(push.target(registrationID: "dev-b", generation: 4))
    XCTAssertNil(push.target(registrationID: "dev-unknown", generation: 1))
  }

  func testAnUnresolvedArtifactLinkIsHandedBackInsteadOfOpeningOutside() async {
    let model = await makeHarness().model
    let known = URL(string: "\(originA)/artifacts/art_1")!
    let unknown = URL(string: "https://elsewhere.example.com/artifacts/art_1")!
    for url in [known, unknown] {
      let opener = ArtifactLinkOpener(resolve: { _, _ in throw APIError.transport("offline") })
      let handedBack = expectation(description: url.absoluteString)
      var received: URL?
      opener.open(url, app: model, push: { _ in XCTFail("pushed") }) {
        received = $0
        handedBack.fulfill()
      }
      await fulfillment(of: [handedBack], timeout: 5)
      XCTAssertEqual(received, url)
      XCTAssertFalse(opener.resolving)
    }
  }

  func testAResolvedOrCancelledArtifactLinkNeverLeavesTheApp() async {
    let model = await makeHarness().model
    let url = URL(string: "\(originA)/artifacts/art_1")!
    let route = ArtifactRoute(id: "art_1", title: "Plan")
    let pushed = expectation(description: "pushed")
    let opener = ArtifactLinkOpener(resolve: { _, _ in route })
    opener.open(url, app: model, push: { _ in pushed.fulfill() }) { _ in XCTFail("left the app") }
    await fulfillment(of: [pushed], timeout: 5)

    let cancelled = ArtifactLinkOpener(resolve: { _, _ in throw APIError.transport("offline") })
    cancelled.open(url, app: model, push: { _ in XCTFail("pushed") }) { _ in XCTFail("left the app") }
    cancelled.cancel()
    for _ in 0..<50 { await Task.yield() }
    XCTAssertFalse(cancelled.resolving)
  }

  func testSwitchingServersDropsUnsentDraftsAndAnOldConversationCannotBringThemBack() async {
    let model = await makeHarness().model
    let old = ConversationModel(
      sessionID: "s1", readTarget: .main(agentSlug: "analyst"), api: FakeServer(), onUnauthorized: {},
      onRead: { _, _ in }, drafts: model.drafts)
    old.draft = "for server A"

    model.select(originB)
    old.draft = "still typing"

    XCTAssertNil(model.drafts.open("s1").restored)
  }

  func testWorkOfAnotherAccountGetsNoDraftsAndAReturnDoesNotReviveItsStore() async {
    let model = await makeHarness().model
    let api = model.api!
    let started = model.drafts(for: api)
    XCTAssertNotNil(started)

    model.select(originB)
    XCTAssertNil(model.drafts(for: api))
    XCTAssertFalse(model.drafts === started)

    model.select(originA)
    XCTAssertNotNil(model.drafts(for: api))
    XCTAssertFalse(model.drafts === started)
  }

  func testSigningOutOneServerKeepsPushForTheOthers() async {
    let hang = HangingTeardown()
    let harness = await makeHarness(teardown: hang)
    harness.tray.cards = [
      DeliveredCard(
        identifier: "a1", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-a", generation: 1),
      DeliveredCard(
        identifier: "b1", sessionID: "s2", requestID: "r2", kind: "approval", registrationID: "dev-b", generation: 5),
    ]

    await harness.model.signOut()

    XCTAssertEqual(harness.model.session?.origin, originB)
    XCTAssertNil(harness.model.push.target(registrationID: "dev-a", generation: 1))
    XCTAssertNotNil(harness.model.push.target(registrationID: "dev-b", generation: 5))
    XCTAssertEqual(harness.system.unregistrations, 0)
    XCTAssertEqual(harness.system.clearedDelivered, 0)
    while hang.calls == 0 { await Task.yield() }
    hang.finish(true)
    await harness.model.teardownTask?.value
    XCTAssertEqual(harness.tray.cards.map(\.identifier), ["b1"])
  }

  func testAnUpdatingServerStaysSignedInIsItsOwnAndIsForgottenOnSignOut() async throws {
    let harness = await makeHarness()
    harness.model.adopt(session(originB, tokenID: "tok-b"))
    harness.model.select(originA)
    let accountA = try XCTUnwrap(harness.model.selectedAccount)
    harness.model.heard(.updating(retryAfter: 15), from: accountA, started: .now)
    XCTAssertTrue(harness.model.servers.isAway(originA))
    harness.model.select(originB)
    XCTAssertEqual(harness.model.accounts.count, 2)
    XCTAssertFalse(harness.model.servers.isAway(harness.model.session?.origin))
    harness.model.select(originA)
    XCTAssertTrue(harness.model.servers.isAway(harness.model.session?.origin))
    harness.model.expire(rejecting: try XCTUnwrap(harness.model.api))
    XCTAssertFalse(harness.model.servers.isAway(originA))
    harness.model.heard(.updating(retryAfter: 15), from: accountA, started: .now)
    XCTAssertFalse(harness.model.servers.isAway(originA))
  }

  func testALate401ExpiresTheAccountThatAskedAndNotTheOneOnScreen() async throws {
    let harness = await makeHarness()
    harness.model.adopt(session(originB, tokenID: "tok-b"))
    harness.model.select(originA)
    let rejected = harness.model.rejection(of: try XCTUnwrap(harness.model.api))
    harness.model.select(originB)
    rejected()
    XCTAssertEqual(harness.model.session?.origin, originB)
    XCTAssertEqual(harness.model.accounts.map(\.origin), [originB])
  }

  func testARenewedSignInWithTheSameRegistrationAndGenerationKeepsItsNewAlerts() async {
    let hang = HangingTeardown()
    let harness = await makeHarness(teardown: hang)
    let old = harness.model.selectedAccount!
    await harness.model.signOut()
    harness.backends[originA]?.results = [.success(PushRegistration(id: "dev-a", generation: 1))]
    harness.model.adopt(session(originA, tokenID: "tok-a2"))
    await harness.model.push.waitForRegistration()
    harness.tray.cards = [
      DeliveredCard(
        identifier: "a-old", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-a", generation: 0),
      DeliveredCard(
        identifier: "a-new", sessionID: "s1", requestID: "r2", kind: "approval", registrationID: "dev-a", generation: 1),
    ]

    harness.model.expire(origin: old.origin, credential: old.credential)
    harness.model.expire(rejecting: AgnesAPI(origin: URL(string: originA)!, token: old.session.token))
    while hang.calls == 0 { await Task.yield() }
    hang.finish(false)
    await harness.model.teardownTask?.value

    XCTAssertEqual(harness.model.session?.tokenID, "tok-a2")
    XCTAssertEqual(harness.model.push.bindings[originA]?.generation, 1)
    XCTAssertEqual(harness.tray.cards.map(\.identifier), ["a-new"])
    XCTAssertNil(harness.model.notice)
  }

  func testAnOfflineSignOutBacksOffAndRetriesUntilTheServerStopsPushing() async {
    let script = TeardownScript([
      TeardownResult(deviceRemoved: false, revoked: false, retryAfter: 120),
      TeardownResult(deviceRemoved: true, revoked: false),
    ])
    let clock = TestClock()
    let harness = await makeHarness(scripted: { session, binding in await script.run(session, binding) }, clock: clock)
    await harness.model.signOut()
    await harness.model.teardownTask?.value
    XCTAssertEqual(harness.pending.records.values.first?.nextAttempt, clock.date.addingTimeInterval(120))
    XCTAssertNil(harness.model.push.target(registrationID: "dev-a", generation: 1))

    harness.tray.cards = [
      DeliveredCard(
        identifier: "a1", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-a", generation: 1),
      DeliveredCard(
        identifier: "b1", sessionID: "s2", requestID: "r2", kind: "approval", registrationID: "dev-b", generation: 5),
    ]
    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()
    let early = await script.calls
    XCTAssertEqual(early.count, 1)
    XCTAssertEqual(harness.tray.cards.map(\.identifier), ["b1"])

    clock.date += 121
    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()
    XCTAssertEqual(harness.pending.records.values.first?.pushesStopped, true)

    clock.date += 3600
    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()

    XCTAssertTrue(harness.pending.records.isEmpty)
    let calls = await script.calls
    XCTAssertEqual(calls, ["tok-a:dev-a", "tok-a:dev-a", "tok-a:-"])
  }

  func testRemovingTheDeviceRetiresItsCardsButKeepsTheRevocationUntilConfirmed() async {
    let script = TeardownScript([TeardownResult(deviceRemoved: true, revoked: false)])
    let clock = TestClock()
    let harness = await makeHarness(scripted: { session, binding in await script.run(session, binding) }, clock: clock)
    harness.tray.cards = [
      DeliveredCard(
        identifier: "a1", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-a", generation: 1),
      DeliveredCard(
        identifier: "b1", sessionID: "s2", requestID: "r2", kind: "approval", registrationID: "dev-b", generation: 5),
    ]

    await harness.model.signOut()
    await harness.model.teardownTask?.value
    await harness.model.waitForSweeps()

    XCTAssertEqual(harness.tray.cards.map(\.identifier), ["b1"])
    XCTAssertEqual(harness.pending.records.count, 1)
    XCTAssertEqual(harness.model.notice, PhoneText.signOutNotConfirmed)

    clock.date += 31
    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()
    XCTAssertTrue(harness.pending.records.isEmpty)
  }

  func testASignOutWithoutAPushBindingRetriesTheRevocationAfterALaterLaunch() async {
    let script = TeardownScript([TeardownResult(deviceRemoved: true, revoked: false)])
    let clock = TestClock()
    let harness = await makeHarness(
      register: false, scripted: { session, binding in await script.run(session, binding) }, clock: clock)

    await harness.model.signOut()
    await harness.model.teardownTask?.value
    await harness.model.waitForSweeps()
    XCTAssertEqual(harness.pending.loadAll().map(\.session.tokenID), ["tok-a"])

    clock.date += 31
    let relaunched = AppModel(
      push: PushRegistrar(
        system: harness.system, makeBackend: { _ in FakePushBackend() }, store: FakePushStore(),
        environment: "sandbox", defaults: UserDefaults(suiteName: "MultiServerTests-\(UUID().uuidString)")!),
      reconciler: NotificationReconciler(tray: harness.tray), accounts: harness.store,
      teardown: { session, binding in await script.run(session, binding) }, readerOrigin: { _ in .found(nil) },
      pendingUnregisters: harness.pending, now: { clock.date })
    await relaunched.retryPendingUnregisters()
    await relaunched.waitForSweeps()

    XCTAssertTrue(harness.pending.records.isEmpty)
    let calls = await script.calls
    XCTAssertEqual(calls, ["tok-a:-", "tok-a:-"])
  }

  func testPendingRevocationStopsWhenTheTokenExpires() async {
    let script = TeardownScript([])
    let clock = TestClock()
    let harness = await makeHarness(scripted: { session, binding in await script.run(session, binding) }, clock: clock)
    let stale = AuthSession(
      origin: originA, token: "secret-old", tokenID: "tok-old", email: "a@example.com",
      expiresAt: "2020-01-01T00:00:00Z")
    _ = harness.pending.save(PendingUnregister(session: stale, binding: nil))

    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()

    XCTAssertTrue(harness.pending.records.isEmpty)
    let calls = await script.calls
    XCTAssertEqual(calls, [])
  }

  func testARevocationWithoutAnExpiryIsAbandonedNinetyDaysAfterItFirstFailed() async {
    let failed = TeardownResult(deviceRemoved: true, revoked: false)
    let script = TeardownScript([failed, failed])
    let clock = TestClock()
    let harness = await makeHarness(scripted: { session, binding in await script.run(session, binding) }, clock: clock)
    _ = harness.pending.save(PendingUnregister(session: session(originA, tokenID: "tok-old"), binding: nil))
    let started = clock.date

    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()
    clock.date += 89 * 86_400
    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()
    XCTAssertEqual(harness.pending.loadAll().map(\.firstFailed), [started])

    clock.date += 86_400
    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()
    XCTAssertTrue(harness.pending.records.isEmpty)
    let calls = await script.calls
    XCTAssertEqual(calls.count, 2)
  }

  func testSigningInAgainKeepsTheNewTokenWhileTheOldOneIsStillRevoked() async {
    let failed = TeardownResult(deviceRemoved: false, revoked: false)
    let script = TeardownScript([failed])
    let clock = TestClock()
    let harness = await makeHarness(scripted: { session, binding in await script.run(session, binding) }, clock: clock)
    await harness.model.signOut()
    await harness.model.teardownTask?.value

    harness.backends[originA]?.results = [.success(PushRegistration(id: "dev-a", generation: 2))]
    harness.model.adopt(session(originA, tokenID: "tok-a2"))
    await harness.model.push.waitForRegistration()
    clock.date += 31
    await harness.model.retryPendingUnregisters()
    await harness.model.waitForSweeps()

    XCTAssertTrue(harness.pending.records.isEmpty)
    XCTAssertEqual(harness.model.session?.tokenID, "tok-a2")
    XCTAssertEqual(harness.model.push.bindings[originA]?.generation, 2)
    let calls = await script.calls
    XCTAssertEqual(calls, ["tok-a:dev-a", "tok-a:dev-a"])
  }

  func testAReplacedSignInKeepsRetryingToRevokeItsOldToken() async {
    let script = TeardownScript([TeardownResult(deviceRemoved: true, revoked: false)])
    let harness = await makeHarness(scripted: { session, binding in await script.run(session, binding) })

    harness.model.adopt(session(originA, tokenID: "tok-a2"))
    while harness.pending.loadAll().first?.attempts != 1 { await Task.yield() }

    XCTAssertEqual(harness.pending.loadAll().map(\.session.tokenID), ["tok-a"])
    XCTAssertEqual(harness.model.session?.tokenID, "tok-a2")
    let calls = await script.calls
    XCTAssertEqual(calls, ["tok-a:dev-a"])
  }

  func testARecordStoredBeforeTheRevocationWasTrackedStillDecodes() throws {
    let old = """
      {"session":{"origin":"https://a.invalid","token":"secret","tokenID":"tok-a","email":"a@example.com"},
       "binding":{"id":"dev-a","generation":1,"origin":"https://a.invalid","tokenID":"tok-a","environment":"sandbox"},
       "attempts":2}
      """
    let pending = try JSONDecoder().decode(PendingUnregister.self, from: Data(old.utf8))

    XCTAssertEqual(pending.key, "https://a.invalid|dev-a|tok-a")
    XCTAssertEqual(pending.attempts, 2)
    XCTAssertEqual(pending.liveBinding?.id, "dev-a")
    XCTAssertNil(pending.pushesStopped)
    XCTAssertNil(pending.firstFailed)
  }

  func testSignOutRefusesWhenItsUnregisterRecordCannotBeSaved() async {
    let script = TeardownScript([])
    let harness = await makeHarness(scripted: { session, binding in await script.run(session, binding) })
    harness.pending.failsSaves = true

    await harness.model.signOut()

    XCTAssertEqual(harness.model.session?.origin, originA)
    XCTAssertEqual(harness.model.accounts.map(\.origin), [originA, originB])
    XCTAssertNotNil(harness.model.push.target(registrationID: "dev-a", generation: 1))
    XCTAssertEqual(harness.model.noticeKind, .signOutFailed(origin: originA))
    XCTAssertTrue(harness.store.removals.isEmpty)
    let calls = await script.calls
    XCTAssertEqual(calls, [])
  }

  func testASecondRetryTriggerDuringARunDoesNotAttemptAgain() async {
    let gate = TeardownGate()
    let harness = await makeHarness(scripted: { _, _ in await gate.next() })
    let record = PendingUnregister(
      session: session(originA, tokenID: "tok-old"),
      binding: PushBinding(id: "dev-a", generation: 1, origin: originA, tokenID: "tok-old", environment: "sandbox"))
    _ = harness.pending.save(record)

    let first = Task { await harness.model.retryPendingUnregisters() }
    while await gate.waiting == 0 { await Task.yield() }
    let second = Task { await harness.model.retryPendingUnregisters() }
    for _ in 0..<50 { await Task.yield() }
    await gate.answer(TeardownResult(confirmed: false))
    await first.value
    await second.value

    let calls = await gate.calls
    XCTAssertEqual(calls, 1)
    XCTAssertEqual(harness.pending.loadAll().first?.attempts, 1)
  }

  func testAStaleRetryNeverTouchesANewerPendingSignOut() async {
    let gate = TeardownGate()
    let harness = await makeHarness(scripted: { _, _ in await gate.next() })
    let older = PendingUnregister(
      session: session(originA, tokenID: "tok-old"),
      binding: PushBinding(id: "dev-a", generation: 1, origin: originA, tokenID: "tok-old", environment: "sandbox"))
    let newer = PendingUnregister(
      session: session(originA, tokenID: "tok-new"),
      binding: PushBinding(id: "dev-a", generation: 2, origin: originA, tokenID: "tok-new", environment: "sandbox"))
    _ = harness.pending.save(older)

    let retry = Task { await harness.model.retryPendingUnregisters() }
    while await gate.waiting == 0 { await Task.yield() }
    _ = harness.pending.save(newer)
    await gate.answer(TeardownResult(deviceRemoved: false, revoked: true))
    await retry.value
    await harness.model.waitForSweeps()

    XCTAssertEqual(harness.pending.loadAll(), [newer])
  }

  func testAColdLaunchClearsOnlyTheAlertsOfAnExpiredServer() async {
    let expired = AuthSession(
      origin: originA, token: "secret-a", tokenID: "tok-a", email: "a@example.com", expiresAt: "2000-01-01T00:00:00Z")
    let store = FakeAccountStore(sessions: [expired, session(originB, tokenID: "tok-b")], selected: originA)
    let bindings = FakePushStore()
    bindings.saved = [
      originA: PushBinding(id: "dev-a", generation: 1, origin: originA, tokenID: "tok-a", environment: "sandbox"),
      originB: PushBinding(id: "dev-b", generation: 5, origin: originB, tokenID: "tok-b", environment: "sandbox"),
    ]
    let tray = FakeTray()
    tray.cards = [
      DeliveredCard(
        identifier: "a1", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-a", generation: 1),
      DeliveredCard(
        identifier: "b1", sessionID: "s2", requestID: "r2", kind: "approval", registrationID: "dev-b", generation: 5),
    ]
    let system = FakePushSystem(status: .authorized)
    let push = PushRegistrar(
      system: system, makeBackend: { _ in FakePushBackend() }, store: bindings, environment: "sandbox",
      defaults: UserDefaults(suiteName: "MultiServerTests-\(UUID().uuidString)")!, sleep: { _ in })
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray), accounts: store,
      teardown: { _, _ in TeardownResult(confirmed: true) }, readerOrigin: { _ in .found(nil) },
      pendingUnregisters: FakePendingStore())

    await model.cleanupTask?.value

    XCTAssertEqual(model.session?.origin, originB)
    XCTAssertEqual(tray.cards.map(\.identifier), ["b1"])
    XCTAssertEqual(system.clearedDelivered, 0)
    XCTAssertNil(bindings.saved[originA])
  }

  func testAKeychainWriteUpdatesAnExistingItemAndNeverDeletesIt() {
    let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "s"]
    var adds = 0
    XCTAssertTrue(
      KeychainItems.store(Data("x".utf8), query: query, update: { _, _ in errSecSuccess }, add: { _ in
        adds += 1
        return errSecSuccess
      }))
    XCTAssertEqual(adds, 0)
    XCTAssertFalse(
      KeychainItems.store(Data("x".utf8), query: query, update: { _, _ in errSecInteractionNotAllowed }, add: { _ in
        adds += 1
        return errSecSuccess
      }))
    XCTAssertEqual(adds, 0)
    XCTAssertTrue(
      KeychainItems.store(Data("x".utf8), query: query, update: { _, _ in errSecItemNotFound }, add: { _ in
        adds += 1
        return errSecSuccess
      }))
    XCTAssertEqual(adds, 1)
  }

  func testAPendingTapSurvivesUnlockingAndOpensItsServer() async {
    let bindings = FakePushStore()
    bindings.saved = [
      originA: PushBinding(id: "dev-a", generation: 1, origin: originA, tokenID: "tok-a", environment: "sandbox"),
      originB: PushBinding(id: "dev-b", generation: 5, origin: originB, tokenID: "tok-b", environment: "sandbox"),
    ]
    let harness = await makeHarness(bindings: bindings, locked: true, register: false)
    let model = harness.model
    let tap = PushPayload(sessionID: "s-b", registrationID: "dev-b", generation: 5)

    await model.handleTap(tap)
    await model.restore()
    XCTAssertEqual(model.phase, .locked)

    harness.store.locked = false
    await model.didBecomeActive()

    XCTAssertEqual(model.session?.origin, originB)
  }

  func testTheIconBadgeIsTheSumOfEveryServersLatestKnownCount() async {
    let countA = FakeNeedsYouBackend(newCount: 4)
    let countB = FakeNeedsYouBackend(newCount: 2)
    let harness = await makeHarness(counts: [originA: countA, originB: countB])
    harness.model.tab = .agents

    await harness.model.refreshNeedsYou()
    await harness.model.refreshOtherCounts()
    XCTAssertEqual(harness.tray.badge, 6)
    let callsB = await countB.calls
    XCTAssertEqual(callsB, ["count"])

    harness.model.select(originB)
    XCTAssertEqual(harness.model.needsYou.count, 2)

    harness.model.expire(rejecting: AgnesAPI(origin: URL(string: originA)!, token: "secret-tok-a"))
    XCTAssertEqual(harness.tray.badge, 2)
  }

  private func eventually(_ condition: () async -> Bool) async -> Bool {
    let deadline = Date().addingTimeInterval(5)
    while Date() < deadline {
      if await condition() { return true }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
    return await condition()
  }

  func testOtherServersWithNewItemsAreListedAndOpeningOneMarksOnlyItSeen() async {
    let countA = FakeNeedsYouBackend(newCount: 0)
    let countB = FakeNeedsYouBackend(newCount: 3)
    let harness = await makeHarness(counts: [originA: countA, originB: countB])
    let model = harness.model
    model.sceneActive = true
    await model.refreshOtherCounts()
    XCTAssertEqual(model.otherServersWithNew.map(\.account.origin), [originB])
    XCTAssertEqual(model.otherServersWithNew.map(\.count), [3])
    XCTAssertEqual(model.shownCounts[originB], 3)

    model.select(originB)
    XCTAssertEqual(model.tab, .needsYou)
    XCTAssertTrue(model.otherServersWithNew.isEmpty)
    model.setNeedsYouListShowing(true)
    await model.refreshNeedsYou()

    let callsA = await countA.calls
    let callsB = await countB.calls
    XCTAssertFalse(callsA.contains("seen"))
    XCTAssertTrue(callsB.contains("seen"))
    XCTAssertEqual(model.counts[originB], 0)
    model.select(originA)
    XCTAssertTrue(model.otherServersWithNew.isEmpty)
    XCTAssertEqual(harness.tray.badge, 0)
  }

  func testAnOlderCountOfAnotherServerNeverComesBackOverANewerZero() async {
    for (older, newer) in [(Int64?(100), Int64?(200)), (nil, nil)] {
      let countB = FakeNeedsYouBackend(newCount: 4, holdsCount: true)
      let harness = await makeHarness(counts: [originB: countB])
      let model = harness.model
      model.sceneActive = true
      await countB.set(count: 4, asOf: older)
      let stale = Task { await model.refreshOtherCounts() }
      let held = await eventually { await countB.isHoldingCount }
      XCTAssertTrue(held)

      await countB.set(count: 4, asOf: newer)
      model.select(originB)
      model.setNeedsYouListShowing(true)
      await model.refreshNeedsYou()
      XCTAssertEqual(model.counts[originB], 0)
      model.select(originA)
      await countB.releaseCount(4)
      await stale.value

      XCTAssertEqual(model.counts[originB], 0)
      XCTAssertTrue(model.otherServersWithNew.isEmpty)
      XCTAssertEqual(harness.tray.badge, 0)
    }
  }

  func testTheTabNeverShowsACountThatWasRejectedAsStale() async {
    let countB = FakeNeedsYouBackend(newCount: 4)
    let harness = await makeHarness(counts: [originB: countB])
    let model = harness.model
    model.sceneActive = true
    await countB.set(count: 4, asOf: 100)
    await countB.holdAfterSeen()
    model.select(originB)
    model.setNeedsYouListShowing(true)
    let first = Task { await model.refreshNeedsYou() }
    let firstHeld = await eventually { await countB.isHoldingCount }
    XCTAssertTrue(firstHeld)

    model.select(originA)
    model.select(originB)
    XCTAssertEqual(model.needsYou.count, 4)
    await countB.set(count: 4, asOf: 50)
    let second = Task { await model.refreshNeedsYou() }
    await countB.releaseCount(0)
    await first.value
    await second.value

    XCTAssertEqual(model.counts[originB], 0)
    XCTAssertEqual(model.needsYou.count, 0)
  }

  func testLeavingAServerWhileItsCountClearsStillClearsIt() async {
    let countB = FakeNeedsYouBackend(newCount: 4)
    let harness = await makeHarness(counts: [originB: countB])
    let model = harness.model
    model.sceneActive = true
    model.select(originB)
    model.setNeedsYouListShowing(true)
    await countB.holdAfterSeen()
    let refresh = Task { await model.refreshNeedsYou() }
    let held = await eventually { await countB.isHoldingCount }
    XCTAssertTrue(held)
    XCTAssertEqual(model.counts[originB], 4)

    model.select(originA)
    await countB.releaseCount(0)
    await refresh.value

    XCTAssertEqual(model.counts[originB], 0)
    XCTAssertTrue(model.otherServersWithNew.isEmpty)
  }

  func testAnOlderReaderOriginAnswerDoesNotOverwriteANewerOne() async {
    let gate = ReaderOriginGate()
    let harness = await makeHarness(register: false, readerOrigin: { _ in await gate.next() })
    let model = harness.model
    let account = model.accounts.first { $0.origin == originA }!

    let older = Task { await model.refreshReaderOrigin(of: account) }
    while await gate.waiting == 0 { await Task.yield() }
    let newer = Task { await model.refreshReaderOrigin(of: account) }
    while await gate.waiting == 1 { await Task.yield() }
    await gate.answer(.found(URL(string: "https://new-reader.invalid")!))
    await newer.value
    await gate.answer(.found(URL(string: "https://old-reader.invalid")!))
    await older.value

    XCTAssertEqual(model.readerOrigin(of: originA), URL(string: "https://new-reader.invalid"))

    let cleared = Task { await model.refreshReaderOrigin(of: account) }
    while await gate.waiting == 0 { await Task.yield() }
    await gate.answer(.found(nil))
    await cleared.value
    XCTAssertNil(model.readerOrigin(of: originA))
  }

  func testALinkOpensInTheAccountOfItsServerAndAnUnknownHostStaysExternal() {
    let a = "https://a.example.com"
    let b = "https://b.example.com"
    let accounts = [a, b]
    let readerB = ["https://b.example.com": URL(string: "https://reader.example.com")!]
    func owner(_ raw: String, _ accounts: [String], origins: [String: URL] = [:], hosts: [String: Set<String>] = [:])
      -> String?
    {
      LinkAccounts.origin(for: URL(string: raw)!, accounts: accounts, readerOrigins: origins, readerHosts: hosts)
    }

    XCTAssertEqual(owner("https://B.example.com:443/artifacts/x", accounts), b)
    XCTAssertNil(owner("https://a.example.com:8443/artifacts/x", accounts))
    XCTAssertNil(owner("http://a.example.com/artifacts/x", accounts))
    XCTAssertEqual(owner("https://reader.example.com/p/s1", accounts, origins: readerB), b)
    XCTAssertNil(owner("https://reader.example.com/artifacts/x", accounts, origins: readerB))
    XCTAssertEqual(owner("https://seen.example.com/p/s1", accounts, hosts: [a: ["seen.example.com"]]), a)
    XCTAssertNil(owner("https://seen.example.com/p/s1", accounts, hosts: [a: ["seen.example.com"], b: ["seen.example.com"]]))
    XCTAssertNil(owner("https://unknown.example.com/p/s1", accounts))
    XCTAssertNil(owner("https://unknown.example.com/p/s1", [a]))
  }
}

actor ReaderOriginGate {
  private var pending: [CheckedContinuation<ReaderOriginOutcome, Never>] = []

  var waiting: Int { pending.count }

  func next() async -> ReaderOriginOutcome {
    await withCheckedContinuation { pending.append($0) }
  }

  func answer(_ outcome: ReaderOriginOutcome) {
    guard !pending.isEmpty else { return }
    pending.removeLast().resume(returning: outcome)
  }
}

actor TeardownScript {
  private var results: [TeardownResult]
  private(set) var calls: [String] = []

  init(_ results: [TeardownResult]) {
    self.results = results
  }

  func run(_ session: AuthSession, _ binding: PushBinding?) -> TeardownResult {
    calls.append("\(session.tokenID):\(binding?.id ?? "-")")
    return results.isEmpty ? TeardownResult(confirmed: true) : results.removeFirst()
  }
}

actor TeardownGate {
  private var pending: [CheckedContinuation<TeardownResult, Never>] = []
  private(set) var calls = 0

  var waiting: Int { pending.count }

  func next() async -> TeardownResult {
    calls += 1
    return await withCheckedContinuation { pending.append($0) }
  }

  func answer(_ result: TeardownResult) {
    guard !pending.isEmpty else { return }
    pending.removeFirst().resume(returning: result)
  }
}
