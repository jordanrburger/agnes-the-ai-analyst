import Foundation

/// Named bounds for escalating a cancelled one-shot CLI process from SIGINT
/// to SIGTERM to SIGKILL — the one-shot run's equivalent of
/// `ChatShutdownEnvelope`, same shape for the same reason: a child that
/// ignores an earlier signal must still be forced to exit on a bounded
/// timer, or `AppModel.cancelForTermination()`'s `await runTask?.value` (and
/// the whole quit, since `TerminationCoordinator` awaits that) can hang on a
/// misbehaving CLI process indefinitely (re-review round 2, Important 1).
enum AgentRunShutdownEnvelope {
  static let sigintWait: TimeInterval = 2
  static let terminateWait: TimeInterval = 2
  static let killWait: TimeInterval = 2
  static let worstCase: TimeInterval = sigintWait + terminateWait + killWait
}

/// Foundation `Process` implementation with request-scoped cancellation.
///
/// A CLI verification (`--version`) read and an agent run may execute
/// concurrently. A Stop action
/// addresses only the UUID assigned to that run, so a delayed SIGINT cannot
/// hit a later or unrelated CLI process.
final class SystemAgnesCLIProcessRunner: AgnesCLIProcessRunning, @unchecked Sendable {
  static let defaultStandardOutputLimit = 8 * 1_024 * 1_024
  static let defaultStandardErrorLimit = 1 * 1_024 * 1_024

  private let lock = NSLock()
  private var activeProcesses: [UUID: ProcessSlot] = [:]
  private var pendingCancellationIDs: Set<UUID> = []
  private let standardOutputLimit: Int
  private let standardErrorLimit: Int
  /// Test seam: how many times `escalateIfStillRunning` has actually run,
  /// across all three call sites. A real end-to-end test cannot reliably
  /// force a freshly-`exec`'d child to survive a signal sent immediately
  /// after `Process.run()` returns — on a lightly-loaded machine the initial
  /// `interrupt()` routinely kills the child before it (or even the
  /// dynamic linker) has run a single instruction, regardless of whether
  /// escalation is wired in, which would make a purely signal-outcome-based
  /// test pass identically before and after the fix. Counting the actual
  /// call is what lets a test tell "the pre-launch branch wires into
  /// escalation" apart from "the child happened to die from the first
  /// signal anyway" (re-review round 3).
  private var escalationCount = 0

  func escalationCountForTesting() -> Int { lock.withLock { escalationCount } }

  /// Review C6: the app-wide registry quitting cancels through.
  private let registry: CLIProcessRegistry

  /// Children started and not yet reaped.
  var activeProcessCount: Int { lock.withLock { activeProcesses.count } }

  init(
    registry: CLIProcessRegistry = .shared,
    standardOutputLimit: Int = defaultStandardOutputLimit,
    standardErrorLimit: Int = defaultStandardErrorLimit
  ) {
    precondition(standardOutputLimit > 0 && standardErrorLimit > 0)
    self.registry = registry
    self.standardOutputLimit = standardOutputLimit
    self.standardErrorLimit = standardErrorLimit
    registry.register(self)
  }

  func run(
    requestID: UUID,
    executable: URL,
    arguments: [String],
    environment: [String: String]
  ) async throws -> AgnesCLIProcessOutput {
    // Review C6: once the app is quitting, no new child is started at all.
    // A quit landing after this check is caught in `setActiveProcess`.
    if registry.isTerminating { throw CancellationError() }
    return try await withCheckedThrowingContinuation { continuation in
      let process = Process()
      let slot = ProcessSlot(process: process)
      let stdout = Pipe()
      let stderr = Pipe()
      process.executableURL = executable
      process.arguments = arguments
      process.standardOutput = stdout
      process.standardError = stderr
      process.environment = ProcessInfo.processInfo.environment.merging(environment) { _, new in new
      }

      // Pipes must be consumed while the process is running. Waiting to read
      // until termination can deadlock once a pipe buffer fills.
      let readers = DispatchGroup()
      let outputBox = OutputBox()
      readers.enter()
      DispatchQueue.global(qos: .userInitiated).async {
        outputBox.setStandardOutput(
          Self.readAndDrain(stdout.fileHandleForReading, limit: self.standardOutputLimit)
        )
        readers.leave()
      }
      readers.enter()
      DispatchQueue.global(qos: .userInitiated).async {
        outputBox.setStandardError(
          Self.readAndDrain(stderr.fileHandleForReading, limit: self.standardErrorLimit)
        )
        readers.leave()
      }

      process.terminationHandler = { [weak self] terminatedProcess in
        readers.notify(queue: .global(qos: .userInitiated)) {
          self?.clearActiveProcess(requestID: requestID, process: terminatedProcess)
          let capturedOutput = outputBox.snapshot()
          continuation.resume(
            returning: AgnesCLIProcessOutput(
              exitCode: terminatedProcess.terminationStatus,
              standardOutput: String(decoding: capturedOutput.standardOutput.data, as: UTF8.self),
              standardError: String(decoding: capturedOutput.standardError.data, as: UTF8.self),
              standardOutputTruncated: capturedOutput.standardOutput.truncated,
              standardErrorTruncated: capturedOutput.standardError.truncated
            )
          )
        }
      }

      setActiveProcess(slot, requestID: requestID)
      do {
        try process.run()
        if lock.withLock({ activeProcesses[requestID]?.cancelRequested == true }) {
          // Re-review round 3: a cancel recorded in `pendingCancellationIDs`
          // before `Process.run()` (the caller cancelled before the child
          // even launched) must escalate exactly like the other two call
          // sites (`cancel(requestID:)`, `cancelAll()`) — a bare
          // `interrupt()` here left a child that ignores SIGINT orphaned,
          // since nothing else was ever going to send it SIGTERM/SIGKILL.
          process.interrupt()
          escalateIfStillRunning(process)
        }
      } catch {
        clearActiveProcess(requestID: requestID, process: process)
        stdout.fileHandleForWriting.closeFile()
        stderr.fileHandleForWriting.closeFile()
        continuation.resume(throwing: error)
      }
    }
  }

