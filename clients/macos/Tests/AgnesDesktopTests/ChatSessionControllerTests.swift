import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class ChatSessionControllerTests: XCTestCase {
  private let launch = ChatLaunch(
    executable: URL(fileURLWithPath: "/tmp/agnes"),
    arguments: ["chat", "--agent", "bot", "--jsonl"],
    environment: ["AGNES_NO_UPDATE_CHECK": "1"]
  )

  private let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """
  private let session = """
    {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
    "state":"active","resumed":false,"messages":[],"history_truncated":false}
    """

  private func makeController(
    runner: FakeChatSessionRunner,
    generation: Int = 1,
    startupTimeout: TimeInterval = ChatSessionController.defaultStartupTimeout,
    sink: @escaping @MainActor (Int, ChatRecord) -> Void = { _, _ in }
  ) -> ChatSessionController {
    ChatSessionController(
      generation: generation, runner: runner, launch: launch, startupTimeout: startupTimeout,
      onRecord: sink)
  }

  func testStartupReturnsReadyOnSessionAndRemembersHello() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)

    let outcome = await result
    XCTAssertEqual(
      outcome,
      .ready(
        ChatSessionInfo(
          sessionID: "s1", agentID: "a1", agentSlug: "bot", state: "active",
          resumed: false, messages: [], historyTruncated: false)))
    XCTAssertEqual(controller.hello?.protocolMajor, 1)
    XCTAssertEqual(controller.session?.sessionID, "s1")
  }

  func testStartupFailsWhenTheProtocolMajorIsNotOne() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello.replacingOccurrences(of: "\"protocol\":1", with: "\"protocol\":2"))

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("protocol"), message)
  }

  func testStartupFailsWhenARequiredCapabilityIsMissing() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(
      hello.replacingOccurrences(
        of: "[\"send\",\"cancel\",\"upload\",\"history\",\"delete\",\"exit\"]",
        with: "[\"send\",\"history\"]"))

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("cancel"), message)
    XCTAssertTrue(message.contains("exit"), message)
  }

  func testStartupFailsWhenTheFirstRecordIsNotHello() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(session)

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("HELLO"), message)
  }

  func testStartupFailsOnFatalAndKeepsTheSessionIDForLaterResume() async {
    let runner = FakeChatSessionRunner()
    var seen: [ChatRecord] = []
    let controller = makeController(runner: runner) { _, record in seen.append(record) }

    async let result = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(
      #"{"type":"FATAL","op_id":null,"code":"startup_failed","message":"session unavailable","session_id":"s9"}"#
    )

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("session unavailable"), message)
    // The FATAL is still forwarded — the model records `s9` in the list.
    XCTAssertTrue(seen.contains { if case .fatal = $0 { return true } else { return false } })
  }

  func testStartupFailsWhenTheProcessCannotLaunch() async {
    let runner = FakeChatSessionRunner(startError: .launchFailed("No such file"))
    let controller = makeController(runner: runner)

    guard case .failed(let message) = await controller.start() else {
      return XCTFail("expected failure")
    }
    XCTAssertTrue(message.contains("No such file"), message)
  }

  func testStartupFailsWhenTheChildDiesBeforeSession() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emit(.processExited(1))
    runner.finish()

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("exited"), message)
  }

  func testStartupFailsAfterTheBoundedTimeoutWhenNothingEverArrives() async {
    let runner = FakeChatSessionRunner()
    // A short injected timeout keeps this test fast; production uses
    // `ChatSessionController.defaultStartupTimeout` (10 s).
    let controller = makeController(runner: runner, startupTimeout: 0.05)

    let result = await controller.start()

    guard case .failed(let message) = result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.lowercased().contains("time"), message)
  }

  func testEveryRecordIncludingStartupOnesIsForwardedStampedWithTheGeneration() async {
    let runner = FakeChatSessionRunner()
    var stamped: [(Int, ChatRecord)] = []
    let controller = makeController(runner: runner, generation: 7) { generation, record in
      stamped.append((generation, record))
    }

    async let result = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await result

    runner.emitLine(
      #"{"type":"EVENT","op_id":"t1","sse_id":"s1:1","event":{"type":"RUN_STARTED"}}"#)
    runner.emit(.processExited(0))
    runner.finish()
    await controller.waitForStreamEnd()

    XCTAssertEqual(stamped.count, 4)
    XCTAssertTrue(stamped.allSatisfy { $0.0 == 7 })
    guard case .hello = stamped[0].1 else { return XCTFail("record 0 is not HELLO") }
    guard case .session = stamped[1].1 else { return XCTFail("record 1 is not SESSION") }
    guard case .event = stamped[2].1 else { return XCTFail("record 2 is not EVENT") }
    XCTAssertEqual(stamped[3].1, .processExited(0))
  }

  func testOnlyOneConsumerTaskIsStartedNoMatterHowManyTimesStartIsCalled() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let first = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await first
    _ = await controller.start()

    XCTAssertEqual(runner.startCount, 1)
  }

  func testShutdownForwardsThePolicyAndReturnsTheRunnerOutcome() async {
    let runner = FakeChatSessionRunner()
    runner.shutdownOutcome = .remoteExecutionUnknown
    let controller = makeController(runner: runner)

    async let started = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await started

    let outcome = await controller.shutdown(.graceful(cancelRunningTurn: "t1"))

    XCTAssertEqual(outcome, .remoteExecutionUnknown)
    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: "t1")])
  }

  func testSendReachesTheWriterAndPropagatesItsError() async throws {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let started = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await started

    try await controller.send(.send(opID: "t1", input: "ping"))
    XCTAssertEqual(runner.sentCommands(), [.send(opID: "t1", input: "ping")])

    runner.sendError = .queueFull
    do {
      try await controller.send(.send(opID: "t2", input: "again"))
      XCTFail("a writer error must reach the caller")
    } catch let error as ChatCommandError {
      XCTAssertEqual(error, .queueFull)
    }
  }

  func testStartupArmsTheWriterStdinLimitFromHello() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await result

    // `hello.limits.stdin_line_bytes` is 1048576 in the fixture above.
    XCTAssertEqual(runner.stdinLimitCalls(), [1_048_576])
  }
}
