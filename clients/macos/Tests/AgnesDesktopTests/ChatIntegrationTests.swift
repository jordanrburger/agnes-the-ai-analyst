import Foundation
import XCTest

@testable import AgnesDesktop

/// End-to-end over the real CLI. Gated: it needs a Python virtualenv and an
/// installed `agnes`, neither of which a plain `swift test` can assume.
///
///     AGNES_DESKTOP_INTEGRATION=1 swift test --package-path clients/macos \
///       --disable-sandbox --filter ChatIntegrationTests
///
/// Fix round 1 / Important 5 (ruling): the turn is driven through
/// `ChatSessionController` — the production single consumer of
/// `ChatConnection.records` — rather than iterating `ChatSessionRunner`'s
/// stream directly. Every record the controller forwards is captured by
/// `RecordSink` via the `onRecord` callback, which is also where the test
/// reacts to `SESSION` and `TURN_END` to drive the turn forward.
@MainActor
final class ChatIntegrationTests: XCTestCase {
  private var server: Process?
  private var serverStdin: FileHandle?
  private var controller: ChatSessionController?

  /// Bound on the fake server printing its base URL line on stdout.
  private static let serverStartupTimeout: TimeInterval = 20
  /// Bound on waiting for `TURN_END` after `send` — generous, since this is a
  /// real CLI process plus a real (if fake) HTTP round trip.
  private static let turnEndTimeout: TimeInterval = 30
  /// Bound on the CLI actually exiting after `exit` is sent.
  private static let processExitTimeout: TimeInterval = 10
  /// Bound on the fake server exiting cleanly (stdin-close path) before
  /// `tearDown` escalates to `terminate()`.
  private static let serverStopGraceSeconds: TimeInterval = 3
  /// Matches `spawn()`'s baked-in defaults in `tests/chat_jsonl_fake_server.py`
  /// so this harness exercises the same child environment the Python
  /// integration suite does (fix round 1 / Minor 7).
  private static let hardExitSeconds = 2
  private static let stdinPollSeconds = 0.05

  override func tearDown() async throws {
    // Fix round 1 / Important 2: every path out of the test method — pass,
    // fail, thrown error, or skip after the child was created — reaches
    // `tearDown`, so shutting the CLI down here (rather than only at the end
    // of the happy path) is what actually guarantees no orphan survives.
    if let controller {
      _ = await controller.shutdown(.forced)
    }
    controller = nil

    // Fix round 1 / Minor 8: close stdin first and give the fake server its
    // documented grace window to run `_serve_standalone`'s own `finally:
    // fake.stop()` on a clean EOF, before falling back to SIGTERM — a signal
    // arrives before Python unwinds into that `finally` and would otherwise
    // mean the stdin-close stop path is never actually exercised.
    try? serverStdin?.close()
    serverStdin = nil
    if let server {
      let exitedCleanly = await raceAsyncWithTimeout(
        seconds: Self.serverStopGraceSeconds, whenTimedOut: false
      ) {
        await Self.pollUntilExited(server)
        return true
      }
      if !exitedCleanly && server.isRunning {
        server.terminate()
      }
    }
    server = nil

    try await super.tearDown()
  }