  func cancel(requestID: UUID) {
    let process = lock.withLock { () -> Process? in
      guard let slot = activeProcesses[requestID] else {
        // `AppModel` publishes the run before its Task reaches `Process.run`.
        // Retain this exact UUID so an immediate Stop cannot be lost.
        pendingCancellationIDs.insert(requestID)
        return nil
      }
      slot.cancelRequested = true
      return slot.process
    }
    guard let process, process.isRunning else { return }
    process.interrupt()
    escalateIfStillRunning(process)
  }

  func cancelAll() {
    let processes = lock.withLock { () -> [Process] in
      for slot in activeProcesses.values {
        slot.cancelRequested = true
      }
      return activeProcesses.values.map(\.process)
    }
    for process in processes where process.isRunning {
      process.interrupt()
      escalateIfStillRunning(process)
    }
  }

  /// Escalates a cancelled process from SIGINT to bounded SIGTERM then
  /// SIGKILL if it does not exit in time. Runs detached and does not itself
  /// observe process exit — `run(...)`'s `terminationHandler` (already
  /// installed before this is ever called) is what resolves the caller's
  /// awaited result, whichever signal actually ends up killing the child.
  private func escalateIfStillRunning(_ process: Process) {
    lock.withLock { escalationCount += 1 }
    Task.detached {
      try? await Task.sleep(
        nanoseconds: UInt64(AgentRunShutdownEnvelope.sigintWait * 1_000_000_000))
      guard process.isRunning else { return }
      process.terminate()
      try? await Task.sleep(
        nanoseconds: UInt64(AgentRunShutdownEnvelope.terminateWait * 1_000_000_000))
      guard process.isRunning else { return }
      kill(process.processIdentifier, SIGKILL)
    }
  }

  private func setActiveProcess(_ slot: ProcessSlot, requestID: UUID) {
    lock.withLock {
      precondition(activeProcesses[requestID] == nil, "Duplicate Agnes CLI request id")
      // A quit that began after `run`'s own check but before this slot was
      // visible to `cancelAll()` still cancels it: `run` interrupts right
      // after `Process.run()` when `cancelRequested` is set.
      slot.cancelRequested =
        pendingCancellationIDs.remove(requestID) != nil || registry.isTerminating
      activeProcesses[requestID] = slot
    }
  }

  private func clearActiveProcess(requestID: UUID, process: Process) {
    lock.withLock {
      if activeProcesses[requestID]?.process === process {
        activeProcesses.removeValue(forKey: requestID)
      }
    }
  }

  /// Retains at most `limit` bytes but keeps draining the pipe to EOF so a
  /// verbose child cannot deadlock on a full pipe buffer.
  private static func readAndDrain(_ handle: FileHandle, limit: Int) -> BoundedRead {
    var retained = Data()
    var truncated = false

    while true {
      let chunk: Data
      do {
        chunk = try handle.read(upToCount: 64 * 1_024) ?? Data()
      } catch {
        break
      }
      guard !chunk.isEmpty else { break }

      let remaining = max(0, limit - retained.count)
      if remaining > 0 {
        retained.append(chunk.prefix(remaining))
      }
      if chunk.count > remaining {
        truncated = true
      }
    }

    return BoundedRead(data: retained, truncated: truncated)
  }
}

private final class ProcessSlot: @unchecked Sendable {
  let process: Process
  var cancelRequested = false

  init(process: Process) {
    self.process = process
  }
}

private final class OutputBox: @unchecked Sendable {
  private let lock = NSLock()
  private var standardOutput = BoundedRead(data: Data(), truncated: false)
  private var standardError = BoundedRead(data: Data(), truncated: false)

  func setStandardOutput(_ value: BoundedRead) {
    lock.withLock { standardOutput = value }
  }

  func setStandardError(_ value: BoundedRead) {
    lock.withLock { standardError = value }
  }

  func snapshot() -> (standardOutput: BoundedRead, standardError: BoundedRead) {
    lock.withLock { (standardOutput, standardError) }
  }
}

private struct BoundedRead: Sendable {
  let data: Data
  let truncated: Bool
}
