import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class AppModelTests: XCTestCase {
  private let executablePathKey = "agnesExecutablePath"
  private let agentSlugKey = "agnesAgentSlug"

  override func setUp() {
    super.setUp()
    UserDefaults.standard.removeObject(forKey: executablePathKey)
    UserDefaults.standard.removeObject(forKey: agentSlugKey)
  }

  override func tearDown() {
    UserDefaults.standard.removeObject(forKey: executablePathKey)
    UserDefaults.standard.removeObject(forKey: agentSlugKey)
    super.tearDown()
  }

  /// Round 1, Minor 11: the navigation wiring itself had no test — a future
  /// edit could silently drop `.chat` as the first case or change the
  /// default destination without any suite catching it.
  ///
  /// Task 3: the destination list is now the web's four (spec 3.1); the
  /// fuller navigation coverage (gating, rail ordering) lives in
  /// `NavigationTests.swift`. The old marketplace catalog screen, One-shot
  /// runs and Settings left the destination list (spec 3.1's "Removed from
  /// the rail") but their underlying AppModel state and views are untouched
  /// here — Task 4 replaced the catalog screen with Library, Task 9 owns
  /// replacing Settings and adding the Developer menu that will make
  /// One-shot runs reachable again.
  func testChatIsTheFirstDestinationAndTheDefaultSelection() {
    let model = AppModel(cli: ChatTestCLI())

    XCTAssertEqual(model.selectedDestination, .chat)
    XCTAssertEqual(
      AppModel.Destination.allCases.map(\.rawValue), ["chat", "chats", "library", "agents"])
  }

  func testBootstrapResolvesAndVerifiesTheExecutable() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI()
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path

    await model.bootstrap()

    XCTAssertEqual(model.cliStatus, .ready(version: "agnes test"))
    XCTAssertFalse(model.isVerifyingCLI)
  }

  func testVersionFailureIsVisibleOnTheCLIStatus() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI(versionError: TestError.offline)
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path

    await model.bootstrap()

    let message = TestError.offline.localizedDescription
    XCTAssertEqual(model.cliStatus, .unavailable(message))
  }

  func testManualAgentRunCanBeCancelledByRequestID() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI(blockRun: true)
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path
    await model.bootstrap()
    model.agentSlug = "manual-analyst"
    model.prompt = "Keep working"

    XCTAssertTrue(model.canRun)
    model.submitRun()
    await cli.waitUntilRunStarted()
    let requestID = try XCTUnwrap(cli.capturedRunInvocation()?.requestID)
    model.stopRun()

    XCTAssertEqual(cli.capturedCancelCount(), 1)
    XCTAssertEqual(cli.capturedCancelledRequestIDs(), [requestID])
    XCTAssertTrue(model.isStoppingAgent)
    for _ in 0..<20 where model.isRunningAgent {
      await Task.yield()
    }
    XCTAssertFalse(model.isRunningAgent)
    XCTAssertEqual(model.runs.first?.state, .stopped)
    XCTAssertEqual(model.runs.first?.errorMessage, "Run stopped by you.")
    XCTAssertEqual(cli.capturedRunInvocation()?.agentSlug, "manual-analyst")
  }

  func testCompletedRunRetainsEventsAndRefreshesAgentUsage() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI()
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path
    await model.bootstrap()
    model.agentSlug = "revenue-analyst"
    model.prompt = "Explain the change"

    model.submitRun()
    await waitForAgentRunToFinish(in: model)
    for _ in 0..<50 where model.agentUsage == nil {
      await Task.yield()
    }

    let run = try XCTUnwrap(model.runs.first)
    XCTAssertEqual(run.state, .completed)
    XCTAssertEqual(run.result?.answer, "Done")
    XCTAssertEqual(run.result?.toolNames, ["agnes_query"])
    XCTAssertEqual(model.selectedRunID, run.id)
    XCTAssertEqual(model.agentUsage?.agentSlug, "revenue-analyst")
    XCTAssertEqual(model.agentUsage?.totalTokens, 250)
  }

  func testCLIVerificationCanRunWhileAnAgentRunIsActive() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI(blockRun: true)
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path
    await model.bootstrap()
    model.agentSlug = "manual-analyst"
    model.prompt = "Keep working"
    model.submitRun()
    await cli.waitUntilRunStarted()

    await model.verifyCLI()

    XCTAssertTrue(model.isRunningAgent)
    XCTAssertEqual(model.cliStatus, .ready(version: "agnes test"))
    model.stopRun()
    await waitForAgentRunToFinish(in: model)
  }

  func testCompletedRunDoesNotStayActiveWhileUsageIsLoading() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI(blockUsage: true)
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path
    await model.bootstrap()
    model.agentSlug = "manual-analyst"
    model.prompt = "Finish before usage loads"

    model.submitRun()
    await cli.waitUntilUsageStarted()

    XCTAssertFalse(model.isRunningAgent)
    XCTAssertFalse(model.isStoppingAgent)
    XCTAssertEqual(model.runs.first?.state, .completed)
    XCTAssertTrue(model.isLoadingAgentUsage)

    cli.finishUsage()
    for _ in 0..<20 where model.isLoadingAgentUsage {
      await Task.yield()
    }
    XCTAssertFalse(model.isLoadingAgentUsage)
  }

  /// Task 9 deferred Important: the same latch pattern `ChatModel.
  /// beginTerminating()` uses, applied to `AppModel` — a one-shot run
  /// requested after termination has begun must never spawn.
  func testSubmitRunIsRefusedAfterTerminationBegins() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI()
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path
    await model.bootstrap()
    model.agentSlug = "manual-analyst"
    model.prompt = "Keep working"
    XCTAssertTrue(model.canRun)

    model.beginTerminating()
    model.submitRun()

    XCTAssertFalse(model.isRunningAgent)
    XCTAssertNil(cli.capturedRunInvocation(), "a run requested after termination began must never spawn")
  }

  /// Task 8 Minor 12 (paired with the latch above): cancelling a one-shot
  /// run for termination must await the run task's own completion rather
  /// than firing the cancel and returning immediately.
  func testCancelForTerminationAwaitsTheRunTaskRatherThanFiringAndForgetting() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI(blockRun: true)
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path
    await model.bootstrap()
    model.agentSlug = "manual-analyst"
    model.prompt = "Keep working"
    model.submitRun()
    await cli.waitUntilRunStarted()

    await model.cancelForTermination()

    // If this merely fired the cancel and returned, this would be racy —
    // awaiting it must guarantee the run task has already finished by the
    // time control returns here.
    XCTAssertFalse(model.isRunningAgent)
    XCTAssertEqual(model.runs.first?.state, .stopped)
  }

  /// Re-review round 2, Important 1: `submitRun()`'s own `runTask` tail
  /// unconditionally calls `refreshAgentUsage(for:executable:)` once a run
  /// finishes — including a run that finishes *normally* (not cancelled)
  /// after termination has already begun. That call must be refused by the
  /// same latch `submitRun()` itself checks, or a fresh `agnes agent usage`
  /// child is spawned inside the shutdown window.
  func testARunFinishingAfterTerminationBeginsSpawnsNoFollowUpCLICall() async throws {
    let executable = try makeExecutable()
    defer { try? FileManager.default.removeItem(at: executable.deletingLastPathComponent()) }
    let cli = ModelTestCLI(blockRun: true)
    let model = AppModel(cli: cli)
    model.preferredExecutablePath = executable.path
    await model.bootstrap()
    model.agentSlug = "manual-analyst"
    model.prompt = "Keep working"
    model.submitRun()
    await cli.waitUntilRunStarted()

    model.beginTerminating()
    // The run finishes on its own (success), not via cancellation —
    // `runTask`'s tail still runs and still tries to refresh agent usage.
    cli.completeBlockedRun()
    await waitForAgentRunToFinish(in: model)
    // Give the (wrongly, if the guard is missing) scheduled usage refresh
    // every remaining scheduling opportunity to run before asserting it
    // never did.
    for _ in 0..<50 { await Task.yield() }

    XCTAssertEqual(
      cli.capturedAgentUsageCallCount(), 0,
      "a run finishing after termination began must never spawn agnes agent usage")
  }

  private func waitForAgentRunToFinish(in model: AppModel) async {
    for _ in 0..<50 where model.isRunningAgent {
      await Task.yield()
    }
    XCTAssertFalse(model.isRunningAgent)
  }

  private func makeExecutable() throws -> URL {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let executable = directory.appendingPathComponent("agnes")
    try "#!/bin/sh\nexit 0\n".write(to: executable, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes(
      [.posixPermissions: 0o755],
      ofItemAtPath: executable.path
    )
    return executable
  }
}

