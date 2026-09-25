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
  private var _shutdownDelay: TimeInterval = 0
  private var _holdNextSend = false
  private var _heldSend: CheckedContinuation<Void, Error>?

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
  /// Delays the `shutdown` closure's return — simulates a `ChatShutdownGate`
  /// escalation that takes longer than a caller's own bounding deadline
  /// (`TerminationCoordinatorTests`).
  var shutdownDelay: TimeInterval {
    get { lock.withLock { _shutdownDelay } }
    set { lock.withLock { _shutdownDelay = newValue } }
  }

  /// Makes the next `send` suspend until `failHeldSend(_:)` releases it —
  /// the stand-in for a stdin write still queued behind the writer when the
  /// model moves on to another conversation.
  func holdNextSend() { lock.withLock { _holdNextSend = true } }
  var hasHeldSend: Bool { lock.withLock { _heldSend != nil } }
  func failHeldSend(_ error: Error) {
    let held = lock.withLock { () -> CheckedContinuation<Void, Error>? in
      defer { _heldSend = nil }
      return _heldSend
    }
    held?.resume(throwing: error)
  }
  func waitUntilSendIsHeld(maxAttempts: Int = 10_000) async {
    var attempts = 0
    while !hasHeldSend, attempts < maxAttempts {
      await Task.yield()
      attempts += 1
    }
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
        let delay = self.shutdownDelay
        if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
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
      let hold = owner.lock.withLock { () -> Bool in
        defer { owner._holdNextSend = false }
        return owner._holdNextSend
      }
      if hold {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
          owner.lock.withLock { owner._heldSend = continuation }
        }
      }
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
/// `@unchecked Sendable`: round 1 (Finding 16) replaced the previous
/// "configured before the model ever calls in" argument — which stopped
/// being true once a test needed to mutate `sessions` *while* a call is
/// in flight (see `blockNextListChatSessions()`) — with the same
/// `lock.withLock` discipline `ModelTestCLI` already uses for the same job.
final class ChatTestCLI: AgnesCLIProviding, @unchecked Sendable {
  private let lock = NSLock()
  private var _sessions: [ConversationRow] = []
  private var _agents: [AgentRow] = []
  private var _sessionsError: Error?
  private var _agentsError: Error?
  private var _listChatSessionsCallCount = 0
  private var _blockNextListChatSessions = false
  private var _sessionsContinuation: CheckedContinuation<Void, Never>?

  var sessions: [ConversationRow] {
    get { lock.withLock { _sessions } }
    set { lock.withLock { _sessions = newValue } }
  }
  var agents: [AgentRow] {
    get { lock.withLock { _agents } }
    set { lock.withLock { _agents = newValue } }
  }
  var sessionsError: Error? {
    get { lock.withLock { _sessionsError } }
    set { lock.withLock { _sessionsError = newValue } }
  }
  var agentsError: Error? {
    get { lock.withLock { _agentsError } }
    set { lock.withLock { _agentsError = newValue } }
  }
  var listChatSessionsCallCount: Int { lock.withLock { _listChatSessionsCallCount } }

  private var _hangListingsUntilCancelled = false
  private var _listingsInFlight = 0
  private var _listingsCancelled = 0

  /// Makes every `listChatSessions`/`listAgents` call hang until its task is
  /// cancelled — the stand-in for an `agnes chat sessions` / `agnes agent
  /// list` child that never finishes on its own.
  var hangListingsUntilCancelled: Bool {
    get { lock.withLock { _hangListingsUntilCancelled } }
    set { lock.withLock { _hangListingsUntilCancelled = newValue } }
  }
  var listingsInFlight: Int { lock.withLock { _listingsInFlight } }
  var listingsCancelled: Int { lock.withLock { _listingsCancelled } }

  private func hangIfArmed() async throws {
    guard hangListingsUntilCancelled else { return }
    lock.withLock { _listingsInFlight += 1 }
    defer { lock.withLock { _listingsInFlight -= 1 } }
    do {
      try await Task.sleep(nanoseconds: 60_000_000_000)
    } catch {
      lock.withLock { _listingsCancelled += 1 }
      throw error
    }
  }

  /// Arms the *next* `listChatSessions` call to suspend, after it has
  /// already snapshotted `sessions`/`sessionsError`, until
  /// `resumeListChatSessions()` releases it — lets a test cross an in-flight
  /// listing with a real transition before the listing's result lands.
  func blockNextListChatSessions() {
    lock.withLock { _blockNextListChatSessions = true }
  }

  /// Waits until a blocked `listChatSessions` call has actually suspended, or
  /// gives up after a bounded number of scheduling turns.
  func waitUntilListChatSessionsIsBlocked(maxAttempts: Int = 10_000) async {
    var attempts = 0
    while lock.withLock({ _sessionsContinuation == nil }), attempts < maxAttempts {
      await Task.yield()
      attempts += 1
    }
  }

  func resumeListChatSessions() {
    let continuation = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { _sessionsContinuation = nil }
      return _sessionsContinuation
    }
    continuation?.resume()
  }

  func listChatSessions(executable: URL, limit: Int?) async throws -> [ConversationRow] {
    let (shouldBlock, snapshot, error) = lock.withLock {
      () -> (Bool, [ConversationRow], Error?) in
      _listChatSessionsCallCount += 1
      let block = _blockNextListChatSessions
      _blockNextListChatSessions = false
      return (block, _sessions, _sessionsError)
    }
    if shouldBlock {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        lock.withLock { _sessionsContinuation = continuation }
      }
    }
    try await hangIfArmed()
    if let error { throw error }
    return snapshot
  }

  func listAgents(executable: URL) async throws -> [AgentRow] {
    try await hangIfArmed()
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
