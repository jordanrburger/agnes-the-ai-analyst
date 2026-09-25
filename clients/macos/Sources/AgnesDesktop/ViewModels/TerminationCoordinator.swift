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
  /// Review C6: every one-shot CLI runner in the app. Production passes
  /// `CLIProcessRegistry.shared`; the default is a fresh, empty registry so
  /// a test's simulated quit never latches the shared one.
  private let processes: CLIProcessRegistry
  private var started = false
  private let deadline: TimeInterval

  private(set) var replyCount = 0
  private(set) var lastOutcome: ShutdownOutcome?

  /// Margin added on top of the derived envelope below for this
  /// coordinator's own scheduling between here and the first real step —
  /// never a margin against any escalation itself, each of which already
  /// accounts for its own worst case in full.
  static let deadlineMargin: TimeInterval = 2

  /// Re-review round 2, Important 2: a single deadline for the WHOLE quit,
  /// not just `ChatShutdownGate`'s own escalation. `chat.disconnect(_:)`
  /// first awaits any in-flight `transitionTask` before running its own
  /// shutdown, and that task can itself be a `detach()` (one full graceful
  /// shutdown, `ChatShutdownEnvelope.worstCase`) followed by a `launch(_:)`
  /// whose `controller.start()` can hang for the full
  /// `ChatSessionController.defaultStartupTimeout` before its own
  /// `.failed`-path reap runs. Two mutually exclusive worst paths follow
  /// that first wait:
  ///   (a) detach (`worstCase`) → launch hangs → startup timeout → launch's
  ///       own forced reap, all bounded by another `worstCase` as a safe
  ///       upper bound on that reap;
  ///   (b) detach (`worstCase`) → launch succeeds quickly → `disconnect`'s
  ///       own final graceful shutdown of the new connection (`worstCase`).
  /// Both land at `2 * worstCase + defaultStartupTimeout` in the worst case
  /// (path (a)) or `2 * worstCase` (path (b), safely under (a)), so
  /// `2 * worstCase + startupTimeout` covers either. Deliberately generous
  /// rather than tightly fit to one path — this is a hard upper bound, not a
  /// typical case.
  static let defaultDeadline: TimeInterval =
    2 * ChatShutdownEnvelope.worstCase + ChatSessionController.defaultStartupTimeout
    + deadlineMargin

  init(
    chat: ChatModel, runs: AppModel, processes: CLIProcessRegistry = CLIProcessRegistry(),
    deadline: TimeInterval = TerminationCoordinator.defaultDeadline
  ) {
    self.chat = chat
    self.runs = runs
    self.processes = processes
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
    // Review C6: every other CLI child — Library, Agents, Chats, the
    // dashboard, the account's sign-in — is refused from here on and the
    // running ones are cancelled; the refresh timer stops synchronously
    // through the registry's termination handler.
    processes.beginTerminating()

    Task {
      // Re-review round 2, Important 1 + 2: the transition join, `disconnect`,
      // AND the one-shot run's own cancellation now share ONE clock — moving
      // `await runCancellation` inside `raceWithDeadline`'s operation closure
      // (rather than awaiting it separately afterward, unbounded) is what
      // makes the whole quit bounded rather than only the chat side of it.
      let outcome = await Self.raceWithDeadline(seconds: self.deadline) {
        async let runCancellation: Void = self.runs.cancelForTermination()
        // Chat's discovery listings run on their own CLI client, so the
        // runs-side `cancelAll()` above never reaches them.
        async let listingCancellation: Void = self.chat.cancelDirectoryListingsForTermination()
        async let processDrain: Void = self.processes.waitUntilIdle()
        // Always `true`: `disconnect` cancels whatever turn is live when it
        // actually runs (`turn.opID`, nil when idle), never a decision
        // snapshotted before this Task was scheduled.
        let outcome = await self.chat.disconnect(cancelRunningTurn: true)
        await runCancellation
        await listingCancellation
        await processDrain
        return outcome
      }
      self.lastOutcome = outcome
      self.replyCount += 1
      reply(true)
    }
  }

  /// Races `operation` against `seconds`. If the deadline wins, `.forced` is
  /// recorded — the escalation is presumed to be at (or past) SIGKILL, the
  /// only outcome the underlying gates would still produce this late — and
  /// `operation` is left running: it is not cancelled, and there is nothing
  /// left here to observe its eventual result.
  private static func raceWithDeadline(
    seconds: TimeInterval,
    operation: @escaping @Sendable () async -> ShutdownOutcome
  ) async -> ShutdownOutcome {
    // Re-review round 2, Minor 3: reuses `ChatSessionRunner`'s
    // `ResumeOnceBox` (widened to module visibility for exactly this) rather
    // than keeping a second, independently-maintained verbatim copy.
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