private enum TestError: LocalizedError {
  case offline

  var errorDescription: String? {
    "Agnes CLI is temporarily unavailable."
  }
}

private final class ModelTestCLI: AgnesCLIProviding, @unchecked Sendable {
  struct RunInvocation: Equatable {
    let requestID: UUID
    let agentSlug: String
    let prompt: String
  }

  private let lock = NSLock()
  private let blockRun: Bool
  private let blockUsage: Bool
  private let versionError: Error?
  private var runInvocation: RunInvocation?
  private var runContinuation: CheckedContinuation<AgentRunResult, Error>?
  private var runStarted = false
  private var runStartWaiters: [CheckedContinuation<Void, Never>] = []
  private var cancelCount = 0
  private var cancelledRequestIDs: [UUID] = []
  private var usageContinuation: CheckedContinuation<AgentUsage, Never>?
  private var usageStarted = false
  private var usageStartWaiters: [CheckedContinuation<Void, Never>] = []
  private var agentUsageCallCount = 0

  init(
    blockRun: Bool = false,
    blockUsage: Bool = false,
    versionError: Error? = nil
  ) {
    self.blockRun = blockRun
    self.blockUsage = blockUsage
    self.versionError = versionError
  }

  func version(executable: URL) async throws -> String {
    if let versionError { throw versionError }
    return "agnes test"
  }

