import Foundation

@testable import AgnesCore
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

  private var _holdNextStart = false
  private var _startHold: CheckedContinuation<Void, Never>?

  /// Makes the next `start(launch:)` suspend — the child is being spawned
  /// but no connection has been handed back yet — until `releaseStart()`.
  func holdNextStart() { lock.withLock { _holdNextStart = true } }

  func waitUntilStartIsHeld(maxAttempts: Int = 10_000) async {
    var attempts = 0
    while lock.withLock({ _startHold == nil }), attempts < maxAttempts {
      await Task.yield()
      attempts += 1
    }
  }

  func releaseStart() {
    let hold = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { _startHold = nil }
      return _startHold
    }
    hold?.resume()
  }

  func start(launch: ChatLaunch) async throws -> ChatConnection {
    let hold = lock.withLock { () -> Bool in
      starts += 1
      defer { _holdNextStart = false }
      return _holdNextStart
    }
    if hold {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        lock.withLock { _startHold = continuation }
      }
    }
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

/// A CLI double that answers the chat discovery methods `ChatModelDirectory`
/// and `ChatsBrowseModel` (both Task 6) need. Every other call is
/// unreachable from these tests.
///
/// `@unchecked Sendable`: this replaced the previous
/// "configured before the model ever calls in" argument — which stopped
/// being true once a test needed to mutate `sessions` *while* a call is
/// in flight (see `blockNextListChatSessions()`) — with the same
/// `lock.withLock` discipline `ModelTestCLI` already uses for the same job.
final class ChatTestCLI: AgnesCLIProviding, @unchecked Sendable {
  private let lock = NSLock()
  private var _sessions: [ConversationRow] = []
  /// A per-scope override, consulted before falling back to `_sessions`
  /// — lets a test give `.active` and `.all` two distinguishable
  /// answers (an archived/deleted row absent from one, present in the
  /// other), which the un-scope-aware `_sessions` alone cannot express.
  private var _sessionsByScope: [ChatSessionScope: [ConversationRow]] = [:]
  private var _agents: [AgentRow] = []
  private var _sessionsError: Error?
  private var _agentsError: Error?
  private var _listChatSessionsCallCount = 0
  /// How `RefreshCoordinatorTests` proves a `.mutation` sweep never
  /// re-lists agents (the negative half of the mutation-only narrowing).
  private var _listAgentsCallCount = 0
  private var _blockNextListChatSessions = false
  private var _sessionsContinuation: CheckedContinuation<Void, Never>?
  /// Every `(scope, limit, cursor)` a `listChatSessions` call was made with,
  /// in order — how `ChatsBrowseModelTests` proves the archived filter and
  /// the page size actually reach the CLI.
  private var _listChatSessionsCalls: [(scope: ChatSessionScope, limit: Int?, cursor: String?)] = []
  /// What `listChatSessionsPage` reports as `next_cursor` on its NEXT answer
  /// — `nil` (the default) means "last page". Consumed once per call via the
  /// queue (FIFO), same convention as `_libraryListResultsQueue`, so a test
  /// can script "page 1 has more, page 2 does not".
  private var _nextCursorQueue: [String?] = []
  /// `ChatsBrowseModel`'s row-mutation verbs (pin/rename/archive) all return
  /// the server's updated row through the same `--json` shape; one settable
  /// result covers every one of them, consumed once per call unless a
  /// queued entry is provided (mirrors `_libraryListResultsQueue`'s FIFO
  /// pattern for a test that needs two distinguishable answers).
  private var _conversationRowResult: Result<ConversationRow, Error>?
  private var _conversationRowResultsQueue: [Result<ConversationRow, Error>] = []
  private var _deleteConversationError: Error?
  private var _pinCalls: [(id: String, pinned: Bool)] = []
  private var _renameCalls: [(id: String, title: String)] = []
  private var _archiveCalls: [(id: String, archived: Bool)] = []
  private var _deleteCalls: [(id: String, permanent: Bool)] = []
  private var _whoamiResult: Result<AccountIdentity, Error> = .failure(
    AgnesCLIError.invalidJSON("not used"))
  /// What `status(executable:)` answers. `nil` falls back to the
  /// shared "not used" default.
  private var _statusResult: Result<CLIStatusReport, Error>?
  private var _statusCallCount = 0
  private var _whoamiCallCount = 0
  // Satisfies `CLIRequirements` by default so a test that does not care
  // about the version gate does not have to restate it; the too-old and
  // command-unavailable paths override this explicitly.
  private var _versionResult = "agnes, version \(CLIRequirements.step1Release.displayText)"
  private var _authLoginCallCount = 0
  private var _authLoginTargets: [SignInTarget?] = []
  private var _authLoginError: Error?
  private var _authStatusResult: Result<AuthStatus, Error>?
  private var _authLogoutCallCount = 0
  private var _authLogoutError: Error?
  private var _searchResult: Result<SearchResponse, Error> = .success(SearchResponse())
  private var _libraryListResult: Result<LibraryModel, Error>?
  private var _libraryDetailResult: Result<LibraryDetail, Error>?
  private var _libraryMutateResult: Result<LibraryRow, Error>?
  private var _libraryQueries: [LibraryQuery] = []
  /// FIFO results consumed one per `libraryList` call before falling back to
  /// `libraryListResult` — lets a coalescing test give two overlapping
  /// refreshes two distinguishable answers.
  private var _libraryListResultsQueue: [Result<LibraryModel, Error>] = []
  private var _blockNextLibraryList = false
  private var _libraryListContinuation: CheckedContinuation<Void, Never>?
  private var _libraryAddRemoveCalls: [(kind: String, id: String)] = []
  /// Task 5 (Agents): what `agentCards(executable:)` answers. `nil` falls
  /// back to the shared "not used" default (empty array).
  private var _agentCardsResult: Result<[AgentCard], Error>?
  private var _agentCardsCallCount = 0
  /// Lets a test suspend an in-flight `agentCards` call — after it has
  /// already claimed its result — until `resumeAgentCards()` releases it,
  /// so a workspace-switch `invalidate()` can be interleaved before the old
  /// call's answer lands.
  private var _blockNextAgentCards = false
  private var _agentCardsContinuation: CheckedContinuation<Void, Never>?
  /// Task 7: what `chatSuggestions(executable:)` answers. `nil` falls back
  /// to the shared "empty" default.
  private var _suggestionsResult: Result<[ChatSuggestion], Error>?
  /// Task 7: what `conversationFiles(executable:conversationID:)` answers.
  /// `nil` falls back to the shared "empty" default.
  private var _filesResult: Result<[ConversationFile], Error>?
  /// What `conversationFilesPage`'s `truncated` answers.
  private var _filesTruncated = false
  /// What `downloadConversationFile` throws, if anything.
  private var _downloadConversationFileError: Error?
  /// Every `download(file:to:executable:)` call, in order.
  private var _downloadCalls: [(conversationID: String, fileID: String, destination: URL)] = []
  /// Task 7: what `chatTranscriptMarkdown(executable:conversationID:)`
  /// answers. `nil` falls back to the shared "not used" default.
  private var _transcriptMarkdownResult: Result<String, Error>?
  /// Every conversation id a `chatTranscriptMarkdown` call was made with, in
  /// order — proves Copy transcript fetches the open conversation's own
  /// thread, not an arbitrary one.
  private var _transcriptRequests: [String] = []
  /// Task 8: fired synchronously at the start of every `libraryList` call,
  /// before the queued/default result is read — lets `RefreshCoordinatorTests`
  /// observe the model's state (e.g. `library.model == nil`) at the exact
  /// moment the CLI is asked, proving an invalidation happened BEFORE the
  /// refresh that follows it rather than merely before the test's assertion.
  private var _onLibraryList: (@MainActor () -> Void)?

