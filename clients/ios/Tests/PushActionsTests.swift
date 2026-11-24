import AgnesCore
import LocalAuthentication
import UserNotifications
import XCTest

@testable import AgnesPhone

@MainActor
final class FakeDeviceCheck: DeviceOwnerChecking {
  var outcome: DeviceCheck = .allowed
  var during: (() async -> Void)?
  private(set) var checks = 0

  func check(reason: String) async -> DeviceCheck {
    checks += 1
    await during?()
    return outcome
  }
}

actor FakePushInbox: PushInboxBackend {
  var items: [String: NeedsYouItem] = [:]
  var failure: APIError = .server(status: 404, code: nil, message: "Not Found")
  private(set) var lookups: [String] = []
  private(set) var opened: [String] = []

  func put(_ item: NeedsYouItem) { items[item.id] = item }
  func fail(_ error: APIError) { failure = error }

  func notification(id: String) async throws -> NeedsYouItem {
    lookups.append(id)
    guard let item = items[id] else { throw failure }
    return item
  }

  func reportPushOpened(deliveryID: String) async throws { opened.append(deliveryID) }
}

@MainActor
final class PushActionsTests: XCTestCase {
  private let originA = "https://a.invalid"
  private let originB = "https://b.invalid"

  private struct Harness {
    let model: AppModel
    let push: PushRegistrar
    let tray: FakeTray
    let system: FakePushSystem
    let check: FakeDeviceCheck
    let inboxA: FakePushInbox
    let inboxB: FakePushInbox
    let clock: TestClock
    let external: ExternalLog
    let backendA: FakePushBackend
    let backendB: FakePushBackend
  }

  @MainActor
  final class ExternalLog {
    var urls: [URL] = []
  }

  private func session(_ origin: String, tokenID: String) -> AuthSession {
    AuthSession(origin: origin, token: "secret-\(tokenID)", tokenID: tokenID, email: "a@example.com", expiresAt: nil)
  }

