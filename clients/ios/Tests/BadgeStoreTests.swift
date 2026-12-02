import AgnesCore
import UserNotifications
import XCTest

@testable import AgnesPhone

extension SQLiteBadgeStore {
  fileprivate func activate(_ key: BadgeKey, account: String) -> Bool {
    activate(key, account: account, seed: nil, reactivate: true)
  }
}

@MainActor
final class BadgeStoreTests: XCTestCase {
  private let keyA = BadgeKey(registrationID: "dev-a", generation: 1)
  private let keyB = BadgeKey(registrationID: "dev-b", generation: 5)
  private var directories: [URL] = []

  override func tearDown() {
    for directory in directories { try? FileManager.default.removeItem(at: directory) }
    directories = []
    super.tearDown()
  }

  private func makeStore() -> SQLiteBadgeStore {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent("badges-\(UUID().uuidString)")
    directories.append(directory)
    return SQLiteBadgeStore(directory: directory)!
  }

  private func payload(_ key: BadgeKey, count: Int, asOf: Int64) -> [AnyHashable: Any] {
    [
      "registration_id": key.registrationID, "registration_generation": NSNumber(value: key.generation),
      "agnes_badge": NSNumber(value: count), "agnes_badge_as_of": NSNumber(value: asOf),
      "aps": ["badge": 9, "mutable-content": 1],
    ]
  }

  private func content(_ userInfo: [AnyHashable: Any]) -> UNNotificationContent {
    let content = UNMutableNotificationContent()
    content.title = "Agent answered"
    content.badge = 9
    content.userInfo = userInfo
    return content
  }

