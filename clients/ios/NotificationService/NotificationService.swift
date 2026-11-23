import Foundation
import UserNotifications

final class NotificationService: UNNotificationServiceExtension {
  private let lock = NSLock()
  private var deliver: ((UNNotificationContent) -> Void)?
  private var original: UNNotificationContent?

  override func didReceive(
    _ request: UNNotificationRequest, withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void
  ) {
    lock.lock()
    deliver = contentHandler
    original = request.content
    lock.unlock()
    let store = SQLiteBadgeStore.appGroup()
    let badged = BadgeDelivery.content(request.content, store: store)
    lock.lock()
    original = badged
    lock.unlock()
    finish(BadgeDelivery.labeled(badged, store: store))
  }

  override func serviceExtensionTimeWillExpire() {
    lock.lock()
    let handler = deliver
    let content = original
    deliver = nil
    lock.unlock()
    if let handler, let content { handler(content) }
  }

  private func finish(_ content: UNNotificationContent) {
    lock.lock()
    let handler = deliver
    deliver = nil
    lock.unlock()
    handler?(content)
  }
}
