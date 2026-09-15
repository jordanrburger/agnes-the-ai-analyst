import SwiftUI

/// The app's top-level layout: the web's rail (spec 3.1) plus a detail pane
/// switched over the four destinations, or the one signed-out state (spec
/// 3.8) whenever the CLI credential is missing or expired.
struct ContentView: View {
  @ObservedObject var model: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  @StateObject private var library = LibraryBrowseModel()
  @StateObject private var agents = AgentsBrowseModel()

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
      // Spec 3.9: a workspace (account or instance) change drops every
      // cached list before the next refresh, so a CLI configuration switch
      // can never mix workspaces.
      account.onWorkspaceChanged = { _ in
        library.invalidate()
        agents.invalidate()
      }
      await model.bootstrap()
      await account.bootstrap(executable: model.executableURL)
    }
  }

  @ViewBuilder
  private var detail: some View {
    switch model.selectedDestination {
    case .chat:
      ChatView(model: chat)
    case .library:
      LibraryView(model: library, app: model, account: account)
    case .agents:
      AgentsView(model: agents, app: model, chat: chat, account: account)
    case .chats:
      // Task 6 (Chats) replaces this placeholder with the real screen.
      Text(Vocabulary.commonLoading)
        .foregroundStyle(AgnesTheme.textMuted)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
  }
}
