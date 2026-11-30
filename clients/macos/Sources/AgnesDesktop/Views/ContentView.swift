import AgnesCore
import AppKit
import SwiftUI

/// The app's top-level layout: the web's rail (spec 3.1) plus a detail pane
/// switched over the four destinations, or the one signed-out state (spec
/// 3.8) whenever the CLI credential is missing or expired.
struct ContentView: View {
  @ObservedObject var model: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  @ObservedObject private var library: LibraryBrowseModel
  @ObservedObject private var agents: AgentsBrowseModel
  @ObservedObject private var chats: ChatsBrowseModel
  @ObservedObject private var chatDashboard: ChatDashboardModel
  @ObservedObject private var agentConversations: AgentConversationsModel
  @ObservedObject private var inbox: InboxModel
  @ObservedObject private var artifacts: ArtifactsModel
  @ObservedObject private var artifactsHome: ArtifactsHomeModel
  @ObservedObject private var reader: ArtifactReaderModel
  @ObservedObject private var readerComments: ReaderCommentsModel
  @ObservedObject private var channels: ChannelsModel
  @ObservedObject private var channel: ChannelModel
  @StateObject private var coordinator: RefreshCoordinator
  /// The actual `NSWindow` hosting this view, captured via
  /// `WindowAccessor` below — never assumed from the window's `id`/title
  /// — so the miniaturize/deminiaturize handlers can tell THIS window's
  /// notifications apart from the separate Settings window's. Without
  /// this, minimizing Settings stopped (and restoring it started) the main
  /// timer.
  @State private var mainWindow: NSWindow?

  init(model: AppModel, chat: ChatModel, account: AccountModel, workspace: WorkspaceModels) {
    self.model = model
    self.chat = chat
    self.account = account
    library = workspace.library
    agents = workspace.agents
    chats = workspace.chats
    chatDashboard = workspace.dashboard
    agentConversations = workspace.agentConversations
    inbox = workspace.inbox
    artifacts = workspace.artifacts
    artifactsHome = workspace.artifactsHome
    reader = workspace.reader
    readerComments = workspace.readerComments
    channels = workspace.channels
    channel = workspace.channel
    // Spec 3.9: one coordinator owns every refresh trigger (foreground, the
    // visible timer, a mutation, a browser jump returning focus, a
    // workspace change) so no screen has to invent its own — see
    // `RefreshCoordinator`.
    _coordinator = StateObject(
      wrappedValue: RefreshCoordinator(
        account: account, library: workspace.library, agents: workspace.agents,
        chats: workspace.chats, dashboard: workspace.dashboard, chat: chat, app: model,
        agentConversations: workspace.agentConversations, inbox: workspace.inbox,
        artifacts: workspace.artifacts, artifactsHome: workspace.artifactsHome, reader: workspace.reader,
        channels: workspace.channels, channel: workspace.channel))
  }