  func testARealCLISessionRunsOneTurnAndExitsCleanly() async throws {
    try XCTSkipUnless(
      ProcessInfo.processInfo.environment["AGNES_DESKTOP_INTEGRATION"] == "1",
      "set AGNES_DESKTOP_INTEGRATION=1 to run the integration test")

    let root = ChatFixture.repositoryRoot
    let python = root.appendingPathComponent(".venv/bin/python")
    let agnes = root.appendingPathComponent(".venv/bin/agnes")
    try XCTSkipUnless(
      FileManager.default.isExecutableFile(atPath: python.path)
        && FileManager.default.isExecutableFile(atPath: agnes.path),
      "the checkout has no .venv/bin/python + .venv/bin/agnes")

    let url = try await startFakeServer(python: python, root: root)
    let configDir = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-desktop-integration-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: configDir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: configDir) }

    let launch = ChatLaunch(
      executable: agnes,
      arguments: ["chat", "--agent", "bot", "--jsonl"],
      environment: [
        "AGNES_SERVER": url,
        "AGNES_TOKEN": "test",
        "AGNES_CONFIG_DIR": configDir.path,
        "AGNES_NO_UPDATE_CHECK": "1",
        "AGNES_CHAT_JSONL_HARD_EXIT_S": String(Self.hardExitSeconds),
        "AGNES_CHAT_JSONL_STDIN_POLL_S": String(Self.stdinPollSeconds),
        "PYTHONUNBUFFERED": "1",
        "NO_COLOR": "1",
      ]
    )

    let sink = RecordSink()
    let controller = ChatSessionController(
      generation: 1,
      runner: ChatSessionRunner(),
      launch: launch
    ) { _, record in
      sink.append(record)
    }
    self.controller = controller

    let startupResult = await controller.start()
    guard case .ready = startupResult else {
      return XCTFail("startup did not reach SESSION: \(startupResult)")
    }

    let hello = try XCTUnwrap(
      controller.hello, "HELLO was never recorded despite a successful startup")
    XCTAssertEqual(hello.protocolMajor, 1)
    XCTAssertTrue(hello.capabilities.contains("send"))

    let session = try XCTUnwrap(
      controller.session, "SESSION was never recorded despite a successful startup")
    XCTAssertEqual(session.state, "active")

    // Fix round 1 / Important 1 + 6: no unbounded `for await` over the raw
    // record stream. Each step below is raced against a named, enforced
    // deadline; a CLI that never emits TURN_END fails the test with a clear
    // message instead of hanging.
    try await controller.send(.send(opID: "t1", input: "ping"))

    let turnEndOutcome = await raceAsyncWithTimeout(
      seconds: Self.turnEndTimeout, whenTimedOut: TimedOutcome<ChatTurnEnd>.timedOut
    ) {
      .value(await sink.waitForTurnEnd(opID: "t1"))
    }
    guard case .value(let turnEnd) = turnEndOutcome else {
      return XCTFail("no TURN_END for op t1 within \(Self.turnEndTimeout)s")
    }

    // Fix round 1 / Important 9 (minor, promoted): correlate TURN_END with
    // the op id that was actually sent, not merely "some TURN_END arrived".
    XCTAssertEqual(turnEnd.opID, "t1")
    XCTAssertEqual(turnEnd.outcome, .finished)
    XCTAssertEqual(turnEnd.remoteState, .stopped)

    try await controller.send(.exit(opID: "x1"))

    let exited = await raceAsyncWithTimeout(
      seconds: Self.processExitTimeout, whenTimedOut: false
    ) {
      await controller.waitForStreamEnd()
      return true
    }
    XCTAssertTrue(exited, "the CLI did not exit within \(Self.processExitTimeout)s of `exit`")

    let records = sink.snapshot()

    let firstRecord = try XCTUnwrap(records.first, "no records were forwarded at all")
    guard case .hello = firstRecord else {
      return XCTFail("the first record must be HELLO, got \(firstRecord)")
    }

    let sessionRecord = try XCTUnwrap(
      records.compactMap { record -> ChatSessionInfo? in
        if case .session(let info) = record { return info } else { return nil }
      }.first,
      "no SESSION record was forwarded")
    XCTAssertEqual(sessionRecord.state, "active")

    let turnEnds = records.compactMap { record -> ChatTurnEnd? in
      if case .turnEnd(let end) = record { return end } else { return nil }
    }
    XCTAssertEqual(turnEnds.count, 1)

    // Fix round 1 / Important 4: assert the deltas the CLI actually streamed
    // ("po", "ng"), not only the `TEXT_MESSAGE_END` payload the fake put on
    // the wire — a CLI that dropped every delta would still pass on that
    // alone.
    let deltas = records.compactMap { record -> String? in
      guard case .event(_, _, .textDelta(let delta), _) = record else { return nil }
      return delta
    }
    XCTAssertEqual(deltas, ["po", "ng"])

    let answer = records.compactMap { record -> String? in
      guard case .event(_, _, .textEnd(let content), _) = record else { return nil }
      return content
    }
    XCTAssertEqual(answer, ["pong"])
    XCTAssertEqual(deltas.joined(), answer.first)

    XCTAssertEqual(records.last, .processExited(0))
  }

  /// "Continue anyway" over the real CLI: the first turn ends uncertain
  /// (`TURN_END transport_error remote_state:unknown`), after which that
  /// child refuses every `send` with `session_uncertain`. Continuing must
  /// resume the same session on a fresh child so the next send succeeds.
  func testContinueAnywayAfterAnUncertainTurnLetsTheNextSendSucceed() async throws {
    try XCTSkipUnless(
      ProcessInfo.processInfo.environment["AGNES_DESKTOP_INTEGRATION"] == "1",
      "set AGNES_DESKTOP_INTEGRATION=1 to run the integration test")
    let root = ChatFixture.repositoryRoot
    let python = root.appendingPathComponent(".venv/bin/python")
    let agnes = root.appendingPathComponent(".venv/bin/agnes")
    try XCTSkipUnless(
      FileManager.default.isExecutableFile(atPath: python.path)
        && FileManager.default.isExecutableFile(atPath: agnes.path),
      "the checkout has no .venv/bin/python + .venv/bin/agnes")

    let url = try await startFakeServer(
      python: python, root: root, extraArguments: ["--first-turn-uncertain"])
    let configDir = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-desktop-integration-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: configDir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: configDir) }

    // `ChatModel` builds its own launch; the server/auth environment (and
    // PYTHONPATH, so the CLI under test is this checkout's `cli/`, whatever
    // the venv's editable install points at) is layered on by the runner.
    let environment = [
      "AGNES_SERVER": url,
      "AGNES_TOKEN": "test",
      "AGNES_CONFIG_DIR": configDir.path,
      "AGNES_CHAT_JSONL_HARD_EXIT_S": String(Self.hardExitSeconds),
      "AGNES_CHAT_JSONL_STDIN_POLL_S": String(Self.stdinPollSeconds),
      "PYTHONPATH": root.path,
      "PYTHONUNBUFFERED": "1",
    ]
    let model = ChatModel(
      runnerFactory: { EnvironmentLayeringRunner(environment: environment) },
      cli: ChatTestCLI(),
      executableLocator: { .success(agnes) })
    defer { Task { @MainActor in _ = await model.disconnect(cancelRunningTurn: false) } }

    await model.openNew(agentSlug: "bot")
    XCTAssertTrue(model.isConnected, model.connectionError ?? "not connected")

    model.setDraft("first")
    await model.send()
    let uncertain = await Self.waitUntil(seconds: Self.turnEndTimeout) {
      model.currentState.executionMayContinue && model.turn == .idle
    }
    XCTAssertTrue(uncertain, "the first turn never ended uncertain")

    model.setDraft("second")
    await model.continueAnyway()
    XCTAssertTrue(model.canSend, model.sendBlockedReason ?? "")
    XCTAssertEqual(model.currentState.draft, "second")

    await model.send()
    let answered = await Self.waitUntil(seconds: Self.turnEndTimeout) {
      model.turn == .idle
        && model.currentState.items.contains { $0.kind == .agent && $0.text == "pong" }
    }
    let texts = model.currentState.items.map(\.text)
    XCTAssertTrue(answered, "the send after Continue anyway got no answer: \(texts)")
    XCTAssertFalse(
      texts.contains { $0.contains("session_uncertain") },
      "the CLI still refused the send as uncertain: \(texts)")
  }

  private static func waitUntil(
    seconds: TimeInterval, _ condition: @MainActor () -> Bool
  ) async -> Bool {
    let deadline = Date().addingTimeInterval(seconds)
    while !condition() {
      if Date() > deadline { return false }
      try? await Task.sleep(nanoseconds: 20_000_000)
    }
    return true
  }

  /// Fix round 1 / Important 3: a real, enforced deadline via
  /// `raceAsyncWithTimeout` (not a decorative `Date()` check between blocking
  /// reads), and a harness failure — the process exiting before printing a
  /// line, or the deadline expiring — is reported as `XCTFail`/a thrown
  /// error, never as a skip. `XCTSkip` remains reserved for the genuine
  /// environmental precondition checked before this is called.
  private func startFakeServer(
    python: URL, root: URL, extraArguments: [String] = []
  ) async throws -> String {
    let process = Process()
    process.executableURL = python
    process.arguments = ["-m", "tests.chat_jsonl_fake_server"] + extraArguments
    process.currentDirectoryURL = root
    var environment = ProcessInfo.processInfo.environment
    environment["PYTHONUNBUFFERED"] = "1"
    process.environment = environment

    let output = Pipe()
    let input = Pipe()
    let errorPipe = Pipe()
    process.standardOutput = output
    process.standardInput = input
    process.standardError = errorPipe

    let reader = LineReader()
    let stderrBuffer = ByteBuffer()
    output.fileHandleForReading.readabilityHandler = { handle in
      reader.ingest(handle.availableData)
    }
    errorPipe.fileHandleForReading.readabilityHandler = { handle in
      stderrBuffer.append(handle.availableData)
    }
    defer {
      output.fileHandleForReading.readabilityHandler = nil
      errorPipe.fileHandleForReading.readabilityHandler = nil
    }

    try process.run()
    server = process
    serverStdin = input.fileHandleForWriting

    let outcome = await raceAsyncWithTimeout(
      seconds: Self.serverStartupTimeout, whenTimedOut: LineReader.Outcome.timedOut
    ) {
      await reader.result()
    }

    switch outcome {
    case .line(let data):
      return String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespaces)
    case .eof:
      let stderrText = String(decoding: stderrBuffer.snapshot(), as: UTF8.self)
      XCTFail("the fake server exited before printing its URL. stderr:\n\(stderrText)")
      throw IntegrationTestError.serverExitedEarly(stderrText)
    case .timedOut:
      XCTFail("the fake server did not print its URL within \(Self.serverStartupTimeout)s")
      throw IntegrationTestError.serverStartupTimedOut
    }
  }

  private static func pollUntilExited(_ process: Process, pollInterval: TimeInterval = 0.05) async {
    while process.isRunning {
      try? await Task.sleep(nanoseconds: UInt64(pollInterval * 1_000_000_000))
    }
  }

  // MARK: - One-shot `--json` command fixtures (Task 12 fix round 1, C1)
  //
  // Coordinator ruling: no test in this suite spawns a real `agnes` binary.
  // These tests drive the REAL production adapter — `AgnesCLIClient` over
  // the REAL `SystemAgnesCLIProcessRunner`, a genuine `Process` spawn, real
  // argument arrays, real stdout capture and real JSON decode — against the
  // `ChatFakeChild` product built by this same package, standing in for
  // `agnes` itself. Unlike the `--jsonl` session coverage above, these
  // commands are one-shot: the fake child recognizes the argument array and
  // prints one JSON body, matching what `AgnesCLIProviding`'s command
  // builders actually send. No env gate — these run in every `swift test`
  // invocation, in CI and locally, because nothing here depends on a Python
  // virtualenv or a real `agnes` install. (The `--jsonl` session test above
  // stays env-gated: it is unrelated to this fix — it needs a real `agnes`
  // binary plus a Python virtualenv to exercise the actual streaming
  // protocol end to end, which no fake child can stand in for.)

  /// The `ChatFakeChild` executable SwiftPM built next to the test bundle —
  /// same pattern as `AgnesCLIClientTests.fakeChild` /
  /// `ChatSessionRunnerTests.fakeChild`.
  private var oneShotFakeChild: URL {
    Bundle(for: Self.self).bundleURL
      .deletingLastPathComponent()
      .appendingPathComponent("ChatFakeChild")
  }

  private func oneShotClient() -> AgnesCLIClient {
    AgnesCLIClient(runner: SystemAgnesCLIProcessRunner())
  }

  func testWhoami() async throws {
    let identity = try await oneShotClient().whoami(executable: oneShotFakeChild)
    XCTAssertEqual(identity.accountId, "u_1")
    XCTAssertEqual(identity.instance.webUrl, "https://agnes.example.com")
  }

  func testAuthStatus() async throws {
    let status = try await oneShotClient().authStatus(executable: oneShotFakeChild)
    XCTAssertTrue(status.signedIn)
    XCTAssertEqual(status.accountId, "u_1")
  }

  func testLibraryList() async throws {
    let model = try await oneShotClient().libraryList(executable: oneShotFakeChild, query: LibraryQuery())
    XCTAssertFalse(model.tabs.isEmpty)
    XCTAssertEqual(model.tabs.first?.sections.first?.rows.first?.key, "data_package:crm")
  }

  func testLibraryShow() async throws {
    let detail = try await oneShotClient().libraryShow(executable: oneShotFakeChild, kind: "data_package", id: "crm")
    XCTAssertEqual(detail.kind, "data_package")
    XCTAssertEqual(detail.detailId, "crm")
  }

  func testLibraryAdd() async throws {
    let row = try await oneShotClient().libraryAdd(executable: oneShotFakeChild, kind: "data_package", id: "web")
    XCTAssertTrue(row.access.member)
  }

  func testLibraryRemove() async throws {
    let row = try await oneShotClient().libraryRemove(executable: oneShotFakeChild, kind: "data_package", id: "web")
    XCTAssertFalse(row.access.member)
  }

  func testAgentList() async throws {
    let agents = try await oneShotClient().listAgents(executable: oneShotFakeChild)
    XCTAssertEqual(agents.map(\.slug), ["revenue", "insights"])
  }

  func testSearch() async throws {
    let response = try await oneShotClient().search(executable: oneShotFakeChild, term: "crm", limit: 5)
    XCTAssertFalse(response.groups.isEmpty)
  }

  func testChatSuggestions() async throws {
    let suggestions = try await oneShotClient().chatSuggestions(executable: oneShotFakeChild)
    XCTAssertFalse(suggestions.isEmpty)
  }

  func testChatSessionsList() async throws {
    let rows = try await oneShotClient().listChatSessions(executable: oneShotFakeChild)
    XCTAssertEqual(rows.map(\.id), ["s1", "s2"])
  }

  func testChatSessionsPin() async throws {
    let row = try await oneShotClient().pinConversation(executable: oneShotFakeChild, conversationID: "s1", pinned: true)
    XCTAssertEqual(row.id, "s1")
    XCTAssertEqual(row.pinned, true)
  }

  func testChatSessionsUnpin() async throws {
    let row = try await oneShotClient().pinConversation(executable: oneShotFakeChild, conversationID: "s1", pinned: false)
    XCTAssertEqual(row.pinned, false)
  }

  func testChatSessionsRename() async throws {
    let row = try await oneShotClient().renameConversation(
      executable: oneShotFakeChild, conversationID: "s1", title: "Renamed")
    XCTAssertEqual(row.title, "Renamed")
  }

  func testChatSessionsArchive() async throws {
    let row = try await oneShotClient().setConversationArchived(
      executable: oneShotFakeChild, conversationID: "s1", archived: true)
    XCTAssertEqual(row.archived, true)
  }

  func testChatSessionsUnarchive() async throws {
    let row = try await oneShotClient().setConversationArchived(
      executable: oneShotFakeChild, conversationID: "s1", archived: false)
    XCTAssertEqual(row.archived, false)
  }

  func testChatSessionsDelete() async throws {
    try await oneShotClient().deleteConversation(executable: oneShotFakeChild, conversationID: "s1", permanent: false)
  }

  func testChatSessionsFiles() async throws {
    let files = try await oneShotClient().conversationFiles(executable: oneShotFakeChild, conversationID: "s1")
    XCTAssertEqual(files.map(\.id), ["workspace/orders.csv", "workspace/revenue.png"])
  }

  func testChatTranscript() async throws {
    let messages = try await oneShotClient().chatTranscriptMessages(executable: oneShotFakeChild, conversationID: "s1")
    XCTAssertFalse(messages.isEmpty)
  }
}