  func agentUsage(executable: URL, agentSlug: String) async throws -> AgentUsage {
    lock.withLock { agentUsageCallCount += 1 }
    guard blockUsage else { return makeUsage(agentSlug: agentSlug) }
    return await withCheckedContinuation { continuation in
      let waiters = lock.withLock {
        usageContinuation = continuation
        usageStarted = true
        let waiters = usageStartWaiters
        usageStartWaiters.removeAll()
        return waiters
      }
      for waiter in waiters {
        waiter.resume()
      }
    }
  }

  private func makeUsage(agentSlug: String) -> AgentUsage {
    AgentUsage(
      period: "2026-08",
      agentSlug: agentSlug,
      inputTokens: 120,
      outputTokens: 80,
      cacheReadTokens: 40,
      cacheCreationTokens: 10,
      totalTokens: 250,
      budgetLimit: 1000,
      budgetRemaining: 750
    )
  }

  func runAgent(
    executable: URL,
    requestID: UUID,
    agentSlug: String,
    prompt: String
  ) async throws -> AgentRunResult {
    lock.withLock {
      runInvocation = .init(requestID: requestID, agentSlug: agentSlug, prompt: prompt)
    }
    guard blockRun else { return completedRunResult() }
    return try await withCheckedThrowingContinuation { continuation in
      let waiters = lock.withLock {
        runContinuation = continuation
        runStarted = true
        let waiters = runStartWaiters
        runStartWaiters.removeAll()
        return waiters
      }
      for waiter in waiters {
        waiter.resume()
      }
    }
  }

  func cancel(requestID: UUID) {
    let continuation: CheckedContinuation<AgentRunResult, Error>? = lock.withLock {
      guard runInvocation?.requestID == requestID else { return nil }
      cancelCount += 1
      cancelledRequestIDs.append(requestID)
      let continuation = runContinuation
      runContinuation = nil
      return continuation
    }
    continuation?.resume(throwing: CancellationError())
  }

  func cancelAll() {
    let requestID = lock.withLock { runInvocation?.requestID }
    if let requestID {
      cancel(requestID: requestID)
    }
  }

  /// Test-only completion path distinct from `cancel`: resumes a blocked
  /// `runAgent` with a normal, successful result rather than throwing —
  /// exercises the "the run finishes on its own after termination began"
  /// case, as opposed to "the run was cancelled".
  func completeBlockedRun() {
    let continuation: CheckedContinuation<AgentRunResult, Error>? = lock.withLock {
      let continuation = runContinuation
      runContinuation = nil
      return continuation
    }
    continuation?.resume(returning: completedRunResult())
  }

  func capturedAgentUsageCallCount() -> Int { lock.withLock { agentUsageCallCount } }

  // The one-shot screen never calls either of these.
  func listChatSessions(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> [ConversationRow] { [] }
  func listChatSessionsPage(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> ConversationPage { ConversationPage(rows: [], nextCursor: nil) }
  func listAgents(executable: URL) async throws -> [AgentRow] { [] }

  // Every other `AgnesCLIProviding` surface (whoami through search) is
  // unused by this one-shot-screen double and comes from the shared default
  // in `AgnesCLIProvidingTestDefaults.swift` (fix round 1, Minor 8).

  func waitUntilRunStarted() async {
    await withCheckedContinuation { continuation in
      let shouldResume = lock.withLock {
        guard !runStarted else { return true }
        runStartWaiters.append(continuation)
        return false
      }
      if shouldResume {
        continuation.resume()
      }
    }
  }

  func waitUntilUsageStarted() async {
    await withCheckedContinuation { continuation in
      let shouldResume = lock.withLock {
        guard !usageStarted else { return true }
        usageStartWaiters.append(continuation)
        return false
      }
      if shouldResume {
        continuation.resume()
      }
    }
  }

  func finishUsage() {
    let state: (CheckedContinuation<AgentUsage, Never>?, String) = lock.withLock {
      let continuation = usageContinuation
      usageContinuation = nil
      return (continuation, runInvocation?.agentSlug ?? "manual-analyst")
    }
    state.0?.resume(returning: makeUsage(agentSlug: state.1))
  }

  func capturedRunInvocation() -> RunInvocation? {
    lock.withLock { runInvocation }
  }

  func capturedCancelCount() -> Int {
    lock.withLock { cancelCount }
  }

  func capturedCancelledRequestIDs() -> [UUID] {
    lock.withLock { cancelledRequestIDs }
  }

  private func completedRunResult() -> AgentRunResult {
    AgentRunResult(
      outcome: .completed,
      answer: "Done",
      events: [
        AgentRunEvent(
          sequence: 1,
          type: "TOOL_CALL_START",
          title: "Tool call",
          detail: "agnes_query",
          rawJSON: #"{"type":"TOOL_CALL_START","name":"agnes_query"}"#
        ),
        AgentRunEvent(
          sequence: 2,
          type: "RUN_FINISHED",
          title: "Run finished",
          detail: nil,
          rawJSON: #"{"type":"RUN_FINISHED"}"#
        ),
      ],
      rawEventsJSON: #"[{"type":"RUN_FINISHED"}]"#
    )
  }
}
