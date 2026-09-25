import Foundation

/// Owns the single lifetime consumer of one connection's record stream.
///
/// Exactly one task reads `ChatConnection.records`, from the first byte to the
/// stream's end. Startup is not a second reader: the same task resolves the
/// startup continuation when it sees `SESSION`, `FATAL`, `CLI_EXIT` or
/// `processExited`, and keeps going afterwards. Every record — startup records
/// included — is forwarded to `onRecord` with this connection's generation, so
/// a `ChatModel` that has already moved on can discard it.
///
/// The consumer task itself runs off the main actor (`Task.detached`) and does
/// decode-and-append only — it never awaits the UI. Only the per-record
/// `consume(_:)` call hops onto the main actor to update this controller's
/// own state and invoke `onRecord`; the loop driving the `AsyncStream` does
/// not otherwise depend on the main actor's schedule.
///
/// `start()` is safe to call concurrently: every caller before the first
/// resolution shares the same underlying attempt (`startTask`), so calling it
/// twice launches the child once. And a `.failed` `StartupResult` — from a
/// protocol/capability mismatch, `FATAL`, an unexpected first record, or the
/// startup timeout — always means the controller has already asked the child
/// to shut down (`shutdown(.forced)`, fire-and-forget internally, so `.failed`
/// itself does not wait for the child to actually exit). A caller that is
/// about to launch a replacement connection — the transition coordinator in
/// `ChatModel` is the one that matters — MUST still `await controller.
/// shutdown(...)` itself after `.failed` before starting the next child: that
/// is the only way to observe real process exit rather than merely that a
/// reap was requested. Calling it again is not merely harmless cleanup, it is
/// required for that ordering guarantee; `ChatConnection.shutdown` is
/// idempotent, so the redundant call costs nothing. `stderrTail()` and
/// `retainedBytes()` remain readable afterwards.
@MainActor
public final class ChatSessionController {
  public enum StartupResult: Equatable, Sendable {
    case ready(ChatSessionInfo)
    case failed(String)
  }

  /// `HELLO.capabilities` this client depends on. Availability of an op, not a
  /// claim that this client implements it (approvals stay off in this revision).
  static let requiredCapabilities: Set<String> = ["send", "cancel", "exit"]
  static let supportedProtocolMajor = 1

  /// Bound on `start()` when the CLI never sends enough to resolve startup
  /// either way (no `SESSION`/`FATAL`/`CLI_EXIT`, and the process never
  /// exits). Without this, a wedged or silently-hanging child would leave
  /// `start()`'s continuation suspended forever — the brief's own reference
  /// startup wait has exactly this milder hazard, and review flagged it.
  public nonisolated static let defaultStartupTimeout: TimeInterval = 10

  public let generation: Int
  public private(set) var hello: ChatHello?
  public private(set) var session: ChatSessionInfo?

  private let runner: any ChatSessionRunning
  private let launch: ChatLaunch
  private let startupTimeout: TimeInterval
  private let onRecord: @MainActor (Int, ChatRecord) -> Void
  private var connection: ChatConnection?
  private var lifetime: Task<Void, Never>?
  private var startupTimeoutTask: Task<Void, Never>?
  private var startTask: Task<StartupResult, Never>?
  private var startupContinuation: CheckedContinuation<StartupResult, Never>?
  private var startupResult: StartupResult?
  /// Set by a `shutdown` that arrives while `runner.start` is still
  /// spawning the child — there is no connection to stop yet. `performStart`
  /// shuts the connection down the moment the runner hands it back.
  private var shutdownDuringStartup: ShutdownPolicy?

  public init(
    generation: Int,
    runner: any ChatSessionRunning,
    launch: ChatLaunch,
    startupTimeout: TimeInterval = ChatSessionController.defaultStartupTimeout,
    onRecord: @escaping @MainActor (Int, ChatRecord) -> Void
  ) {
    self.generation = generation
    self.runner = runner
    self.launch = launch
    self.startupTimeout = startupTimeout
    self.onRecord = onRecord
  }