  var body: some View {
    HStack(spacing: 0) {
      RailView(
        app: model, chat: chat, account: account, coordinator: coordinator,
        agentConversations: agentConversations, inbox: inbox, artifacts: artifacts,
        channels: channels, channel: channel)
      Divider().overlay(AgnesTheme.border)

      Group {
        switch account.state {
        case .signedOut:
          SignedOutView(account: account, executable: model.executableURL)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .rejected(let reason):
          AccountRejectedView(account: account, reason: reason, executable: model.executableURL)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .unknown, .signedIn, .unavailable, .cliBroken:
          VStack(spacing: 0) {
            AccountStatusBanner(account: account, executable: model.executableURL)
            detail
              .environment(\.openURL, OpenURLAction { url in reader.openLink(url) ? .handled : .systemAction })
          }
        }
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
      .background(AgnesTheme.canvas)
    }
    .background(WindowAccessor(window: $mainWindow))
    .tint(AgnesTheme.action)
    .task {
      library.onAuthenticationFailure = { error in account.handle(error) }
      agents.onAuthenticationFailure = { error in account.handle(error) }
      chats.onAuthenticationFailure = { error in account.handle(error) }
      // The fourth browse model gets the same wiring.
      chatDashboard.onAuthenticationFailure = { error in account.handle(error) }
      agentConversations.onAuthenticationFailure = { error in account.handle(error) }
      inbox.onAuthenticationFailure = { error in account.handle(error) }
      artifacts.onAuthenticationFailure = { error in account.handle(error) }
      channels.onAuthenticationFailure = { error in account.handle(error) }
      channel.onAuthenticationFailure = { error in account.handle(error) }
      wireArtifactReading()
      coordinator.attach()
      await model.bootstrap()
      await account.bootstrap(
        executable: model.executableURL, unavailableMessage: model.cliUnavailableReason)
      // Spec 3.9: "the desktop refreshes … when the app becomes active
      // again (foreground)" — this first pass covers the app's own launch,
      // which is not itself a `didBecomeActiveNotification`.
      await coordinator.refreshAll(reason: .foreground, executable: model.executableURL)
      coordinator.startTimer(executableProvider: { model.executableURL })
    }
    .onDisappear { coordinator.stopTimer() }
    .task(id: account.activeProfile) { await reader.prepare() }
    .onChange(of: account.activeProfile) { _, _ in invalidateArtifactReading() }
    // Spec 3.9: "after a browser jump returns focus" is the same signal as
    // the app becoming active again — macOS does not distinguish the two.
    // The timer restarts here too (it must not keep sweeping while the app
    // is inactive, minimized or occluded).
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) {
      _ in
      coordinator.setVisible(true)
      Task {
        await coordinator.refreshAll(reason: .foreground, executable: model.executableURL)
        coordinator.startTimer(executableProvider: { model.executableURL })
      }
    }
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didResignActiveNotification)) {
      _ in
      coordinator.setVisible(false)
    }
    // Scoped to `mainWindow` — these notifications fire for ANY
    // window, so without the check minimizing the separate Settings window
    // stopped (and restoring it started) the main timer.
    .onReceive(NotificationCenter.default.publisher(for: NSWindow.didMiniaturizeNotification)) {
      notification in
      guard isMainWindow(notification) else { return }
      coordinator.setVisible(false)
    }
    .onReceive(NotificationCenter.default.publisher(for: NSWindow.didDeminiaturizeNotification)) {
      notification in
      guard isMainWindow(notification) else { return }
      coordinator.setVisible(true)
      coordinator.startTimer(executableProvider: { model.executableURL })
    }
  }

  private func wireArtifactReading() {
    let provider: @MainActor () -> AgnesRESTClient? = { account.restClient() }
    let report: @MainActor (Error, String) -> Void = { error, profile in account.handleREST(error, profile: profile) }
    artifactsHome.clientProvider = provider
    artifactsHome.onRESTError = report
    reader.clientProvider = provider
    reader.onRESTError = report
    readerComments.clientProvider = provider
    readerComments.onRESTError = report
    reader.artifactsEnabled = { account.identity?.features.state(.canArtifacts) == .on }
    reader.onShow = { model.selectedDestination = .artifacts }
    model.artifactLinkRouter = { url in reader.openLink(url) }
    model.artifactsHomeRequested = { reader.close() }
    coordinator.onCachesInvalidated = {
      invalidateArtifactReading()
      Task { await reader.prepare() }
    }
  }

  private func invalidateArtifactReading() {
    artifactsHome.invalidate()
    reader.invalidate()
    readerComments.invalidate()
  }

  private func isMainWindow(_ notification: Notification) -> Bool {
    guard let window = notification.object as? NSWindow else { return false }
    return window === mainWindow
  }

  @ViewBuilder
  private var detail: some View {
    switch model.selectedDestination {
    case .chat:
      ChatView(
        model: chat, app: model, account: account, dashboard: chatDashboard,
        agentConversations: agentConversations)
    case .library:
      LibraryView(model: library, app: model, account: account)
    case .agents:
      AgentsView(
        model: agents, app: model, chat: chat, account: account,
        agentConversations: agentConversations)
    case .chats:
      ChatsView(model: chats, app: model, chat: chat, account: account)
    case .inbox:
      InboxView(
        model: inbox, app: model, chat: chat, account: account,
        agentConversations: agentConversations)
    case .artifacts:
      ArtifactsView(
        model: artifacts, home: artifactsHome, reader: reader, comments: readerComments, app: model,
        account: account)
    case .channel:
      ChannelView(model: channel, app: model, account: account)
    }
  }
}

/// Captures the real `NSWindow` hosting a SwiftUI view without
/// assuming anything about how SwiftUI names or identifies it, so
/// `ContentView` can tell its own window's miniaturize/deminiaturize
/// notifications apart from the separate Settings window's.
///
/// Reports the window via `viewDidMoveToWindow()` on a small `NSView`
/// subclass rather than relying only on a `DispatchQueue.main.async` hop
/// in `makeNSView`/`updateNSView` — that hop can still observe
/// `view.window == nil` on the very first pass (the view has not been
/// inserted into a window yet when it runs), and if no later
/// `updateNSView` call ever happens, `window` would stay nil forever,
/// silently disabling the miniaturize/deminiaturize scoping (the opposite
/// regression from the one this accessor was built to fix).
/// `viewDidMoveToWindow()` fires exactly when AppKit actually attaches the
/// view to a window — on the first pass and any later re-hosting alike —
/// so there is no async gap to lose. Both write paths also guard with
/// `!==` before touching `@State`: an unconditional write on every
/// `updateNSView` call would invalidate the view, which calls
/// `updateNSView` again — a self-sustaining update loop.
private struct WindowAccessor: NSViewRepresentable {
  @Binding var window: NSWindow?

  final class ReportingView: NSView {
    var onWindowChange: ((NSWindow?) -> Void)?
    override func viewDidMoveToWindow() {
      super.viewDidMoveToWindow()
      onWindowChange?(window)
    }
  }

  func makeNSView(context: Context) -> ReportingView {
    let view = ReportingView()
    view.onWindowChange = { [self] newWindow in
      if window !== newWindow {
        window = newWindow
      }
    }
    return view
  }

  func updateNSView(_ nsView: ReportingView, context: Context) {
    if window !== nsView.window {
      window = nsView.window
    }
  }
}
