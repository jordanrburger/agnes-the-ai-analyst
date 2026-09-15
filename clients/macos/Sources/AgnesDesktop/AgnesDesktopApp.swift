import AppKit
import SwiftUI

/// Layout constants for the app's single window (Round 1, Minor 9): `mainWindowID`
/// in particular is the one string a future `openWindow(id:)` call must match
/// exactly, so it is named rather than repeated as a literal.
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
}

@MainActor
final class AgnesApplicationDelegate: NSObject, NSApplicationDelegate {
  var coordinator: TerminationCoordinator?

  /// Round 1, Minor 7: `NSApplication.shared.reply` is hard-wired in
  /// production but untestable, so `applicationShouldTerminate` is routed
  /// through this seam instead of calling it directly — a test can swap it
  /// out and assert on both the `.terminateNow` (no coordinator) and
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
  @StateObject private var account = AccountModel()
  @Environment(\.openSettings) private var openSettings
  @Environment(\.openWindow) private var openWindow

  var body: some Scene {
    // One `Window`, not a `WindowGroup`: a second window would mean a second
    // live chat process, which this revision deliberately does not support.
    Window("Agnes", id: AgnesWindowMetrics.mainWindowID) {
      ContentView(model: model, chat: chat, account: account)
        .frame(minWidth: AgnesWindowMetrics.minWidth, minHeight: AgnesWindowMetrics.minHeight)
        .onAppear {
          // Round 1, Minor 8: `onAppear` is not one-shot (SwiftUI may fire it
          // again, e.g. on window re-creation), so guard against silently
          // replacing a coordinator that already has state (`started`,
          // `replyCount`) accumulated.
          if appDelegate.coordinator == nil {
            appDelegate.coordinator = TerminationCoordinator(chat: chat, runs: model)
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
      // Fix round 1, Critical 1 (ruling): the Developer menu is
      // conditionally PRESENT, never merely greyed — with the switch off
      // there must be no "Developer" title in the menu bar at all, since a
      // visible-but-inert menu still advertises the hidden tools' names to
      // every non-developer user. `@CommandsBuilder` supports a plain `if`,
      // so wrapping the whole `CommandMenu` removes it wholesale.
      if model.isDeveloperMenuVisible {
        CommandMenu(Vocabulary.desktopDeveloper) {
          Button(Vocabulary.desktopOneShotRun) {
            model.isOneShotWindowOpen = true
            openWindow(id: AgnesWindowMetrics.oneShotWindowID)
          }
          Toggle(
            Vocabulary.desktopDeveloperShowChatInspector,
            isOn: Binding(
              get: { model.isChatInspectorVisible },
              set: { model.isChatInspectorVisible = $0 }
            )
          )
          Button(Vocabulary.desktopDeveloperCommandSurface) {
            model.isDesktopSettingsPresented = true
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
    // Fix round 1, Critical 3 + Important 3 (ruling): `isOneShotWindowOpen`
    // must follow the REAL window (cleared on close, via `onDisappear`
    // below — the app has no separate NSWindow-delegate plumbing to hook
    // instead), and the window body itself gates on
    // `model.keepsOneShotWindowOpen` at appear time so macOS window
    // restoration or its automatic "Window" menu entry cannot revive this
    // screen with the switch off and no run active: an appearance that
    // fails the gate renders nothing and immediately dismisses itself.
    // Turning the switch off while the window is already open does NOT
    // dismiss it (Important 1 ruling) — that path never touches
    // `isOneShotWindowOpen`, so this gate only ever fires on a fresh
    // appearance, not on an existing, already-visible session.
    Window(Vocabulary.desktopOneShotRun, id: AgnesWindowMetrics.oneShotWindowID) {
      OneShotRunWindowContent(model: model)
    }
    .defaultSize(
      width: AgnesWindowMetrics.oneShotMinWidth, height: AgnesWindowMetrics.oneShotMinHeight)
  }
}

/// The one-shot window's content, split out so it can gate its own
/// appearance independently of the menu action that (usually) opens it —
/// fix round 1, Critical 3 + Important 3.
private struct OneShotRunWindowContent: View {
  @ObservedObject var model: AppModel
  @Environment(\.dismissWindow) private var dismissWindow

  var body: some View {
    Group {
      if model.keepsOneShotWindowOpen {
        ChatWorkspaceView(model: model)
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
      guard model.keepsOneShotWindowOpen else {
        model.isOneShotWindowOpen = false
        dismissWindow(id: AgnesWindowMetrics.oneShotWindowID)
        return
      }
      model.isOneShotWindowOpen = true
    }
    .onDisappear {
      // The only place `isOneShotWindowOpen` is cleared on a real,
      // user-initiated close (Cmd+W, the red-dot button, or Close from the
      // Window menu) — fix round 1, Critical 3.
      model.isOneShotWindowOpen = false
    }
  }
}