  var suggestionsResult: Result<[ChatSuggestion], Error>? {
    get { lock.withLock { _suggestionsResult } }
    set { lock.withLock { _suggestionsResult = newValue } }
  }
  var filesResult: Result<[ConversationFile], Error>? {
    get { lock.withLock { _filesResult } }
    set { lock.withLock { _filesResult = newValue } }
  }
  var filesTruncated: Bool {
    get { lock.withLock { _filesTruncated } }
    set { lock.withLock { _filesTruncated = newValue } }
  }
  var downloadConversationFileError: Error? {
    get { lock.withLock { _downloadConversationFileError } }
    set { lock.withLock { _downloadConversationFileError = newValue } }
  }
  var downloadCalls: [(conversationID: String, fileID: String, destination: URL)] {
    lock.withLock { _downloadCalls }
  }
  var transcriptMarkdownResult: Result<String, Error>? {
    get { lock.withLock { _transcriptMarkdownResult } }
    set { lock.withLock { _transcriptMarkdownResult = newValue } }
  }
  var transcriptRequests: [String] { lock.withLock { _transcriptRequests } }

  var sessions: [ConversationRow] {
    get { lock.withLock { _sessions } }
    set { lock.withLock { _sessions = newValue } }
  }
  func setSessions(_ rows: [ConversationRow], forScope scope: ChatSessionScope) {
    lock.withLock { _sessionsByScope[scope] = rows }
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
  var listAgentsCallCount: Int { lock.withLock { _listAgentsCallCount } }
  var listChatSessionsCalls: [(scope: ChatSessionScope, limit: Int?, cursor: String?)] {
    lock.withLock { _listChatSessionsCalls }
  }
  /// Queues one `next_cursor` answer for the next `listChatSessionsPage`
  /// call; unset calls answer `nil` (last page).
  func queueNextCursor(_ cursor: String?) {
    lock.withLock { _nextCursorQueue.append(cursor) }
  }
  var conversationRowResult: Result<ConversationRow, Error>? {
    get { lock.withLock { _conversationRowResult } }
    set { lock.withLock { _conversationRowResult = newValue } }
  }
  var conversationRowResultsQueue: [Result<ConversationRow, Error>] {
    get { lock.withLock { _conversationRowResultsQueue } }
    set { lock.withLock { _conversationRowResultsQueue = newValue } }
  }
  var deleteConversationError: Error? {
    get { lock.withLock { _deleteConversationError } }
    set { lock.withLock { _deleteConversationError = newValue } }
  }
  var pinCalls: [(id: String, pinned: Bool)] { lock.withLock { _pinCalls } }
  var renameCalls: [(id: String, title: String)] { lock.withLock { _renameCalls } }
  var archiveCalls: [(id: String, archived: Bool)] { lock.withLock { _archiveCalls } }
  var deleteCalls: [(id: String, permanent: Bool)] { lock.withLock { _deleteCalls } }
  var whoamiResult: Result<AccountIdentity, Error> {
    get { lock.withLock { _whoamiResult } }
    set { lock.withLock { _whoamiResult = newValue } }
  }
  var statusCallCount: Int { lock.withLock { _statusCallCount } }
  var whoamiCallCount: Int { lock.withLock { _whoamiCallCount } }
  var statusResult: Result<CLIStatusReport, Error>? {
    get { lock.withLock { _statusResult } }
    set { lock.withLock { _statusResult = newValue } }
  }
  var versionResult: String {
    get { lock.withLock { _versionResult } }
    set { lock.withLock { _versionResult = newValue } }
  }
  var authLoginCallCount: Int { lock.withLock { _authLoginCallCount } }
  var authLoginTargets: [SignInTarget?] { lock.withLock { _authLoginTargets } }
  var authLoginError: Error? {
    get { lock.withLock { _authLoginError } }
    set { lock.withLock { _authLoginError = newValue } }
  }
  var authStatusResult: Result<AuthStatus, Error>? {
    get { lock.withLock { _authStatusResult } }
    set { lock.withLock { _authStatusResult = newValue } }
  }
  var authLogoutCallCount: Int { lock.withLock { _authLogoutCallCount } }
  var authLogoutError: Error? {
    get { lock.withLock { _authLogoutError } }
    set { lock.withLock { _authLogoutError = newValue } }
  }
  var searchResult: Result<SearchResponse, Error> {
    get { lock.withLock { _searchResult } }
    set { lock.withLock { _searchResult = newValue } }
  }
  var libraryListResult: Result<LibraryModel, Error>? {
    get { lock.withLock { _libraryListResult } }
    set { lock.withLock { _libraryListResult = newValue } }
  }
  var libraryDetailResult: Result<LibraryDetail, Error>? {
    get { lock.withLock { _libraryDetailResult } }
    set { lock.withLock { _libraryDetailResult = newValue } }
  }
  var libraryMutateResult: Result<LibraryRow, Error>? {
    get { lock.withLock { _libraryMutateResult } }
    set { lock.withLock { _libraryMutateResult = newValue } }
  }
  /// Every `LibraryQuery` a `libraryList` call was made with, in order —
  /// how `LibraryBrowseModelTests` proves the toolbar's controls reach the
  /// server rather than filtering an already-fetched page.
  var libraryQueries: [LibraryQuery] { lock.withLock { _libraryQueries } }
  var libraryListResultsQueue: [Result<LibraryModel, Error>] {
    get { lock.withLock { _libraryListResultsQueue } }
    set { lock.withLock { _libraryListResultsQueue = newValue } }
  }
  var onLibraryList: (@MainActor () -> Void)? {
    get { lock.withLock { _onLibraryList } }
    set { lock.withLock { _onLibraryList = newValue } }
  }
  /// Every `(kind, id)` a `libraryAdd`/`libraryRemove` call targeted, in
  /// order — proves a mutation reaches the clicked row, not an arbitrary one.
  var libraryAddRemoveCalls: [(kind: String, id: String)] {
    lock.withLock { _libraryAddRemoveCalls }
  }
  var agentCardsResult: Result<[AgentCard], Error>? {
    get { lock.withLock { _agentCardsResult } }
    set { lock.withLock { _agentCardsResult = newValue } }
  }
  var agentCardsCallCount: Int { lock.withLock { _agentCardsCallCount } }

  func blockNextAgentCards() {
    lock.withLock { _blockNextAgentCards = true }
  }

  func waitUntilAgentCardsIsBlocked(maxAttempts: Int = 10_000) async {
    var attempts = 0
    while lock.withLock({ _agentCardsContinuation == nil }), attempts < maxAttempts {
      await Task.yield()
      attempts += 1
    }
  }

  func resumeAgentCards() {
    let continuation = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { _agentCardsContinuation = nil }
      return _agentCardsContinuation
    }
    continuation?.resume()
  }

