import AgnesCore
import AppKit
import SwiftUI

/// Layout constants for the app's single window: `mainWindowID` in particular is
/// the one string a future `openWindow(id:)` call must match exactly, so it is
/// named rather than repeated as a literal.
enum AgnesWindowMetrics {
  static let mainWindowID = "main"
  static let minWidth: CGFloat = 1_100
  static let minHeight: CGFloat = 700
  static let defaultWidth: CGFloat = 1_320
  static let defaultHeight: CGFloat = 840

  /// Task 9, spec 3.6: the Developer menu's "One-shot run…" window, hosting
  /// the existing `ChatWorkspaceView` as a separate `Window` scene.
  static let oneShotWindowID = "one-shot-run"
  static let oneShotMinWidth: CGFloat = 900
  static let oneShotMinHeight: CGFloat = 600

  static let expertWindowID = "expert"
  static let expertMinWidth: CGFloat = 900
  static let expertMinHeight: CGFloat = 560
}

@MainActor
final class AgnesApplicationDelegate: NSObject, NSApplicationDelegate {
  var coordinator: TerminationCoordinator?

  /// `NSApplication.shared.reply` is hard-wired in production but
  /// untestable, so `applicationShouldTerminate` is routed through this
  /// seam instead of calling it directly — a test can swap it out and
  /// assert on both the `.terminateNow` (no coordinator) and
  /// `.terminateLater` (coordinator present) branches.
  var replySink: @MainActor (Bool) -> Void = {
    NSApplication.shared.reply(toApplicationShouldTerminate: $0)
  }

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
    // Single-window app: closing the window is quitting.
    true
  }

  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    guard let coordinator else { return .terminateNow }
    coordinator.beginTermination { [replySink] shouldTerminate in
      replySink(shouldTerminate)
    }
    return .terminateLater
  }
}

@main
struct AgnesDesktopApp: App {
  @NSApplicationDelegateAdaptor(AgnesApplicationDelegate.self) private var appDelegate
  @StateObject private var model = AppModel()
  @StateObject private var chat = ChatModel()
  @StateObject private var account: AccountModel
  @StateObject private var connect: ConnectLinkModel
  @StateObject private var workspace = WorkspaceModels()
  @Environment(\.openSettings) private var openSettings
  @Environment(\.openWindow) private var openWindow

  init() {
    let account = AccountModel()
    _account = StateObject(wrappedValue: account)
    _connect = StateObject(wrappedValue: ConnectLinkModel(account: account))
  }

