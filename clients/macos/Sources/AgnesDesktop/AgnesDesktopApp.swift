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
  @Environment(\.dismissWindow) private var dismissWindow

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
        // Task 9, spec 3.6: the one-shot run window opens and closes with
        // `keepsOneShotWindowOpen`, not with the raw `isOneShotWindowOpen`
        // flag — an active run keeps the window (and its Stop control)
        // open even after Developer mode goes off; only the menu vanishes.
        .onChange(of: model.keepsOneShotWindowOpen) { _, isOpen in
          if isOpen {
            openWindow(id: AgnesWindowMetrics.oneShotWindowID)
          } else {
            dismissWindow(id: AgnesWindowMetrics.oneShotWindowID)
          }
        }
    }
    .defaultSize(
      width: AgnesWindowMetrics.defaultWidth, height: AgnesWindowMetrics.defaultHeight)
    .commands {
      // Spec 3.6: "a Developer menu appears in the menu bar with One-shot
      // run…, Show chat inspector … and Command surface" — the whole menu
      // disappears with the switch. `CommandMenu` itself has no `.disabled`
      // modifier, so every item inside is disabled individually instead —
      // with `isDeveloperMenuVisible` off the menu title still shows, but
      // it opens no functioning surface.
      CommandMenu(Vocabulary.desktopDeveloper) {
        Button(Vocabulary.desktopOneShotRun) { model.isOneShotWindowOpen = true }
          .disabled(!model.isDeveloperMenuVisible)
        Toggle(
          Vocabulary.desktopDeveloperShowChatInspector,
          isOn: Binding(
            get: { model.isChatInspectorVisible },
            set: { model.isChatInspectorVisible = $0 }
          )
        )
        .disabled(!model.isDeveloperMenuVisible)
        Button(Vocabulary.desktopDeveloperCommandSurface) {
          model.isDesktopSettingsPresented = true
        }
        .disabled(!model.isDeveloperMenuVisible)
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
    // be. Presentation is driven entirely by `keepsOneShotWindowOpen` above,
    // so this window body never checks `model.isDeveloperModeEnabled` on its
    // own — that would race with the "keep it open during an active run"
    // rule.
    Window(Vocabulary.desktopOneShotRun, id: AgnesWindowMetrics.oneShotWindowID) {
      ChatWorkspaceView(model: model)
        .navigationSubtitle(Vocabulary.desktopOneShotRunLede)
        .frame(
          minWidth: AgnesWindowMetrics.oneShotMinWidth,
          minHeight: AgnesWindowMetrics.oneShotMinHeight)
    }
    .defaultSize(
      width: AgnesWindowMetrics.oneShotMinWidth, height: AgnesWindowMetrics.oneShotMinHeight)
  }
}