private enum IntegrationTestError: Error {
  case serverStartupTimedOut
  case serverExitedEarly(String)
}

/// Distinguishes "the awaited value arrived" from "the deadline fired" for a
/// `raceAsyncWithTimeout` whose payload does not already have a natural
/// sentinel for that (unlike `LineReader.Outcome`, which already has `.eof`
/// alongside `.line`).
private enum TimedOutcome<T: Sendable>: Sendable {
  case value(T)
  case timedOut
}

/// Races `operation` against a bounded sleep, mirroring the shape of
/// `ChatSessionRunner`'s own internal timeout races: two unstructured `Task`s
/// report through a once-only box, so whichever finishes first resolves the
/// continuation without the caller ever waiting on the loser. Unlike
/// `withTaskGroup`, an unstructured `Task` that loses the race is not a
/// structured child the enclosing scope must await before returning — which
/// matters here because `operation` may itself be built on a plain
/// `withCheckedContinuation` with no way to cancel the in-flight wait (a
/// wedged CLI's `TURN_END` that never arrives, a process that never exits).
private func raceAsyncWithTimeout<T: Sendable>(
  seconds: TimeInterval,
  whenTimedOut: T,
  operation: @escaping @Sendable () async -> T
) async -> T {
  let box = ResumeOnceBox<T>()
  return await withCheckedContinuation { (continuation: CheckedContinuation<T, Never>) in
    box.arm(continuation)
    Task {
      let value = await operation()
      box.resume(value)
    }
    Task {
      try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
      box.resume(whenTimedOut)
    }
  }
}