  func testAnOlderUpdateDoesNotOverwriteANewerCount() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))

    XCTAssertEqual(store.apply(keyA, count: 0, asOf: 2_000), .applied(total: 0))
    XCTAssertEqual(store.apply(keyA, count: 3, asOf: 1_000), .stale(total: 0))
    XCTAssertEqual(store.apply(keyA, count: 3, asOf: 2_000), .stale(total: 0))
    XCTAssertEqual(store.row(keyA)?.count, 0)

    XCTAssertEqual(store.apply(keyA, count: 4, asOf: 3_000), .applied(total: 4))
    XCTAssertEqual(store.row(keyA)?.asOf, 3_000)
  }

  func testATombstonedBindingIgnoresLaterUpdatesAndIsNotRecreatedByThem() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertEqual(store.apply(keyA, count: 2, asOf: 1_000), .applied(total: 2))

    XCTAssertTrue(store.tombstone(keyA, account: "https://a.invalid"))
    XCTAssertEqual(store.apply(keyA, count: 5, asOf: 2_000), .unknown)
    XCTAssertEqual(store.apply(keyB, count: 5, asOf: 2_000), .unknown)
    XCTAssertNil(store.row(keyB))
    XCTAssertEqual(store.total(), 0)
    XCTAssertEqual(store.row(keyA)?.tombstoned, true)

    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertEqual(store.apply(keyA, count: 1, asOf: 900), .stale(total: 2))
    XCTAssertEqual(store.apply(keyA, count: 5, asOf: 3_000), .applied(total: 5))
  }

  func testTheIconIsTheSumOverActiveBindingsOnly() {
    let store = makeStore()
    let older = BadgeKey(registrationID: "dev-a", generation: 0)
    XCTAssertTrue(store.activate(older, account: "https://a.invalid"))
    XCTAssertEqual(store.apply(older, count: 7, asOf: 500), .applied(total: 7))
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertTrue(store.activate(keyB, account: "https://b.invalid"))

    XCTAssertEqual(store.apply(keyA, count: 2, asOf: 1_000), .applied(total: 2))
    XCTAssertEqual(store.apply(keyB, count: 3, asOf: 1_000), .applied(total: 5))
    XCTAssertEqual(store.row(older)?.tombstoned, true)

    XCTAssertTrue(store.tombstone(keyB, account: "https://b.invalid"))
    XCTAssertEqual(store.total(), 2)
    XCTAssertTrue(store.tombstoneAll(except: []))
    XCTAssertEqual(store.total(), 0)
  }

  func testTheExtensionSetsTheSumForAKnownBinding() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertTrue(store.activate(keyB, account: "https://b.invalid"))
    XCTAssertEqual(store.apply(keyB, count: 4, asOf: 1_000), .applied(total: 4))

    let delivered = BadgeDelivery.content(content(payload(keyA, count: 2, asOf: 2_000)), store: store)

    XCTAssertEqual(delivered.badge, 6)
    XCTAssertEqual(delivered.title, "Agent answered")
  }

  func testAnUnknownTombstonedOrIncompletePushShowsTheStoreTotalNotItsOwnBadge() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertEqual(store.apply(keyA, count: 2, asOf: 1_000), .applied(total: 2))
    XCTAssertTrue(store.activate(keyB, account: "https://b.invalid"))
    XCTAssertTrue(store.tombstone(keyB, account: "https://b.invalid"))

    let unknown = BadgeKey(registrationID: "dev-x", generation: 1)
    XCTAssertEqual(BadgeDelivery.content(content(payload(unknown, count: 7, asOf: 2_000)), store: store).badge, 2)
    XCTAssertEqual(BadgeDelivery.content(content(payload(keyB, count: 7, asOf: 2_000)), store: store).badge, 2)
    var missing = payload(keyA, count: 7, asOf: 2_000)
    missing["agnes_badge_as_of"] = nil
    let incomplete = BadgeDelivery.content(content(missing), store: store)
    XCTAssertEqual(incomplete.badge, 2)
    XCTAssertEqual(incomplete.title, "Agent answered")
    XCTAssertEqual(store.row(keyA)?.count, 2)
    XCTAssertNil(store.row(unknown))
  }

  func testAnUnseededBindingIsLeftOutOfTheSumAndSeededFromTheLatestReading() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertEqual(store.apply(keyA, count: 2, asOf: 1_000), .applied(total: 2))
    XCTAssertTrue(store.activate(keyB, account: "https://b.invalid"))
    XCTAssertNil(store.row(keyB)?.count)
    XCTAssertEqual(store.total(), 2)
    XCTAssertEqual(
      BadgeTotal.icon(
        stored: store.activeRows(), keys: ["https://a.invalid": keyA, "https://b.invalid": keyB],
        counts: ["https://a.invalid": 9, "https://b.invalid": 5], accounts: ["https://a.invalid", "https://b.invalid"]),
      7)

    let seeded = BadgeKey(registrationID: "dev-c", generation: 1)
    XCTAssertTrue(
      store.activate(seeded, account: "https://c.invalid", seed: BadgeSeed(count: 4, asOf: 3_000), reactivate: true))
    XCTAssertEqual(store.row(seeded)?.count, 4)
    XCTAssertEqual(store.row(seeded)?.asOf, 3_000)
    XCTAssertEqual(store.apply(seeded, count: 1, asOf: 2_000), .stale(total: 6))
  }

  func testLoadingAStoredBindingKeepsItsTombstoneAndOnlyARegistrationReactivatesIt() async {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertTrue(store.tombstone(keyA, account: "https://a.invalid"))
    let session = AuthSession(
      origin: "https://a.invalid", token: "secret", tokenID: "tok-a", email: "a@example.com", expiresAt: nil)
    let bindings = FakePushStore()
    _ = bindings.save(
      PushBinding(id: "dev-a", generation: 1, origin: session.origin, tokenID: "tok-a", environment: "sandbox"))
    let backend = FakePushBackend()
    backend.results = [.success(PushRegistration(id: "dev-a", generation: 1))]
    let push = PushRegistrar(
      system: FakePushSystem(status: .authorized), makeBackend: { _ in backend }, store: bindings,
      environment: "sandbox", defaults: UserDefaults(suiteName: "BadgeStoreTests-\(UUID().uuidString)")!,
      sleep: { _ in }, badges: store)

    push.begin(Account(session: session, credential: "c1"))
    push.retainCurrentBadges()
    XCTAssertEqual(store.row(keyA)?.tombstoned, true)
    XCTAssertEqual(store.apply(keyA, count: 3, asOf: 1_000), .unknown)

    push.receive(deviceToken: Data(repeating: 0xAB, count: 32))
    await push.waitForRegistration()
    XCTAssertEqual(store.row(keyA)?.tombstoned, false)
    XCTAssertEqual(store.apply(keyA, count: 3, asOf: 1_000), .applied(total: 3))
  }

  func testTheForegroundRepairTombstonesARowWhoseTombstoneWasLost() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertEqual(store.apply(keyA, count: 3, asOf: 1_000), .applied(total: 3))
    let push = PushRegistrar(
      system: FakePushSystem(status: .authorized), makeBackend: { _ in nil }, store: FakePushStore(),
      environment: "sandbox", defaults: UserDefaults(suiteName: "BadgeStoreTests-\(UUID().uuidString)")!,
      badges: store)

    push.retainCurrentBadges()

    XCTAssertEqual(store.row(keyA)?.tombstoned, true)
    XCTAssertEqual(store.total(), 0)
  }

  func testTheSumIncludesAnAccountWithoutAPushBindingAndTheExtensionNeverWritesIt() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertEqual(store.apply(keyA, count: 2, asOf: 1_000), .applied(total: 2))

    XCTAssertEqual(store.applyAccount("https://b.invalid", count: 3, asOf: 1_000), .applied(total: 5))
    XCTAssertEqual(store.applyAccount("https://b.invalid", count: 9, asOf: 900), .stale(total: 5))
    XCTAssertEqual(
      BadgeTotal.icon(
        stored: store.activeRows(), keys: ["https://a.invalid": keyA], counts: [:],
        accounts: ["https://a.invalid", "https://b.invalid"]), 5)

    let accountOnly = BadgeKey.account("https://b.invalid")
    let delivered = BadgeDelivery.content(content(payload(accountOnly, count: 8, asOf: 2_000)), store: store)
    XCTAssertEqual(delivered.badge, 5)
    XCTAssertEqual(store.row(accountOnly)?.count, 3)
  }

  func testAnAccountIsNotCountedTwiceOnceItGetsAPushBinding() {
    let store = makeStore()
    XCTAssertEqual(store.applyAccount("https://a.invalid", count: 4, asOf: 1_000), .applied(total: 4))

    XCTAssertTrue(
      store.activate(keyA, account: "https://a.invalid", seed: BadgeSeed(count: 4, asOf: 1_000), reactivate: true))

    XCTAssertEqual(store.total(), 4)
    XCTAssertEqual(store.row(BadgeKey.account("https://a.invalid"))?.tombstoned, true)
    XCTAssertEqual(store.applyAccount("https://a.invalid", count: 6, asOf: 2_000), .unknown)
    XCTAssertEqual(store.apply(keyA, count: 6, asOf: 2_000), .applied(total: 6))
    XCTAssertEqual(
      BadgeTotal.icon(
        stored: store.activeRows(), keys: ["https://a.invalid": keyA], counts: ["https://a.invalid": 6],
        accounts: ["https://a.invalid"]), 6)
  }

  func testTheFirstBindingTakesOverTheCountOnlyRowUnlessTheAppHasANewerReading() {
    let store = makeStore()
    XCTAssertEqual(store.applyAccount("https://a.invalid", count: 4, asOf: 1_000), .applied(total: 4))
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid", seed: nil, reactivate: true))
    XCTAssertEqual(store.row(keyA)?.count, 4)
    XCTAssertEqual(store.row(keyA)?.asOf, 1_000)
    XCTAssertEqual(store.total(), 4)

    XCTAssertEqual(store.applyAccount("https://b.invalid", count: 4, asOf: 1_000), .applied(total: 8))
    XCTAssertTrue(
      store.activate(keyB, account: "https://b.invalid", seed: BadgeSeed(count: 1, asOf: 2_000), reactivate: true))
    XCTAssertEqual(store.row(keyB)?.count, 1)
    XCTAssertEqual(store.total(), 5)
  }

  func testReactivatingATombstonedCountOnlyRowStartsFromAnUnknownCount() {
    let store = makeStore()
    let accountKey = BadgeKey.account("https://a.invalid")
    XCTAssertEqual(store.applyAccount("https://a.invalid", count: 6, asOf: 5_000), .applied(total: 6))
    XCTAssertTrue(store.tombstone(accountKey, account: "https://a.invalid"))

    XCTAssertEqual(store.applyAccount("https://a.invalid", count: 1, asOf: 1_000), .applied(total: 1))
    XCTAssertEqual(store.row(accountKey)?.count, 1)
    XCTAssertEqual(store.row(accountKey)?.asOf, 1_000)
  }

  func testABindingThatStaysTombstonedLeavesTheCountOnlyRowActive() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.invalid"))
    XCTAssertTrue(store.tombstone(keyA, account: "https://a.invalid"))
    XCTAssertEqual(store.applyAccount("https://a.invalid", count: 3, asOf: 1_000), .applied(total: 3))

    XCTAssertTrue(
      store.activate(keyA, account: "https://a.invalid", seed: BadgeSeed(count: 3, asOf: 1_000), reactivate: false))

    XCTAssertEqual(store.row(keyA)?.tombstoned, true)
    XCTAssertEqual(store.row(BadgeKey.account("https://a.invalid"))?.tombstoned, false)
    XCTAssertEqual(store.total(), 3)
  }

  func testWithoutTheAppGroupContainerTheIconFallsBackToTheInMemorySum() {
    XCTAssertNil(SQLiteBadgeStore(directory: nil))
    let file = FileManager.default.temporaryDirectory.appendingPathComponent("badges-file-\(UUID().uuidString)")
    directories.append(file)
    XCTAssertTrue(FileManager.default.createFile(atPath: file.path, contents: Data()))
    XCTAssertNil(SQLiteBadgeStore(directory: file))

    let original = content(payload(keyA, count: 2, asOf: 2_000))
    XCTAssertTrue(BadgeDelivery.content(original, store: nil) === original)
    XCTAssertEqual(BadgeDelivery.content(original, store: nil).badge, 9)

    let counts = ["https://a.invalid": 2, "https://b.invalid": 3]
    XCTAssertEqual(
      BadgeTotal.icon(
        stored: nil, keys: ["https://a.invalid": keyA], counts: counts,
        accounts: ["https://a.invalid", "https://b.invalid"]), 5)
  }

  func testSigningOutTombstonesTheBindingBeforeItIsRemoved() async {
    let store = makeStore()
    let session = AuthSession(
      origin: "https://a.invalid", token: "secret", tokenID: "tok-a", email: "a@example.com", expiresAt: nil)
    let bindings = FakePushStore()
    _ = bindings.save(
      PushBinding(id: "dev-a", generation: 1, origin: session.origin, tokenID: "tok-a", environment: "sandbox"))
    let push = PushRegistrar(
      system: FakePushSystem(status: .authorized), makeBackend: { _ in nil }, store: bindings,
      environment: "sandbox", defaults: UserDefaults(suiteName: "BadgeStoreTests-\(UUID().uuidString)")!,
      badges: store)

    push.begin(Account(session: session, credential: "c1"))
    XCTAssertEqual(store.apply(keyA, count: 3, asOf: 1_000), .applied(total: 3))

    _ = push.end(origin: session.origin)

    XCTAssertEqual(store.apply(keyA, count: 4, asOf: 2_000), .unknown)
    XCTAssertEqual(store.total(), 0)
  }
}
