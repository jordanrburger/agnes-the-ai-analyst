import AgnesCore
import SwiftUI

enum FeatureState: Equatable {
  case unknown
  case on
  case off

  static func probe(_ check: () async throws -> Void) async -> FeatureState {
    do {
      try await check()
      return .on
    } catch let error as APIError {
      if error.isFeatureOff { return .off }
      return .on
    } catch {
      return .on
    }
  }
}

struct MainTabView: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  @State private var artifacts: FeatureState = .unknown
  @State private var apps: FeatureState = .unknown
  @State private var loader: CoverLoader?

  var body: some View {
    Group {
      if artifacts == .on || apps == .on {
        TabView {
          AgentListView(session: session)
            .tabItem { Label(PhoneText.agentsTitle, systemImage: "bubble.left.and.bubble.right") }
          if artifacts == .on {
            ArtifactListView(session: session, loader: loader)
              .tabItem { Label(PhoneText.artifactsTitle, systemImage: "doc.text") }
          }
          if apps == .on {
            AppListView(session: session, loader: loader)
              .tabItem { Label(PhoneText.appsTitle, systemImage: "square.grid.2x2") }
          }
        }
        .tint(Paper.action)
      } else {
        AgentListView(session: session)
      }
    }
    .task { await probe() }
  }

  private func probe() async {
    guard let api = app.api else { return }
    if loader == nil { loader = CoverLoader(api: api) }
    async let artifactState = FeatureState.probe {
      _ = try await api.artifacts(scope: .all, query: "", offset: 0, limit: 1)
    }
    async let appState = FeatureState.probe {
      _ = try await api.dataApps(scope: .mine, query: "")
    }
    let (nextArtifacts, nextApps) = await (artifactState, appState)
    artifacts = nextArtifacts
    apps = nextApps
  }
}