/// Resumes a `CheckedContinuation` at most once, whichever of two racing
/// callers (the real event, or the timeout) gets there first.
private final class ResumeOnceBox<T: Sendable>: @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: CheckedContinuation<T, Never>?

  func arm(_ continuation: CheckedContinuation<T, Never>) {
    lock.withLock { self.continuation = continuation }
  }

  func resume(_ value: T) {
    let continuation: CheckedContinuation<T, Never>? = lock.withLock {
      let existing = self.continuation
      self.continuation = nil
      return existing
    }
    continuation?.resume(returning: value)
  }
}

/// Thread-safe sink for records forwarded by `ChatSessionController`'s
/// `onRecord` callback (which fires on the main actor, but from inside a
/// detached consumer task whose exact timing this test must not assume),
/// plus a bounded-by-caller wait for one op's `TURN_END`.
///
/// Fix round 1 / Important 5: this is what lets the test drive the real CLI
/// through the controller — the production single consumer of
/// `ChatConnection.records` — instead of iterating the runner's stream
/// itself, while still reacting to individual records (`SESSION` to send,
/// `TURN_END` to exit) the way the brief's original runner-based version did.
private final class RecordSink: @unchecked Sendable {
  private let lock = NSLock()
  private var records: [ChatRecord] = []
  private var turnEndWaiters: [String: [(ChatTurnEnd) -> Void]] = [:]

