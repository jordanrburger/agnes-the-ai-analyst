import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class AgnesCLIClientTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  /// The `ChatFakeChild` executable SwiftPM built next to the test bundle —
  /// `ignore-sigterm` mode also ignores SIGINT (only SIGKILL stops it),
  /// which is exactly what a pre-launch-cancel escalation test needs.
  private var fakeChild: URL {
    Bundle(for: Self.self).bundleURL
      .deletingLastPathComponent()
      .appendingPathComponent("ChatFakeChild")
  }

  func testWatchingAnArtifactAsksForNewVersionsAndCommentsLikeTheWeb() async throws {
    let runner = StubRunner(outputs: [
      .success(.init(exitCode: 0, standardOutput: "{}", standardError: ""))
    ])
    let client = AgnesCLIClient(runner: runner)

    try await client.watchArtifact(executable: executable, id: "a_1", channelID: "awc_1")

    let arguments = try XCTUnwrap(runner.capturedInvocations().first?.arguments)
    let events = try XCTUnwrap(arguments.firstIndex(of: "--events"))
    XCTAssertEqual(arguments[events + 1], "version,comment")
    XCTAssertEqual(arguments.suffix(2), ["--", "a_1"])
  }

  func testACommentBodyTravelsInAPrivateFileThatIsGoneAfterTheCall() async throws {
    for exitCode: Int32 in [0, 1] {
      let runner = CommentFileRunner(exitCode: exitCode)
      let client = AgnesCLIClient(runner: runner)

      _ = try? await client.postArtifactComment(
        executable: executable, id: "a_1", body: "secret review -- note", thread: "t_1")

      let seen = try XCTUnwrap(runner.seen)
      XCTAssertFalse(seen.arguments.contains { $0.contains("secret") || $0.hasPrefix("--body") })
      XCTAssertEqual(Array(seen.arguments.suffix(5)), ["--thread", "t_1", "--json", "--", "a_1"])
      XCTAssertEqual(seen.contents, "secret review -- note")
      XCTAssertEqual(seen.permissions, 0o600)
      XCTAssertFalse(FileManager.default.fileExists(atPath: seen.path), "exit \(exitCode)")
    }
  }

  func testVersionUsesDirectVersionArgument() async throws {
    let runner = StubRunner(outputs: [
      .success(.init(exitCode: 0, standardOutput: "agnes 1.2.3\n", standardError: ""))
    ])
    let client = AgnesCLIClient(runner: runner)

    let version = try await client.version(executable: executable)

    XCTAssertEqual(version, "agnes 1.2.3")
    let invocations = runner.capturedInvocations()
    XCTAssertEqual(
      invocations,
      [
        .init(arguments: ["--version"], environment: expectedEnvironment)
      ])
  }

  func testRunAgentKeepsHostileLookingPromptAsOneArgument() async throws {
    let prompt = "hello; rm -rf / $(whoami) && echo pwned"
    let events = """
      [
        {"type":"RUN_STARTED"},
        {"type":"TEXT_MESSAGE_CONTENT","delta":"Safe answer"},
        {"type":"RUN_FINISHED"}
      ]
      """
    let runner = StubRunner(outputs: [
      .success(.init(exitCode: 0, standardOutput: events, standardError: ""))
    ])
    let client = AgnesCLIClient(runner: runner)

    let requestID = UUID()
    let result = try await client.runAgent(
      executable: executable,
      requestID: requestID,
      agentSlug: "sales",
      prompt: prompt
    )

    XCTAssertEqual(result.answer, "Safe answer")
    XCTAssertEqual(result.outcome, .completed)
    let invocations = runner.capturedInvocations()
    XCTAssertEqual(
      invocations.first?.arguments,
      [
        "chat", "--agent", "sales", "--once", prompt, "--json",
      ])
    XCTAssertEqual(invocations.first?.arguments.count, 6)
  }

  func testRunAgentRejectsNonzeroInvalidJSONOutput() async {
    let runner = StubRunner(outputs: [
      .success(.init(exitCode: 2, standardOutput: "not json", standardError: "not logged in"))
    ])
    let client = AgnesCLIClient(runner: runner)

    await assertThrowsErrorAsync(
      try await client.runAgent(
        executable: executable,
        requestID: UUID(),
        agentSlug: "sales",
        prompt: "hi"
      )
    ) { error in
      XCTAssertEqual(
        error as? AgnesCLIError, .commandFailed(exitCode: 2, standardError: "not logged in"))
    }
  }

  func testListChatSessionsLeavesMessageCountAndPinnedNilWhenTheRowOmitsThem() async throws {
    let body = """
      [
        {"id": "s1", "title": "Revenue", "agent_id": "a1", "message_count": 4, "pinned": true},
        {"id": "s2", "title": "No counters"}
      ]
      """
    let runner = StubRunner(outputs: [
      .success(.init(exitCode: 0, standardOutput: body, standardError: ""))
    ])
    let client = AgnesCLIClient(runner: runner)

    let rows = try await client.listChatSessions(
      executable: executable, scope: .active, limit: nil, cursor: nil)

    XCTAssertEqual(rows.map(\.id), ["s1", "s2"])
    XCTAssertEqual(rows[0].messageCount, 4)
    XCTAssertEqual(rows[0].pinned, true)
    XCTAssertNil(rows[1].messageCount, "an omitted field must stay unknown, never a fake 0")
    XCTAssertNil(rows[1].pinned, "an omitted field must stay unknown, never a fake false")
  }

  func testCancelForwardsOnlyTheRequestedProcessID() async throws {
    let runner = BlockingRunner()
    let client = AgnesCLIClient(runner: runner)
    let requestID = UUID()
    let run = Task {
      try await client.runAgent(
        executable: self.executable,
        requestID: requestID,
        agentSlug: "sales",
        prompt: "hi"
      )
    }
    await runner.waitUntilStarted()

    client.cancel(requestID: UUID())
    XCTAssertEqual(runner.capturedCancelCount(), 0)
    client.cancel(requestID: requestID)

    await assertThrowsErrorAsync(try await run.value) { error in
      XCTAssertEqual(
        error as? AgnesCLIError, .commandFailed(exitCode: 130, standardError: "cancelled"))
    }
    let cancelCount = runner.capturedCancelCount()
    XCTAssertEqual(cancelCount, 1)
  }

  /// Chat discovery listings are awaited by `ChatModel`, not addressed by a
  /// caller-owned request id: cancelling the awaiting task must cancel that
  /// exact child, or quitting leaves `agnes chat sessions` running.
  func testCancellingTheAwaitingTaskCancelsTheListingChild() async throws {
    let runner = BlockingRunner()
    let client = AgnesCLIClient(runner: runner)
    let listing = Task { try await client.listChatSessions(executable: self.executable, limit: nil) }
    await runner.waitUntilStarted()

    listing.cancel()

    let deadline = Date().addingTimeInterval(2)
    while runner.capturedCancelCount() == 0, Date() < deadline {
      try await Task.sleep(nanoseconds: 2_000_000)
    }
    XCTAssertEqual(runner.capturedCancelCount(), 1, "task cancellation never reached the child")
    runner.cancelAll()  // unblocks the listing if the assertion above failed
    await assertThrowsErrorAsync(try await listing.value) { error in
      XCTAssertTrue(
        error is CancellationError,
        "a cancelled listing must surface as CancellationError, not \(error)")
    }
  }

  func testAgentUsageUsesStableJSONCommandAndDecodesBudget() async throws {
    let body = """
      {
        "period": "2026-08",
        "agent_slug": "sales",
        "input_tokens": 120,
        "output_tokens": 80,
        "cache_read_tokens": 40,
        "cache_creation_tokens": 10,
        "total_tokens": 250,
        "budget_limit": 1000,
        "budget_remaining": 750
      }
      """
    let runner = StubRunner(outputs: [
      .success(.init(exitCode: 0, standardOutput: body, standardError: ""))
    ])
    let client = AgnesCLIClient(runner: runner)

    let usage = try await client.agentUsage(executable: executable, agentSlug: "sales")

    XCTAssertEqual(
      runner.capturedInvocations().first?.arguments,
      ["agent", "usage", "sales", "--json"]
    )
    XCTAssertEqual(usage.totalTokens, 250)
    XCTAssertEqual(usage.budgetRemaining, 750)
  }

  func testRunAgentSurfacesBoundedOutputAsTruncated() async throws {
    let runner = StubRunner(outputs: [
      .success(
        .init(
          exitCode: 0,
          standardOutput: #"[{"type":"TEXT_MESSAGE_CONTENT","delta":"partial"}"#,
          standardError: "",
          standardOutputTruncated: true
        ))
    ])
    let client = AgnesCLIClient(runner: runner)

    let result = try await client.runAgent(
      executable: executable,
      requestID: UUID(),
      agentSlug: "sales",
      prompt: "hi"
    )

    XCTAssertEqual(result.outcome, .truncated)
    XCTAssertTrue(result.errorMessage?.contains("safety limit") == true)
    XCTAssertTrue(result.rawEventsJSON.contains("TEXT_MESSAGE_CONTENT"))
  }

  func testSystemRunnerDrainsButRetainsOnlyConfiguredOutputLimit() async throws {
    let runner = SystemAgnesCLIProcessRunner(
      standardOutputLimit: 8,
      standardErrorLimit: 8
    )

    let output = try await runner.run(
      requestID: UUID(),
      executable: URL(fileURLWithPath: "/usr/bin/printf"),
      arguments: ["123456789012"],
      environment: [:]
    )

    XCTAssertEqual(output.exitCode, 0)
    XCTAssertEqual(output.standardOutput, "12345678")
    XCTAssertTrue(output.standardOutputTruncated)
    XCTAssertFalse(output.standardErrorTruncated)
  }

  func testSystemRunnerCancellationBeforeProcessStartIsNotLost() async throws {
    let runner = SystemAgnesCLIProcessRunner()
    let requestID = UUID()
    runner.cancel(requestID: requestID)

    let output = try await runner.run(
      requestID: requestID,
      executable: URL(fileURLWithPath: "/bin/sleep"),
      arguments: ["5"],
      environment: [:]
    )

    XCTAssertNotEqual(output.exitCode, 0)
  }

  func testSystemRunnerCanCancelOneConcurrentChildWithoutStoppingAnother() async throws {
    let runner = SystemAgnesCLIProcessRunner()
    let slowID = UUID()
    let fastID = UUID()
    let slow = Task {
      try await runner.run(
        requestID: slowID,
        executable: URL(fileURLWithPath: "/bin/sleep"),
        arguments: ["5"],
        environment: [:]
      )
    }

    try await Task.sleep(for: .milliseconds(50))
    let fast = try await runner.run(
      requestID: fastID,
      executable: URL(fileURLWithPath: "/usr/bin/printf"),
      arguments: ["still-running"],
      environment: [:]
    )
    runner.cancel(requestID: slowID)
    let cancelled = try await slow.value

    XCTAssertEqual(fast.exitCode, 0)
    XCTAssertEqual(fast.standardOutput, "still-running")
    XCTAssertNotEqual(cancelled.exitCode, 0)
  }

  /// The pre-launch cancel path (`run(...)`'s own `process.interrupt()`
  /// right after `Process.run()`, for a request already recorded in
  /// `pendingCancellationIDs`) must escalate exactly like
  /// `cancel(requestID:)`/`cancelAll()` do. Before the fix, a bare
  /// `interrupt()` there left a child that ignores SIGINT running forever —
  /// nothing else was ever going to send it SIGTERM/SIGKILL.
  ///
  /// This asserts `escalationCountForTesting()` rather than only the
  /// eventual signal/exit code: a freshly-`exec`'d child racing against a
  /// signal sent immediately after `Process.run()` returns is not a fair
  /// fight on a lightly-loaded machine — the initial `interrupt()` reliably
  /// kills even a native, statically-fast child before it (or the dynamic
  /// linker) has run a single instruction, `escalateIfStillRunning` present
  /// or not (verified empirically: `/bin/sh`, a compiled C binary, and
  /// `python3` all die from the bare initial SIGINT 100% of the time in this
  /// environment, regardless of the fix). An outcome-only assertion would
  /// therefore pass identically before and after the fix. Counting the
  /// actual call is what makes this fail before / pass after: before the
  /// fix, the pre-launch branch never calls `escalateIfStillRunning` at all
  /// (count stays 0 no matter how the child dies); after the fix, it always
  /// does (count becomes 1), independent of which signal ultimately reaps
  /// the child.
  func testSystemRunnerEscalatesAPreLaunchCancelAgainstAChildIgnoringSIGINT() async throws {
    let runner = SystemAgnesCLIProcessRunner()
    let requestID = UUID()
    runner.cancel(requestID: requestID)

    let fakeChild = self.fakeChild
    let output = await withTaskGroup(of: AgnesCLIProcessOutput?.self) { group in
      group.addTask {
        try? await runner.run(
          requestID: requestID,
          executable: fakeChild,
          arguments: ["ignore-sigterm"],
          environment: [:]
        )
      }
      group.addTask {
        // Generous relative to `AgentRunShutdownEnvelope.worstCase` (6s),
        // but this is a bound against a hang, not a tight fit — a genuine
        // regression should fail this test promptly rather than wedge the
        // whole suite.
        try? await Task.sleep(nanoseconds: 15_000_000_000)
        return nil
      }
      let first = await group.next() ?? nil
      group.cancelAll()
      return first
    }

    XCTAssertEqual(
      runner.escalationCountForTesting(), 1,
      "the pre-launch cancel branch must call escalateIfStillRunning exactly once")

    guard let output else {
      return XCTFail(
        "the pre-launch-cancelled child was never reaped within the escalation bound")
    }
    XCTAssertNotEqual(output.exitCode, 0)
  }
}

