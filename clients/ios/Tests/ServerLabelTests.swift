import UserNotifications
import XCTest

@testable import AgnesPhone

final class ServerLabelTests: XCTestCase {
  private let keyA = BadgeKey(registrationID: "dev-a", generation: 1)
  private let keyB = BadgeKey(registrationID: "dev-b", generation: 5)
  private let keyC = BadgeKey(registrationID: "dev-c", generation: 2)
  private var directories: [URL] = []

  override func tearDown() {
    for directory in directories { try? FileManager.default.removeItem(at: directory) }
    directories = []
    super.tearDown()
  }

  private func makeStore() -> SQLiteBadgeStore {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent("labels-\(UUID().uuidString)")
    directories.append(directory)
    return SQLiteBadgeStore(directory: directory)!
  }

  private func alert(_ key: BadgeKey, instanceName: String? = nil) -> UNNotificationContent {
    let content = UNMutableNotificationContent()
    content.title = "Agent answered"
    content.subtitle = "Original"
    var userInfo: [AnyHashable: Any] = [
      "registration_id": key.registrationID, "registration_generation": NSNumber(value: key.generation),
      "aps": ["mutable-content": 1],
    ]
    if let instanceName { userInfo["agnes_instance_name"] = instanceName }
    content.userInfo = userInfo
    return content
  }

  private func twoAccounts() -> SQLiteBadgeStore {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.example.com", seed: nil, reactivate: true))
    XCTAssertTrue(store.activate(keyB, account: "https://b.example.com", seed: nil, reactivate: true))
    return store
  }

  func testWithTwoAccountsTheSubtitleIsTheBindingsHostEvenWhenThePayloadNamesAnother() {
    let store = twoAccounts()
    let delivered = BadgeDelivery.labeled(alert(keyA, instanceName: "b.example.com"), store: store)
    XCTAssertEqual(delivered.subtitle, "Original · a.example.com")
    XCTAssertEqual(delivered.title, "Agent answered")
    XCTAssertEqual(BadgeDelivery.labeled(alert(keyB), store: store).subtitle, "Original · b.example.com")
  }

  func testAnAlertWithoutAPhraseShowsOnlyTheServer() {
    let store = twoAccounts()
    let content = alert(keyA).mutableCopy() as! UNMutableNotificationContent
    content.subtitle = " "
    XCTAssertEqual(BadgeDelivery.labeled(content, store: store).subtitle, "a.example.com")
  }

  func testTheLabelKeepsTheComputedBadge() {
    let store = twoAccounts()
    let original = alert(keyA)
    let badged = BadgeDelivery.content(original, store: store)
    XCTAssertEqual(BadgeDelivery.labeled(badged, store: store).badge, badged.badge)
  }

  func testTwoServersOnOneHostAreLabelledWithTheirPorts() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.example.com:8443", seed: nil, reactivate: true))
    XCTAssertTrue(store.activate(keyB, account: "https://a.example.com:9443", seed: nil, reactivate: true))
    XCTAssertEqual(BadgeDelivery.labeled(alert(keyA), store: store).subtitle, "Original · a.example.com:8443")
    XCTAssertEqual(BadgeDelivery.labeled(alert(keyB), store: store).subtitle, "Original · a.example.com:9443")
  }

  func testWithOneAccountTheSubtitleIsUnchanged() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://a.example.com", seed: nil, reactivate: true))
    XCTAssertEqual(BadgeDelivery.labeled(alert(keyA, instanceName: "Keboola Dev"), store: store).subtitle, "Original")
  }

  func testAnUnknownOrTombstonedBindingKeepsTheSubtitle() {
    let store = twoAccounts()
    XCTAssertTrue(store.activate(keyC, account: "https://c.example.com", seed: nil, reactivate: true))
    XCTAssertTrue(store.tombstone(keyB, account: "https://b.example.com"))
    let unknown = BadgeKey(registrationID: "dev-x", generation: 1)
    XCTAssertEqual(BadgeDelivery.labeled(alert(unknown, instanceName: "Keboola Dev"), store: store).subtitle, "Original")
    XCTAssertEqual(BadgeDelivery.labeled(alert(keyB, instanceName: "Keboola Dev"), store: store).subtitle, "Original")
    XCTAssertEqual(BadgeDelivery.labeled(alert(keyC), store: store).subtitle, "Original · c.example.com")
  }
}
