import Foundation
import UIKit
import UserNotifications

@MainActor
final class SystemPushCenter: PushSystem {
  func authorizationStatus() async -> PushAuthorization {
    let settings = await UNUserNotificationCenter.current().notificationSettings()
    switch settings.authorizationStatus {
    case .notDetermined: return .notDetermined
    case .denied: return .denied
    default: return .authorized
    }
  }

  func requestAuthorization() async -> Bool {
    (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])) ?? false
  }

  func registerForRemoteNotifications() {
    UIApplication.shared.registerForRemoteNotifications()
  }

  func clearDelivered() {
    UNUserNotificationCenter.current().removeAllDeliveredNotifications()
  }

  func openSettings() {
    guard let url = URL(string: UIApplication.openSettingsURLString) else { return }
    UIApplication.shared.open(url)
  }
}

extension PushRegistrar {
  static func live() -> PushRegistrar {
    PushRegistrar(
      system: SystemPushCenter(),
      makeBackend: { session in session.originURL.map { AgnesAPI(origin: $0, token: session.token) } },
      store: PushBindingKeychain(),
      environment: PushEnvironment.current)
  }
}
