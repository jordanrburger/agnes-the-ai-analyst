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
    XCTAssertTrue(store.activate(keyA, account: "https://agnes.keboola.dev", seed: nil, reactivate: true))
    XCTAssertTrue(store.activate(keyB, account: "https://other.example.com", seed: nil, reactivate: true))
    return store
  }

  func testWithTwoAccountsTheSubtitleIsTheInstanceName() {
    let delivered = BadgeDelivery.content(alert(keyA, instanceName: "Keboola Dev"), store: twoAccounts())
    XCTAssertEqual(delivered.subtitle, "Keboola Dev")
    XCTAssertEqual(delivered.title, "Agent answered")
  }

  func testWithTwoAccountsAndNoInstanceNameTheSubtitleIsTheHost() {
    let store = twoAccounts()
    XCTAssertEqual(BadgeDelivery.content(alert(keyA), store: store).subtitle, "agnes.keboola.dev")
    XCTAssertEqual(BadgeDelivery.content(alert(keyB, instanceName: "  "), store: store).subtitle, "other.example.com")
  }

  func testWithOneAccountTheSubtitleIsUnchanged() {
    let store = makeStore()
    XCTAssertTrue(store.activate(keyA, account: "https://agnes.keboola.dev", seed: nil, reactivate: true))
    XCTAssertEqual(BadgeDelivery.content(alert(keyA, instanceName: "Keboola Dev"), store: store).subtitle, "Original")
  }

  func testAnUnknownOrTombstonedBindingKeepsTheSubtitle() {
    let store = twoAccounts()
    XCTAssertTrue(store.activate(keyC, account: "https://third.example.com", seed: nil, reactivate: true))
    XCTAssertTrue(store.tombstone(keyB, account: "https://other.example.com"))
    let unknown = BadgeKey(registrationID: "dev-x", generation: 1)
    XCTAssertEqual(BadgeDelivery.content(alert(unknown, instanceName: "Keboola Dev"), store: store).subtitle, "Original")
    XCTAssertEqual(BadgeDelivery.content(alert(keyB, instanceName: "Keboola Dev"), store: store).subtitle, "Original")
    XCTAssertEqual(BadgeDelivery.content(alert(keyC), store: store).subtitle, "third.example.com")
  }
}
