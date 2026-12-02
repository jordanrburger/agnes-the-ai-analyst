import Foundation
import UserNotifications

struct BadgePush: Equatable, Sendable {
  let key: BadgeKey
  let count: Int
  let asOf: Int64

  init?(userInfo: [AnyHashable: Any]) {
    guard let key = Self.key(userInfo),
      let count = Self.integer(userInfo["agnes_badge"]), count >= 0,
      let asOf = Self.integer(userInfo["agnes_badge_as_of"]), asOf > 0
    else { return nil }
    self.key = key
    self.count = Int(count)
    self.asOf = asOf
  }

  static func key(_ userInfo: [AnyHashable: Any]) -> BadgeKey? {
    guard let registrationID = userInfo["registration_id"] as? String, !registrationID.isEmpty,
      !registrationID.hasPrefix(BadgeKey.accountPrefix),
      let generation = integer(userInfo["registration_generation"])
    else { return nil }
    return BadgeKey(registrationID: registrationID, generation: Int(generation))
  }

  private static func integer(_ value: Any?) -> Int64? {
    guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
    let double = number.doubleValue
    guard double.rounded() == double, double.magnitude <= 9_007_199_254_740_992 else { return nil }
    return number.int64Value
  }
}

enum BadgeDelivery {
  static func badge(for userInfo: [AnyHashable: Any], store: BadgeStoring?) -> Int? {
    guard let store else { return nil }
    guard let push = BadgePush(userInfo: userInfo) else { return store.total() }
    switch store.apply(push.key, count: push.count, asOf: push.asOf) {
    case .applied(let total), .stale(let total): return total
    case .unknown: return store.total()
    case .failed: return nil
    }
  }

  static func content(_ original: UNNotificationContent, store: BadgeStoring?) -> UNNotificationContent {
    guard let total = badge(for: original.userInfo, store: store),
      let content = original.mutableCopy() as? UNMutableNotificationContent
    else { return original }
    content.badge = NSNumber(value: total)
    return content
  }

  static func serverLabel(for userInfo: [AnyHashable: Any], store: BadgeStoring?) -> String? {
    guard let store, let key = BadgePush.key(userInfo), let rows = store.activeRows(),
      let row = rows.first(where: { $0.key == key }), Set(rows.map(\.account)).count >= 2
    else { return nil }
    let label = ServerDisplay.host(row.account)
    return label.isEmpty ? nil : label
  }

  static func subtitle(_ phrase: String, label: String) -> String {
    let phrase = phrase.trimmingCharacters(in: .whitespacesAndNewlines)
    return phrase.isEmpty ? label : "\(phrase) · \(label)"
  }

  static func labeled(_ original: UNNotificationContent, store: BadgeStoring?) -> UNNotificationContent {
    guard let label = serverLabel(for: original.userInfo, store: store),
      let content = original.mutableCopy() as? UNMutableNotificationContent
    else { return original }
    content.subtitle = subtitle(original.subtitle, label: label)
    return content
  }
}
