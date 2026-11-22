import Foundation
import UIKit

@MainActor
private final class BackgroundTaskBox {
  var identifier: UIBackgroundTaskIdentifier = .invalid
}

final class GuardedBadgeStore: BadgeStoring {
  static let minimumBackgroundSeconds: TimeInterval = 2

  private let inner: BadgeStoring

  init(_ inner: BadgeStoring) {
    self.inner = inner
  }

  static func appGroup() -> GuardedBadgeStore? {
    SQLiteBadgeStore.appGroup().map(GuardedBadgeStore.init)
  }

  private func guarded<T>(_ skipped: T, _ body: () -> T) -> T {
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
      return body()
    }
  }

  func activate(_ key: BadgeKey, account: String, seed: BadgeSeed?, reactivate: Bool) -> Bool {
    guarded(false) { inner.activate(key, account: account, seed: seed, reactivate: reactivate) }
  }

  func tombstone(_ key: BadgeKey, account: String) -> Bool {
    guarded(false) { inner.tombstone(key, account: account) }
  }

  func tombstoneAll(except keep: Set<BadgeKey>) -> Bool {
    guarded(false) { inner.tombstoneAll(except: keep) }
  }

  func apply(_ key: BadgeKey, count: Int, asOf: Int64?) -> BadgeApplyResult {
    guarded(.failed) { inner.apply(key, count: count, asOf: asOf) }
  }

  func activeRows() -> [BadgeRow]? {
    guarded(nil) { inner.activeRows() }
  }

  func row(_ key: BadgeKey) -> BadgeRow? {
    guarded(nil) { inner.row(key) }
  }
}
