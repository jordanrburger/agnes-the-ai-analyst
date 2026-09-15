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

  var body: some Scene {
    // One `Window`, not a `WindowGroup`: a second window would mean a second
    // live chat process, which this revision deliberately does not support.
    Window("Agnes", id: AgnesWindowMetrics.mainWindowID) {
      ContentView(model: model, chat: chat)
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
    }
    .defaultSize(
      width: AgnesWindowMetrics.defaultWidth, height: AgnesWindowMetrics.defaultHeight)
  }
}
