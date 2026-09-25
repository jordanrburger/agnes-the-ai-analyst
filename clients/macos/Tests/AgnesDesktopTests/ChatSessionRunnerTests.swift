import Foundation
import XCTest

@testable import AgnesDesktop

final class ChatSessionRunnerTests: XCTestCase {
  private var scratch: URL!

  override func setUpWithError() throws {
    scratch = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-chat-runner-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
  }

  override func tearDownWithError() throws {
    try? FileManager.default.removeItem(at: scratch)
  }

  // MARK: helpers

  /// The `ChatFakeChild` executable SwiftPM built next to the test bundle.
  private var fakeChild: URL {
    Bundle(for: Self.self).bundleURL
      .deletingLastPathComponent()
      .appendingPathComponent("ChatFakeChild")
  }

  /// Writes an executable `/bin/sh` script that answers one JSON command per
  /// line. `IFS= read -r` keeps the line intact; `printf '%s\n'` writes it back
  /// unbuffered.
  private func writeCommandDrivenFake(replyingToSendWith goldenName: String) throws -> URL {
    let golden = String(decoding: try ChatFixture.data(goldenName), as: UTF8.self)
    let helloAndSession = golden.split(separator: "\n").prefix(2).joined(separator: "\n")
    let turn = golden.split(separator: "\n").dropFirst(2).filter { !$0.contains("\"CLI_EXIT\"") }
      .joined(separator: "\n")
    let script = """
      #!/bin/sh
      printf '%b\\n' '\(helloAndSession.replacingOccurrences(of: "\n", with: "\\n"))'
      while IFS= read -r line; do
        case "$line" in
          *'"op": "send"'*|*'"op":"send"'*)
            printf '%b\\n' '\(turn.replacingOccurrences(of: "\n", with: "\\n"))'
            ;;
          *'"op": "exit"'*|*'"op":"exit"'*)
            printf '%b\\n' '{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"s1"}'
            exit 0
            ;;
          *)
            printf '%b\\n' '{"type":"OP_RESULT","op_id":null,"op":"other","ok":true,"result":{}}'
            ;;
        esac
      done
      printf '%b\\n' '{"type":"CLI_EXIT","op_id":null,"reason":"eof","exit_code":0,"session_id":"s1"}'
      """
    let url = scratch.appendingPathComponent("fake-cli.sh")
    try script.write(to: url, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path)
    return url
  }

  private func collect(
    _ connection: ChatConnection,
    upToTimeout seconds: TimeInterval = 10
  ) async -> [ChatRecord] {
    await withTaskGroup(of: [ChatRecord]?.self) { group in
      group.addTask {
        var records: [ChatRecord] = []
        for await record in connection.records { records.append(record) }
        return records
      }
      group.addTask {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        return nil
      }
      let first = await group.next()
      group.cancelAll()
      return first.flatMap { $0 } ?? []
    }
  }

  // MARK: launch

  func testStartThrowsWhenTheExecutableCannotBeLaunched() async {
    let runner = ChatSessionRunner()
    let launch = ChatLaunch(
      executable: scratch.appendingPathComponent("does-not-exist"),
      arguments: [],
      environment: [:]
    )
    do {
      _ = try await runner.start(launch: launch)
      XCTFail("start must throw when Process.run() fails")
    } catch let error as ChatStartupError {
      guard case .launchFailed = error else { return XCTFail("expected .launchFailed, got \(error)") }
    } catch {
      XCTFail("expected ChatStartupError, got \(error)")
    }
  }

  // MARK: delivery and ordering

