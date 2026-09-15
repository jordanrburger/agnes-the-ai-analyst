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
  @StateObject private var chats = ChatsBrowseModel()
  @StateObject private var chatDashboard = ChatDashboardModel()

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
        chats.invalidate()
        chatDashboard.invalidate()
        chat.invalidateTrust()
      }
      // Spec 5.4: a Library membership change can change what Chat suggests
      // next, so a mutation there refreshes the dashboard's suggestions too.
      library.onMembershipChanged = {
        guard let executable = model.executableURL else { return }
        Task { await chatDashboard.refresh(executable: executable) }
      }
      // `chats.onConversationDeleted`/`onConversationRenamed` are wired to
      // the currently open conversation by Task 8 (spec 3.9 reconciliation);
      // left unset here, a delete/rename from this screen still updates its
      // own `rows` and the rail (via `chat.refreshConversations()`), just
      // not the live chat pane if that same conversation happens to be open.
      await model.bootstrap()
      await account.bootstrap(executable: model.executableURL)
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
