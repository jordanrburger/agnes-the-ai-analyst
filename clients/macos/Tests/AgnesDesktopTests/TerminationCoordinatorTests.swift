import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class TerminationCoordinatorTests: XCTestCase {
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

  private func makeConnectedModel(_ runner: FakeChatSessionRunner) async -> ChatModel {
    let model = ChatModel(
      runnerFactory: { runner },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    async let opened: Void = model.openNew(agentSlug: "bot")
    // `waitUntilStarted()`, not a bare `Task.yield()`: `emitLine` before the
    // fake runner's stream continuation exists drops the line silently, and
    // `openNew()` crosses more than one scheduling turn before calling
    // `start(launch:)` on the runner.
    await runner.waitUntilStarted()
    runner.emitLine(hello)
    runner.emitLine(session)
    await opened
    return model
  }

  func testTerminationCancelsARunningTurnBeforeExitingAndRepliesExactlyOnce() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)
    chat.setDraft("ping")
    await chat.send()
    let turnOpID = chat.turn.opID!

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(replies, [true])
    XCTAssertEqual(coordinator.replyCount, 1)
    XCTAssertEqual(
      runner.shutdownCalls(), [.graceful(cancelRunningTurn: turnOpID)],
      "client obligation: cancel the in-flight turn, wait for its TURN_END, then exit")
  }

  func testAnIdleSessionIsDetachedWithoutCancellingAnything() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    coordinator.beginTermination { _ in }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)])
  }

  func testASecondTerminationRequestDoesNotReplyTwice() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies = 0
    coordinator.beginTermination { _ in replies += 1 }
    coordinator.beginTermination { _ in replies += 1 }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
    try? await Task.sleep(nanoseconds: 200_000_000)

    XCTAssertEqual(replies, 1, "reply(toApplicationShouldTerminate:) must be called exactly once")
    XCTAssertEqual(runner.shutdownCalls().count, 1)
  }

  func testTerminationWithNoLiveConnectionStillReplies() async {
    let chat = ChatModel(
      runnerFactory: { FakeChatSessionRunner() },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(replies, [true])
  }
}
