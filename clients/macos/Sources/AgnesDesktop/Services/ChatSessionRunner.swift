import Foundation

/// The stdin writer: serialized, bounded, and validating.
///
/// One serial queue does every write, so commands reach the child in the order
/// the caller issued them. A bounded pending count (16) makes a wedged child
/// surface as `queueFull` instead of unbounded memory. A failed write is thrown
/// to the caller, which never auto-retries a `send`.
final class ChatCommandWriter: ChatCommandWriting, @unchecked Sendable {
  static let maxPending = 16

  private let queue = DispatchQueue(label: "com.agnes.desktop.chat.stdin")
  private let handle: FileHandle
  private let stdinLineBytes: Int?
  private let lock = NSLock()
  private var pending = 0
  private var isClosed = false

  init(handle: FileHandle, stdinLineBytes: Int?) {
    self.handle = handle
    self.stdinLineBytes = stdinLineBytes
    // Writing into a pipe whose read end already closed (a child that exited)
    // raises SIGPIPE, whose default disposition kills this process outright.
    // Ignoring it once, process-wide, is what turns that into the ordinary
    // POSIX EPIPE `write()` reports — which `handle.write` surfaces as a
    // thrown error below, exactly the `.writeFailed` a caller can catch.
    signal(SIGPIPE, SIG_IGN)
  }

  func send(_ command: ChatCommand) async throws {
    let line = try command.jsonLine()
    if let stdinLineBytes, line.count > stdinLineBytes {
      throw ChatCommandError.lineTooLong(bytes: line.count, limit: stdinLineBytes)
    }
    try lock.withLock {
      if isClosed { throw ChatCommandError.closed }
      guard pending < Self.maxPending else { throw ChatCommandError.queueFull }
      pending += 1
    }
    try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
      queue.async { [self] in
        defer { lock.withLock { pending -= 1 } }
        if lock.withLock({ isClosed }) {
          continuation.resume(throwing: ChatCommandError.closed)
          return
        }
        do {
          try handle.write(contentsOf: line)
          continuation.resume()
        } catch {
          continuation.resume(throwing: ChatCommandError.writeFailed(error.localizedDescription))
        }
      }
    }
  }

  /// Closes stdin. EOF is itself a shutdown trigger for the child.
  func close() {
    let alreadyClosed = lock.withLock { () -> Bool in
      if isClosed { return true }
      isClosed = true
      return false
    }
    guard !alreadyClosed else { return }
    queue.async { [handle] in try? handle.close() }
  }
}

/// All mutable transport state, guarded by one serial queue.
///
/// `readabilityHandler` fires on Foundation's own queue; every handler hops
/// here immediately, which is what makes stdout ordering and the EOF contract
/// (exit **and** both pipes drained) a single-threaded decision.
private final class ChatRunnerState: @unchecked Sendable {
  private let queue = DispatchQueue(label: "com.agnes.desktop.chat.session")
  private var framer = ChatLineFramer()
  private var continuation: AsyncStream<ChatRecord>.Continuation?
  private var stderrRing = Data()
  private var retainedBytes = 0
  private var stdoutAtEOF = false
  private var stderrAtEOF = false
  private var exitStatus: Int32?
  private var finished = false
  private var turnEnds: [String: ChatTurnEnd] = [:]
  private var turnEndWaiters: [String: [@Sendable (ChatTurnEnd?) -> Void]] = [:]
  private var exitWaiters: [@Sendable (Int32) -> Void] = []
  private var sawActivity = false
  private var activityWaiters: [@Sendable () -> Void] = []

  static let stderrRingBytes = 64 * 1_024

  func attach(_ continuation: AsyncStream<ChatRecord>.Continuation) {
    queue.sync { self.continuation = continuation }
  }

