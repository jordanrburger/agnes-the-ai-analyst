import SwiftUI

@main
struct AgnesPhoneApp: App {
  @State private var app = AppModel()

  var body: some Scene {
    WindowGroup {
      RootView()
        .environment(app)
    }
  }
}

struct RootView: View {
  @Environment(AppModel.self) private var app

  var body: some View {
    switch app.phase {
    case .signedOut(let notice):
      SignInView(notice: notice)
    case .signedIn(let session):
      AgentListView(session: session)
        .id(session.tokenID)
    }
  }
}
