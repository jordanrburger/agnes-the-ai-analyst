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
  let revision: Int
  @State private var artifacts: FeatureState = .unknown
  @State private var apps: FeatureState = .unknown
  @State private var loader: CoverLoader?

  var body: some View {
    @Bindable var app = app
    TabView(selection: $app.tab) {
      NeedsYouView(session: session, revision: revision)
        .tabItem { Label(PhoneText.needsYouTitle, systemImage: "bell.badge") }
        .badge(app.needsYou.count)
        .tag(MainTab.needsYou)
      AgentListView(session: session)
        .tabItem { Label(PhoneText.agentsTitle, systemImage: "bubble.left.and.bubble.right") }
        .tag(MainTab.agents)
      if artifacts == .on {
        ArtifactListView(session: session, loader: loader)
          .tabItem { Label(PhoneText.artifactsTitle, systemImage: "doc.text") }
          .tag(MainTab.artifacts)
      }
      if apps == .on {
        AppListView(session: session, loader: loader)
          .tabItem { Label(PhoneText.appsTitle, systemImage: "square.grid.2x2") }
          .tag(MainTab.apps)
      }
      MoreView(session: session)
        .tabItem { Label(PhoneText.moreTitle, systemImage: "ellipsis.circle") }
        .tag(MainTab.more)
    }
    .tint(Paper.action)
    .overlay(alignment: .top) {
      if let notice = app.notice {
        Text(notice)
          .font(.callout)
          .foregroundStyle(Paper.infoInk)
          .padding(12)
          .frame(maxWidth: .infinity, alignment: .leading)
          .background(RoundedRectangle(cornerRadius: 10).fill(Paper.infoBackground))
          .padding(.horizontal, 16)
          .padding(.top, 8)
          .onTapGesture { app.dismissNotice() }
          .accessibilityAddTraits(.updatesFrequently)
          .transition(.move(edge: .top).combined(with: .opacity))
      }
    }
    .animation(.easeOut(duration: 0.2), value: app.notice)
    .alert(
      PhoneText.deviceCheckTitle,
      isPresented: Binding(get: { app.blockedTap != nil }, set: { if !$0 { app.dismissBlockedTap() } }),
      presenting: app.blockedTap
    ) { tap in
      Button(PhoneText.tryAgain) { Task { await app.retryBlockedTap(tap) } }
      Button(PhoneText.cancel, role: .cancel) {}
    } message: { _ in
      Text(PhoneText.deviceCheckRefused)
    }
    .sheet(isPresented: .constant(app.push.explainerVisible)) {
      PushExplainerView()
        .interactiveDismissDisabled()
    }
    .sheet(isPresented: $app.addingServer) {
      SignInView(notice: nil, adding: true)
    }
    .task { await probe() }
    .onServerReturn {
      loader?.serverReturned()
      app.outbox.reconnected()
      Task { await probe() }
    }
  }

  private func probe() async {
    guard let api = app.api else { return }
    if loader == nil { loader = CoverLoader(api: api) }
    async let artifactState = FeatureState.probe {
      _ = try await api.artifacts(ArtifactQuery(), offset: 0, limit: 1)
    }
    async let appState = FeatureState.probe {
      _ = try await api.dataApps(scope: .mine, query: "")
    }
    let (nextArtifacts, nextApps) = await (artifactState, appState)
    artifacts = nextArtifacts
    apps = nextApps
  }
}

struct PushExplainerView: View {
  @Environment(AppModel.self) private var app

  var body: some View {
    VStack(alignment: .leading, spacing: 20) {
      Image(systemName: "bell.badge")
        .font(.largeTitle)
        .foregroundStyle(Paper.action)
        .accessibilityHidden(true)
      Text(PhoneText.pushExplainerTitle)
        .font(.title2.weight(.semibold))
        .foregroundStyle(Paper.text)
        .accessibilityAddTraits(.isHeader)
      Text(PhoneText.pushExplainerBody)
        .font(.body)
        .foregroundStyle(Paper.textSecondary)
      Spacer(minLength: 0)
      Button {
        Task { await app.push.answerExplainer(allow: true) }
      } label: {
        Text(PhoneText.pushExplainerAllow)
          .font(.headline)
          .frame(maxWidth: .infinity)
          .padding(.vertical, 6)
      }
      .buttonStyle(.borderedProminent)
      .tint(Paper.actionFill)
      .foregroundStyle(Paper.actionInk)
      Button(PhoneText.pushExplainerLater) {
        Task { await app.push.answerExplainer(allow: false) }
      }
      .frame(maxWidth: .infinity)
      .foregroundStyle(Paper.textSecondary)
    }
    .padding(24)
    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    .background(Paper.canvas.ignoresSafeArea())
    .presentationDetents([.medium])
  }
}