  func ingestStdout(_ chunk: Data) {
    queue.async { [self] in
      if chunk.isEmpty {
        stdoutAtEOF = true
        finishIfDone()
        return
      }
      retainedBytes += chunk.count
      markActivity()
      for line in framer.append(chunk) where !line.isEmpty {
        let record = ChatRecordDecoder.decode(line: line)
        if case .turnEnd(let end) = record {
          turnEnds[end.opID] = end
          let waiters = turnEndWaiters.removeValue(forKey: end.opID) ?? []
          for waiter in waiters { waiter(end) }
        }
        continuation?.yield(record)
      }
    }
  }

  func ingestStderr(_ chunk: Data) {
    queue.async { [self] in
      if chunk.isEmpty {
        stderrAtEOF = true
        finishIfDone()
        return
      }
      stderrRing.append(chunk)
      if stderrRing.count > Self.stderrRingBytes {
        stderrRing = stderrRing.suffix(Self.stderrRingBytes)
      }
      markActivity()
    }
  }

  func processTerminated(status: Int32) {
    queue.async { [self] in
      exitStatus = status
      markActivity()
      let waiters = exitWaiters
      exitWaiters = []
      for waiter in waiters { waiter(status) }
      finishIfDone()
    }
  }

  /// Fires once, the first time the child produces any observable evidence
  /// that it is actually running past `exec()` — output on either pipe, or
  /// its own exit. `ChatShutdownGate` waits (briefly, bounded) for this
  /// before delivering a signal: a freshly `posix_spawn`ed process can still
  /// be inside dynamic-linker / runtime start-up when the parent asks to
  /// terminate it, and a signal delivered in that window bypasses whatever
  /// handler the child's own code was about to install (its default
  /// disposition still applies). Must be called only from `queue`.
  private func markActivity() {
    guard !sawActivity else { return }
    sawActivity = true
    let waiters = activityWaiters
    activityWaiters = []
    for waiter in waiters { waiter() }
  }

  /// Aborts the stream when the process never started.
  func abort() {
    queue.async { [self] in
      finished = true
      continuation?.finish()
      continuation = nil
    }
  }

  func stderrTail() -> String {
    queue.sync { String(decoding: stderrRing, as: UTF8.self) }
  }

  func retainedStdoutBytes() -> Int {
    queue.sync { retainedBytes }
  }

  func hasExited() -> Bool {
    queue.sync { exitStatus != nil }
  }

  func turnEnd(for opID: String) -> ChatTurnEnd? {
    queue.sync { turnEnds[opID] }
  }

  func awaitTurnEnd(_ opID: String, _ body: @escaping @Sendable (ChatTurnEnd?) -> Void) {
    queue.async { [self] in
      if let end = turnEnds[opID] {
        body(end)
      } else if exitStatus != nil {
        body(nil)
      } else {
        turnEndWaiters[opID, default: []].append(body)
      }
    }
  }

  func awaitExit(_ body: @escaping @Sendable (Int32) -> Void) {
    queue.async { [self] in
      if let exitStatus {
        body(exitStatus)
      } else {
        exitWaiters.append(body)
      }
    }
  }

  func hasActivity() -> Bool {
    queue.sync { sawActivity }
  }

  func awaitActivity(_ body: @escaping @Sendable () -> Void) {
    queue.async { [self] in
      if sawActivity {
        body()
      } else {
        activityWaiters.append(body)
      }
    }
  }

  /// The EOF contract: finish only after the process terminated **and** both
  /// pipes drained. The trailing unterminated fragment is discarded, then
  /// exactly one `.processExited` is yielded and the stream ends.
  private func finishIfDone() {
    guard !finished, stdoutAtEOF, stderrAtEOF, let exitStatus else { return }
    finished = true
    framer.discardPartial()
    continuation?.yield(.processExited(exitStatus))
    continuation?.finish()
    continuation = nil
    let waiters = turnEndWaiters.values.flatMap { $0 }
    turnEndWaiters = [:]
    for waiter in waiters { waiter(nil) }
  }
}