  private func makeHarness(restored: Bool = true) async -> Harness {
    let bindings = FakePushStore()
    bindings.saved = [
      originA: PushBinding(id: "dev-a", generation: 1, origin: originA, tokenID: "tok-a", environment: "sandbox"),
      originB: PushBinding(id: "dev-b", generation: 5, origin: originB, tokenID: "tok-b", environment: "sandbox"),
    ]
    let backendA = FakePushBackend()
    let backendB = FakePushBackend()
    let system = FakePushSystem(status: .authorized)
    let tray = FakeTray()
    let push = PushRegistrar(
      system: system, makeBackend: { [originA] in $0.origin == originA ? backendA : backendB }, store: bindings,
      environment: "sandbox", defaults: UserDefaults(suiteName: "PushActionsTests-\(UUID().uuidString)")!,
      sleep: { _ in })
    let check = FakeDeviceCheck()
    let inboxA = FakePushInbox()
    let inboxB = FakePushInbox()
    let clock = TestClock()
    let external = ExternalLog()
    let counts = FakeNeedsYouBackend(newCount: 0)
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray),
      accounts: FakeAccountStore(
        sessions: [session(originA, tokenID: "tok-a"), session(originB, tokenID: "tok-b")], selected: originA),
      teardown: { _, _ in TeardownResult(confirmed: true) }, openExternal: { external.urls.append($0) },
      needsYouBackend: { _ in counts }, readerOrigin: { _ in .found(nil) }, pendingUnregisters: FakePendingStore(),
      now: { clock.date }, deviceCheck: check,
      pushInbox: { [originA] api in api.origin.absoluteString == originA ? inboxA : inboxB })
    model.sceneActive = true
    model.tab = .agents
    if restored { await model.restore() }
    return Harness(
      model: model, push: push, tray: tray, system: system, check: check, inboxA: inboxA, inboxB: inboxB, clock: clock,
      external: external, backendA: backendA, backendB: backendB)
  }

  private func workflow(_ id: String, url: String = "/workflows/approvals/x", resolved: Bool = false) -> NeedsYouItem {
    NeedsYouItem(
      id: id, kind: "workflow_approval", title: "t", body: nil, url: url, reason: nil, createdAt: nil,
      waiting: !resolved, resolved: resolved)
  }

  private func tap(
    _ id: String, registration: String = "dev-b", generation: Int = 5, category: String? = PushCategory.needsYou,
    delivery: String? = nil, deadline: Date? = nil
  ) -> PushPayload {
    PushPayload(
      sessionID: nil, registrationID: registration, generation: generation, notificationID: id, deliveryID: delivery,
      kind: "workflow_approval", category: category, deadline: deadline)
  }

  private func content(_ payload: PushPayload) -> UNNotificationContent {
    let content = UNMutableNotificationContent()
    content.title = "Invoices"
    content.subtitle = "Approval needed · b.invalid"
    content.badge = 7
    content.categoryIdentifier = PushCategory.needsYou
    var info: [AnyHashable: Any] = [
      "registration_id": payload.registrationID, "registration_generation": payload.generation,
      "kind": payload.kind ?? "", "session_id": NSNull(),
    ]
    info["notification_id"] = payload.notificationID
    info["deadline"] = payload.deadline?.timeIntervalSince1970
    content.userInfo = info
    return content
  }

  func testAReviewOpensTheItemOnTheServerThatSentIt() async {
    let harness = await makeHarness()
    await harness.inboxB.put(workflow("n1"))

    await harness.model.handleTap(tap("n1", delivery: "d1"), action: .review)
    await harness.model.handleTap(tap("n1", delivery: "d1"), action: .review)
    for _ in 0..<50 { await Task.yield() }

    XCTAssertEqual(harness.model.session?.origin, originB)
    XCTAssertEqual(harness.external.urls.first?.absoluteString, "https://b.invalid/workflows/approvals/x")
    let opened = await harness.inboxB.opened
    let elsewhere = await harness.inboxA.lookups
    XCTAssertEqual(opened, ["d1"])
    XCTAssertEqual(elsewhere, [])
  }

  func testACancelledDeviceCheckOpensNothingAndTryAgainAsksAgain() async {
    let harness = await makeHarness()
    await harness.inboxB.put(workflow("n1"))
    harness.check.outcome = .refused

    await harness.model.handleTap(tap("n1"), action: .review)

    XCTAssertEqual(harness.model.session?.origin, originA)
    XCTAssertEqual(harness.external.urls, [])
    guard let blocked = harness.model.blockedTap else { return XCTFail("expected a message with Try again") }
    XCTAssertEqual(blocked.action, .review)

    harness.check.outcome = .allowed
    await harness.model.retryBlockedTap(blocked)

    XCTAssertNil(harness.model.blockedTap)
    XCTAssertEqual(harness.check.checks, 2)
    XCTAssertEqual(harness.external.urls.count, 1)
  }

  func testAPhoneWithoutAPasscodeOpensTheItem() async {
    let harness = await makeHarness()
    await harness.inboxB.put(workflow("n1"))
    harness.check.outcome = .noPasscode
    await harness.model.handleTap(tap("n1"))
    XCTAssertEqual(harness.external.urls.count, 1)
    XCTAssertEqual(SystemDeviceOwnerCheck.outcome(LAError(.passcodeNotSet)), .noPasscode)
    XCTAssertEqual(SystemDeviceOwnerCheck.outcome(LAError(.userCancel)), .refused)
    XCTAssertEqual(SystemDeviceOwnerCheck.outcome(LAError(.biometryLockout)), .refused)
  }

  func testAnUpdateOpensWithoutADeviceCheck() async {
    let harness = await makeHarness()
    await harness.inboxB.put(workflow("n1"))
    await harness.model.handleTap(tap("n1", category: PushCategory.update))
    XCTAssertEqual(harness.check.checks, 0)
    XCTAssertEqual(harness.external.urls.count, 1)
  }

  func testAnAccountReplacedDuringTheDeviceCheckOpensNothing() async {
    let harness = await makeHarness()
    await harness.inboxB.put(workflow("n1"))
    let model = harness.model
    let replacement = session(originB, tokenID: "tok-b2")
    harness.check.during = { model.adopt(replacement) }

    await model.handleTap(tap("n1"))

    let lookups = await harness.inboxB.lookups
    XCTAssertEqual(lookups, [])
    XCTAssertEqual(harness.external.urls, [])
    XCTAssertNil(model.blockedTap)
  }

  func testASignOutDuringTheDeviceCheckOpensNothing() async {
    let harness = await makeHarness()
    await harness.inboxA.put(workflow("n1"))
    let model = harness.model
    harness.check.during = { await model.signOut() }
    await model.handleTap(tap("n1", registration: "dev-a", generation: 1))
    let lookups = await harness.inboxA.lookups
    XCTAssertEqual(lookups, [])
    XCTAssertEqual(harness.external.urls, [])
  }

  func testATapBeforeRestoreKeepsItsActionAndOpensAfterIt() async {
    let harness = await makeHarness(restored: false)
    await harness.inboxB.put(workflow("n1"))

    await harness.model.handleTap(tap("n1"), action: .review)
    XCTAssertEqual(harness.check.checks, 0)
    XCTAssertEqual(harness.model.pendingTap?.action, .review)
    XCTAssertEqual(harness.model.pendingTap?.payload.generation, 5)

    await harness.model.restore()

    XCTAssertNil(harness.model.pendingTap)
    XCTAssertEqual(harness.check.checks, 1)
    XCTAssertEqual(harness.model.session?.origin, originB)
    XCTAssertEqual(harness.external.urls.count, 1)
  }

  func testACheckWaitsUntilTheAppIsActive() async {
    let harness = await makeHarness()
    await harness.inboxB.put(workflow("n1"))
    harness.model.sceneActive = false
    await harness.model.handleTap(tap("n1"))
    XCTAssertEqual(harness.check.checks, 0)

    harness.model.sceneActive = true
    await harness.model.didBecomeActive()

    XCTAssertEqual(harness.check.checks, 1)
    XCTAssertEqual(harness.external.urls.count, 1)
  }

  func testAPendingTapIsDroppedWhenItsAccountSignsOutOrIsReplaced() async {
    let signedOut = await makeHarness(restored: false)
    await signedOut.model.handleTap(tap("n1", registration: "dev-a", generation: 1))
    await signedOut.model.signOut()
    XCTAssertNil(signedOut.model.pendingTap)

    let replaced = await makeHarness(restored: false)
    await replaced.model.handleTap(tap("n1"))
    replaced.model.adopt(session(originB, tokenID: "tok-b2"))
    XCTAssertNil(replaced.model.pendingTap)

    let other = await makeHarness(restored: false)
    await other.model.handleTap(tap("n1"))
    await other.model.signOut()
    XCTAssertNotNil(other.model.pendingTap)
  }

  func testAnUnknownNotificationShowsNeedsYouWithAMessage() async {
    let harness = await makeHarness()
    await harness.model.handleTap(tap("gone"))
    XCTAssertEqual(harness.model.tab, .needsYou)
    XCTAssertEqual(harness.model.notice, PhoneText.itemUnavailable)
    XCTAssertEqual(harness.external.urls, [])

    let handled = await makeHarness()
    await handled.inboxB.put(workflow("n1", resolved: true))
    await handled.model.handleTap(tap("n1"))
    XCTAssertEqual(handled.model.notice, PhoneText.itemHandled)
    XCTAssertEqual(handled.external.urls, [])

    XCTAssertEqual(AppModel.lookupMessage(APIError.transport("x")), APIError.transport("x").userMessage)
    XCTAssertEqual(
      AppModel.lookupMessage(APIError.server(status: 422, code: nil, message: nil)), PhoneText.itemUnavailable)
  }

  func testAnOldPayloadStillRoutesAndAnIncompleteOneIsIgnored() {
    let old = PushPayload(userInfo: [
      "session_id": "s1", "kind": "approval", "registration_id": "dev-a", "registration_generation": 1,
      "request_id": "r1",
    ])
    XCTAssertEqual(old?.sessionID, "s1")
    XCTAssertEqual(old?.requestID, "r1")
    XCTAssertEqual(old?.needsYou, true)
    XCTAssertNil(old?.notificationID)
    XCTAssertNil(old?.deadline)
    let answer = PushPayload(userInfo: [
      "session_id": "s1", "kind": "answer", "registration_id": "dev-a", "registration_generation": 1,
    ])
    XCTAssertEqual(answer?.needsYou, false)
    let generic = PushPayload(userInfo: [
      "session_id": NSNull(), "notification_id": "n1", "registration_id": "dev-a", "registration_generation": 1,
      "deadline": 1_800_000_600, "aps": ["category": PushCategory.needsYou],
    ])
    XCTAssertEqual(generic?.notificationID, "n1")
    XCTAssertEqual(generic?.needsYou, true)
    XCTAssertEqual(generic?.deadline, Date(timeIntervalSince1970: 1_800_000_600))
    XCTAssertNil(PushPayload(userInfo: ["registration_id": "dev-a", "registration_generation": 1]))
  }

  func testAReminderIsNeverLaterThanHalfwayToACloseDeadline() {
    let now = Date(timeIntervalSince1970: 1_800_000_000)
    func delay(_ seconds: TimeInterval) -> TimeInterval? {
      Reminder.delay(deadline: now.addingTimeInterval(seconds), now: now)
    }
    XCTAssertEqual(Reminder.delay(deadline: nil, now: now), 300)
    XCTAssertEqual(delay(3600), 300)
    XCTAssertEqual(delay(600), 300)
    XCTAssertEqual(delay(400), 200)
    XCTAssertEqual(delay(60), 30)
    XCTAssertNil(delay(59))
    XCTAssertNil(delay(-10))
  }

  func testAReminderCopiesTheAlertWithoutItsBadgeOrNulls() async {
    let harness = await makeHarness()
    let payload = tap("n1")
    await harness.model.remind(payload, content: content(payload))

    let scheduled = harness.tray.schedules.first
    XCTAssertEqual(scheduled?.delay, 300)
    XCTAssertEqual(scheduled?.content.subtitle, "Approval needed · b.invalid")
    XCTAssertNil(scheduled?.content.badge)
    XCTAssertNil(scheduled?.content.userInfo["session_id"])
    XCTAssertEqual(scheduled.flatMap { PushPayload(userInfo: $0.content.userInfo) }?.needsYou, true)
    XCTAssertEqual(scheduled.flatMap { PushPayload(userInfo: $0.content.userInfo) }?.notificationID, "n1")
  }

  func testARefusedReminderPutsTheOriginalBackQuietly() async {
    let harness = await makeHarness()
    let payload = tap("n1", deadline: harness.clock.date.addingTimeInterval(30))
    await harness.model.remind(payload, content: content(payload))
    XCTAssertEqual(harness.tray.pending, [])
    XCTAssertEqual(harness.tray.schedules.map(\.delay), [nil])
    XCTAssertNil(harness.tray.schedules.first?.content.sound)
    XCTAssertEqual(harness.model.tab, .agents)
  }

  func testAReminderOfAnotherBindingOrGenerationIsNotScheduled() async {
    let harness = await makeHarness()
    for payload in [tap("n1", generation: 4), tap("n1", registration: "dev-x")] {
      await harness.model.remind(payload, content: content(payload))
    }
    XCTAssertTrue(harness.tray.schedules.isEmpty)
  }

  func testARetractCancelsTheReminderOfItsItemOnly() async {
    let harness = await makeHarness()
    for id in ["n1", "n2"] {
      let payload = tap(id)
      await harness.model.remind(payload, content: content(payload))
    }
    let retract = RetractPayload(userInfo: [
      "kind": "retract", "notification_id": "n1", "registration_id": "dev-b", "registration_generation": 5,
    ])
    XCTAssertNotNil(retract)
    await harness.model.retract(retract!)
    XCTAssertEqual(harness.tray.pending.map(\.notificationID), ["n2"])
  }

  func testARetractThatArrivesWhileTheReminderIsBeingScheduledWins() async {
    let harness = await makeHarness()
    let model = harness.model
    harness.tray.whileScheduling = {
      await model.retract(RetractPayload(notificationID: "n1", registrationID: "dev-b", generation: 5))
    }
    let payload = tap("n1")
    await model.remind(payload, content: content(payload))
    XCTAssertEqual(harness.tray.pending, [])
  }

  func testForegroundCancelsTheReminderOfAResolvedItem() async {
    let harness = await makeHarness()
    for id in ["n1", "n2"] {
      let payload = tap(id)
      await harness.model.remind(payload, content: content(payload))
    }
    await harness.inboxB.put(workflow("n1", resolved: true))
    await harness.inboxB.put(workflow("n2"))
    await harness.model.didBecomeActive()
    XCTAssertEqual(harness.tray.pending.map(\.notificationID), ["n2"])
  }

  func testAServerWithoutTheLookupKeepsTheReminder() async {
    let harness = await makeHarness()
    let payload = tap("n1")
    await harness.model.remind(payload, content: content(payload))
    await harness.model.didBecomeActive()
    XCTAssertEqual(harness.tray.pending.map(\.notificationID), ["n1"])
  }

  func testSigningOutCancelsOnlyThatServersReminders() async {
    let harness = await makeHarness()
    let mine = tap("n1", registration: "dev-a", generation: 1)
    let theirs = tap("n2")
    await harness.model.remind(mine, content: content(mine))
    await harness.model.remind(theirs, content: content(theirs))

    await harness.model.signOut()
    while harness.tray.pending.count > 1 { await Task.yield() }

    XCTAssertEqual(harness.tray.pending.map(\.notificationID), ["n2"])
  }

  func testAReplacedSignInCancelsItsReminders() async {
    let harness = await makeHarness()
    let payload = tap("n1")
    await harness.model.remind(payload, content: content(payload))
    harness.model.adopt(session(originB, tokenID: "tok-b2"))
    while !harness.tray.pending.isEmpty { await Task.yield() }
    XCTAssertEqual(harness.tray.pending, [])
  }

  func testTheAlertLevelBelongsToOneServer() async {
    let harness = await makeHarness()
    harness.backendB.results = [
      .success(PushRegistration(id: "dev-b", generation: 5, alertLevelSupported: true)),
      .success(PushRegistration(id: "dev-b", generation: 5, alertLevelSupported: true)),
    ]
    harness.push.receive(deviceToken: Data(repeating: 0xAB, count: 32))
    await harness.push.waitForRegistration()
    XCTAssertTrue(harness.push.showsAlertLevel(origin: originB))
    XCTAssertFalse(harness.push.showsAlertLevel(origin: originA))

    harness.push.setAlertLevel(.needsYou, origin: originB)
    await harness.push.waitForRegistration()

    XCTAssertEqual(harness.backendB.levels, [.everything, .needsYou])
    XCTAssertEqual(harness.backendA.levels, [.everything])
    XCTAssertEqual(harness.push.alertLevel(origin: originA), .everything)

    harness.model.expire(rejecting: AgnesAPI(origin: URL(string: originB)!, token: "secret-tok-b"))
    XCTAssertEqual(harness.push.alertLevel(origin: originB), .everything)
  }

  func testAnAlertLevelChangedWhileRegisteringIsSentNext() async {
    let harness = await makeHarness()
    harness.backendB.gated = true
    harness.push.receive(deviceToken: Data(repeating: 0xAB, count: 32))
    while !harness.backendB.entered { await Task.yield() }
    harness.push.setAlertLevel(.needsYou, origin: originB)
    harness.backendB.gated = false
    harness.backendB.release()
    await harness.push.waitForRegistration()
    XCTAssertEqual(harness.backendB.levels, [.everything, .needsYou])
  }

  func testOnlyARefusedBodyFallsBackToThePlainRegistration() {
    XCTAssertTrue(AgnesAPI.refusesFields(.server(status: 422, code: nil, message: nil)))
    XCTAssertTrue(AgnesAPI.refusesFields(.server(status: 400, code: nil, message: nil)))
    XCTAssertFalse(AgnesAPI.refusesFields(.server(status: 409, code: "push_device_limit", message: nil)))
    XCTAssertFalse(AgnesAPI.refusesFields(.pushNotEnabled))
  }

  func testOnlyTheConversationOnScreenIsSilentInTheForeground() async {
    let harness = await makeHarness()
    harness.model.setSessionVisible("s1", true)
    XCTAssertFalse(
      harness.model.presentAlert(PushPayload(sessionID: "s1", registrationID: "dev-a", generation: 1)))
    XCTAssertTrue(harness.model.presentAlert(tap("n1", registration: "dev-a", generation: 1)))
    XCTAssertTrue(harness.model.presentAlert(tap("n1")))
    XCTAssertFalse(harness.model.presentAlert(tap("n1", generation: 4)))
  }
}
