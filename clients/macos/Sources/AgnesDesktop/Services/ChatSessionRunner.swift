import AgnesCore
import Foundation

/// Named bounds for the bounded shutdown escalation `ChatShutdownGate` runs.
/// Kept at module scope, not nested inside the `private actor` that uses
/// them, so a caller that must reason about the whole wall-clock envelope
/// (`TerminationCoordinator`) can derive its own deadline from these same
/// numbers instead of an independently-chosen literal that can silently
/// drift out of sync with the real escalation (an 8 s coordinator deadline —
/// the spec's literal step sum — would reply `true` before the gate's own
/// SIGKILL step is even reached).
enum ChatShutdownEnvelope {
  /// Bound on each shutdown-path `send` (the cancel, and the closing `exit`).
  static let sendTimeout: TimeInterval = 2
  /// Bound on waiting for the cancelled turn's `TURN_END` before `exit` is sent.
  static let turnEndWait: TimeInterval = 3
  /// Bound on waiting for the child to exit after a graceful `exit` was sent.
  static let gracefulExitWait: TimeInterval = 3
  /// Bound on waiting, before the first signal, for evidence the child is
  /// past its own `exec()` start-up (`ChatRunnerState.markActivity`).
  static let settleBeforeSignal: TimeInterval = 0.5
  /// Bound on waiting for the child to exit after `SIGTERM`.
  static let terminateWait: TimeInterval = 2
  /// Bound on waiting for the child to exit after `SIGKILL`.
  static let killWait: TimeInterval = 2

