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
  private let deadline: TimeInterval

  private(set) var replyCount = 0
  private(set) var lastOutcome: ShutdownOutcome?

  /// Margin added on top of `ChatShutdownEnvelope.worstCase` (~14.5 s) for
  /// this coordinator's own scheduling between here and the gate's first
  /// step — never a margin against the escalation itself, which the
  /// envelope already accounts for in full.
  ///
  /// Final review, finding 5: the earlier deferred plan was "the
  /// coordinator's deadline equals the spec's literal envelope (3+3+2=8s)" —
  /// that would reply `true` *before* the real worst case (SIGTERM wait +
  /// SIGKILL wait alone add another 4s past 8s) ever reaches SIGKILL,
  /// orphaning the child. Deriving from the gate's own constants instead of
  /// a second, independently-chosen literal is what keeps the two from
  /// drifting apart again.
  static let deadlineMargin: TimeInterval = 2
  static let defaultDeadline: TimeInterval = ChatShutdownEnvelope.worstCase + deadlineMargin

  init(chat: ChatModel, runs: AppModel, deadline: TimeInterval = TerminationCoordinator.defaultDeadline) {
    self.chat = chat
    self.runs = runs
    self.deadline = deadline
  }

  /// Calls `reply` exactly once, however many times this is invoked.
  func beginTermination(reply: @escaping @MainActor (Bool) -> Void) {
    guard !started else { return }
    started = true

    // Fix round 1, Critical 1: latch `chat`'s terminal flag synchronously,
    // before anything below suspends — including before the `Task {}` is
    // even created. A conversation switch requested any time after this
    // line, however that request is scheduled relative to the `Task` below,
    // is guaranteed to observe the latch and refuse to spawn a child.
    chat.beginTerminating()
    // Same latch pattern, on the one-shot runs side (Task 9 deferred
    // Important): a run requested after termination has begun must never
    // spawn, whichever of `beginTerminating()`/the `Task` below runs first.
    runs.beginTerminating()

    let cancelRunningTurn = chat.turn.isActive

    Task {
      async let runCancellation: Void = runs.cancelForTermination()
      let outcome = await Self.raceWithDeadline(seconds: self.deadline) {
        await self.chat.disconnect(cancelRunningTurn: cancelRunningTurn)
      }
      // Task 8 Minor 12: await the one-shot run's own cancellation rather
      // than firing it and moving on — otherwise `AppModel.runTask` could
      // still be talking to the CLI process after `reply(true)`.
      await runCancellation
      self.lastOutcome = outcome
      self.replyCount += 1
      reply(true)
    }
  }

  /// Races `operation` against `seconds`. If the deadline wins, `.forced` is
  /// recorded — the escalation is presumed to be at (or past) SIGKILL, the
  /// only outcome `ChatShutdownGate` itself would still produce this late —
  /// and `operation` is left running: it is not cancelled, and there is
  /// nothing left here to observe its eventual result.
  private static func raceWithDeadline(
    seconds: TimeInterval,
    operation: @escaping @Sendable () async -> ShutdownOutcome
  ) async -> ShutdownOutcome {
    let box = ResumeOnceBox<ShutdownOutcome>()
    return await withCheckedContinuation { (continuation: CheckedContinuation<ShutdownOutcome, Never>) in
      box.arm(continuation)
      Task {
        let value = await operation()
        box.resume(value)
      }
      Task {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        box.resume(.forced)
      }
    }
  }
}

/// Resumes a `CheckedContinuation` at most once, whichever of two racing
/// callers (the real event, or the deadline) gets there first.
private final class ResumeOnceBox<T: Sendable>: @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: CheckedContinuation<T, Never>?

  func arm(_ continuation: CheckedContinuation<T, Never>) {
    lock.withLock { self.continuation = continuation }
  }

  func resume(_ value: T) {
    lock.withLock {
      guard let continuation else { return }
      self.continuation = nil
      continuation.resume(returning: value)
    }
  }
}