  var body: some Scene {
    // One `Window`, not a `WindowGroup`: a second window would mean a second
    // live chat process, which this revision deliberately does not support.
    Window("Agnes", id: AgnesWindowMetrics.mainWindowID) {
      ContentView(model: model, chat: chat, account: account, workspace: workspace)
        .frame(minWidth: AgnesWindowMetrics.minWidth, minHeight: AgnesWindowMetrics.minHeight)
        .navigationSubtitle(account.activeServerHost ?? account.instanceHost ?? "")
        .onChange(of: model.appearance, initial: true) { _, appearance in
          NSApp.appearance = Self.nsAppearance(for: appearance)
        }
        .onOpenURL { url in
          NSApp.activate(ignoringOtherApps: true)
          Task {
            if model.executableURL == nil { await model.bootstrap() }
            await connect.receive(url, executable: model.executableURL)
          }
        }
        .sheet(
          isPresented: Binding(
            get: { connect.proposal != nil },
            set: { if !$0 { connect.cancel() } })
        ) {
          if let proposal = connect.proposal {
            ConnectLinkSheet(connect: connect, proposal: proposal, executable: model.executableURL)
          }
        }
        .onAppear {
          // `onAppear` is not one-shot (SwiftUI may fire it again, e.g. on
          // window re-creation), so guard against silently replacing a
          // coordinator that already has state (`started`, `replyCount`)
          // accumulated.
          if appDelegate.coordinator == nil {
            appDelegate.coordinator = TerminationCoordinator(
              chat: chat, runs: model, processes: .shared)
          }
        }
        // Task 3, spec 3.6: the user menu's "Desktop settings…" item opens
        // the same Settings scene Cmd+, opens, through the one programmatic
        // action SwiftUI exposes for it — `AppModel.isDesktopSettingsPresented`
        // is reset immediately after so it always reads as an edge, never a
        // sticky "settings are open" flag this view has no way to track.
        .onChange(of: model.isDesktopSettingsPresented) { _, isPresented in
          guard isPresented else { return }
          openSettings()
          model.isDesktopSettingsPresented = false
        }
    }
    .defaultSize(
      width: AgnesWindowMetrics.defaultWidth, height: AgnesWindowMetrics.defaultHeight)
    .commands {
      // Cmd+1…Cmd+4, moved here from per-button `.keyboardShortcut`s on the
      // rail (`RailView.swift`). A `CommandGroup` is the conventional home
      // for an app-wide navigation shortcut: it stays live regardless of
      // which view currently has focus, it is listed in the menu bar (View
      // menu) so it is discoverable, and — unlike a shortcut bound to a
      // button that may not even be in the view tree — it can be gated
      // explicitly, here, on the exact same
      // `AppModel.Destination.isVisible(for:)` the rail itself uses, so a
      // hidden destination's shortcut is genuinely absent rather than bound
      // to nothing.
      CommandGroup(after: .sidebar) {
        if AppModel.Destination.chat.isVisible(for: account.identity) {
          Button(Vocabulary.railNewChat) {
            model.selectedDestination = .chat
            Task { await chat.beginNewConversation() }
          }
          .keyboardShortcut("o", modifiers: [.command, .shift])
        }
        Button(Vocabulary.railSearch) {
          model.isRailSearchPresented = true
        }
        .keyboardShortcut("k", modifiers: .command)
        if AppModel.Destination.chats.isVisible(for: account.identity) {
          Button(Vocabulary.railViewAllChats) {
            model.selectedDestination = .chats
          }
          .keyboardShortcut("2", modifiers: .command)
        }
        if AppModel.Destination.library.isVisible(for: account.identity) {
          Button(Vocabulary.railLibrary) {
            model.selectedDestination = .library
          }
          .keyboardShortcut("3", modifiers: .command)
        }
        if AppModel.Destination.agents.isVisible(for: account.identity) {
          Button(Vocabulary.railAgents) {
            model.selectedDestination = .agents
          }
          .keyboardShortcut("4", modifiers: .command)
        }
      }
      // The Developer menu is conditionally PRESENT, never merely greyed —
      // with the switch off there must be no "Developer" title in the menu
      // bar at all, since a visible-but-inert menu still advertises the
      // hidden tools' names to every non-developer user. `@CommandsBuilder`
      // supports a plain `if`, so wrapping the whole `CommandMenu` removes
      // it wholesale.
      if model.isDeveloperMenuVisible {
        CommandMenu(Vocabulary.desktopDeveloper) {
          Button(Vocabulary.desktopExpertToolsMenuItem) {
            openWindow(id: AgnesWindowMetrics.expertWindowID)
          }
          // The ellipsis belongs to the MENU ITEM (it opens a window), not
          // to the window title or in-view header — the same split as for
          // Desktop settings.
          Button(Vocabulary.desktopOneShotRunMenuItem) {
            openWindow(id: AgnesWindowMetrics.oneShotWindowID)
          }
          Toggle(
            Vocabulary.desktopDeveloperShowChatInspector,
            isOn: Binding(
              get: { model.isChatInspectorVisible },
              set: { model.isChatInspectorVisible = $0 }
            )
          )
          // Call `openSettings()` directly — the same "second door" bug
          // already fixed for One-shot run (`isDesktopSettingsPresented` is observed
          // only by an `.onChange` in the MAIN window's content body, so
          // with the main window closed that handler is unmounted and this
          // item did nothing). `openSettings` is already an environment
          // value on this App, so no flag is needed for this call site at
          // all.
          Button(Vocabulary.desktopDeveloperCommandSurface) {
            openSettings()
          }
        }
      }
    }

    // Cmd+, (spec 3.6): the CLI-path settings screen, the account block and
    // the Developer switch. Reachable before the CLI is configured or the
    // user is signed in.
    Settings {
      DesktopSettingsView(app: model, chat: chat, account: account)
    }

    // Task 9, spec 3.6: the Developer menu's "One-shot run…" — the existing
    // isolated-run screen, now reachable only behind Developer mode, opened
    // as its own window rather than the mainWindowID destination it used to
    // be.
    //
    // The window body renders off `model.isOneShotWindowOpen` — a LATCH set
    // once by `oneShotWindowDidAppear()` — rather than recomputing
    // `keepsOneShotWindowOpen` on every body evaluation. That is what makes
    // the keep-open rule actually hold: a run finishing, or the switch flipping
    // off, after the window is already showing its workspace no longer
    // blanks the content out from under the user.
    Window(Vocabulary.desktopOneShotRun, id: AgnesWindowMetrics.oneShotWindowID) {
      OneShotRunWindowContent(model: model)
    }
    .defaultSize(
      width: AgnesWindowMetrics.oneShotMinWidth, height: AgnesWindowMetrics.oneShotMinHeight)

    Window(Vocabulary.desktopExpertTools, id: AgnesWindowMetrics.expertWindowID) {
      ExpertWindowContent(app: model, chat: chat, account: account, workspace: workspace)
    }
    .defaultSize(
      width: AgnesWindowMetrics.expertMinWidth, height: AgnesWindowMetrics.expertMinHeight)
  }