  deinit {
    // A controller can be dropped without an explicit `shutdown` — an
    // abandoned generation after the coordinator switches conversations, a
    // cancelled test. `[weak self]` in both tasks already keeps this class
    // from being kept alive by them; cancelling here additionally stops the
    // timeout sleeper promptly and lets the lifetime task's `for await` exit
    // as soon as its cancellation is observed, rather than only when the
    // stream itself eventually ends. `shutdown` remains the correct way to
    // also stop the *child process* — cancelling these tasks alone does not
    // touch it.
    lifetime?.cancel()
    startupTimeoutTask?.cancel()
  }

  /// Safe to call concurrently or repeatedly: the first call's attempt is
  /// cached in `startTask` and shared by every caller until it resolves, and
  /// the resolved `startupResult` short-circuits every call after that. This
  /// matters because the transition coordinator described in the spec can
  /// issue two `start()` calls on one controller before the first resolves
  /// (a rapid `select`/`select` or `select`/`openNew`) — without this, a
  /// second concurrent call would launch a second child, orphan the first
  /// detached consumer, and strand the first caller's continuation forever.
  public func start() async -> StartupResult {
    if let startupResult { return startupResult }
    if let startTask { return await startTask.value }

    let task = Task { await self.performStart() }
    startTask = task
    return await task.value
  }

  private func performStart() async -> StartupResult {
    let connection: ChatConnection
    do {
      connection = try await runner.start(launch: launch)
    } catch let error as ChatStartupError {
      guard case .launchFailed(let message) = error else {
        return finishStartup(.failed("The Agnes CLI could not be started."))
      }
      return finishStartup(.failed("The Agnes CLI could not be started: \(message)"))
    } catch {
      return finishStartup(.failed("The Agnes CLI could not be started: \(error.localizedDescription)"))
    }
    self.connection = connection
    if let policy = shutdownDuringStartup {
      _ = await connection.shutdown(policy)
      return finishStartup(.failed("The Agnes CLI was stopped before its session opened."))
    }

    // Off the main actor by construction (`Task.detached`): the loop that
    // drains `connection.records` must not inherit this controller's main-
    // actor isolation, or it would tie the stream's pace to the UI's own
    // schedule. Each iteration still hops onto the main actor — briefly,
    // through `consume(_:)` — to update this controller's state and forward
    // the record; that hop is the only place UI-relevant work happens.
    lifetime = Task.detached { [weak self] in
      for await record in connection.records {
        guard let self else { return }
        await self.consume(record)
      }
      await self?.streamEnded()
    }

    // Bounds the case the brief's reference implementation left unbounded: a
    // child that never sends enough to resolve startup and never exits
    // either. Guarded the same way every other startup-resolving path is
    // guarded (`finishStartup`'s own `startupResult == nil` check), so
    // whichever of "a real record arrived", "the stream ended", or "this
    // timer fired" gets there first wins — no `TaskGroup`, no bare
    // continuation raced against anything. `finishStartup` cancels this task
    // the moment any of those other paths wins, so a normal, fast startup
    // never leaves a 10 s sleeper running down in the background.
    startupTimeoutTask = Task.detached { [weak self, startupTimeout] in
      try? await Task.sleep(nanoseconds: UInt64(startupTimeout * 1_000_000_000))
      await self?.timeoutStartupIfStillPending()
    }

    return await withCheckedContinuation { continuation in
      if let startupResult {
        continuation.resume(returning: startupResult)
      } else {
        startupContinuation = continuation
      }
    }
  }

  public func send(_ command: ChatCommand) async throws {
    guard let connection else { throw ChatCommandError.closed }
    try await connection.commands.send(command)
  }

  /// Stops the child. Called while the runner is still spawning it, the
  /// shutdown is recorded for `performStart` to apply as soon as the
  /// connection exists, and this waits for that start to finish so the
  /// caller never returns while a child it asked to stop is still coming up.
  public func shutdown(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
    if connection == nil, startupResult == nil, let startTask {
      shutdownDuringStartup = policy
      _ = await startTask.value
    }
    guard let connection else { return .graceful }
    return await connection.shutdown(policy)
  }

