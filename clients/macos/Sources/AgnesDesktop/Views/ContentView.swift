import AppKit
import SwiftUI

/// The app's top-level layout: the web's rail (spec 3.1) plus a detail pane
/// switched over the four destinations, or the one signed-out state (spec
/// 3.8) whenever the CLI credential is missing or expired.
struct ContentView: View {
  @ObservedObject var model: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  @StateObject private var library: LibraryBrowseModel
  @StateObject private var agents: AgentsBrowseModel
  @StateObject private var chats: ChatsBrowseModel
  @StateObject private var chatDashboard: ChatDashboardModel
  @StateObject private var coordinator: RefreshCoordinator

  init(model: AppModel, chat: ChatModel, account: AccountModel) {
    self.model = model
    self.chat = chat
    self.account = account
    let library = LibraryBrowseModel()
    let agents = AgentsBrowseModel()
    let chats = ChatsBrowseModel()
    let chatDashboard = ChatDashboardModel()
    _library = StateObject(wrappedValue: library)
    _agents = StateObject(wrappedValue: agents)
    _chats = StateObject(wrappedValue: chats)
    _chatDashboard = StateObject(wrappedValue: chatDashboard)
    // Spec 3.9: one coordinator owns every refresh trigger (foreground, the
    // visible timer, a mutation, a browser jump returning focus, a
    // workspace change) so no screen has to invent its own — see
    // `RefreshCoordinator`.
    _coordinator = StateObject(
      wrappedValue: RefreshCoordinator(
        account: account, library: library, agents: agents, chats: chats,
        dashboard: chatDashboard, chat: chat))
  }

  var body: some View {
    HStack(spacing: 0) {
      RailView(app: model, chat: chat, account: account)
      Divider().overlay(AgnesTheme.border)

      Group {
        if account.state == .signedOut {
          SignedOutView(account: account, executable: model.executableURL)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
          detail
        }
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
      .background(AgnesTheme.canvas)
    }
    .tint(AgnesTheme.action)
    .task {
      library.onAuthenticationFailure = { error in account.handle(error) }
      agents.onAuthenticationFailure = { error in account.handle(error) }
      chats.onAuthenticationFailure = { error in account.handle(error) }
      coordinator.attach()
      await model.bootstrap()
      await account.bootstrap(executable: model.executableURL)
      // Spec 3.9: "the desktop refreshes … when the app becomes active
      // again (foreground)" — this first pass covers the app's own launch,
      // which is not itself a `didBecomeActiveNotification`.
      await coordinator.refreshAll(reason: .foreground, executable: model.executableURL)
      coordinator.startTimer(executableProvider: { model.executableURL })
    }
    .onDisappear { coordinator.stopTimer() }
    // Spec 3.9: "after a browser jump returns focus" is the same signal as
    // the app becoming active again — macOS does not distinguish the two.
    // The timer restarts here too (Fix round 1, Important 2: it must not
    // keep sweeping while the app is inactive, minimized or occluded).
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) {
      _ in
      Task {
        await coordinator.refreshAll(reason: .foreground, executable: model.executableURL)
        coordinator.startTimer(executableProvider: { model.executableURL })
      }
    }
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didResignActiveNotification)) {
      _ in
      coordinator.stopTimer()
    }
    .onReceive(NotificationCenter.default.publisher(for: NSWindow.didMiniaturizeNotification)) { _ in
      coordinator.stopTimer()
    }
    .onReceive(NotificationCenter.default.publisher(for: NSWindow.didDeminiaturizeNotification)) {
      _ in
      coordinator.startTimer(executableProvider: { model.executableURL })
    }
  }

  @ViewBuilder
  private var detail: some View {
    switch model.selectedDestination {
    case .chat:
      ChatView(model: chat, app: model, account: account, dashboard: chatDashboard)
    case .library:
      LibraryView(model: library, app: model, account: account)
    case .agents:
      AgentsView(model: agents, app: model, chat: chat, account: account)
    case .chats:
      ChatsView(model: chats, app: model, chat: chat, account: account)
    }
  }
}
