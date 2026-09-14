import Foundation

@testable import AgnesDesktop

/// An in-memory `ChatSessionRunning` for controller and model tests.
///
/// `emitLine` decodes through the real `ChatRecordDecoder`, so a fake
/// transcript is held to exactly the shapes `docs/cli-chat-jsonl.md` documents
/// — a fake that can express an impossible record proves nothing.
final class FakeChatSessionRunner: ChatSessionRunning, @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: AsyncStream<ChatRecord>.Continuation?
  private var commands: [ChatCommand] = []
  private var shutdowns: [ShutdownPolicy] = []
  private var stdinLimits: [Int?] = []
  private var starts = 0
  private let startError: ChatStartupError?

  var stderrText = ""
  var shutdownOutcome: ShutdownOutcome = .graceful
  var sendError: ChatCommandError?

  init(startError: ChatStartupError? = nil) {
    self.startError = startError
  }

  var startCount: Int { lock.withLock { starts } }
  func sentCommands() -> [ChatCommand] { lock.withLock { commands } }
  func shutdownCalls() -> [ShutdownPolicy] { lock.withLock { shutdowns } }
  /// Every value the controller has armed on the writer, in order — `nil`
  /// entries are the writer's unarmed starting state, if ever re-cleared.
  func stdinLimitCalls() -> [Int?] { lock.withLock { stdinLimits } }

  func start(launch: ChatLaunch) async throws -> ChatConnection {
    lock.withLock { starts += 1 }
    if let startError { throw startError }

    var made: AsyncStream<ChatRecord>.Continuation!
    let stream = AsyncStream<ChatRecord>(bufferingPolicy: .unbounded) { made = $0 }
    lock.withLock { continuation = made }

    return ChatConnection(
      records: stream,
      commands: Writer(owner: self),
      shutdown: { [weak self] policy in
        guard let self else { return .graceful }
        self.lock.withLock { self.shutdowns.append(policy) }
        self.finish()
        return self.shutdownOutcome
      },
      stderrTail: { [weak self] in self?.stderrText ?? "" },
      retainedStdoutBytes: { 0 }
    )
  }

  func emit(_ record: ChatRecord) {
    lock.withLock { continuation }?.yield(record)
  }

  /// Waits until `start(launch:)` has run far enough to have created the
  /// stream's continuation. A single `await Task.yield()` is not a reliable
  /// substitute: `ChatSessionController.start()` awaits this runner across a
  /// protocol existential before it does anything else, and how many
  /// scheduling turns that takes is not guaranteed — `emit`/`emitLine` called
  /// before the continuation exists have nothing to buffer into and are
  /// silently dropped, not queued. Callers that expect `start(launch:)` to
  /// throw (`startError` set) have no continuation to wait for.
  func waitUntilStarted() async {
    while lock.withLock({ continuation == nil && startError == nil }) {
      await Task.yield()
    }
  }

  /// Emits one raw protocol line, decoded by the production decoder.
  func emitLine(_ jsonl: String) {
    emit(ChatRecordDecoder.decode(line: Data(jsonl.utf8)))
  }

  func finish() {
    let continuation = lock.withLock { () -> AsyncStream<ChatRecord>.Continuation? in
      defer { self.continuation = nil }
      return self.continuation
    }
    continuation?.finish()
  }

  private struct Writer: ChatCommandWriting {
    let owner: FakeChatSessionRunner

    func send(_ command: ChatCommand) async throws {
      if let error = owner.sendError { throw error }
      owner.lock.withLock { owner.commands.append(command) }
    }

    func setStdinLineLimit(_ bytes: Int?) {
      owner.lock.withLock { owner.stdinLimits.append(bytes) }
    }
  }
}
