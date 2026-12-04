import SwiftUI
import UIKit
import UserNotifications

@MainActor
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
  let model = AppModel()
  private(set) lazy var approvals = ApprovalActionHandler.live(model: model)

  override init() {
    super.init()
    AgnesAPI.removeStaleShareFiles()
    Task { [drafts = model.commentDrafts] in drafts.prune() }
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
    _ center: UNUserNotificationCenter, willPresent notification: UNNotification,
    withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
  ) {
    let payload = PushPayload(userInfo: notification.request.content.userInfo)
    onMain {
      let shows = payload.map { self.model.presentAlert($0) } ?? false
      completionHandler(shows ? [.banner, .list, .sound] : [])
    }
  }

  nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
    withCompletionHandler completionHandler: @escaping () -> Void
  ) {
    let content = response.notification.request.content
    let identifier = response.notification.request.identifier
    let deliveredAt = response.notification.date
    let action = PushAction(identifier: response.actionIdentifier)
    let payload = PushPayload(userInfo: content.userInfo)
    onMain {
      guard let action, let payload else { return completionHandler() }
      if let decision = action.decision {
        self.approvals.respond(
          payload, decision: decision, identifier: identifier, content: content, completion: completionHandler)
      } else if action == .remind {
        Task { @MainActor in
          await self.model.remind(payload, content: content, deliveredAt: deliveredAt)
          completionHandler()
        }
      } else {
        Task { @MainActor in await self.model.handleTap(payload, action: action) }
        completionHandler()
      }
    }
  }

  private nonisolated func onMain(_ work: @escaping @MainActor () -> Void) {
    DispatchQueue.main.async { MainActor.assumeIsolated(work) }
  }
}

@main
struct AgnesPhoneApp: App {
  @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
  @Environment(\.scenePhase) private var scenePhase

  var body: some Scene {
    WindowGroup {
      RootView()
        .modifier(UniversalLinkHandling())
        .environment(delegate.model)
        .task { await delegate.model.restore() }
        .onChange(of: scenePhase, initial: true) { _, phase in
          delegate.model.sceneActive = phase == .active
          if phase == .active { delegate.model.offline.enterForeground() }
          if phase == .background { delegate.model.offline.enterBackground() }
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