  /// The worst-case wall-clock time `ChatShutdownGate.shutdown(_:)` can take:
  /// a graceful cancel+exit attempt that gets no reply at all, escalating all
  /// the way through SIGTERM to SIGKILL. ~14.5s with the constants above.
  static let worstCase: TimeInterval =
    sendTimeout + turnEndWait + sendTimeout + gracefulExitWait
    + settleBeforeSignal + terminateWait + killWait
}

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
    // `stdin_line_bytes` measures the payload; the CLI strips the one `\n`
    // terminator `jsonLine()` appends before comparing.
    let payloadBytes = line.count - 1
    if let limit, payloadBytes > limit {
      throw ChatCommandError.lineTooLong(bytes: payloadBytes, limit: limit)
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

/// One decoded stdout record plus the wire bytes it still holds against
/// `ChatStdoutBacklog` (its line plus the `\n`; `0` for local records).
struct ChatWeightedRecord: Sendable {
  let record: ChatRecord
  let bytes: Int
}

/// Counts stdout bytes read from the pipe but not yet taken by the consumer:
/// raw chunks waiting on the state queue, the framer's unterminated tail, and
/// decoded records still sitting in the stream's buffer. Admission happens on
/// the read side (before a chunk is queued), release on the consumer side (as
/// each record is taken), so a consumer that stalls — the main actor busy for
/// a long time — trips the bound instead of letting the buffers grow without
/// limit. Wire bytes stand in for memory: a decoded `JSONValue` is larger than
/// its line, but proportional to it, which is all a bound needs.
final class ChatStdoutBacklog: @unchecked Sendable {
  enum Admission: Equatable {
    case admitted
    /// Already failed: the chunk is read and dropped so the pipe keeps
    /// draining (and EOF still arrives), but nothing is queued.
    case refused
    case overflow(total: Int)
  }

  let limit: Int
  private let lock = NSLock()
  private var bytes = 0
  private var tripped = false

  init(limit: Int) {
    self.limit = limit
  }

  func admit(_ count: Int) -> Admission {
    lock.withLock {
      if tripped { return .refused }
      bytes += count
      guard bytes <= limit else {
        tripped = true
        return .overflow(total: bytes)
      }
      return .admitted
    }
  }

  func release(_ count: Int) {
    guard count > 0 else { return }
    lock.withLock { bytes = max(0, bytes - count) }
  }

  func trip() {
    lock.withLock { tripped = true }
  }
}

/// Adapts the runner's weighted stream into the public `AsyncStream<ChatRecord>`,
/// releasing each record's bytes from the backlog the moment the consumer
/// takes it. `@unchecked Sendable` rests on `ChatConnection.records` being
/// single-consumer by contract: only one task ever calls `next()`.
private final class ChatConsumedRecordIterator: @unchecked Sendable {
  private var iterator: AsyncStream<ChatWeightedRecord>.Iterator
  private let backlog: ChatStdoutBacklog

  init(_ stream: AsyncStream<ChatWeightedRecord>, backlog: ChatStdoutBacklog) {
    self.iterator = stream.makeAsyncIterator()
    self.backlog = backlog
  }

  func next() async -> ChatRecord? {
    guard let item = await iterator.next() else { return nil }
    backlog.release(item.bytes)
    return item.record
  }
}

/// All mutable transport state, guarded by one serial queue.
///
/// `readabilityHandler` fires on Foundation's own queue; every handler hops
/// here immediately, which is what makes stdout ordering and the EOF contract
/// (exit **and** both pipes drained) a single-threaded decision. `internal`,
/// not `private`: the descendant-pipe test pins its elapsed time against
/// `postExitDrainTimeout` through `@testable import`, which needs at least
/// module visibility.
final class ChatRunnerState: @unchecked Sendable {
  private let queue = DispatchQueue(label: "com.agnes.desktop.chat.session")
  private var framer: ChatLineFramer
  let backlog: ChatStdoutBacklog
  private var continuation: AsyncStream<ChatWeightedRecord>.Continuation?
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
  private var drainDeadlineArmed = false
  private var forceDropHandler: (@Sendable () -> Void)?
  private var transportFailure: ChatTransportError?
  private var transportFailureHandler: (@Sendable () -> Void)?

  init(limits: ChatStdoutLimits = .standard) {
    framer = ChatLineFramer(maxLineBytes: limits.maxFrameBytes)
    backlog = ChatStdoutBacklog(limit: limits.maxBacklogBytes)
  }

  static let stderrRingBytes = 64 * 1_024

  /// Bound on the EOF contract's second half, once the process itself has
  /// exited: a descendant it spawned can still hold fd 1/2 open, so
  /// `availableData` on the read end never returns empty and
  /// `finishIfDone()`'s two EOF flags never both become true on their own.
  /// Past this bound the stream is force-completed anyway — the descendant
  /// itself is never signalled (SIGKILL still lands only on the direct
  /// child), but the `AsyncStream`, the controller's lifetime consumer task
  /// and both `readabilityHandler`s must not live for the app's whole
  /// lifetime just because a grandchild is still breathing on the pipe.
  static let postExitDrainTimeout: TimeInterval = 2

  /// Registered once by `ChatSessionRunner.start()`: drops both
  /// `readabilityHandler`s and closes the read ends, run only when
  /// `forceFinish()` completes the stream ahead of a natural double-EOF.
  func setForceDropHandler(_ handler: @escaping @Sendable () -> Void) {
    queue.async { [self] in forceDropHandler = handler }
  }

  /// Registered once by `ChatSessionRunner.start()`: shuts the child down
  /// after `fail(_:)`. Kept as a handler so this state object never has to
  /// know about the shutdown gate that owns the process.
  func setTransportFailureHandler(_ handler: @escaping @Sendable () -> Void) {
    queue.async { [self] in transportFailureHandler = handler }
  }

  func attach(_ continuation: AsyncStream<ChatWeightedRecord>.Continuation) {
    queue.sync { self.continuation = continuation }
  }

  /// Called on Foundation's reader thread. Admission is decided here, before
  /// the chunk is queued, so the state queue's own backlog is bounded too.
  func ingestStdout(_ chunk: Data) {
    if !chunk.isEmpty {
      switch backlog.admit(chunk.count) {
      case .admitted:
        break
      case .refused:
        return
      case .overflow(let total):
        let limit = backlog.limit
        queue.async { [self] in fail(.backlogExceeded(bytes: total, limit: limit)) }
        return
      }
    }
    queue.async { [self] in
      if chunk.isEmpty {
        stdoutAtEOF = true
        finishIfDone()
        return
      }
      retainedBytes += chunk.count
      markActivity()
      // A chunk admitted just before a failure can still be queued behind
      // it; once failed, nothing more is framed or delivered.
      guard transportFailure == nil else { return }
      var unweighted = 0
      for line in framer.append(chunk) {
        guard !line.isEmpty else {
          unweighted += 1
          continue
        }
        let record = ChatRecordDecoder.decode(line: line)
        if case .turnEnd(let end) = record {
          turnEnds[end.opID] = end
          let waiters = turnEndWaiters.removeValue(forKey: end.opID) ?? []
          for waiter in waiters { waiter(end) }
        }
        continuation?.yield(ChatWeightedRecord(record: record, bytes: line.count + 1))
      }
      backlog.release(unweighted)
      if let overflow = framer.overflow {
        fail(.frameTooLarge(bytes: overflow.bytes, limit: overflow.limit))
      }
    }
  }

  /// Gives up on this connection's stdout: one `.transportFailed` record, no
  /// further delivery, and the child is shut down (the stream then still ends
  /// with `.processExited`, per the EOF contract). Never truncates a record
  /// and carries on — a stream with a hole in it cannot be trusted. Must be
  /// called only from `queue`.
  private func fail(_ error: ChatTransportError) {
    guard transportFailure == nil, !finished else { return }
    transportFailure = error
    backlog.trip()
    framer.discardPartial()
    continuation?.yield(ChatWeightedRecord(record: .transportFailed(error), bytes: 0))
    transportFailureHandler?()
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
      armDrainDeadlineIfNeeded()
    }
  }

  /// Arms `postExitDrainTimeout` once the process has exited but the stream
  /// has not yet finished (the ordinary case, when both pipes were already
  /// drained by `finishIfDone()` above, never arms anything — `finished` is
  /// already `true`). Must be called only from `queue`, after `exitStatus`
  /// is set.
  private func armDrainDeadlineIfNeeded() {
    guard !finished, !drainDeadlineArmed else { return }
    drainDeadlineArmed = true
    let queue = self.queue
    Task { [weak self] in
      try? await Task.sleep(nanoseconds: UInt64(Self.postExitDrainTimeout * 1_000_000_000))
      queue.async { [weak self] in self?.forceFinish() }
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
    completeStream(exitStatus: exitStatus, forced: false)
  }

  /// The bounded escape hatch from `finishIfDone()`'s own contract: the
  /// process has exited, but a descendant is still holding a pipe open, so
  /// the EOF flags will never both become true. Called only from `queue`,
  /// after `postExitDrainTimeout` has elapsed since `processTerminated`.
  private func forceFinish() {
    guard !finished, let exitStatus else { return }
    completeStream(exitStatus: exitStatus, forced: true)
  }

  private func completeStream(exitStatus: Int32, forced: Bool) {
    finished = true
    backlog.release(framer.discardPartial())
    continuation?.yield(ChatWeightedRecord(record: .processExited(exitStatus), bytes: 0))
    continuation?.finish()
    continuation = nil
    let waiters = turnEndWaiters.values.flatMap { $0 }
    turnEndWaiters = [:]
    for waiter in waiters { waiter(nil) }
    // Only the forced path needs to actively tear the pipes down: the
    // natural double-EOF path already got there — each `readabilityHandler`
    // drops and closes itself the moment it sees an empty read.
    if forced { forceDropHandler?() }
  }
}

/// Owns one `agnes chat --jsonl` child process.
public actor ChatSessionRunner: ChatSessionRunning {
  private let stdoutLimits: ChatStdoutLimits
  private let log: CLIInvocationLog

  public init(stdoutLimits: ChatStdoutLimits = .standard, log: CLIInvocationLog = .shared) {
    self.stdoutLimits = stdoutLimits
    self.log = log
  }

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

    let state = ChatRunnerState(limits: stdoutLimits)
    // `.unbounded` here is bounded in bytes by `ChatStdoutBacklog` instead:
    // a count-based policy would either drop records silently or cap by
    // record count, and a record can be anything from a 50-byte delta to a
    // 50 MiB `SESSION`.
    var madeContinuation: AsyncStream<ChatWeightedRecord>.Continuation!
    let weighted = AsyncStream<ChatWeightedRecord>(bufferingPolicy: .unbounded) {
      madeContinuation = $0
    }
    state.attach(madeContinuation)
    let consumed = ChatConsumedRecordIterator(weighted, backlog: state.backlog)
    let stream = AsyncStream<ChatRecord>(unfolding: { await consumed.next() })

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
    // The natural per-handler drop above only runs when THIS process's own
    // write end closes; a descendant holding a duplicated fd keeps the read
    // end from ever seeing that empty read. `forceFinish()` (bounded by
    // `postExitDrainTimeout`) calls this regardless, so both handlers and
    // the read ends are torn down even when a grandchild is still alive.
    state.setForceDropHandler { [stdoutPipe, stderrPipe] in
      stdoutPipe.fileHandleForReading.readabilityHandler = nil
      stderrPipe.fileHandleForReading.readabilityHandler = nil
      try? stdoutPipe.fileHandleForReading.close()
      try? stderrPipe.fileHandleForReading.close()
    }
    let logToken = log.begin(arguments: launch.arguments)
    let log = self.log
    process.terminationHandler = { finished in
      let status = Self.exitStatus(of: finished)
      state.processTerminated(status: status)
      log.finish(
        logToken, outcome: status == 0 ? .ok : .failed, exitStatus: status,
        standardOutputBytes: state.retainedStdoutBytes(), standardError: state.stderrTail())
    }

    // `stdin_line_bytes` is not known until HELLO; the writer is created with
    // the documented protocol value only once HELLO confirms it, so start with
    // no local pre-validation rather than an invented limit.
    let writer = ChatCommandWriter(handle: stdinPipe.fileHandleForWriting, stdinLineBytes: nil)
    let shutdownGate = ChatShutdownGate(process: process, writer: writer, state: state)
    state.setTransportFailureHandler {
      Task { _ = await shutdownGate.shutdown(.forced) }
    }

    do {
      try process.run()
    } catch {
      log.finish(
        logToken, outcome: .failed, exitStatus: nil, standardError: error.localizedDescription)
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
  /// `SIGKILL` at all. Sourced from `ChatShutdownEnvelope` (single source of
  /// truth) rather than a private literal here.
  private static let sendTimeout = ChatShutdownEnvelope.sendTimeout

  private func run(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
    var remoteUnknown = false

    if case .graceful(let cancelTarget) = policy {
      if let cancelTarget {
        // Client obligation: cancel, wait for that turn's TURN_END, then exit.
        try? await writer.send(.cancel(opID: opIDs.next(), targetOpID: cancelTarget), timeout: Self.sendTimeout)
        let end = await waitForTurnEnd(cancelTarget, seconds: ChatShutdownEnvelope.turnEndWait)
        remoteUnknown = end.map(\.marksSessionUncertain) ?? true
      }
      try? await writer.send(.exit(opID: opIDs.next()), timeout: Self.sendTimeout)
      writer.close()
      if await waitForExit(seconds: ChatShutdownEnvelope.gracefulExitWait) {
        return remoteUnknown ? .remoteExecutionUnknown : .graceful
      }
    } else {
      writer.close()
    }

    await settleBeforeSignal(seconds: ChatShutdownEnvelope.settleBeforeSignal)
    if process.isRunning { process.terminate() }
    if await waitForExit(seconds: ChatShutdownEnvelope.terminateWait) {
      return remoteUnknown ? .remoteExecutionUnknown : .forced
    }

    if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    _ = await waitForExit(seconds: ChatShutdownEnvelope.killWait)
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
        await ResumeOnceBox.cancellable(whenCancelled: false) { resume in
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
        await ResumeOnceBox.cancellable(whenCancelled: false) { resume in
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
        await ResumeOnceBox.cancellable(whenCancelled: ChatTurnEnd?.none) { resume in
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
}

/// Resumes a `CheckedContinuation` at most once, whichever of two racing
/// callers (the real event, or a cancellation handler) gets there first.
///
/// `internal`, not `private`: `TerminationCoordinator` wants the exact same "resume
/// once from two racers" primitive for its own deadline race and used to keep a
/// verbatim duplicate rather than reusing this one.
///
/// A result may arrive before the continuation is armed: when the awaiting
/// task is already cancelled, `withTaskCancellationHandler` runs `onCancel`
/// synchronously *before* `operation` gets to `arm`. The box therefore
/// remembers the first result under its lock and `arm` resumes with it at
/// once; dropping it (the earlier behaviour) left the later-armed
/// continuation suspended forever and could hang shutdown.
final class ResumeOnceBox<T: Sendable>: @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: CheckedContinuation<T, Never>?
  private var early: T?
  private var resolved = false

  func arm(_ continuation: CheckedContinuation<T, Never>) {
    lock.withLock {
      if let early {
        self.early = nil
        continuation.resume(returning: early)
      } else {
        self.continuation = continuation
      }
    }
  }

  func resume(_ value: T) {
    lock.withLock {
      guard !resolved else { return }
      resolved = true
      if let continuation {
        self.continuation = nil
        continuation.resume(returning: value)
      } else {
        early = value
      }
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
  /// resolved and silently does nothing. Cancellation that lands before
  /// `arm` is kept by the box, not lost (see the type's doc comment).
  static func cancellable(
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
