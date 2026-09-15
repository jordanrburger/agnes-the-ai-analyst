import Foundation

@testable import AgnesDesktop

/// An in-memory `ChatSessionRunning` for controller and model tests.
///
/// `emitLine` decodes through the real `ChatRecordDecoder`, so a fake
/// transcript is held to exactly the shapes `docs/cli-chat-jsonl.md` documents
/// — a fake that can express an impossible record proves nothing.
///
/// `@unchecked Sendable`: every piece of shared mutable state (`continuation`,
/// `commands`, `shutdowns`, `stdinLimits`, `starts`, and the four
/// test-configuration properties below) is stored privately and reached only
/// through `lock`; nothing bypasses it, including from the `Writer` and the
/// closures handed to `ChatConnection`.
final class FakeChatSessionRunner: ChatSessionRunning, @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: AsyncStream<ChatRecord>.Continuation?
  private var commands: [ChatCommand] = []
  private var shutdowns: [ShutdownPolicy] = []
  private var stdinLimits: [Int?] = []
  private var starts = 0
  private let startError: ChatStartupError?
  private var _stderrText = ""
  private var _retainedBytes = 0
  private var _shutdownOutcome: ShutdownOutcome = .graceful
  private var _sendError: ChatCommandError?

  var stderrText: String {
    get { lock.withLock { _stderrText } }
    set { lock.withLock { _stderrText = newValue } }
  }
  var retainedBytes: Int {
    get { lock.withLock { _retainedBytes } }
    set { lock.withLock { _retainedBytes = newValue } }
  }
  var shutdownOutcome: ShutdownOutcome {
    get { lock.withLock { _shutdownOutcome } }
    set { lock.withLock { _shutdownOutcome = newValue } }
  }
  var sendError: ChatCommandError? {
    get { lock.withLock { _sendError } }
    set { lock.withLock { _sendError = newValue } }
  }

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
      retainedStdoutBytes: { [weak self] in self?.retainedBytes ?? 0 }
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

  /// Waits until at least one `shutdown` call has been recorded, or gives up
  /// after a bounded number of scheduling turns. A controller's post-failure
  /// reap is fire-and-forget relative to `start()` returning, so a test that
  /// needs to observe it polls rather than assumes synchronous completion;
  /// the bound keeps a genuine regression a fast test failure, not a hang.
  func waitUntilShutdownCalled(maxAttempts: Int = 10_000) async {
    var attempts = 0
    while lock.withLock({ shutdowns.isEmpty }), attempts < maxAttempts {
      await Task.yield()
      attempts += 1
    }
  }

  /// Waits until `start(launch:)` has been called at least `count` times, or
  /// gives up after a bounded number of scheduling turns.
  ///
  /// `waitUntilStarted()` alone is not enough for a detach-then-relaunch on
  /// the SAME fake runner (one runner instance is reused across a whole
  /// conversation switch in `ChatModelTests`, since `runnerFactory` always
  /// returns the same box): it only checks whether *some* continuation
  /// exists, which is already true from a still-live previous connection at
  /// the moment a caller triggers the next one. Waiting for the start count
  /// to advance instead distinguishes the next connection's continuation
  /// from the one just torn down.
  func waitUntilStartCount(atLeast count: Int, maxAttempts: Int = 10_000) async {
    var attempts = 0
    while lock.withLock({ starts < count }), attempts < maxAttempts {
      await Task.yield()
      attempts += 1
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

/// A CLI double that answers nothing beyond the two chat discovery methods
/// Task 6 needs. Every other call is unreachable from these tests.
///
/// `@unchecked Sendable`: `sessions`/`agents`/`*Error` are configured by the
/// test on `@MainActor` before the model (also `@MainActor`) ever calls into
/// this double, and read back on that same actor — there is no concurrent
/// writer, so the unsynchronized storage is safe in practice even though the
/// compiler cannot see that through the protocol existential.
final class ChatTestCLI: AgnesCLIProviding, @unchecked Sendable {
  var sessions: [ConversationRow] = []
  var agents: [AgentRow] = []
  var sessionsError: Error?
  var agentsError: Error?

  func listChatSessions(executable: URL, limit: Int?) async throws -> [ConversationRow] {
    if let sessionsError { throw sessionsError }
    return sessions
  }

  func listAgents(executable: URL) async throws -> [AgentRow] {
    if let agentsError { throw agentsError }
    return agents
  }

  func version(executable: URL) async throws -> String { "agnes test" }
  func searchMarketplace(
    executable: URL, query: String?, type: MarketplaceItemType?, source: MarketplaceSource?,
    sort: MarketplaceSort, limit: Int
  ) async throws -> MarketplaceSearchResult { MarketplaceSearchResult(items: [], total: 0) }
  func myStack(executable: URL) async throws -> MarketplaceStackResult {
    MarketplaceStackResult(items: [])
  }
  func marketplaceDetail(executable: URL, itemID: String) async throws -> MarketplaceDetail {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func addMarketplaceItem(executable: URL, itemID: String) async throws -> String { "" }
  func removeMarketplaceItem(executable: URL, itemID: String) async throws -> String { "" }
  func agentUsage(executable: URL, agentSlug: String) async throws -> AgentUsage {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func runAgent(executable: URL, requestID: UUID, agentSlug: String, prompt: String) async throws
    -> AgentRunResult
  {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func cancel(requestID: UUID) {}
  func cancelAll() {}
}
