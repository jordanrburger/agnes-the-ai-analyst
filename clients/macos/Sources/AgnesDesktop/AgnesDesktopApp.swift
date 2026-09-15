import AppKit
import SwiftUI

@MainActor
final class AgnesApplicationDelegate: NSObject, NSApplicationDelegate {
  var coordinator: TerminationCoordinator?

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
    // Single-window app: closing the window is quitting.
    true
  }

  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    guard let coordinator else { return .terminateNow }
    coordinator.beginTermination { shouldTerminate in
      NSApplication.shared.reply(toApplicationShouldTerminate: shouldTerminate)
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
    Window("Agnes", id: "main") {
      ContentView(model: model, chat: chat)
        .frame(minWidth: 1_100, minHeight: 700)
        .onAppear {
          appDelegate.coordinator = TerminationCoordinator(chat: chat, runs: model)
        }
    }
    .defaultSize(width: 1_320, height: 840)
  }
}