final class AgnesCLIOutputParserTests: XCTestCase {
  func testParserConcatenatesDeltasAndCollectsTools() throws {
    let text = """
      [
        {"type":"RUN_STARTED"},
        {"type":"TEXT_MESSAGE_CONTENT","delta":"Hello"},
        {"type":"TOOL_CALL_START","name":"agnes_query"},
        {"type":"TEXT_MESSAGE_CONTENT","delta":" world"},
        {"type":"RUN_FINISHED"}
      ]
      """

    let result = try AgnesCLIOutputParser.parseAgentRun(text)

    XCTAssertEqual(result.outcome, .completed)
    XCTAssertEqual(result.answer, "Hello world")
    XCTAssertEqual(result.toolNames, ["agnes_query"])
    XCTAssertEqual(
      result.notableEvents.map(\.type),
      ["RUN_STARTED", "TOOL_CALL_START", "RUN_FINISHED"]
    )
    XCTAssertTrue(result.rawEventsJSON.contains(#""type" : "TOOL_CALL_START""#))
  }

  func testParserFallsBackToFinalContentWhenNoVisibleDeltaArrived() throws {
    let text = """
      [
        {"type":"TEXT_MESSAGE_CONTENT","delta":" \\n"},
        {"type":"TEXT_MESSAGE_END","content":"Final answer"},
        {"type":"RUN_FINISHED"}
      ]
      """

    let result = try AgnesCLIOutputParser.parseAgentRun(text)

    XCTAssertEqual(result.answer, "Final answer")
    XCTAssertTrue(result.toolNames.isEmpty)
  }

  func testParserStripsOnlyACompleteTrailingNextActionsBlock() throws {
    let text = """
      [
        {"type":"TEXT_MESSAGE_CONTENT","delta":"Answer.\\n\\n```next_actions\\n- Follow up\\n```"},
        {"type":"RUN_FINISHED"}
      ]
      """

    XCTAssertEqual(try AgnesCLIOutputParser.parseAgentRun(text).answer, "Answer.")
  }

  func testParserReturnsStructuredRunErrorAndPreservesPartialAnswer() throws {
    let text = """
      [
        {"type":"TEXT_MESSAGE_CONTENT","delta":"Partial"},
        {"type":"RUN_ERROR","message":"tool failed"},
        {"type":"RUN_FINISHED"}
      ]
      """

    let result = try AgnesCLIOutputParser.parseAgentRun(text)

    XCTAssertEqual(result.outcome, .failed)
    XCTAssertEqual(result.errorMessage, "tool failed")
    XCTAssertEqual(result.answer, "Partial")
  }

  func testRunAgentPreservesStructuredRunErrorFromValidNonzeroJSONOutput() async throws {
    let events = """
      [
        {"type":"TEXT_MESSAGE_CONTENT","delta":"Partial"},
        {"type":"RUN_ERROR","message":"tool failed"}
      ]
      """
    let runner = StubRunner(outputs: [
      .success(.init(exitCode: 1, standardOutput: events, standardError: "CLI error"))
    ])
    let client = AgnesCLIClient(runner: runner)

    let result = try await client.runAgent(
      executable: URL(fileURLWithPath: "/tmp/agnes"),
      requestID: UUID(),
      agentSlug: "sales",
      prompt: "hi"
    )

    XCTAssertEqual(result.outcome, .failed)
    XCTAssertEqual(result.errorMessage, "tool failed")
    XCTAssertEqual(result.answer, "Partial")
  }

  func testParserMarksMissingTerminalEventAsTruncated() throws {
    let text = """
      [{"type":"TEXT_MESSAGE_CONTENT","delta":"Partial"}]
      """

    let result = try AgnesCLIOutputParser.parseAgentRun(text)

    XCTAssertEqual(result.outcome, .truncated)
    XCTAssertEqual(result.answer, "Partial")
    XCTAssertNotNil(result.errorMessage)
  }
}

final class ExecutableLocatorTests: XCTestCase {
  private var root: URL!

  override func setUpWithError() throws {
    root = try makeTemporaryDirectory()
  }

  override func tearDown() {
    try? FileManager.default.removeItem(at: root)
  }

  private func resolve(
    preferred: String? = nil,
    bundled: BundledCLI = .notShipped,
    pathDirectory: URL? = nil
  ) -> Result<URL, ExecutableLocationError> {
    ExecutableLocator.resolve(
      preferredPath: preferred,
      bundledCLI: bundled,
      environment: ["PATH": pathDirectory?.path ?? ""],
      fileManager: .default,
      homeDirectory: root,
      guiSearchDirectories: []
    )
  }

  private func makeBundle(
    complete: Bool,
    trees: [String] = ["arm64"],
    process: String = "arm64",
    translated: Bool = false
  ) throws -> BundledCLI {
    let cli = root.appendingPathComponent("Resources/cli")
    let bin = cli.appendingPathComponent("bin")
    try FileManager.default.createDirectory(at: bin, withIntermediateDirectories: true)
    let launcher = try makeExecutable(named: "agnes", in: bin)
    if complete {
      for tree in trees {
        let interpreterDirectory = cli.appendingPathComponent("\(tree)/bin")
        try FileManager.default.createDirectory(at: interpreterDirectory, withIntermediateDirectories: true)
        _ = try makeExecutable(named: "python3", in: interpreterDirectory)
      }
    }
    return .shipped(launcher: launcher, architecture: process, translated: translated)
  }

  func testAnInvalidSettingsPathIsAnErrorNotAFallthrough() throws {
    let pathDirectory = root.appendingPathComponent("path")
    try FileManager.default.createDirectory(at: pathDirectory, withIntermediateDirectories: true)
    _ = try makeExecutable(named: "agnes", in: pathDirectory)
    let bundle = try makeBundle(complete: true)

    let result = resolve(
      preferred: root.appendingPathComponent("missing-agnes").path,
      bundled: bundle,
      pathDirectory: pathDirectory)

    guard case .failure(let error) = result else { return XCTFail("expected a failure") }
    XCTAssertTrue(error.message.contains("missing-agnes"))
  }

  func testSettingsPathWinsOverTheBundledCLI() throws {
    let preferred = try makeExecutable(named: "preferred-agnes", in: root)
    let bundle = try makeBundle(complete: true)

    XCTAssertEqual(
      try resolve(preferred: preferred.path, bundled: bundle).get().path, preferred.path)
  }

  func testTheBundledCLIWinsOverPathAndAnIncompleteBundleIsDamaged() throws {
    let pathDirectory = root.appendingPathComponent("path")
    try FileManager.default.createDirectory(at: pathDirectory, withIntermediateDirectories: true)
    _ = try makeExecutable(named: "agnes", in: pathDirectory)

    let complete = try makeBundle(complete: true)
    guard case .shipped(let launcher, _, _) = complete else { return XCTFail("expected a bundle") }
    XCTAssertEqual(try resolve(bundled: complete, pathDirectory: pathDirectory).get().path, launcher.path)

    try FileManager.default.removeItem(at: root.appendingPathComponent("Resources/cli/arm64"))
    guard case .failure(let error) = resolve(bundled: complete, pathDirectory: pathDirectory) else {
      return XCTFail("a damaged bundle must not fall back to PATH")
    }
    XCTAssertEqual(error.message, Vocabulary.desktopCliDamaged)
  }

  func testAPackageForTheOtherChipSaysWhichVersionToDownloadAndRosettaSaysToOpenWithoutIt() throws {
    func failure(_ bundle: BundledCLI) -> String? {
      guard case .failure(let error) = resolve(bundled: bundle) else { return nil }
      return error.message
    }

    let intelPackageOnAppleSilicon = try makeBundle(complete: true, trees: ["x86_64"], process: "arm64")
    XCTAssertEqual(failure(intelPackageOnAppleSilicon), Vocabulary.desktopCliForIntel)

    try FileManager.default.removeItem(at: root.appendingPathComponent("Resources"))
    let appleSiliconPackageOnIntel = try makeBundle(complete: true, trees: ["arm64"], process: "x86_64")
    XCTAssertEqual(failure(appleSiliconPackageOnIntel), Vocabulary.desktopCliForAppleSilicon)

    let appleSiliconPackageUnderRosetta = try makeBundle(
      complete: true, trees: ["arm64"], process: "x86_64", translated: true)
    XCTAssertEqual(failure(appleSiliconPackageUnderRosetta), Vocabulary.desktopCliOpenWithoutRosetta)

    try FileManager.default.removeItem(at: root.appendingPathComponent("Resources"))
    let bothTrees = try makeBundle(complete: true, trees: ["arm64", "x86_64"], process: "x86_64", translated: true)
    XCTAssertNotNil(try? resolve(bundled: bothTrees).get())

    try FileManager.default.removeItem(at: root.appendingPathComponent("Resources"))
    let neither = try makeBundle(complete: false, process: "x86_64", translated: true)
    XCTAssertEqual(failure(neither), Vocabulary.desktopCliDamaged)
  }

  func testPathIsSearchedOnlyWhenTheBuildShipsNoCLI() throws {
    let pathDirectory = root.appendingPathComponent("path")
    try FileManager.default.createDirectory(at: pathDirectory, withIntermediateDirectories: true)
    let onPath = try makeExecutable(named: "agnes", in: pathDirectory)

    XCTAssertEqual(try resolve(pathDirectory: pathDirectory).get().path, onPath.path)
    guard case .failure = resolve() else { return XCTFail("no CLI anywhere must be an error") }
    XCTAssertTrue(ExecutableLocator.defaultGUISearchDirectories.contains("/opt/homebrew/bin"))
    XCTAssertTrue(ExecutableLocator.defaultGUISearchDirectories.contains("/usr/local/bin"))
  }

  func testTheBundleIsOnlyAssumedWhenInfoPlistSaysSo() {
    let resources = URL(fileURLWithPath: "/Applications/Agnes.app/Contents/Resources")
    XCTAssertEqual(BundledCLI.current(infoDictionary: [:], resourceURL: resources), .notShipped)
    guard case .shipped(let launcher, _, _) = BundledCLI.current(
      infoDictionary: ["AgnesBundledCLI": true], resourceURL: resources)
    else { return XCTFail("expected a bundle") }
    XCTAssertEqual(launcher.path, "/Applications/Agnes.app/Contents/Resources/cli/bin/agnes")
  }

  private func makeTemporaryDirectory() throws -> URL {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    return directory
  }

  private func makeExecutable(named name: String, in directory: URL) throws -> URL {
    let file = directory.appendingPathComponent(name)
    try "#!/bin/sh\\nexit 0\\n".write(to: file, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: file.path)
    return file
  }
}

private let expectedEnvironment = [
  "NO_COLOR": "1",
  "AGNES_NO_UPDATE_CHECK": "1",
]

private final class StubRunner: AgnesCLIProcessRunning, @unchecked Sendable {
  struct Invocation: Equatable {
    let arguments: [String]
    let environment: [String: String]
  }

  private var queuedOutputs: [Result<AgnesCLIProcessOutput, Error>]
  private var invocations: [Invocation] = []
  private let lock = NSLock()

  init(outputs: [Result<AgnesCLIProcessOutput, Error>]) {
    queuedOutputs = outputs
  }

  func run(
    requestID: UUID,
    executable: URL,
    arguments: [String],
    environment: [String: String]
  ) async throws -> AgnesCLIProcessOutput {
    let next = lock.withLock {
      invocations.append(.init(arguments: arguments, environment: environment))
      return queuedOutputs.removeFirst()
    }
    return try next.get()
  }

  func cancel(requestID: UUID) {}

  func cancelAll() {}

  func capturedInvocations() -> [Invocation] {
    lock.withLock { invocations }
  }
}

private final class CommentFileRunner: AgnesCLIProcessRunning, @unchecked Sendable {
  struct Seen {
    let arguments: [String]
    let path: String
    let contents: String?
    let permissions: Int?
  }

  private let lock = NSLock()
  private let exitCode: Int32
  private var _seen: Seen?

  init(exitCode: Int32) { self.exitCode = exitCode }

  var seen: Seen? { lock.withLock { _seen } }

  func run(
    requestID: UUID, executable: URL, arguments: [String], environment: [String: String]
  ) async throws -> AgnesCLIProcessOutput {
    let index = arguments.firstIndex(of: "--file").map { $0 + 1 } ?? arguments.endIndex
    let path = index < arguments.endIndex ? arguments[index] : ""
    let attributes = try? FileManager.default.attributesOfItem(atPath: path)
    let seen = Seen(
      arguments: arguments, path: path,
      contents: try? String(contentsOfFile: path, encoding: .utf8),
      permissions: (attributes?[.posixPermissions] as? NSNumber)?.intValue)
    lock.withLock { _seen = seen }
    return AgnesCLIProcessOutput(
      exitCode: exitCode, standardOutput: "{}", standardError: exitCode == 0 ? "" : "Error: boom",
      standardOutputTruncated: false, standardErrorTruncated: false)
  }

  func cancel(requestID: UUID) {}
  func cancelAll() {}
}

private final class BlockingRunner: AgnesCLIProcessRunning, @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: CheckedContinuation<AgnesCLIProcessOutput, Never>?
  private var cancelCount = 0
  private var activeRequestID: UUID?
  private var started = false
  private var startWaiters: [CheckedContinuation<Void, Never>] = []

  func run(
    requestID: UUID,
    executable: URL,
    arguments: [String],
    environment: [String: String]
  ) async throws -> AgnesCLIProcessOutput {
    return await withCheckedContinuation { continuation in
      let waiters = lock.withLock {
        self.continuation = continuation
        activeRequestID = requestID
        started = true
        let waiters = startWaiters
        startWaiters.removeAll()
        return waiters
      }
      for waiter in waiters {
        waiter.resume()
      }
    }
  }

  func cancel(requestID: UUID) {
    let continuation: CheckedContinuation<AgnesCLIProcessOutput, Never>? = lock.withLock {
      guard activeRequestID == requestID else { return nil }
      cancelCount += 1
      let continuation = self.continuation
      self.continuation = nil
      activeRequestID = nil
      return continuation
    }
    continuation?.resume(
      returning: .init(exitCode: 130, standardOutput: "", standardError: "cancelled"))
  }

  func cancelAll() {
    let requestID = lock.withLock { activeRequestID }
    if let requestID {
      cancel(requestID: requestID)
    }
  }

  func waitUntilStarted() async {
    await withCheckedContinuation { continuation in
      let shouldResume = lock.withLock {
        guard !started else { return true }
        startWaiters.append(continuation)
        return false
      }
      if shouldResume {
        continuation.resume()
      }
    }
  }

  func capturedCancelCount() -> Int {
    lock.withLock { cancelCount }
  }
}

extension XCTestCase {
  fileprivate func assertThrowsErrorAsync<T>(
    _ expression: @autoclosure () async throws -> T,
    _ handler: (Error) -> Void
  ) async {
    do {
      _ = try await expression()
      XCTFail("Expected expression to throw")
    } catch {
      handler(error)
    }
  }
}
