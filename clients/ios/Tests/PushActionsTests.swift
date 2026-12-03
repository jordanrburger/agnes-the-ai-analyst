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

  private(set) var read: [String] = []
  func markNotificationRead(id: String) async throws { read.append(id) }
}

actor FakeDecider: ApprovalDeciding {
  var result: Result<DecideOutcome, Error> = .success(.sent)
  var hangs = false
  private(set) var calls: [String] = []

  func answer(_ result: Result<DecideOutcome, Error>) { self.result = result }
  func hang() { hangs = true }

  func decideApproval(sessionID: String, requestID: String, decision: ApprovalDecision) async throws -> DecideOutcome {
    calls.append("\(sessionID)/\(requestID)/\(decision.rawValue)")
    if hangs { try await Task.sleep(nanoseconds: 60_000_000_000) }
    return try result.get()
  }
}

final class FakeConversationLookup: ConversationLookup, @unchecked Sendable {
  var rows: [AgentConversationRow] = []
  var state: Result<String?, APIError> = .success("idle")
  var during: (@MainActor () async -> Void)?

  func agentConversations() async throws -> [AgentConversationRow] {
    await during?()
    return rows
  }
  func turnState(sessionID: String) async throws -> String? { try state.get() }
}

private final class RowBadgeStore: BadgeStoring, @unchecked Sendable {
  var rows: [BadgeRow] = []
  var available = true

  func activate(_ key: BadgeKey, account: String, seed: BadgeSeed?, reactivate: Bool) -> Bool { available }
  func tombstone(_ key: BadgeKey, account: String) -> Bool { available }
  func tombstoneAll(except keep: Set<BadgeKey>) -> Bool { available }
  func apply(_ key: BadgeKey, count: Int, asOf: Int64?) -> BadgeApplyResult { .failed }
  func applyAccount(_ origin: String, count: Int, asOf: Int64?) -> BadgeApplyResult { .failed }
  func activeRows() -> [BadgeRow]? { available ? rows.filter { !$0.tombstoned } : nil }
  func row(_ key: BadgeKey) -> BadgeRow? { available ? rows.first { $0.key == key } : nil }
}

