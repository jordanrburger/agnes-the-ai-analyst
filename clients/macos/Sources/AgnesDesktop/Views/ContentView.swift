import SwiftUI

/// The app's top-level layout: the web's rail (spec 3.1) plus a detail pane
/// switched over the four destinations, or the one signed-out state (spec
/// 3.8) whenever the CLI credential is missing or expired.
struct ContentView: View {
  @ObservedObject var model: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel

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
      await model.bootstrap()
      await account.bootstrap(executable: model.executableURL)
    }
  }

  @ViewBuilder
  private var detail: some View {
    switch model.selectedDestination {
    case .chat:
      ChatView(model: chat)
    case .chats, .library, .agents:
      // Task 4 (Library), Task 6 (Chats) and a later task (Agents) replace
      // this placeholder with the real screen.
      Text(Vocabulary.commonLoading)
        .foregroundStyle(AgnesTheme.textMuted)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
  }
}
