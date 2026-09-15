import Foundation

/// Runs the bounded shutdown behind `applicationShouldTerminate`.
///
/// `applicationWillTerminate` cannot await anything, so quitting with a turn in
/// flight there would kill the child mid-write — exactly what the protocol's
/// client obligations forbid. `.terminateLater` plus this coordinator is
/// AppKit's supported way to do the work first and answer afterwards.
@MainActor
final class TerminationCoordinator {
  private let chat: ChatModel
  private let runs: AppModel
  private var started = false

  private(set) var replyCount = 0
  private(set) var lastOutcome: ShutdownOutcome?

  init(chat: ChatModel, runs: AppModel) {
    self.chat = chat
    self.runs = runs
  }

  /// Calls `reply` exactly once, however many times this is invoked.
  func beginTermination(reply: @escaping @MainActor (Bool) -> Void) {
    guard !started else { return }
    started = true

    runs.cancelForTermination()
    let cancelRunningTurn = chat.turn.isActive

    Task { [chat] in
      let outcome = await chat.disconnect(cancelRunningTurn: cancelRunningTurn)
      self.lastOutcome = outcome
      self.replyCount += 1
      reply(true)
    }
  }
}