/// Owns one `agnes chat --jsonl` child process.
public actor ChatSessionRunner: ChatSessionRunning {
  public init() {}

  public func start(launch: ChatLaunch) async throws -> ChatConnection {
    let process = Process()
    let stdinPipe = Pipe()
    let stdoutPipe = Pipe()
    let stderrPipe = Pipe()

    process.executableURL = launch.executable
    process.arguments = launch.arguments
    process.environment = ProcessInfo.processInfo.environment
      .merging(launch.environment) { _, new in new }
    process.standardInput = stdinPipe
    process.standardOutput = stdoutPipe
    process.standardError = stderrPipe

    let state = ChatRunnerState()
    var madeContinuation: AsyncStream<ChatRecord>.Continuation!
    let stream = AsyncStream<ChatRecord>(bufferingPolicy: .unbounded) { madeContinuation = $0 }
    state.attach(madeContinuation)

    stdoutPipe.fileHandleForReading.readabilityHandler = { handle in
      let chunk = handle.availableData
      state.ingestStdout(chunk)
      if chunk.isEmpty {
        handle.readabilityHandler = nil
        try? handle.close()
      }
    }
    stderrPipe.fileHandleForReading.readabilityHandler = { handle in
      let chunk = handle.availableData
      state.ingestStderr(chunk)
      if chunk.isEmpty {
        handle.readabilityHandler = nil
        try? handle.close()
      }
    }
    process.terminationHandler = { finished in
      state.processTerminated(status: Self.exitStatus(of: finished))
    }

    // `stdin_line_bytes` is not known until HELLO; the writer is created with
    // the documented protocol value only once HELLO confirms it, so start with
    // no local pre-validation rather than an invented limit.
    let writer = ChatCommandWriter(handle: stdinPipe.fileHandleForWriting, stdinLineBytes: nil)
    let shutdownGate = ChatShutdownGate(process: process, writer: writer, state: state)

    do {
      try process.run()
    } catch {
      state.abort()
      stdoutPipe.fileHandleForReading.readabilityHandler = nil
      stderrPipe.fileHandleForReading.readabilityHandler = nil
      try? stdinPipe.fileHandleForWriting.close()
      throw ChatStartupError.launchFailed(error.localizedDescription)
    }

    return ChatConnection(
      records: stream,
      commands: writer,
      shutdown: { policy in await shutdownGate.shutdown(policy) },
      stderrTail: { state.stderrTail() },
      retainedStdoutBytes: { state.retainedStdoutBytes() }
    )
  }

  private static func exitStatus(of process: Process) -> Int32 {
    // For `.uncaughtSignal` Foundation already reports the signal number here,
    // which is what makes a SIGKILL after a forced shutdown visible as SIGKILL.
    process.terminationStatus
  }
}

