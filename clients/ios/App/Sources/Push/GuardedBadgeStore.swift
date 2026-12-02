import Foundation
import UIKit

@MainActor
private final class BackgroundTaskBox {
  var identifier: UIBackgroundTaskIdentifier = .invalid
}

final class GuardedBadgeStore: BadgeStoring, @unchecked Sendable {
  static let minimumBackgroundSeconds: TimeInterval = 2

  private let open: () -> BadgeStoring?
  private var opened: BadgeStoring?

  init(open: @escaping () -> BadgeStoring?) {
    self.open = open
  }

  static func appGroup() -> GuardedBadgeStore {
    GuardedBadgeStore(open: { SQLiteBadgeStore.appGroup() })
  }

  private func guarded<T>(_ skipped: T, _ body: (BadgeStoring) -> T) -> T {
    MainActor.assumeIsolated {
      let application = UIApplication.shared
      if application.applicationState == .background,
        application.backgroundTimeRemaining < Self.minimumBackgroundSeconds
      {
        return skipped
      }
      let box = BackgroundTaskBox()
      box.identifier = application.beginBackgroundTask(withName: "AgnesBadgeStore") {
        guard box.identifier != .invalid else { return }
        application.endBackgroundTask(box.identifier)
        box.identifier = .invalid
      }
      if box.identifier == .invalid, application.applicationState != .active { return skipped }
      defer {
        if box.identifier != .invalid {
          application.endBackgroundTask(box.identifier)
          box.identifier = .invalid
        }
      }
      if opened == nil { opened = open() }
      guard let inner = opened else { return skipped }
      return body(inner)
    }
  }

  func activate(_ key: BadgeKey, account: String, seed: BadgeSeed?, reactivate: Bool) -> Bool {
    guarded(false) { $0.activate(key, account: account, seed: seed, reactivate: reactivate) }
  }

  func tombstone(_ key: BadgeKey, account: String) -> Bool {
    guarded(false) { $0.tombstone(key, account: account) }
  }

  func tombstoneAll(except keep: Set<BadgeKey>) -> Bool {
    guarded(false) { $0.tombstoneAll(except: keep) }
  }

  func apply(_ key: BadgeKey, count: Int, asOf: Int64?) -> BadgeApplyResult {
    guarded(.failed) { $0.apply(key, count: count, asOf: asOf) }
  }

  func applyAccount(_ origin: String, count: Int, asOf: Int64?) -> BadgeApplyResult {
    guarded(.failed) { $0.applyAccount(origin, count: count, asOf: asOf) }
  }

  func activeRows() -> [BadgeRow]? {
    guarded(nil) { $0.activeRows() }
  }

  func row(_ key: BadgeKey) -> BadgeRow? {
    guarded(nil) { $0.row(key) }
  }
}
