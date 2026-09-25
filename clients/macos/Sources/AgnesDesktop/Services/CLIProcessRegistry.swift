import Foundation

/// Every one-shot CLI process runner in the app, so quitting reaches them all
/// (external review C6).
///
/// The app builds several `AgnesCLIClient`s — one each for Library, Agents,
/// Chats, the chat dashboard, the account and the one-shot runs — and
/// `TerminationCoordinator` used to know only the runs' own client and the
/// chat connection, so a quit during a blocked Library listing, an upload or
/// `agnes auth login` left that child running after the app had replied
/// `true`. Each `SystemAgnesCLIProcessRunner` registers itself here instead
/// of every model being plumbed into the coordinator: once
/// `beginTerminating()` runs, every runner refuses new work, every running
/// child is cancelled (SIGINT, then the runner's own bounded SIGTERM/SIGKILL
/// escalation), and `waitUntilIdle()` returns once each has been reaped.
///
/// `shared` is what production wires; tests build their own so a simulated
/// quit never latches the process-wide instance other tests run against.
final class CLIProcessRegistry: @unchecked Sendable {
  static let shared = CLIProcessRegistry()

  private let lock = NSLock()
  private var runners: [WeakRunner] = []
  private var terminating = false
  private var terminationHandlers: [@MainActor @Sendable () -> Void] = []

  /// How often `waitUntilIdle()` re-checks; bounded above by the
  /// coordinator's own deadline.
  static let idlePollInterval: TimeInterval = 0.02

  var isTerminating: Bool { lock.withLock { terminating } }

  func register(_ runner: SystemAgnesCLIProcessRunner) {
    lock.withLock {
      runners.removeAll { $0.runner == nil }
      runners.append(WeakRunner(runner: runner))
    }
  }

  /// Runs synchronously on the main actor when quitting begins — how
  /// `RefreshCoordinator` stops its timer before anything else can tick.
  func onTerminating(_ handler: @escaping @MainActor @Sendable () -> Void) {
    lock.withLock { terminationHandlers.append(handler) }
  }

  /// Latches the registry, runs the termination handlers, then cancels every
  /// running child. Idempotent.
  @MainActor
  func beginTerminating() {
    let (handlers, live) = lock.withLock { () -> ([@MainActor @Sendable () -> Void], [SystemAgnesCLIProcessRunner]) in
      guard !terminating else { return ([], []) }
      terminating = true
      return (terminationHandlers, runners.compactMap(\.runner))
    }
    for handler in handlers { handler() }
    for runner in live { runner.cancelAll() }
  }

  /// Returns once no registered runner has a child left — every one exited
  /// and was reaped by its termination handler.
  func waitUntilIdle() async {
    while true {
      let busy = lock.withLock { runners.compactMap(\.runner) }.contains { $0.activeProcessCount > 0 }
      guard busy else { return }
      try? await Task.sleep(nanoseconds: UInt64(Self.idlePollInterval * 1_000_000_000))
    }
  }

  private struct WeakRunner {
    weak var runner: SystemAgnesCLIProcessRunner?
  }
}