  public func stderrTail() async -> String {
    guard let connection else { return "" }
    return await connection.stderrTail()
  }

  public func retainedBytes() async -> Int {
    guard let connection else { return 0 }
    return await connection.retainedStdoutBytes()
  }

  /// Test seam: awaits the lifetime task so assertions run after the last
  /// record was forwarded. Not part of the module's public surface — reached
  /// in tests only via `@testable import`.
  func waitForStreamEnd() async {
    await lifetime?.value
  }

  private func consume(_ record: ChatRecord) {
    onRecord(generation, record)

    guard startupResult == nil else { return }
    switch record {
    case .hello(let value):
      hello = value
      // Armed as soon as the real limit is known, regardless of whether
      // startup goes on to succeed — a `HELLO` this client cannot otherwise
      // accept is still a real limit for however long the connection lasts.
      connection?.commands.setStdinLineLimit(value.limits.stdinLineBytes)
      if let problem = Self.validate(value) {
        _ = finishStartup(.failed(problem))
      }
    case .session(let value):
      guard hello != nil else {
        _ = finishStartup(.failed("The CLI did not send HELLO before SESSION."))
        return
      }
      session = value
      _ = finishStartup(.ready(value))
    case .cliError(let error):
      // A definite negative answer during the handshake — surface the CLI's
      // own message instead of tolerating it and stalling for the full
      // startup timeout.
      _ = finishStartup(.failed("The CLI rejected the connection: \(error.message)"))
    case .fatal(let fatal):
      _ = finishStartup(.failed("The session could not be opened: \(fatal.message)"))
    case .cliExit(let reason, let exitCode, _):
      _ = finishStartup(
        .failed("The CLI exited during startup (reason \(reason), status \(exitCode))."))
    case .processExited(let status):
      _ = finishStartup(.failed("The CLI exited during startup with status \(status)."))
    default:
      if hello == nil {
        _ = finishStartup(.failed("The CLI did not send HELLO as its first record."))
      }
    }
  }

  private func streamEnded() {
    guard startupResult == nil else { return }
    _ = finishStartup(.failed("The CLI exited during startup without opening a session."))
  }

  private func timeoutStartupIfStillPending() {
    _ = finishStartup(
      .failed(
        "The Agnes CLI did not open a session within \(Self.formatSeconds(startupTimeout)) seconds (timed out)."
      ))
  }

  @discardableResult
  private func finishStartup(_ result: StartupResult) -> StartupResult {
    if let existing = startupResult { return existing }
    startupResult = result
    startupTimeoutTask?.cancel()
    startupTimeoutTask = nil
    startupContinuation?.resume(returning: result)
    startupContinuation = nil

    if case .failed = result {
      // The controller owns the connection, so it owns reaping a child a
      // failed startup leaves running — `processExited`/`CLI_EXIT`/stream-end
      // failures already have a dead child, and `ChatConnection.shutdown` is
      // idempotent and cheap against one, so there is no separate "was it
      // already gone" branch to get wrong here.
      reapAfterFailedStartup()
    }
    return result
  }

  private func reapAfterFailedStartup() {
    guard let connection else { return }
    Task { _ = await connection.shutdown(.forced) }
  }

  private static func formatSeconds(_ value: TimeInterval) -> String {
    value.truncatingRemainder(dividingBy: 1) == 0
      ? String(Int(value))
      : String(format: "%.2f", value)
  }

  private static func validate(_ hello: ChatHello) -> String? {
    guard hello.protocolMajor == supportedProtocolMajor else {
      return "This build speaks chat protocol \(supportedProtocolMajor); the CLI speaks "
        + "\(hello.protocolMajor). Update Agnes for macOS or the Agnes CLI."
    }
    let missing = requiredCapabilities.subtracting(hello.capabilities).sorted()
    guard missing.isEmpty else {
      return "The Agnes CLI does not offer the required capabilities: \(missing.joined(separator: ", "))."
    }
    return nil
  }
}