  func append(_ record: ChatRecord) {
    let outcome: (waiters: [(ChatTurnEnd) -> Void], end: ChatTurnEnd?) = lock.withLock {
      records.append(record)
      if case .turnEnd(let end) = record {
        return (turnEndWaiters.removeValue(forKey: end.opID) ?? [], end)
      }
      return ([], nil)
    }
    if let end = outcome.end {
      for resume in outcome.waiters { resume(end) }
    }
  }

  func snapshot() -> [ChatRecord] {
    lock.withLock { records }
  }

  /// Not itself bounded — callers race this against `raceAsyncWithTimeout`.
  func waitForTurnEnd(opID: String) async -> ChatTurnEnd {
    return await withCheckedContinuation { (continuation: CheckedContinuation<ChatTurnEnd, Never>) in
      let existing: ChatTurnEnd? = lock.withLock {
        if let found = records.compactMap({ record -> ChatTurnEnd? in
          if case .turnEnd(let end) = record, end.opID == opID { return end } else { return nil }
        }).first {
          return found
        }
        turnEndWaiters[opID, default: []].append { end in continuation.resume(returning: end) }
        return nil
      }
      if let existing {
        continuation.resume(returning: existing)
      }
    }
  }
}

/// Detects the fake server's one-line URL (or an early EOF) off a pipe fed by
/// a `readabilityHandler`, without blocking the reading thread on
/// `availableData` the way a plain polling loop would (fix round 1 /
/// Important 3).
private final class LineReader: @unchecked Sendable {
  enum Outcome: Sendable {
    case line(Data)
    case eof
    case timedOut
  }