  static func nsAppearance(for appearance: AppModel.Appearance) -> NSAppearance? {
    switch appearance {
    case .system: nil
    case .light: NSAppearance(named: .aqua)
    case .dark: NSAppearance(named: .darkAqua)
    }
  }
}

/// The one-shot window's content. Internal (not `private`) and its
/// rendering decision (`showsWorkspace`) is a plain computed property so
/// `AgnesDesktopAppTests` can construct it and assert on the branch
/// directly: the
/// appear/disappear closures are now one call each into `AppModel`, and
/// the actual decision logic lives there as ordinary,
/// headlessly-testable unit work (`oneShotWindowDidAppear()` /
/// `oneShotWindowDidClose()`).
struct OneShotRunWindowContent: View {
  @ObservedObject var model: AppModel
  @Environment(\.dismissWindow) private var dismissWindow

  /// What the body renders off — a direct read of the latch, never a live
  /// recomputation of `keepsOneShotWindowOpen`.
  var showsWorkspace: Bool { model.isOneShotWindowOpen }

  var body: some View {
    Group {
      if showsWorkspace {
        VStack(spacing: 0) {
          Label(Vocabulary.desktopExpertOneShotWarning, systemImage: "exclamationmark.triangle.fill")
            .font(AgnesTheme.bodyFont)
            .foregroundStyle(AgnesTheme.warnInk)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(10)
            .background(AgnesTheme.warnBackground)
          ChatWorkspaceView(model: model)
        }
        .navigationSubtitle(Vocabulary.desktopOneShotRunLede)
      } else {
        // A revived window (restoration, the automatic Window menu) with
        // the switch off and no run active: an empty, closing state rather
        // than the developer screen.
        Color.clear
      }
    }
    .frame(
      minWidth: AgnesWindowMetrics.oneShotMinWidth,
      minHeight: AgnesWindowMetrics.oneShotMinHeight)
    .onAppear {
      if !model.oneShotWindowDidAppear() {
        dismissWindow(id: AgnesWindowMetrics.oneShotWindowID)
      }
    }
    .onDisappear {
      model.oneShotWindowDidClose()
    }
  }
}
