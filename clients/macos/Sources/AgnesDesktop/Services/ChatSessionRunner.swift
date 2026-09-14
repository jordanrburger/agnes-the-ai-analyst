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
  private let lock = NSLock()
  private var stdinLineBytes: Int?
  private var pending = 0
  private var isClosed = false

  init(handle: FileHandle, stdinLineBytes: Int?) {
    self.handle = handle
    self.stdinLineBytes = stdinLineBytes
    // Writing into a pipe whose read end already closed (a child that exited)
    // raises SIGPIPE, whose default disposition kills this process outright.
    // `F_SETNOSIGPIPE` is Darwin's per-descriptor equivalent of ignoring it —
    // scoped to this one fd, unlike `signal(SIGPIPE, SIG_IGN)`, which would
    // silently change the disposition for every fd in the whole process.
    // With it set, the same failed `write()` instead returns the ordinary
    // POSIX `EPIPE`, which `handle.write` surfaces as a thrown error below —
    // exactly the `.writeFailed` a caller can catch.
    _ = fcntl(handle.fileDescriptor, F_SETNOSIGPIPE, 1)
  }

  /// Arms (or clears, with `nil`) the local `stdin_line_bytes` validation.
  func setStdinLineLimit(_ bytes: Int?) {
    lock.withLock { stdinLineBytes = bytes }
  }

  func send(_ command: ChatCommand) async throws {
    let line = try command.jsonLine()
    let limit = lock.withLock { stdinLineBytes }
    if let limit, line.count > limit {
      throw ChatCommandError.lineTooLong(bytes: line.count, limit: limit)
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

  /// Races `send` against `timeout`. The write itself is not cancellable —
  /// there is no way to abort an in-flight `write()` syscall — so on timeout
  /// this returns immediately while the underlying attempt is left to
  /// resolve (or keep blocking the writer's serial queue) on its own. That is
  /// exactly the shape shutdown escalation needs: a wedged pipe (the child is
  /// alive but not draining stdin) must not stop the caller from proceeding
  /// to SIGTERM/SIGKILL, which is itself what eventually frees the blocked
  /// write by closing the pipe out from under it.
  func send(_ command: ChatCommand, timeout: TimeInterval) async throws {
    let outcome = await raceWithTimeout(
      seconds: timeout,
      whenTimedOut: .failure(.writeFailed("timed out waiting for the child to accept the command"))
    ) { (resume: @escaping @Sendable (Result<Void, ChatCommandError>) -> Void) in
      Task {
        do {
          try await self.send(command)
          resume(.success(()))
        } catch let error as ChatCommandError {
          resume(.failure(error))
        } catch {
          resume(.failure(.writeFailed(error.localizedDescription)))
        }
      }
    }
    switch outcome {
    case .success: return
    case .failure(let error): throw error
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

/// Arms a continuation before `register` starts whatever racing work it
/// wants, then resolves with whichever of "the real event" or `timeout`
/// happens first. Both racers report through `resume`, wrapped by
/// `ResumeOnceBox` so only the first call actually resumes anything; unlike
/// racing inside a `TaskGroup`, neither racer is a structured child task, so
/// a loser that can never truly be cancelled (an in-flight blocking write, a
/// callback that may not fire for a long time) never forces this function to
/// wait for it.
private func raceWithTimeout<T: Sendable>(
  seconds: TimeInterval,
  whenTimedOut: T,
  register: @escaping (@escaping @Sendable (T) -> Void) -> Void
) async -> T {
  let box = ResumeOnceBox<T>()
  return await withCheckedContinuation { (continuation: CheckedContinuation<T, Never>) in
    box.arm(continuation)
    register { value in box.resume(value) }
    Task {
      try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
      box.resume(whenTimedOut)
    }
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

  /// Bound on each shutdown-path `send`. Writing one command line is
  /// ordinary queueing, not a round trip — but if the child is alive and
  /// simply not draining stdin (a full pipe buffer), the underlying write
  /// blocks the writer's serial queue indefinitely, and without this bound
  /// `run` would never reach `settleBeforeSignal` → `terminate()` →
  /// `SIGKILL` at all.
  private static let sendTimeout: TimeInterval = 2

  private func run(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
    var remoteUnknown = false

    if case .graceful(let cancelTarget) = policy {
      if let cancelTarget {
        // Client obligation: cancel, wait for that turn's TURN_END, then exit.
        try? await writer.send(.cancel(opID: opIDs.next(), targetOpID: cancelTarget), timeout: Self.sendTimeout)
        let end = await waitForTurnEnd(cancelTarget, seconds: 3)
        remoteUnknown = end.map(\.marksSessionUncertain) ?? true
      }
      try? await writer.send(.exit(opID: opIDs.next()), timeout: Self.sendTimeout)
      writer.close()
      if await waitForExit(seconds: 3) {
        return remoteUnknown ? .remoteExecutionUnknown : .graceful
      }
    } else {
      writer.close()
    }

    await settleBeforeSignal(seconds: 0.5)
    if process.isRunning { process.terminate() }
    if await waitForExit(seconds: 2) { return remoteUnknown ? .remoteExecutionUnknown : .forced }

    if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    _ = await waitForExit(seconds: 2)
    return remoteUnknown ? .remoteExecutionUnknown : .forced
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
