import SwiftUI
import UIKit
import UserNotifications

@MainActor
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
  let model = AppModel()

  override init() {
    super.init()
    AgnesAPI.removeStaleShareFiles()
    UNUserNotificationCenter.current().delegate = self
    UNUserNotificationCenter.current().setNotificationCategories(PushCategory.all)
  }

  func application(
    _ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data
  ) {
    model.push.receive(deviceToken: deviceToken)
    Task { await model.retryPendingUnregisters() }
  }

  func application(
    _ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error
  ) {
    model.push.receiveRegistrationFailure()
  }

  func application(
    _ application: UIApplication, didReceiveRemoteNotification userInfo: [AnyHashable: Any]
  ) async -> UIBackgroundFetchResult {
    guard let retract = RetractPayload(userInfo: userInfo) else { return .noData }
    await model.retract(retract)
    return .newData
  }

  nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, willPresent notification: UNNotification
  ) async -> UNNotificationPresentationOptions {
    guard let payload = PushPayload(userInfo: notification.request.content.userInfo) else { return [] }
    let shows = await MainActor.run { model.presentAlert(payload) }
    return shows ? [.banner, .list, .sound] : []
  }

  nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
  ) async {
    let content = response.notification.request.content
    guard let action = PushAction(identifier: response.actionIdentifier),
      let payload = PushPayload(userInfo: content.userInfo)
    else { return }
    if action == .remind {
      await model.remind(payload, content: content, deliveredAt: response.notification.date)
    } else {
      Task { await model.handleTap(payload, action: action) }
    }
  }
}

@main
struct AgnesPhoneApp: App {
  @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
  @Environment(\.scenePhase) private var scenePhase

  var body: some Scene {
    WindowGroup {
      RootView()
        .environment(delegate.model)
        .task { await delegate.model.restore() }
        .onChange(of: scenePhase, initial: true) { _, phase in
          delegate.model.sceneActive = phase == .active
        }
        .onChange(of: scenePhase) { _, phase in
          if phase == .active { Task { await delegate.model.didBecomeActive() } }
        }
    }
  }
}

struct RootKey: Hashable {
  let origin: String
  let credential: String?
  let revision: Int
}

struct RootView: View {
  @Environment(AppModel.self) private var app

  var body: some View {
    switch app.phase {
    case .locked:
      Paper.canvas.ignoresSafeArea()
        .overlay { ProgressView() }
    case .signedOut(let notice):
      SignInView(notice: notice)
    case .signedIn(let session):
      MainTabView(session: session, revision: app.loginRevision)
        .id(RootKey(origin: session.origin, credential: app.selectedAccount?.credential, revision: app.loginRevision))
    }
  }
}