/// The bounded shutdown sequence. Idempotent: the first caller runs it, later
/// callers get the same outcome.
private actor ChatShutdownGate {
  private let process: Process
  private let writer: ChatCommandWriter
  private let state: ChatRunnerState
  private let opIDs = ChatOpIDGenerator()
  private var outcome: ShutdownOutcome?
  private var running: Task<ShutdownOutcome, Never>?

  init(process: Process, writer: ChatCommandWriter, state: ChatRunnerState) {
    self.process = process
    self.writer = writer
    self.state = state
  }

  func shutdown(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
    if let outcome { return outcome }
    if let running { return await running.value }
    let task = Task { await run(policy) }
    running = task
    let result = await task.value
    outcome = result
    return result
  }

  private func run(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
    var remoteUnknown = false

    if case .graceful(let cancelTarget) = policy {
      if let cancelTarget {
        // Client obligation: cancel, wait for that turn's TURN_END, then exit.
        try? await writer.send(.cancel(opID: opIDs.next(), targetOpID: cancelTarget))
        let end = await waitForTurnEnd(cancelTarget, seconds: 3)
        remoteUnknown = end.map(\.marksSessionUncertain) ?? true
      }
      try? await writer.send(.exit(opID: opIDs.next()))
      writer.close()
      if await waitForExit(seconds: 3) {
        return remoteUnknown ? .remoteExecutionUnknown : .graceful
      }
    } else {
      writer.close()
    }

    await settleBeforeSignal(seconds: 0.5)
    if process.isRunning { process.terminate() }
    if await waitForExit(seconds: 2) { return .forced }

    if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    _ = await waitForExit(seconds: 2)
    return .forced
  }

  /// Waits, briefly and boundedly, for the child to prove it is past its own
  /// `exec()` start-up before a signal is sent its way — see
  /// `ChatRunnerState.markActivity`. A process that has already produced
  /// output or already exited returns immediately; a silent, wedged one is
  /// signaled anyway once the bound elapses, so this never delays a forced
  /// shutdown by more than `seconds`.
  private func settleBeforeSignal(seconds: TimeInterval) async {
    if state.hasActivity() || state.hasExited() { return }
    _ = await withTaskGroup(of: Bool.self) { group in
      group.addTask { [state] in
        await Self.cancellable(whenCancelled: false) { resume in
          state.awaitActivity { resume(true) }
        }
      }
      group.addTask {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        return false
      }
      let first = await group.next() ?? false
      group.cancelAll()
      return first
    }
  }

  /// Races an event against a timeout. The sleeping child task is cancelled the
  /// moment the event fires, so no timer outlives the process.
  private func waitForExit(seconds: TimeInterval) async -> Bool {
    if state.hasExited() { return true }
    return await withTaskGroup(of: Bool.self) { group in
      group.addTask { [state] in
        await Self.cancellable(whenCancelled: false) { resume in
          state.awaitExit { _ in resume(true) }
        }
      }
      group.addTask {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        return false
      }
      let first = await group.next() ?? false
      group.cancelAll()
      return first
    }
  }

  private func waitForTurnEnd(_ opID: String, seconds: TimeInterval) async -> ChatTurnEnd? {
    if let end = state.turnEnd(for: opID) { return end }
    return await withTaskGroup(of: ChatTurnEnd?.self) { group in
      group.addTask { [state] in
        await Self.cancellable(whenCancelled: ChatTurnEnd?.none) { resume in
          state.awaitTurnEnd(opID) { resume($0) }
        }
      }
      group.addTask {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        return ChatTurnEnd?.none
      }
      let first = await group.next() ?? nil
      group.cancelAll()
      return first
    }
  }

  /// Adapts a callback-based "notify me once" registration into a
  /// cancellation-aware `async` value.
  ///
  /// `withTaskGroup` cancels its losing sibling when the first child
  /// finishes, but cancellation alone never resumes a bare
  /// `CheckedContinuation` — the callback registered with `register` may not
  /// fire for seconds (or ever, for a wedged process). Left as a plain
  /// continuation, that leaves the loser suspended, and `withTaskGroup`
  /// implicitly awaits every child before its closure returns: the whole
  /// group — and the caller — would hang until the callback eventually
  /// fires, not until the timeout that was supposed to bound this call.
  /// `withTaskCancellationHandler` resumes with `whenCancelled` the instant
  /// cancellation lands, so the group returns promptly; the callback is left
  /// registered and, if it fires later, lands on a box that has already
  /// discarded its continuation and silently does nothing.
  private static func cancellable<T: Sendable>(
    whenCancelled: T,
    register: @escaping (@escaping @Sendable (T) -> Void) -> Void
  ) async -> T {
    let box = ResumeOnceBox<T>()
    return await withTaskCancellationHandler(
      operation: {
        await withCheckedContinuation { (continuation: CheckedContinuation<T, Never>) in
          box.arm(continuation)
          register { value in box.resume(value) }
        }
      },
      onCancel: { box.resume(whenCancelled) }
    )
  }
}

/// Resumes a `CheckedContinuation` at most once, whichever of two racing
/// callers (the real event, or a cancellation handler) gets there first.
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