  /// Arms the *next* `libraryList` call to suspend, after it has already
  /// recorded its query and consumed its queued/default result marker, until
  /// `resumeLibraryList()` releases it (the overlapping-refresh coverage).
  func blockNextLibraryList() {
    lock.withLock { _blockNextLibraryList = true }
  }

  func waitUntilLibraryListIsBlocked(maxAttempts: Int = 10_000) async {
    var attempts = 0
    while lock.withLock({ _libraryListContinuation == nil }), attempts < maxAttempts {
      await Task.yield()
      attempts += 1
    }
  }

  func resumeLibraryList() {
    let continuation = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      defer { _libraryListContinuation = nil }
      return _libraryListContinuation
    }
    continuation?.resume()
  }

  // MARK: - Generic call gates (workspace-isolation review fixes)

  private var _armedGates: [String: Int] = [:]
  private var _gateWaiters: [String: [CheckedContinuation<Void, Never>]] = [:]
  private var _detailByID: [String: Result<LibraryDetail, Error>] = [:]
  private var _filesByConversation: [String: [ConversationFile]] = [:]

  /// Arms the next `count` calls of `method` (e.g. "search", "libraryShow")
  /// to suspend until `resume(_:)` releases them one at a time, FIFO. A call
  /// reads its scripted answer only AFTER it is released, so a test can
  /// change the answer while the call is suspended.
  func blockNext(_ method: String, count: Int = 1) {
    lock.withLock { _armedGates[method, default: 0] += count }
  }

  func waitUntilBlocked(_ method: String, count: Int = 1, maxAttempts: Int = 10_000) async {
    var attempts = 0
    while lock.withLock({ (_gateWaiters[method]?.count ?? 0) < count }), attempts < maxAttempts {
      await Task.yield()
      attempts += 1
    }
  }

  /// Releases the OLDEST suspended call of `method`; `last: true` releases
  /// the newest instead, for an out-of-order completion.
  func resume(_ method: String, last: Bool = false) {
    let continuation = lock.withLock { () -> CheckedContinuation<Void, Never>? in
      guard var waiters = _gateWaiters[method], !waiters.isEmpty else { return nil }
      let next = last ? waiters.removeLast() : waiters.removeFirst()
      _gateWaiters[method] = waiters
      return next
    }
    continuation?.resume()
  }

  private func gate(_ method: String) async {
    let armed = lock.withLock { () -> Bool in
      guard let count = _armedGates[method], count > 0 else { return false }
      _armedGates[method] = count - 1
      return true
    }
    guard armed else { return }
    await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
      lock.withLock { _gateWaiters[method, default: []].append(continuation) }
    }
  }

  /// A per-id `libraryShow` answer, consulted before `libraryDetailResult`.
  func setLibraryDetail(_ result: Result<LibraryDetail, Error>, forID id: String) {
    lock.withLock { _detailByID[id] = result }
  }

  /// A per-conversation file listing, consulted before `filesResult`.
  func setFiles(_ files: [ConversationFile], forConversation id: String) {
    lock.withLock { _filesByConversation[id] = files }
  }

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

  func listChatSessions(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> [ConversationRow] {
    let (shouldBlock, snapshot, error) = lock.withLock {
      () -> (Bool, [ConversationRow], Error?) in
      _listChatSessionsCallCount += 1
      _listChatSessionsCalls.append((scope: scope, limit: limit, cursor: cursor))
      let block = _blockNextListChatSessions
      _blockNextListChatSessions = false
      return (block, _sessionsByScope[scope] ?? _sessions, _sessionsError)
    }
    if shouldBlock {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        lock.withLock { _sessionsContinuation = continuation }
      }
    }
    await gate("listChatSessions")
    try await hangIfArmed()
    if let error { throw error }
    return snapshot
  }

  private var _sessionPages: [ChatSessionScope: [String: Result<ConversationPage, Error>]] = [:]

  /// Scripts a paged listing for `scope`: each cursor (`""` for the first
  /// page) maps to that page's answer. Consulted by `listChatSessionsPage`
  /// before the unpaged `sessions` fallbacks.
  func setSessionPages(_ pages: [String: Result<ConversationPage, Error>], forScope scope: ChatSessionScope) {
    lock.withLock { _sessionPages[scope] = pages }
  }

  func listChatSessionsPage(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> ConversationPage {
    let scripted = lock.withLock { () -> Result<ConversationPage, Error>? in
      guard let pages = _sessionPages[scope] else { return nil }
      _listChatSessionsCalls.append((scope: scope, limit: limit, cursor: cursor))
      return pages[cursor ?? ""] ?? .failure(AgnesCLIError.invalidJSON("unscripted cursor"))
    }
    if let scripted { return try scripted.get() }
    let rows = try await listChatSessions(
      executable: executable, scope: scope, limit: limit, cursor: cursor)
    let nextCursor = lock.withLock { () -> String? in
      guard !_nextCursorQueue.isEmpty else { return nil }
      return _nextCursorQueue.removeFirst()
    }
    return ConversationPage(rows: rows, nextCursor: nextCursor)
  }

  func pinConversation(executable: URL, conversationID: String, pinned: Bool) async throws
    -> ConversationRow
  {
    await gate("pinConversation")
    let result = lock.withLock { () -> Result<ConversationRow, Error>? in
      _pinCalls.append((id: conversationID, pinned: pinned))
      if !_conversationRowResultsQueue.isEmpty { return _conversationRowResultsQueue.removeFirst() }
      return _conversationRowResult
    }
    guard let result else { throw AgnesCLIError.invalidJSON("not used") }
    return try result.get()
  }

  func renameConversation(executable: URL, conversationID: String, title: String) async throws
    -> ConversationRow
  {
    await gate("renameConversation")
    let result = lock.withLock { () -> Result<ConversationRow, Error>? in
      _renameCalls.append((id: conversationID, title: title))
      if !_conversationRowResultsQueue.isEmpty { return _conversationRowResultsQueue.removeFirst() }
      return _conversationRowResult
    }
    guard let result else { throw AgnesCLIError.invalidJSON("not used") }
    return try result.get()
  }

  func setConversationArchived(executable: URL, conversationID: String, archived: Bool) async throws
    -> ConversationRow
  {
    await gate("setConversationArchived")
    let result = lock.withLock { () -> Result<ConversationRow, Error>? in
      _archiveCalls.append((id: conversationID, archived: archived))
      if !_conversationRowResultsQueue.isEmpty { return _conversationRowResultsQueue.removeFirst() }
      return _conversationRowResult
    }
    guard let result else { throw AgnesCLIError.invalidJSON("not used") }
    return try result.get()
  }

  func deleteConversation(executable: URL, conversationID: String, permanent: Bool) async throws {
    await gate("deleteConversation")
    let error = lock.withLock { () -> Error? in
      _deleteCalls.append((id: conversationID, permanent: permanent))
      return _deleteConversationError
    }
    if let error { throw error }
  }

  func listAgents(executable: URL) async throws -> [AgentRow] {
    lock.withLock { _listAgentsCallCount += 1 }
    await gate("listAgents")
    try await hangIfArmed()
    if let agentsError { throw agentsError }
    return agents
  }

  func version(executable: URL) async throws -> String { versionResult }
  func whoami(executable: URL) async throws -> AccountIdentity {
    lock.withLock { _whoamiCallCount += 1 }
    await gate("whoami")
    return try whoamiResult.get()
  }
  func status(executable: URL) async throws -> CLIStatusReport {
    lock.withLock { _statusCallCount += 1 }
    await gate("status")
    guard let statusResult else { throw AgnesCLIError.invalidJSON("not used") }
    return try statusResult.get()
  }
  func authLogin(executable: URL, target: SignInTarget?) async throws {
    lock.withLock {
      _authLoginCallCount += 1
      _authLoginTargets.append(target)
    }
    if let error = lock.withLock({ _authLoginError }) { throw error }
  }
  func authStatus(executable: URL) async throws -> AuthStatus {
    await gate("authStatus")
    guard let result = lock.withLock({ _authStatusResult }) else {
      throw AgnesCLIError.invalidJSON("not used")
    }
    return try result.get()
  }
  func authLogout(executable: URL) async throws -> AuthLogoutResult {
    lock.withLock { _authLogoutCallCount += 1 }
    if let authLogoutError { throw authLogoutError }
    return try AgnesCLIOutputParser.parseAuthLogout(
      "{\"server_token_revoked\": false}")
  }
  func libraryList(executable: URL, query: LibraryQuery) async throws -> LibraryModel {
    let (shouldBlock, queued, hook) = lock.withLock {
      () -> (Bool, Result<LibraryModel, Error>?, (@MainActor () -> Void)?) in
      _libraryQueries.append(query)
      let block = _blockNextLibraryList
      _blockNextLibraryList = false
      let next = _libraryListResultsQueue.isEmpty ? nil : _libraryListResultsQueue.removeFirst()
      return (block, next, _onLibraryList)
    }
    await hook?()
    if shouldBlock {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        lock.withLock { _libraryListContinuation = continuation }
      }
      if Task.isCancelled {
        throw AgnesCLIError.commandFailed(exitCode: 2, standardError: "KeyboardInterrupt")
      }
    }
    if let queued { return try queued.get() }
    guard let result = libraryListResult else {
      throw AgnesCLIError.invalidJSON("not used")
    }
    return try result.get()
  }
  func libraryShow(executable: URL, kind: String, id: String) async throws -> LibraryDetail {
    await gate("libraryShow")
    if let byID = lock.withLock({ _detailByID[id] }) { return try byID.get() }
    guard let result = libraryDetailResult else {
      throw AgnesCLIError.invalidJSON("not used")
    }
    return try result.get()
  }
  func libraryAdd(executable: URL, kind: String, id: String) async throws -> LibraryRow {
    lock.withLock { _libraryAddRemoveCalls.append((kind: kind, id: id)) }
    await gate("libraryAdd")
    guard let result = libraryMutateResult else {
      throw AgnesCLIError.invalidJSON("not used")
    }
    return try result.get()
  }
  func libraryRemove(executable: URL, kind: String, id: String) async throws -> LibraryRow {
    lock.withLock { _libraryAddRemoveCalls.append((kind: kind, id: id)) }
    guard let result = libraryMutateResult else {
      throw AgnesCLIError.invalidJSON("not used")
    }
    return try result.get()
  }
  func libraryUpload(executable: URL, file: URL) async throws -> LibraryRow {
    await gate("libraryUpload")
    guard let result = libraryMutateResult else {
      throw AgnesCLIError.invalidJSON("not used")
    }
    return try result.get()
  }
  var chatHelp = ""
  func chatHelpText(executable: URL) async throws -> String { chatHelp }
  func agentCards(executable: URL) async throws -> [AgentCard] {
    let (shouldBlock, result) = lock.withLock { () -> (Bool, Result<[AgentCard], Error>?) in
      let block = _blockNextAgentCards
      _blockNextAgentCards = false
      _agentCardsCallCount += 1
      return (block, _agentCardsResult)
    }
    if shouldBlock {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        lock.withLock { _agentCardsContinuation = continuation }
      }
    }
    guard let result else { return [] }
    return try result.get()
  }
  func chatSuggestions(executable: URL) async throws -> [ChatSuggestion] {
    await gate("chatSuggestions")
    guard let result = suggestionsResult else { return [] }
    return try result.get()
  }
  func conversationFiles(executable: URL, conversationID: String) async throws
    -> [ConversationFile]
  {
    guard let result = filesResult else { return [] }
    return try result.get()
  }
  func conversationFilesPage(executable: URL, conversationID: String) async throws
    -> ConversationFilesPage
  {
    await gate("conversationFilesPage")
    if let byID = lock.withLock({ _filesByConversation[conversationID] }) {
      return ConversationFilesPage(files: byID, truncated: false)
    }
    guard let result = filesResult else { return ConversationFilesPage(files: [], truncated: false) }
    return ConversationFilesPage(files: try result.get(), truncated: filesTruncated)
  }
  /// What `download(file:to:executable:)` answers, and every
  /// `(conversationID, fileID, destination)` call recorded, in order — `nil`
  /// (the default) succeeds silently, same as the shared "not used" default
  /// this used to fall back to before this override existed.
  func downloadConversationFile(
    executable: URL, conversationID: String, fileID: String, to destination: URL
  ) async throws {
    lock.withLock {
      _downloadCalls.append((conversationID: conversationID, fileID: fileID, destination: destination))
    }
    if let error = lock.withLock({ _downloadConversationFileError }) { throw error }
  }
  func chatTranscriptMarkdown(executable: URL, conversationID: String) async throws -> String {
    lock.withLock { _transcriptRequests.append(conversationID) }
    await gate("chatTranscriptMarkdown")
    guard let result = transcriptMarkdownResult else {
      throw AgnesCLIError.invalidJSON("not used")
    }
    return try result.get()
  }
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
  func search(executable: URL, term: String, limit: Int) async throws -> SearchResponse {
    await gate("search")
    return try searchResult.get()
  }

  // Every other `AgnesCLIProviding` surface (whoami through search) is
  // unused by chat tests and comes from the shared default in
  // `AgnesCLIProvidingTestDefaults.swift`.
}