@MainActor
final class PushActionsTests: XCTestCase {
  private let deliveredAt = Date(timeIntervalSince1970: 1_799_999_000)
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
    let lookup: FakeConversationLookup
    let sheets: SheetLog
  }

  @MainActor
  final class SheetLog {
    var dismissals = 0
  }

  @MainActor
  final class ExternalLog {
    var urls: [URL] = []
  }

  private func session(_ origin: String, tokenID: String) -> AuthSession {
    AuthSession(origin: origin, token: "secret-\(tokenID)", tokenID: tokenID, email: "a@example.com", expiresAt: nil)
  }

  private func makeHarness(restored: Bool = true, locked: Bool = false, badges: BadgeStoring? = nil) async -> Harness {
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
      sleep: { _ in }, badges: badges)
    let lookup = FakeConversationLookup()
    let sheets = SheetLog()
    let accounts = FakeAccountStore(
      sessions: [session(originA, tokenID: "tok-a"), session(originB, tokenID: "tok-b")], selected: originA)
    accounts.locked = locked
    let check = FakeDeviceCheck()
    let inboxA = FakePushInbox()
    let inboxB = FakePushInbox()
    let clock = TestClock()
    let external = ExternalLog()
    let counts = FakeNeedsYouBackend(newCount: 0)
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: tray, now: { clock.date }), accounts: accounts,
      teardown: { _, _ in TeardownResult(confirmed: true) }, openExternal: { external.urls.append($0) },
      needsYouBackend: { _ in counts }, readerOrigin: { _ in .found(nil) }, pendingUnregisters: FakePendingStore(),
      now: { clock.date }, deviceCheck: check,
      pushInbox: { [originA] api in api.origin.absoluteString == originA ? inboxA : inboxB },
      dismissSheets: { sheets.dismissals += 1 }, conversationLookup: { _ in lookup })
    model.sceneActive = true
    model.tab = .team
    if restored { await model.restore() }
    return Harness(
      model: model, push: push, tray: tray, system: system, check: check, inboxA: inboxA, inboxB: inboxB, clock: clock,
      external: external, backendA: backendA, backendB: backendB, lookup: lookup, sheets: sheets)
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
    info["notification_generation"] = payload.notificationGeneration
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

  func testOpeningANeedsYouPushAsksNoDeviceCheck() async {
    let harness = await makeHarness()
    await harness.inboxB.put(workflow("n1"))
    harness.check.outcome = .refused
    await harness.model.handleTap(tap("n1"), action: .review)
    XCTAssertEqual(harness.check.checks, 0)
    XCTAssertEqual(harness.model.session?.origin, originB)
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

  func testATapBeforeRestoreKeepsItsActionAndOpensAfterIt() async {
    let harness = await makeHarness(restored: false)
    await harness.inboxB.put(workflow("n1"))

    await harness.model.handleTap(tap("n1"), action: .review)
    XCTAssertEqual(harness.check.checks, 0)
    XCTAssertEqual(harness.model.pendingTap?.action, .review)
    XCTAssertEqual(harness.model.pendingTap?.payload.generation, 5)

    await harness.model.restore()

    XCTAssertNil(harness.model.pendingTap)
    XCTAssertEqual(harness.model.session?.origin, originB)
    XCTAssertEqual(harness.external.urls.count, 1)
  }

  func testANeedsYouTapWaitsUntilTheAppIsActive() async {
    let harness = await makeHarness()
    await harness.inboxB.put(workflow("n1"))
    harness.model.sceneActive = false
    await harness.model.handleTap(tap("n1"))
    XCTAssertEqual(harness.external.urls, [])

    harness.model.sceneActive = true
    await harness.model.didBecomeActive()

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
    XCTAssertEqual(harness.model.tab, .home)
    XCTAssertTrue(harness.model.needsYouOpen)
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
    let summary = PushPayload(userInfo: [
      "kind": "inbox_summary", "registration_id": "dev-a", "registration_generation": 1,
      "aps": ["category": PushCategory.needsYou],
    ])
    XCTAssertEqual(summary?.needsYou, false)
  }

  func testAReminderIsNeverLaterThanHalfwayToACloseDeadline() {
    let now = Date(timeIntervalSince1970: 1_800_000_000)
    func delay(_ seconds: TimeInterval) -> TimeInterval? {
      guard case .later(let value) = Reminder.plan(deadline: now.addingTimeInterval(seconds), now: now) else {
        return nil
      }
      return value
    }
    XCTAssertEqual(Reminder.plan(deadline: nil, now: now), .later(300))
    XCTAssertEqual(Reminder.plan(deadline: now.addingTimeInterval(59), now: now), .keep)
    XCTAssertEqual(Reminder.plan(deadline: now, now: now), .expired)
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
    await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)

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
    await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    XCTAssertEqual(harness.tray.pending, [])
    XCTAssertEqual(harness.tray.schedules.map(\.delay), [nil])
    XCTAssertNil(harness.tray.schedules.first?.content.sound)
    XCTAssertEqual(harness.model.tab, .team)
  }

  func testAReminderOfAnotherBindingOrGenerationIsNotScheduled() async {
    let harness = await makeHarness()
    for payload in [tap("n1", generation: 4), tap("n1", registration: "dev-x")] {
      await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    }
    XCTAssertTrue(harness.tray.schedules.isEmpty)
  }

  func testARetractCancelsTheReminderOfItsItemOnly() async {
    let harness = await makeHarness()
    for id in ["n1", "n2"] {
      let payload = tap(id)
      await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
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
    await model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    XCTAssertEqual(harness.tray.pending, [])
  }

  func testForegroundCancelsTheReminderOfAResolvedItem() async {
    let harness = await makeHarness()
    for id in ["n1", "n2"] {
      let payload = tap(id)
      await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    }
    await harness.inboxB.put(workflow("n1", resolved: true))
    await harness.inboxB.put(workflow("n2"))
    await harness.model.didBecomeActive()
    XCTAssertEqual(harness.tray.pending.map(\.notificationID), ["n2"])
  }

  func testAServerWithoutTheLookupKeepsTheReminder() async {
    let harness = await makeHarness()
    let payload = tap("n1")
    await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    await harness.model.didBecomeActive()
    XCTAssertEqual(harness.tray.pending.map(\.notificationID), ["n1"])
  }

  func testSigningOutCancelsOnlyThatServersReminders() async {
    let harness = await makeHarness()
    let mine = tap("n1", registration: "dev-a", generation: 1)
    let theirs = tap("n2")
    await harness.model.remind(mine, content: content(mine), deliveredAt: deliveredAt)
    await harness.model.remind(theirs, content: content(theirs), deliveredAt: deliveredAt)

    await harness.model.signOut()
    while harness.tray.pending.count > 1 { await Task.yield() }

    XCTAssertEqual(harness.tray.pending.map(\.notificationID), ["n2"])
  }

  func testAReplacedSignInCancelsItsReminders() async {
    let harness = await makeHarness()
    let payload = tap("n1")
    await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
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

  func testATapClosesWhateverCoversTheApp() async {
    let harness = await makeHarness()
    harness.model.beginAddingServer()
    await harness.model.handleTap(tap("n1", registration: "dev-a", generation: 1))
    XCTAssertFalse(harness.model.addingServer)
    XCTAssertEqual(harness.sheets.dismissals, 1)
  }

  func testARegistrationThatChangesDuringTheConversationLookupOpensNothing() async {
    let harness = await makeHarness()
    harness.lookup.rows = [AgentConversationRow(agentID: "a1", sessionID: "s1", agentSlug: "ana", agentName: "Ana")]
    harness.backendA.results = [.success(PushRegistration(id: "dev-a", generation: 2))]
    let push = harness.push
    harness.lookup.during = {
      push.receive(deviceToken: Data(repeating: 0xAB, count: 32))
      await push.waitForRegistration()
    }
    await harness.model.handleTap(
      PushPayload(sessionID: "s1", registrationID: "dev-a", generation: 1, deliveryID: "d1", kind: "answer"))
    for _ in 0..<20 { await Task.yield() }
    XCTAssertTrue(harness.model.path.isEmpty)
    let opened = await harness.inboxA.opened
    XCTAssertEqual(opened, [])
  }

  func testAChatCardOpensAtItsRequestAndAGoneChatShowsNeedsYou() async {
    let harness = await makeHarness()
    harness.lookup.rows = [AgentConversationRow(agentID: "a1", sessionID: "s1", agentSlug: "ana", agentName: "Ana")]
    await harness.model.handleTap(
      PushPayload(
        sessionID: "s1", registrationID: "dev-a", generation: 1, requestID: "r1", deliveryID: "d1", kind: "approval"))
    guard case .agent(let route) = harness.model.path.first else { return XCTFail("expected the conversation") }
    XCTAssertEqual(route.requestID, "r1")
    XCTAssertEqual(harness.model.tab, .team)

    harness.lookup.rows = []
    harness.lookup.state = .failure(.server(status: 404, code: nil, message: nil))
    await harness.model.handleTap(
      PushPayload(sessionID: "s9", registrationID: "dev-a", generation: 1, deliveryID: "d2", kind: "answer"))
    XCTAssertEqual(harness.model.tab, .home)
    XCTAssertTrue(harness.model.needsYouOpen)
    XCTAssertEqual(harness.model.notice, PhoneText.notificationUnavailable)
    for _ in 0..<20 { await Task.yield() }
    let opened = await harness.inboxA.opened
    XCTAssertEqual(opened, ["d1"])
  }

  func testOpenedIsReportedOnlyAfterTheCardOpened() async {
    let harness = await makeHarness()
    await harness.model.handleTap(tap("n1", delivery: "d1"))
    for _ in 0..<20 { await Task.yield() }
    let before = await harness.inboxB.opened
    XCTAssertEqual(before, [])

    await harness.inboxB.put(workflow("n1"))
    await harness.model.handleTap(tap("n1", delivery: "d1"))
    for _ in 0..<20 { await Task.yield() }
    let after = await harness.inboxB.opened
    XCTAssertEqual(after, ["d1"])
  }

  func testOpeningAnUpdateMarksItReadAndOpeningWorkDoesNot() async {
    let harness = await makeHarness()
    var update = workflow("u1")
    update = NeedsYouItem(
      id: "u1", kind: "workflow_done", title: "t", body: nil, url: update.url, reason: nil, createdAt: nil,
      waiting: false)
    await harness.inboxB.put(update)
    await harness.inboxB.put(workflow("n1"))
    await harness.model.handleTap(tap("u1", category: PushCategory.update))
    await harness.model.handleTap(tap("n1"))
    for _ in 0..<20 { await Task.yield() }
    let read = await harness.inboxB.read
    XCTAssertEqual(read, ["u1"])
  }

  func testASummaryOpensNeedsYouOfItsServerWithoutACheck() async {
    let harness = await makeHarness()
    await harness.model.handleTap(
      PushPayload(sessionID: nil, registrationID: "dev-b", generation: 5, kind: PushPayload.summaryKind))
    XCTAssertEqual(harness.model.session?.origin, originB)
    XCTAssertEqual(harness.model.tab, .home)
    XCTAssertTrue(harness.model.needsYouOpen)
    XCTAssertEqual(harness.check.checks, 0)
    XCTAssertNil(harness.model.notice)
  }

  func testForegroundChecksTheCardItselfWhenItsRowIsKnown() async {
    let harness = await makeHarness()
    harness.tray.cards = [
      DeliveredCard(
        identifier: "c1", sessionID: "s1", requestID: "r1", kind: "approval", registrationID: "dev-b", generation: 5,
        notificationID: "n1")
    ]
    await NotificationReconciler(tray: harness.tray).reconcile(
      binding: harness.push.bindings[originB]!, settled: { _ in false }, notificationSettled: { $0 == "n1" })
    XCTAssertEqual(harness.tray.removed, ["c1"])
  }

  func testACheckThatEndsAfterTheRowCameBackKeepsTheNewerAlert() async {
    let tray = FakeTray()
    func card(_ generation: Int) -> DeliveredCard {
      DeliveredCard(
        identifier: "inbox-1", sessionID: nil, requestID: nil, kind: "inbox", registrationID: "dev-b", generation: 5,
        notificationID: "n1", notificationGeneration: generation)
    }
    tray.cards = [card(1)]
    await NotificationReconciler(tray: tray).reconcile(
      binding: PushBinding(id: "dev-b", generation: 5, origin: originB, tokenID: "tok-b", environment: "sandbox"),
      settled: { _ in false },
      notificationSettled: { _ in
        tray.cards = [card(2)]
        return true
      })
    XCTAssertEqual(tray.removed, [])
  }

  func testARetractBeforeTheRemindCallbackStopsIt() async {
    let harness = await makeHarness()
    let payload = tap("n1")
    await harness.model.retract(RetractPayload(notificationID: "n1", registrationID: "dev-b", generation: 5))
    await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    XCTAssertTrue(harness.tray.schedules.isEmpty)

    await harness.model.remind(
      payload, content: content(payload), deliveredAt: harness.clock.date.addingTimeInterval(1))
    XCTAssertEqual(harness.tray.schedules.count, 1)
  }

  func testARetractOfAnotherRegistrationGenerationDoesNotCancelTheReminder() async {
    let tray = FakeTray()
    let reconciler = NotificationReconciler(tray: tray)
    let payload = tap("n1")
    tray.whileScheduling = {
      await reconciler.retractDirectly(RetractPayload(notificationID: "n1", registrationID: "dev-b", generation: 4))
    }
    await reconciler.remind(payload, content: content(payload), deliveredAt: deliveredAt, allowed: { true })
    XCTAssertEqual(tray.pending.map(\.notificationID), ["n1"])
  }

  func testARetractRemovesOnlyCopiesUpToItsGeneration() async {
    let tray = FakeTray()
    func card(_ id: String, _ generation: Int?) -> DeliveredCard {
      DeliveredCard(
        identifier: id, sessionID: nil, requestID: nil, kind: "inbox", registrationID: "dev-b", generation: 5,
        notificationID: "n1", notificationGeneration: generation)
    }
    tray.cards = [card("old", 1), card("same", 2), card("new", 3), card("none", nil)]
    let retract = RetractPayload(userInfo: [
      "agnes_kind": "retract", "kind": "retract", "notification_id": "n1", "notification_generation": 2,
      "registration_id": "dev-b", "registration_generation": 5,
    ])!
    let reconciler = NotificationReconciler(tray: tray)
    await reconciler.retractDirectly(retract)
    XCTAssertEqual(tray.cards.map(\.identifier), ["new"])

    var newer = tap("n1")
    newer.notificationGeneration = 3
    await reconciler.remind(newer, content: content(newer), deliveredAt: deliveredAt, allowed: { true })
    XCTAssertEqual(tray.pending.map(\.notificationGeneration), [3])
  }

  func testRemindReplacesEveryOtherCopyOfTheSameCard() async {
    for deadline in [nil, Date(timeIntervalSince1970: 1_800_000_030)] {
      let harness = await makeHarness()
      let payload = tap("n1", deadline: deadline)
      harness.tray.cards = ["x1", "x2"].map {
        DeliveredCard(
          identifier: $0, sessionID: nil, requestID: nil, kind: "inbox", registrationID: "dev-b", generation: 5,
          notificationID: "n1")
      }
      await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
      XCTAssertEqual(Set(harness.tray.removed), ["x1", "x2"])
      XCTAssertEqual(harness.tray.cards.count + harness.tray.pending.count, 1)
    }
  }

  func testARemindAfterTheDeadlineDropsTheCard() async {
    let harness = await makeHarness()
    let payload = tap("n1", deadline: harness.clock.date)
    await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    XCTAssertTrue(harness.tray.schedules.isEmpty)
  }

  func testAReminderThatCannotBeScheduledIsPutBackQuietly() async {
    let harness = await makeHarness()
    harness.tray.failsTimed = true
    let payload = tap("n1")
    await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    XCTAssertEqual(harness.tray.cards.map(\.notificationID), ["n1"])
  }

  func testALockedPhoneWithoutABadgeStoreKeepsTheCardAndASignedOutBindingDoesNot() async {
    let store = RowBadgeStore()
    store.available = false
    let locked = await makeHarness(restored: false, locked: true, badges: store)
    let payload = tap("n1")
    await locked.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    XCTAssertEqual(locked.tray.pending.map(\.notificationID), ["n1"])

    let gone = RowBadgeStore()
    gone.rows = [
      BadgeRow(
        key: BadgeKey(registrationID: "dev-b", generation: 5), account: originB, count: nil, asOf: 0, tombstoned: true)
    ]
    let signedOut = await makeHarness(restored: false, locked: true, badges: gone)
    await signedOut.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
    XCTAssertTrue(signedOut.tray.schedules.isEmpty)
  }

  func testOnlyTheServersOwnAnswerMeansTheRowIsGone() async {
    for (code, kept) in [("Not Found", true), ("notification_not_found", false), ("proxy_error", true)] {
      let harness = await makeHarness()
      let payload = tap("n1")
      await harness.model.remind(payload, content: content(payload), deliveredAt: deliveredAt)
      await harness.inboxB.fail(.server(status: 404, code: code, message: code))
      await harness.model.didBecomeActive()
      XCTAssertEqual(harness.tray.pending.isEmpty, !kept, code)
    }
  }

  func testTheAlertLevelIsResetForAnotherPersonAndKeptForTheSameOne() async {
    let harness = await makeHarness()
    harness.push.setAlertLevel(.needsYou, origin: originB)
    harness.model.adopt(session(originB, tokenID: "tok-b2"))
    XCTAssertEqual(harness.push.alertLevel(origin: originB), .needsYou)

    harness.model.adopt(
      AuthSession(origin: originB, token: "t", tokenID: "tok-b3", email: "other@example.com", expiresAt: nil))
    XCTAssertEqual(harness.push.alertLevel(origin: originB), .everything)
  }

  func testTheCardIsSearchedInOlderPagesUntilFoundExhaustedOrBounded() async {
    func search(foundAt: Int?, last: Int, stuck: Bool = false) async -> (ConversationModel.CardSearch, Int) {
      var page = 0
      let result = await ConversationModel.searchPages(
        present: { foundAt.map { page >= $0 } ?? false },
        cursor: { page < last ? "c\(page)" : nil },
        load: { if !stuck { page += 1 } })
      return (result, page)
    }
    let found = await search(foundAt: 3, last: 20)
    XCTAssertEqual(found.0, .found)
    XCTAssertEqual(found.1, 3)
    let exhausted = await search(foundAt: nil, last: 4)
    XCTAssertEqual(exhausted.0, .missing)
    let bounded = await search(foundAt: 15, last: 20)
    XCTAssertEqual(bounded.0, .missing)
    XCTAssertEqual(bounded.1, ConversationModel.maxSearchPages)
    let offline = await search(foundAt: nil, last: 4, stuck: true)
    XCTAssertEqual(offline.0, .unknown)
  }

  private func occurrence(_ generation: Int) -> PushPayload {
    var payload = tap("n1")
    payload.notificationGeneration = generation
    return payload
  }

  func testALateOlderRetractDoesNotReviveANewerRetractedOccurrence() async {
    let tray = FakeTray()
    let reconciler = NotificationReconciler(tray: tray)
    for generation in [3, 2] {
      await reconciler.retractDirectly(
        RetractPayload(
          notificationID: "n1", registrationID: "dev-b", generation: 5, notificationGeneration: generation))
    }
    let third = occurrence(3)
    await reconciler.remind(third, content: content(third), deliveredAt: .now, allowed: { true })
    XCTAssertTrue(tray.schedules.isEmpty)
    let fourth = occurrence(4)
    await reconciler.remind(fourth, content: content(fourth), deliveredAt: .now, allowed: { true })
    XCTAssertEqual(tray.pending.map(\.notificationGeneration), [4])
  }

  func testARetractWithoutAnOccurrenceIsNotForgottenAfterANumberedOne() async {
    let tray = FakeTray()
    let clock = TestClock()
    let reconciler = NotificationReconciler(tray: tray, now: { clock.date })
    await reconciler.retractDirectly(RetractPayload(notificationID: "n1", registrationID: "dev-b", generation: 5))
    await reconciler.retractDirectly(
      RetractPayload(notificationID: "n1", registrationID: "dev-b", generation: 5, notificationGeneration: 1))
    let second = occurrence(2)
    await reconciler.remind(second, content: content(second), deliveredAt: deliveredAt, allowed: { true })
    XCTAssertTrue(tray.schedules.isEmpty)
  }

  func testAnOlderRemindThatFinishesLastNeverReplacesTheNewerReminder() async {
    let tray = FakeTray()
    let reconciler = NotificationReconciler(tray: tray)
    let older = occurrence(1)
    let newer = occurrence(2)
    let newerContent = content(newer)
    let time = deliveredAt
    tray.whileScheduling = {
      tray.whileScheduling = nil
      await reconciler.remind(newer, content: newerContent, deliveredAt: time, allowed: { true })
    }
    await reconciler.remind(older, content: content(older), deliveredAt: time, allowed: { true })
    XCTAssertEqual(tray.pending.map(\.notificationGeneration), [2])
  }

  func testACancelledOlderRemindLeavesTheNewerReminder() async {
    let tray = FakeTray()
    let reconciler = NotificationReconciler(tray: tray)
    let older = occurrence(1)
    let newer = occurrence(2)
    let newerContent = content(newer)
    let time = deliveredAt
    tray.whileScheduling = {
      tray.whileScheduling = nil
      await reconciler.remind(newer, content: newerContent, deliveredAt: time, allowed: { true })
      await reconciler.retractDirectly(
        RetractPayload(notificationID: "n1", registrationID: "dev-b", generation: 5, notificationGeneration: 1))
    }
    await reconciler.remind(older, content: content(older), deliveredAt: time, allowed: { true })
    XCTAssertEqual(tray.pending.map(\.notificationGeneration), [2])
  }

  func testAnUnknownCardSearchIsRetriedWhenTheConnectionRecovers() async {
    var ticks = 0
    var searches = 0
    let slow = await ConversationModel.locate(
      present: { false }, ready: { ticks > 500 },
      search: {
        searches += 1
        return .missing
      }, tick: { ticks += 1 })
    XCTAssertEqual(slow, .missing)
    XCTAssertEqual(searches, 1)

    var connected = true
    var offline = 0
    searches = 0
    let dropped = await ConversationModel.locate(
      present: { searches >= 2 }, ready: { connected },
      search: {
        searches += 1
        if searches == 1 {
          connected = false
          return .missing
        }
        return .found
      },
      tick: {
        if !connected {
          offline += 1
          if offline > 20 { connected = true }
        }
      })
    XCTAssertEqual(dropped, .found)
    XCTAssertEqual(searches, 2)

    searches = 0
    let failed = await ConversationModel.locate(
      present: { false }, ready: { true },
      search: {
        searches += 1
        return searches < 3 ? .unknown : .missing
      }, tick: {})
    XCTAssertEqual(failed, .missing)
    XCTAssertEqual(searches, 3)
  }

  func testAServerSummaryPayloadDecodesWithTheUpdateCategory() {
    let summary = PushPayload(userInfo: [
      "aps": ["category": PushCategory.update, "interruption-level": "active", "sound": "default"],
      "delivery_id": "d1", "kind": "inbox_summary", "registration_id": "dev-b", "registration_generation": 5,
    ])
    XCTAssertEqual(summary?.isSummary, true)
    XCTAssertEqual(summary?.needsYou, false)
    XCTAssertEqual(summary?.deliveryID, "d1")
    XCTAssertNil(
      RetractPayload(userInfo: [
        "agnes_kind": "retract", "notification_id": "n1", "notification_generation": NSNull(),
        "registration_id": "dev-b", "registration_generation": 5,
      ])?.notificationGeneration)
  }

  private func decidable(generation: Int = 1, deadline: Date? = nil) -> PushPayload {
    PushPayload(
      sessionID: "s1", registrationID: "dev-a", generation: generation, requestID: "r1", kind: "approval",
      category: PushCategory.approval, deadline: deadline, decidable: true)
  }

  @MainActor
  final class DestinationLog {
    var destinations: [ApprovalDestination] = []
  }

  private func approvals(
    _ harness: Harness, decider: FakeDecider, tray: FakeTray, timesOut: Bool = false,
    log: DestinationLog? = nil, budget: TimeInterval = ApprovalActionHandler.budget
  ) -> ApprovalActionHandler {
    let model = harness.model
    return ApprovalActionHandler(
      resolve: { model.approvalDestination(for: $0) },
      decider: { destination in
        MainActor.assumeIsolated { log?.destinations.append(destination) }
        return decider
      }, tray: tray,
      onUnauthorized: { model.expire(origin: $0, credential: $1) }, budget: budget,
      sleep: { _ in if !timesOut { try await Task.sleep(nanoseconds: 60_000_000_000) } })
  }

  private func agentContent() -> UNNotificationContent {
    let content = UNMutableNotificationContent()
    content.title = "Ana"
    return content
  }

  func testADecisionFromAnOldRegistrationOrALockedPhoneSendsNothing() async {
    let harness = await makeHarness()
    let decider = FakeDecider()
    let tray = FakeTray()
    let notice = await approvals(harness, decider: decider, tray: tray).handle(
      decidable(generation: 2), decision: .allow, identifier: "push-1", content: UNNotificationContent())
    XCTAssertEqual(notice, .openToCheck)

    let locked = await makeHarness(locked: true)
    let lockedNotice = await approvals(locked, decider: decider, tray: tray).handle(
      decidable(), decision: .allow, identifier: "push-2", content: UNNotificationContent())
    XCTAssertEqual(lockedNotice, .openToCheck)

    let calls = await decider.calls
    XCTAssertEqual(calls, [])
    XCTAssertEqual(tray.schedules.map(\.content.body), [PhoneText.decideOpenToCheck, PhoneText.decideOpenToCheck])
  }

  func testTheAnswerUsesTheSignInTokenAndA401ExpiresOnlyThatAccount() async {
    let harness = await makeHarness()
    let log = DestinationLog()
    let decider = FakeDecider()
    let tray = FakeTray()
    let sent = await approvals(harness, decider: decider, tray: tray, log: log).handle(
      decidable(), decision: .allow, identifier: "push-1", content: agentContent())
    XCTAssertEqual(sent, .sent)
    let account = harness.model.accounts.first { $0.origin == originA }
    XCTAssertEqual(log.destinations.first?.token, "secret-tok-a")
    XCTAssertEqual(log.destinations.first?.account, account?.credential)
    XCTAssertNotEqual(log.destinations.first?.token, account?.credential)

    await decider.answer(.failure(APIError.unauthorized))
    let notice = await approvals(harness, decider: decider, tray: tray).handle(
      decidable(), decision: .allow, identifier: "push-2", content: UNNotificationContent())
    XCTAssertEqual(notice, .openToCheck)
    let calls = await decider.calls
    XCTAssertEqual(calls, ["s1/r1/allow", "s1/r1/allow"])
    XCTAssertEqual(tray.removed, ["push-1", "push-2"])
    XCTAssertEqual(tray.schedules.last?.content.body, PhoneText.decideOpenToCheck)
    XCTAssertEqual(tray.schedules.last?.content.categoryIdentifier, PushCategory.update)
    XCTAssertFalse(harness.model.accounts.contains { $0.origin == originA })
    XCTAssertTrue(harness.model.accounts.contains { $0.origin == originB })
  }

  func testAnAnswerThatLostIsNeverShownAsApproved() async {
    XCTAssertEqual(DecideOutcome.of(.object(["delivered": .bool(true), "outcome": .string("delivered")])), .sent)
    XCTAssertEqual(
      DecideOutcome.of(
        .object([
          "delivered": .bool(false), "outcome": .string("failed"), "reason": .string("already_answered"),
        ])), .alreadyAnswered)
    XCTAssertEqual(
      DecideOutcome.of(.object(["delivered": .bool(false), "reason": .string("unknown_request")])), .noLongerWaiting)
    XCTAssertEqual(DecideOutcome.of(.object(["delivered": .bool(false), "outcome": .string("failed")])), .unconfirmed)

    let harness = await makeHarness()
    let decider = FakeDecider()
    await decider.answer(.success(.alreadyAnswered))
    let tray = FakeTray()
    let notice = await approvals(harness, decider: decider, tray: tray).handle(
      decidable(), decision: .allow, identifier: "push-1", content: UNNotificationContent())
    XCTAssertEqual(notice, .alreadyAnswered)
    let body = tray.schedules.first?.content.body ?? ""
    XCTAssertEqual(body, PhoneText.decideAlreadyAnswered)
    XCTAssertFalse(body.localizedCaseInsensitiveContains("approved"))
  }

  func testSuccessIsAQuietSentNoticeAndAReusedKeyIsDecidedHere() async {
    let harness = await makeHarness()
    let decider = FakeDecider()
    let tray = FakeTray()
    _ = await approvals(harness, decider: decider, tray: tray).handle(
      decidable(), decision: .allow, identifier: "push-1", content: agentContent())
    await decider.answer(.success(.decidedHere))
    _ = await approvals(harness, decider: decider, tray: tray).handle(
      decidable(), decision: .allow, identifier: "push-2", content: UNNotificationContent())
    XCTAssertEqual(tray.schedules.map(\.content.body), [PhoneText.decideSent("Ana"), PhoneText.decideDecidedHere])
    XCTAssertEqual(tray.schedules.map(\.content.categoryIdentifier), [PushCategory.update, PushCategory.update])
    XCTAssertEqual(tray.schedules.map(\.content.interruptionLevel), [.passive, .passive])
    XCTAssertNil(tray.schedules.first?.content.sound)
    XCTAssertFalse(tray.schedules.contains { $0.content.body.localizedCaseInsensitiveContains("approved") })
  }

  func testAPassedPhoneDeadlineStillLetsTheServerDecide() async {
    let harness = await makeHarness()
    let decider = FakeDecider()
    await decider.answer(.success(.noLongerWaiting))
    let tray = FakeTray()
    let notice = await approvals(harness, decider: decider, tray: tray).handle(
      decidable(deadline: harness.clock.date.addingTimeInterval(-60)), decision: .allow, identifier: "push-1",
      content: UNNotificationContent())
    XCTAssertEqual(notice, .noLongerWaiting)
    let calls = await decider.calls
    XCTAssertEqual(calls, ["s1/r1/allow"])
    XCTAssertEqual(tray.schedules.map(\.content.body), [PhoneText.decideNoLongerWaiting])
  }

  func testTheSystemIsToldOnceWhenTheDecisionSucceedsFailsOrTimesOut() async {
    let harness = await makeHarness()
    let cases: [(Result<DecideOutcome, Error>, Bool, ApprovalNotice)] = [
      (.success(.sent), false, .sent),
      (.failure(APIError.transport("offline")), false, .openToCheck),
      (.success(.sent), true, .openToCheck),
    ]
    for (result, timesOut, expected) in cases {
      let decider = FakeDecider()
      await decider.answer(result)
      if timesOut { await decider.hang() }
      let tray = FakeTray()
      let done = expectation(description: "completion")
      done.assertForOverFulfill = true
      approvals(harness, decider: decider, tray: tray, timesOut: timesOut).respond(
        decidable(), decision: .deny, identifier: "push-1", content: UNNotificationContent()
      ) { done.fulfill() }
      await fulfillment(of: [done], timeout: 5)
      try? await Task.sleep(nanoseconds: 50_000_000)
      XCTAssertEqual(tray.removed, ["push-1"])
      XCTAssertEqual(tray.schedules.map(\.content.body), [expected.text(agent: "")])
    }
  }

  func testAStuckNoticeStillCompletesWithinTheBudget() async {
    let harness = await makeHarness()
    let tray = FakeTray()
    tray.whileScheduling = { try? await Task.sleep(nanoseconds: 60_000_000_000) }
    let done = expectation(description: "completion")
    done.assertForOverFulfill = true
    approvals(harness, decider: FakeDecider(), tray: tray, budget: 0.2).respond(
      decidable(), decision: .allow, identifier: "push-1", content: UNNotificationContent()
    ) { done.fulfill() }
    await fulfillment(of: [done], timeout: 5)
    try? await Task.sleep(nanoseconds: 300_000_000)
  }
}
