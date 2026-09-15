import Foundation
import XCTest

@testable import AgnesDesktop

/// End-to-end over the real CLI. Gated: it needs a Python virtualenv and an
/// installed `agnes`, neither of which a plain `swift test` can assume.
///
///     AGNES_DESKTOP_INTEGRATION=1 swift test --package-path clients/macos \
///       --disable-sandbox --filter ChatIntegrationTests
final class ChatIntegrationTests: XCTestCase {
  private var server: Process?

  override func tearDown() {
    server?.terminate()
    server = nil
    super.tearDown()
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

    let url = try startFakeServer(python: python, root: root)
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
        "AGNES_CHAT_JSONL_HARD_EXIT_S": "2",
        "NO_COLOR": "1",
      ]
    )

    let connection = try await ChatSessionRunner().start(launch: launch)
    var records: [ChatRecord] = []
    var sentTurn = false

    for await record in connection.records {
      records.append(record)
      if case .session = record, !sentTurn {
        sentTurn = true
        try await connection.commands.send(.send(opID: "t1", input: "ping"))
      }
      if case .turnEnd = record {
        try await connection.commands.send(.exit(opID: "x1"))
      }
    }

    guard case .hello(let hello) = records.first else {
      return XCTFail("the first record must be HELLO, got \(String(describing: records.first))")
    }
    XCTAssertEqual(hello.protocolMajor, 1)
    XCTAssertTrue(hello.capabilities.contains("send"))

    guard case .session(let session) = records[1] else { return XCTFail("record 1 is not SESSION") }
    XCTAssertEqual(session.state, "active")

    let turnEnds = records.compactMap { record -> ChatTurnEnd? in
      if case .turnEnd(let end) = record { return end } else { return nil }
    }
    XCTAssertEqual(turnEnds.count, 1)
    XCTAssertEqual(turnEnds.first?.outcome, .finished)
    XCTAssertEqual(turnEnds.first?.remoteState, .stopped)

    let answer = records.compactMap { record -> String? in
      guard case .event(_, _, .textEnd(let content), _) = record else { return nil }
      return content
    }
    XCTAssertEqual(answer, ["pong"])

    XCTAssertEqual(records.last, .processExited(0))
  }

  private func startFakeServer(python: URL, root: URL) throws -> String {
    let process = Process()
    process.executableURL = python
    process.arguments = ["-m", "tests.chat_jsonl_fake_server"]
    process.currentDirectoryURL = root
    let output = Pipe()
    let input = Pipe()
    process.standardOutput = output
    process.standardInput = input
    try process.run()
    server = process

    var framer = ChatLineFramer()
    let deadline = Date().addingTimeInterval(20)
    while Date() < deadline {
      let chunk = output.fileHandleForReading.availableData
      if chunk.isEmpty { break }
      if let line = framer.append(chunk).first {
        return String(decoding: line, as: UTF8.self).trimmingCharacters(in: .whitespaces)
      }
    }
    throw XCTSkip("the fake server did not print its URL within 20 s")
  }
}
