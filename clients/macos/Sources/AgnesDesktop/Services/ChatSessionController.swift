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
  private var startupContinuation: CheckedContinuation<StartupResult, Never>?
  private var startupResult: StartupResult?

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

  public func start() async -> StartupResult {
    if let startupResult { return startupResult }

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

  public func shutdown(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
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
  /// record was forwarded.
  public func waitForStreamEnd() async {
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
      .failed("The Agnes CLI did not open a session within \(Int(startupTimeout)) seconds (timed out)."))
  }

  @discardableResult
  private func finishStartup(_ result: StartupResult) -> StartupResult {
    guard startupResult == nil else { return startupResult! }
    startupResult = result
    startupTimeoutTask?.cancel()
    startupTimeoutTask = nil
    startupContinuation?.resume(returning: result)
    startupContinuation = nil
    return result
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