  private let lock = NSLock()
  private var framer = ChatLineFramer()
  private var resolved: Outcome?
  private var waiters: [(Outcome) -> Void] = []

  func ingest(_ chunk: Data) {
    let resolution: (outcome: Outcome, waiters: [(Outcome) -> Void])? = lock.withLock {
      guard resolved == nil else { return nil }
      var newOutcome: Outcome?
      if chunk.isEmpty {
        newOutcome = .eof
      } else {
        let lines = framer.append(chunk)
        if let line = lines.first(where: { !$0.isEmpty }) {
          newOutcome = .line(line)
        }
      }
      guard let newOutcome else { return nil }
      resolved = newOutcome
      let pending = waiters
      waiters = []
      return (newOutcome, pending)
    }
    if let resolution {
      for resume in resolution.waiters { resume(resolution.outcome) }
    }
  }

  /// Not itself bounded — callers race this against `raceAsyncWithTimeout`.
  func result() async -> Outcome {
    return await withCheckedContinuation { (continuation: CheckedContinuation<Outcome, Never>) in
      let alreadyResolved: Outcome? = lock.withLock {
        if let resolved { return resolved }
        waiters.append { outcome in continuation.resume(returning: outcome) }
        return nil
      }
      if let alreadyResolved {
        continuation.resume(returning: alreadyResolved)
      }
    }
  }
}

/// Accumulates a child's stderr for failure diagnostics only.
private final class ByteBuffer: @unchecked Sendable {
  private let lock = NSLock()
  private var data = Data()

  func append(_ chunk: Data) {
    lock.withLock { data.append(chunk) }
  }

  func snapshot() -> Data {
    lock.withLock { data }
  }
}

/// Delegates to the real `ChatSessionRunner`, layering test-only environment
/// (server URL, token, config dir) over the launch `ChatModel` builds.
private struct EnvironmentLayeringRunner: ChatSessionRunning {
  let environment: [String: String]

  func start(launch: ChatLaunch) async throws -> ChatConnection {
    let layered = ChatLaunch(
      executable: launch.executable,
      arguments: launch.arguments,
      environment: launch.environment.merging(environment) { _, new in new })
    return try await ChatSessionRunner().start(launch: layered)
  }
}