  func testEveryRecordIsDeliveredInOrderEvenWithADeliberatelySlowConsumer() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(
        executable: try writeCommandDrivenFake(replyingToSendWith: "success"),
        arguments: [],
        environment: [:]
      ))

    try await connection.commands.send(.send(opID: "t1", input: "ping"))
    try await connection.commands.send(.exit(opID: "x1"))

    var records: [ChatRecord] = []
    for await record in connection.records {
      // A consumer slower than the producer must not lose or reorder anything.
      try? await Task.sleep(nanoseconds: 2_000_000)
      records.append(record)
    }

    guard case .hello = records.first else { return XCTFail("first record is not HELLO") }
    guard case .session = records[1] else { return XCTFail("second record is not SESSION") }
    XCTAssertEqual(
      records.compactMap { if case .turnEnd(let end) = $0 { return end.opID } else { return nil } },
      ["t1"]
    )
    guard case .processExited(let status) = records.last else {
      return XCTFail("stream must end with processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, 0)
  }

  func testStreamFinishesOnlyAfterProcessExitAndPipeDrainWithExactlyOneProcessExited() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["partial-eof"], environment: [:]))

    let records = await collect(connection)

    // The complete record survives; the trailing fragment is discarded.
    XCTAssertEqual(records.count, 2, "expected HELLO + processExited, got \(records)")
    guard case .hello = records[0] else { return XCTFail("record 0 is not HELLO") }
    XCTAssertEqual(records[1], .processExited(7))
    for record in records {
      if case .malformedLine = record { XCTFail("a partial final line must never be parsed") }
    }
  }

  /// A descendant of the direct child can inherit fd 1/2 and keep them open
  /// after the direct child itself has exited — `.processExited` must still
  /// be delivered, bounded by `ChatRunnerState.postExitDrainTimeout`,
  /// rather than the stream hanging forever waiting for a double EOF that
  /// will never come from this alone.
  func testADescendantHoldingThePipeDoesNotStallProcessExitedForever() async throws {
    let runner = ChatSessionRunner()
    let start = Date()
    let connection = try await runner.start(
      launch: ChatLaunch(
        executable: fakeChild, arguments: ["descendant-holds-pipe"], environment: [:]))

    let records = await collect(connection, upToTimeout: 10)
    let elapsed = Date().timeIntervalSince(start)

    // Pin the mechanism, not just the outcome — without this, the test
    // would pass unchanged even if the fake's descendant failed to hold the
    // pipe open at all (an immediate natural EOF also produces the same
    // three records, just in milliseconds instead of via the drain timer).
    // Only a genuinely held-open pipe forces `.processExited` to wait for
    // `postExitDrainTimeout`.
    XCTAssertGreaterThanOrEqual(
      elapsed, ChatRunnerState.postExitDrainTimeout,
      "processExited arrived before the drain bound — the descendant did not actually hold the pipe")

    // Both complete lines this fake wrote before forking are drained
    // normally by the ordinary readability path — only EOF (never coming
    // from this pipe alone) is what the drain timer stands in for.
    XCTAssertEqual(
      records.count, 3, "expected HELLO + CLI_EXIT + processExited, got \(records)")
    guard case .hello = records[0] else { return XCTFail("record 0 is not HELLO") }
    XCTAssertEqual(records[1], .cliExit(reason: "exit", exitCode: 0, sessionID: "s1"))
    guard case .processExited(let status) = records.last else {
      return XCTFail("stream must still end with processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, 0)
  }

  func testMultiByteCharacterSplitAcrossWritesArrivesIntact() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["split-unicode"], environment: [:]))

    let records = await collect(connection)

    XCTAssertEqual(records.first, .cliExit(reason: "exit", exitCode: 0, sessionID: "č"))
  }

  func testAMultiMegabyteSingleRecordIsDeliveredWhole() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(
        executable: fakeChild, arguments: ["big-line", "4194304"], environment: [:]))

    let records = await collect(connection, upToTimeout: 30)

    guard case .unknownRecord(let type, let raw) = records.first else {
      return XCTFail("expected the oversized record, got \(String(describing: records.first))")
    }
    XCTAssertEqual(type, "NOTICE")
    XCTAssertEqual(raw["payload"]?.stringValue?.count, 4_194_304)
  }

  // MARK: stderr

  func testStderrIsDrainedContinuouslyAndRetainedAsABoundedTail() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["flood-stderr"], environment: [:]))

    _ = await collect(connection)
    let tail = await connection.stderrTail()

    XCTAssertGreaterThan(tail.count, 0)
    XCTAssertLessThanOrEqual(
      tail.utf8.count, 64 * 1_024,
      "stderr retention must stay bounded at the 64 KiB ring"
    )
    XCTAssertTrue(tail.allSatisfy { $0 == "E" })
  }

  // MARK: commands

  func testEveryCommandIsEncodedAsOneLineCarryingItsOpID() throws {
    XCTAssertEqual(
      String(decoding: try ChatCommand.send(opID: "o1", input: "hi").jsonLine(), as: UTF8.self),
      "{\"input\":\"hi\",\"op\":\"send\",\"op_id\":\"o1\"}\n"
    )
    XCTAssertEqual(
      String(decoding: try ChatCommand.cancel(opID: "o2", targetOpID: "t1").jsonLine(), as: UTF8.self),
      "{\"op\":\"cancel\",\"op_id\":\"o2\",\"target_op_id\":\"t1\"}\n"
    )
    XCTAssertEqual(
      String(
        decoding: try ChatCommand.upload(opID: "o3", path: "/tmp/a.csv", kind: "data", asTable: "t")
          .jsonLine(), as: UTF8.self),
      "{\"as_table\":\"t\",\"kind\":\"data\",\"op\":\"upload\",\"op_id\":\"o3\",\"path\":\"/tmp/a.csv\"}\n"
    )
    XCTAssertEqual(
      String(decoding: try ChatCommand.history(opID: "o4").jsonLine(), as: UTF8.self),
      "{\"op\":\"history\",\"op_id\":\"o4\"}\n"
    )
    XCTAssertEqual(
      String(decoding: try ChatCommand.exit(opID: "o5").jsonLine(), as: UTF8.self),
      "{\"op\":\"exit\",\"op_id\":\"o5\"}\n"
    )
    // Interactivity is off in this revision: `send` carries no `interactive`.
    XCTAssertFalse(
      String(decoding: try ChatCommand.send(opID: "o6", input: "x").jsonLine(), as: UTF8.self)
        .contains("interactive"))
  }

  func testOpIDsAreUniqueWithinAProcess() {
    let generator = ChatOpIDGenerator()
    let ids = (0..<1_000).map { _ in generator.next() }
    XCTAssertEqual(Set(ids).count, 1_000)
  }

  func testAnOversizedCommandIsRefusedLocallyAgainstTheAnnouncedLimit() async throws {
    let writer = ChatCommandWriter(
      handle: FileHandle(forWritingAtPath: "/dev/null")!,
      stdinLineBytes: 128
    )
    do {
      try await writer.send(.send(opID: "o1", input: String(repeating: "x", count: 4_096)))
      XCTFail("an oversized line must be refused before it reaches the child")
    } catch let error as ChatCommandError {
      guard case .lineTooLong(let bytes, let limit) = error else {
        return XCTFail("expected .lineTooLong, got \(error)")
      }
      XCTAssertGreaterThan(bytes, limit)
      XCTAssertEqual(limit, 128)
    }
  }

  /// `stdin_line_bytes` measures the payload without its `\n` terminator,
  /// as the CLI does: a payload of exactly the limit is accepted, one byte
  /// more is refused and reported by its payload length.
  func testTheLineLimitCountsThePayloadWithoutItsTerminator() async throws {
    let command = ChatCommand.send(opID: "o1", input: String(repeating: "x", count: 64))
    let line = try command.jsonLine()
    XCTAssertEqual(line.last, UInt8(ascii: "\n"))
    let payload = line.count - 1

    let atLimit = ChatCommandWriter(
      handle: FileHandle(forWritingAtPath: "/dev/null")!, stdinLineBytes: payload)
    try await atLimit.send(command)

    let overLimit = ChatCommandWriter(
      handle: FileHandle(forWritingAtPath: "/dev/null")!, stdinLineBytes: payload - 1)
    do {
      try await overLimit.send(command)
      XCTFail("a payload one byte over the limit must be refused")
    } catch let error as ChatCommandError {
      XCTAssertEqual(error, .lineTooLong(bytes: payload, limit: payload - 1))
    }
  }

  func testStdinLineLimitCanBeArmedAfterConstructionThroughTheProtocol() async throws {
    let writer: any ChatCommandWriting = ChatCommandWriter(
      handle: FileHandle(forWritingAtPath: "/dev/null")!,
      stdinLineBytes: nil
    )
    // Unarmed: HELLO hasn't arrived yet, so no local limit is enforced.
    try await writer.send(.send(opID: "o0", input: String(repeating: "x", count: 4_096)))

    writer.setStdinLineLimit(128)
    do {
      try await writer.send(.send(opID: "o1", input: String(repeating: "x", count: 4_096)))
      XCTFail("an oversized line must be refused once the limit is armed")
    } catch let error as ChatCommandError {
      guard case .lineTooLong(let bytes, let limit) = error else {
        return XCTFail("expected .lineTooLong, got \(error)")
      }
      XCTAssertGreaterThan(bytes, limit)
      XCTAssertEqual(limit, 128)
    }
  }

  func testWritingToADeadChildThrowsInsteadOfRetrying() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["partial-eof"], environment: [:]))
    _ = await collect(connection)

    do {
      try await connection.commands.send(.send(opID: "t1", input: "ping"))
      // A write into a closed pipe may be swallowed by the OS on the first
      // attempt; the second must not be.
      try await connection.commands.send(.send(opID: "t2", input: "ping"))
      XCTFail("writing to an exited child must throw")
    } catch let error as ChatCommandError {
      switch error {
      case .writeFailed, .closed: break
      default: XCTFail("expected .writeFailed or .closed, got \(error)")
      }
    }
  }

  // MARK: shutdown

  func testGracefulShutdownCancelsTheRunningTurnThenExitsAndReportsGraceful() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(
        executable: try writeCommandDrivenFake(replyingToSendWith: "success"),
        arguments: [],
        environment: [:]
      ))

    let consumer = Task { await self.collect(connection, upToTimeout: 15) }
    let outcome = await connection.shutdown(.graceful(cancelRunningTurn: nil))
    let records = await consumer.value

    XCTAssertEqual(outcome, .graceful)
    guard case .processExited(let status) = records.last else {
      return XCTFail("expected a final processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, 0)
  }

  func testShutdownEscalatesToSIGKILLForAChildThatIgnoresSIGTERM() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["ignore-sigterm"], environment: [:]))

    let consumer = Task { await self.collect(connection, upToTimeout: 30) }
    let started = Date()
    let outcome = await connection.shutdown(.forced)
    let records = await consumer.value

    XCTAssertEqual(outcome, .forced)
    XCTAssertLessThan(
      Date().timeIntervalSince(started), 15,
      "forced shutdown must be bounded, not open-ended"
    )
    guard case .processExited(let status) = records.last else {
      return XCTFail("expected a final processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, SIGKILL)
  }

  func testGracefulShutdownStillEscalatesToSIGKILLWhenAWedgedWriteWouldOtherwiseBlockForever() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["ignore-sigterm"], environment: [:]))

    // `ignore-sigterm` never reads stdin, so a payload larger than the pipe's
    // kernel buffer blocks the writer's serial queue indefinitely — exactly
    // the wedge forced escalation exists for. Fire-and-forget: it is expected
    // to still be blocked (or to fail once the child is finally killed) when
    // this test ends.
    let hugePath = String(repeating: "x", count: 512 * 1_024)
    Task {
      try? await connection.commands.send(.upload(opID: "u1", path: hugePath, kind: "data", asTable: nil))
    }
    // Give the saturating write a moment to actually start blocking the queue
    // before the shutdown's own `exit` command queues up behind it.
    try? await Task.sleep(nanoseconds: 200_000_000)

    let consumer = Task { await self.collect(connection, upToTimeout: 30) }
    let started = Date()
    let outcome = await connection.shutdown(.graceful(cancelRunningTurn: nil))
    let records = await consumer.value

    XCTAssertEqual(outcome, .forced)
    XCTAssertLessThan(
      Date().timeIntervalSince(started), 15,
      "a wedged stdin write must not block shutdown from escalating"
    )
    guard case .processExited(let status) = records.last else {
      return XCTFail("expected a final processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, SIGKILL)
  }

  func testGracefulShutdownReturnsRemoteExecutionUnknownRatherThanForcedWhenEscalationWasStillNeeded()
    async throws
  {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["ignore-sigterm"], environment: [:]))

    let consumer = Task { await self.collect(connection, upToTimeout: 30) }
    let outcome = await connection.shutdown(.graceful(cancelRunningTurn: "t1"))
    let records = await consumer.value

    // The cancelled turn's TURN_END never arrived, so the session's remote
    // execution state is unknown; even though the child had to be escalated
    // all the way to SIGKILL, that uncertainty must survive in the outcome
    // rather than being reported as an ordinary forced shutdown.
    XCTAssertEqual(outcome, .remoteExecutionUnknown)
    guard case .processExited(let status) = records.last else {
      return XCTFail("expected a final processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, SIGKILL)
  }

  func testShutdownIsIdempotentAndASecondCallReturnsTheSameOutcome() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["flood-stderr"], environment: [:]))

    let consumer = Task { await self.collect(connection, upToTimeout: 15) }
    let first = await connection.shutdown(.graceful(cancelRunningTurn: nil))
    let second = await connection.shutdown(.forced)
    _ = await consumer.value

    XCTAssertEqual(first, second)
  }

  // MARK: bounded stdout

  /// Small caps so the tests exercise the real overflow paths without
  /// allocating the production-sized buffers.
  private static let tinyLimits = ChatStdoutLimits(maxFrameBytes: 16 * 1_024, maxBacklogBytes: 256 * 1_024)

  /// Asserts the stream carried exactly one `.transportFailed`, followed
  /// (bounded) by the child's `.processExited`, and returns the failure.
  private func assertFailedAndReaped(
    _ records: [ChatRecord], file: StaticString = #filePath, line: UInt = #line
  ) -> ChatTransportError? {
    let failures = records.compactMap { record -> ChatTransportError? in
      if case .transportFailed(let error) = record { return error }
      return nil
    }
    XCTAssertEqual(failures.count, 1, "expected exactly one transportFailed", file: file, line: line)
    guard case .processExited = records.last else {
      XCTFail(
        "the child must be shut down after an overflow, got \(String(describing: records.last))",
        file: file, line: line)
      return failures.first
    }
    return failures.first
  }

  func testAnOversizedTerminatedFrameFailsTheConnectionAndShutsTheChildDown() async throws {
    let runner = ChatSessionRunner(stdoutLimits: Self.tinyLimits)
    let connection = try await runner.start(
      launch: ChatLaunch(
        executable: fakeChild, arguments: ["big-line", "65536", "hang"], environment: [:]))

    let records = await collect(connection, upToTimeout: 20)

    let failure = assertFailedAndReaped(records)
    guard case .frameTooLarge(_, let limit) = failure else {
      return XCTFail("expected frameTooLarge, got \(String(describing: failure))")
    }
    XCTAssertEqual(limit, Self.tinyLimits.maxFrameBytes)
    XCTAssertFalse(
      records.contains { if case .unknownRecord = $0 { return true } else { return false } },
      "the oversized record must never be delivered, not even truncated")
  }

  func testAnEndlessUnterminatedLineFailsTheConnectionInsteadOfGrowingWithoutLimit() async throws {
    let runner = ChatSessionRunner(stdoutLimits: Self.tinyLimits)
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["endless-line"], environment: [:]))

    let records = await collect(connection, upToTimeout: 20)

    let failure = assertFailedAndReaped(records)
    guard case .frameTooLarge(let bytes, let limit) = failure else {
      return XCTFail("expected frameTooLarge, got \(String(describing: failure))")
    }
    XCTAssertEqual(limit, Self.tinyLimits.maxFrameBytes)
    XCTAssertGreaterThan(bytes, limit)
  }

  func testAConsumerThatFallsTooFarBehindFailsTheConnectionInsteadOfBufferingForever() async throws {
    let runner = ChatSessionRunner(stdoutLimits: Self.tinyLimits)
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["flood-records"], environment: [:]))

    // Nobody reads for a while: the child keeps writing small, valid records.
    try await Task.sleep(nanoseconds: 1_500_000_000)
    let records = await collect(connection, upToTimeout: 20)

    let failure = assertFailedAndReaped(records)
    guard case .backlogExceeded(_, let limit) = failure else {
      return XCTFail("expected backlogExceeded, got \(String(describing: failure))")
    }
    XCTAssertEqual(limit, Self.tinyLimits.maxBacklogBytes)
    // Everything that WAS delivered is whole and in order; delivery stops at
    // the failure rather than skipping ahead.
    let delivered = records.prefix { if case .transportFailed = $0 { return false } else { return true } }
    XCTAssertFalse(delivered.isEmpty)
    for (index, record) in delivered.enumerated() {
      guard case .unknownRecord(_, let raw) = record else {
        return XCTFail("record \(index) is not a flood record: \(record)")
      }
      XCTAssertEqual(raw["seq"]?.intValue, index)
    }
  }
}
